"""Daromad hisobi: to'lov cheklarini (skrinshot / PDF / ZIP) o'qib, summalarni hisoblaydi.

Admin buyruqlari:
  /cheklar         - cheklarni ommaviy yuborish rejimi (rasm, PDF, ZIP; ko'p-ko'p). Tugagach "Tugatish".
  /daromad         - jami, bugun, shu oy, o'tgan oy, oylar bo'yicha; tekshirish kerak bo'lganlar
  /daromad_tiklash - botda avval tasdiqlangan barcha to'lovlarni (boshidan) hisobga olish
  /daromad_fayl    - barcha yozuvlar CSV fayli
  /daromad_ochir ID - xato yozuvni o'chirish
Yangi tasdiqlangan to'lovlar avtomatik qo'shiladi (record_approved).
Bir xil chek ikki marta sanalmaydi (chek raqami / fayl izi / summa+vaqt bo'yicha).
"""
import asyncio
import base64
import csv
import hashlib
import html
import io
import json
import logging
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (ApplicationHandlerStop, CallbackQueryHandler, CommandHandler,
                          MessageHandler, filters)

import ai_engine
import config

log = logging.getLogger(__name__)
TZ = timezone(timedelta(hours=5))
_LOCK = threading.Lock()
MONTHS = ["Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun", "Iyul", "Avgust",
          "Sentabr", "Oktabr", "Noyabr", "Dekabr"]

SYSTEM = "Sen to'lov cheklarini o'qiydigan aniq dasturisan. Faqat JSON qaytarasan, izohsiz."
PROMPT = (
    "Bu to'lov cheki (Click, Payme, Uzum, Paynet, bank ilovasi, kartadan kartaga o'tkazma va h.k.) "
    "skrinshoti yoki PDF matni. Bugungi sana: {today}.\n"
    "Faqat bitta JSON qaytar:\n"
    '{{"is_receipt": true/false, "status": "success"|"failed"|"unknown", '
    '"amount": faqat butun son (o\'tkazilgan/qabul qilingan summa, komissiyasiz), '
    '"currency": "UZS", "datetime": "YYYY-MM-DD HH:MM" yoki "", '
    '"ref": "chek/tranzaksiya raqami yoki \'\'", "sender": "", "receiver": ""}}\n'
    "Qoidalar: «so'm», «сум», «UZS» = UZS. «1 000 000» = 1000000. Yil yozilmagan bo'lsa joriy yilni ol. "
    "Chek bo'lmasa is_receipt=false. Xato/bekor qilingan to'lov bo'lsa status=failed. "
    "Bir nechta alohida summa ko'rinsa, asosiy o'tkazma summasini ol."
)


# ------------------------------------------------------------------ baza
def _db():
    path = os.path.join(config.DATA_DIR, "income.db")
    os.makedirs(config.DATA_DIR, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS income(
        id INTEGER PRIMARY KEY AUTOINCREMENT, k TEXT UNIQUE, h TEXT, topup_id INTEGER UNIQUE,
        amount INTEGER, currency TEXT, paid_at TEXT, ref TEXT, sender TEXT, source TEXT,
        counted INTEGER, flag TEXT, fname TEXT, created TEXT)""")
    con.execute("CREATE INDEX IF NOT EXISTS ix_income_h ON income(h)")
    return con


def _now():
    return datetime.now(TZ)


# ------------------------------------------------------------------ o'qish
def _pdf_content(raw):
    """PDF -> ('text', matn) yoki ('img', [png baytlar]) yoki (None, None)."""
    for mod in ("pypdf", "PyPDF2"):
        try:
            m = __import__(mod)
            rd = m.PdfReader(io.BytesIO(raw))
            txt = "\n".join((p.extract_text() or "") for p in rd.pages[:3]).strip()
            if len(txt) >= 40:
                return "text", txt[:6000]
            break
        except Exception:  # noqa: BLE001
            continue
    try:
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "a.pdf")
            with open(src, "wb") as fh:
                fh.write(raw)
            subprocess.run(["pdftoppm", "-r", "110", "-f", "1", "-l", "2", "-png", src,
                            os.path.join(d, "p")], check=True, timeout=60,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            pages = sorted(f for f in os.listdir(d) if f.startswith("p") and f.endswith(".png"))
            imgs = [open(os.path.join(d, f), "rb").read() for f in pages]
            if imgs:
                return "img", imgs
    except Exception:  # noqa: BLE001
        pass
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(stream=raw, filetype="pdf")
        imgs = [doc[i].get_pixmap(dpi=110).tobytes("png") for i in range(min(2, len(doc)))]
        if imgs:
            return "img", imgs
    except Exception:  # noqa: BLE001
        pass
    return None, None


def _jpeg(raw):
    try:
        import visionread
        return visionread._jpeg(raw)
    except Exception:  # noqa: BLE001
        return raw


def _parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None


def _num(v):
    s = re.sub(r"[^0-9.,]", "", str(v or ""))
    if not s:
        return 0
    if re.search(r"[.,]\d{1,2}$", s):        # 1500.00 / 1500,50 -> butun qism
        s = re.split(r"[.,]", s)[0] if s.count(".") + s.count(",") == 1 else re.sub(r"[.,]\d{1,2}$", "", s)
    s = re.sub(r"[.,]", "", s)
    try:
        return int(s)
    except ValueError:
        return 0


def read_receipt(raw, fname=""):
    """Chek baytlaridan dict yoki None (o'qib bo'lmadi)."""
    is_pdf = raw[:4] == b"%PDF" or fname.lower().endswith(".pdf")
    content = [{"type": "text", "text": PROMPT.format(today=_now().strftime("%Y-%m-%d"))}]
    if is_pdf:
        kind, data = _pdf_content(raw)
        if kind == "text":
            content.append({"type": "text", "text": "Chek matni:\n" + data})
        elif kind == "img":
            for im in data:
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                            "data": base64.b64encode(_jpeg(im)).decode("ascii")}})
        else:
            return None
    else:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(_jpeg(raw)).decode("ascii")}})
    models = ai_engine._models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""), [config.ANTHROPIC_MODEL])
    for model in models:
        for _ in range(2):
            try:
                out = ai_engine._anthropic_raw(model, content, 500, SYSTEM, 60)
            except Exception as exc:  # noqa: BLE001
                log.warning("Chek o'qish xato: %s", str(exc)[:200])
                continue
            js = _parse_json(out)
            if js is not None:
                return js
    return None


# ------------------------------------------------------------------ yozish
def _norm_ref(ref):
    return re.sub(r"[^0-9A-Za-z]", "", str(ref or "")).lower()


def add(raw, fname="", source="yuklangan", topup_id=None, fallback_amount=None):
    """('new'|'dup'|'skip'|'fail', ma'lumot). Sinxron (thread ichida chaqiring)."""
    h = hashlib.md5(raw).hexdigest()
    with _LOCK:
        con = _db()
        try:
            if topup_id is not None and con.execute("SELECT 1 FROM income WHERE topup_id=?", (topup_id,)).fetchone():
                return "dup", {"why": "to'lov #%s avval qo'shilgan" % topup_id}
            if con.execute("SELECT 1 FROM income WHERE h=?", (h,)).fetchone():
                return "dup", {"why": "bir xil fayl"}
        finally:
            con.close()
    js = read_receipt(raw, fname)          # tarmoq so'rovi — qulf tashqarisida
    flag, counted = [], 1
    amount, cur, paid, ref, sender = 0, "UZS", "", "", ""
    if js is not None and js.get("is_receipt") is False:      # o'qildi, lekin chek emas
        return "skip", {"why": "chek emas"}
    if js is None:
        if fallback_amount:
            amount, counted = int(fallback_amount), 1
            flag.append("chek o'qilmadi, tasdiqlangan summa olindi")
        else:
            return "fail", {"why": "o'qib bo'lmadi"}
    else:
        amount = _num(js.get("amount"))
        cur = (str(js.get("currency") or "UZS").upper().replace("SUM", "UZS").replace("SO'M", "UZS")) or "UZS"
        paid = str(js.get("datetime") or "").strip()
        ref = str(js.get("ref") or "").strip()
        sender = str(js.get("sender") or "").strip()[:60]
        if str(js.get("status")) == "failed":
            counted = 0
            flag.append("to'lov muvaffaqiyatsiz")
        if cur != "UZS":
            counted = 0
            flag.append("valyuta %s: hisobga olinmadi" % cur)
        if amount <= 0:
            if fallback_amount:
                amount = int(fallback_amount)
                flag.append("summa o'qilmadi, tasdiqlangan summa olindi")
            else:
                return "fail", {"why": "summa topilmadi"}
        elif fallback_amount and int(fallback_amount) != amount:
            flag.append("tasdiq summasi %s edi" % fallback_amount)
        if not re.match(r"^\d{4}-\d{2}-\d{2}", paid):
            paid = ""
            flag.append("sana chekda yo'q")
    paid_at = paid or _now().strftime("%Y-%m-%d %H:%M")
    nref = _norm_ref(ref)
    k = ("r:" + nref) if len(nref) >= 5 else ("h:" + h)
    with _LOCK:
        con = _db()
        try:
            if con.execute("SELECT 1 FROM income WHERE k=?", (k,)).fetchone():
                return "dup", {"why": "bir xil chek raqami"}
            if not nref and paid and con.execute(
                    "SELECT 1 FROM income WHERE amount=? AND paid_at=? AND ref=''", (amount, paid_at)).fetchone():
                return "dup", {"why": "bir xil summa va vaqt"}
            cur_ = con.execute(
                "INSERT INTO income(k,h,topup_id,amount,currency,paid_at,ref,sender,source,counted,flag,fname,created)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (k, h, topup_id, amount, cur, paid_at, ref, sender, source, counted, "; ".join(flag),
                 fname[:80], _now().strftime("%Y-%m-%d %H:%M")))
            con.commit()
            return "new", {"id": cur_.lastrowid, "amount": amount, "counted": counted,
                           "flag": "; ".join(flag), "paid_at": paid_at}
        finally:
            con.close()


# ------------------------------------------------------------------ hisobot
def _m(n):
    return "{:,}".format(int(n or 0)).replace(",", " ")


def report_html():
    with _LOCK:
        con = _db()
        try:
            rows = con.execute("SELECT * FROM income").fetchall()
        finally:
            con.close()
    ok = [r for r in rows if r["counted"]]
    now = _now()
    today = now.strftime("%Y-%m-%d")
    this_m = now.strftime("%Y-%m")
    prev = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    d30 = (now - timedelta(days=30)).strftime("%Y-%m-%d")

    def tot(f):
        sel = [r for r in ok if f(r["paid_at"][:10])]
        return sum(r["amount"] for r in sel), len(sel)

    all_s, all_n = tot(lambda d: True)
    lines = ["\U0001f4b0 <b>Daromad hisoboti</b>", "",
             "Jami: <b>%s so'm</b> (%d ta chek)" % (_m(all_s), all_n)]
    if ok:
        first = min(r["paid_at"][:10] for r in ok)
        lines.append("Birinchi chek: %s" % first)
    for title, f in (("Bugun", lambda d: d == today), ("Shu oy", lambda d: d[:7] == this_m),
                     ("O'tgan oy", lambda d: d[:7] == prev), ("Oxirgi 30 kun", lambda d: d >= d30)):
        s, n = tot(f)
        lines.append("%s: %s so'm (%d)" % (title, _m(s), n))
    by = {}
    for r in ok:
        by.setdefault(r["paid_at"][:7], [0, 0])
        by[r["paid_at"][:7]][0] += r["amount"]
        by[r["paid_at"][:7]][1] += 1
    if by:
        lines += ["", "<b>Oylar bo'yicha</b>"]
        for ym in sorted(by, reverse=True)[:14]:
            try:
                name = "%s %s" % (MONTHS[int(ym[5:7]) - 1], ym[:4])
            except (ValueError, IndexError):
                name = ym
            lines.append("%s: %s so'm (%d)" % (name, _m(by[ym][0]), by[ym][1]))
    chk = [r for r in rows if r["flag"]]
    if chk:
        lines += ["", "⚠️ <b>Tekshirish kerak: %d ta</b>" % len(chk)]
        for r in chk[:15]:
            lines.append("#%d — %s so'm — %s%s" % (r["id"], _m(r["amount"]), html.escape(r["flag"], quote=False),
                                                   "" if r["counted"] else " (sanalmagan)"))
        lines.append("Xato bo'lsa: /daromad_ochir ID")
    if not rows:
        lines += ["", "Hozircha yozuv yo'q. Cheklarni /cheklar orqali yuboring "
                      "yoki /daromad_tiklash bilan botdagi tasdiqlanganlarni oling."]
    return "\n".join(lines)


def summary_dict():
    """Sayt admin paneli uchun: jami, oylar bo'yicha, tekshirish kerak soni."""
    with _LOCK:
        con = _db()
        try:
            rows = con.execute("SELECT * FROM income").fetchall()
        finally:
            con.close()
    ok = [r for r in rows if r["counted"]]
    now = _now()
    today, this_m = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")
    months = {}
    for r in ok:
        e = months.setdefault(r["paid_at"][:7], [0, 0])
        e[0] += r["amount"]
        e[1] += 1
    return {
        "total": sum(r["amount"] for r in ok), "count": len(ok),
        "today": sum(r["amount"] for r in ok if r["paid_at"][:10] == today),
        "month": sum(r["amount"] for r in ok if r["paid_at"][:7] == this_m),
        "review": sum(1 for r in rows if r["flag"]),
        "months": [{"month": k, "sum": v[0], "count": v[1]} for k, v in sorted(months.items(), reverse=True)[:24]],
        "recent": [{"id": r["id"], "paid_at": r["paid_at"], "amount": r["amount"], "flag": r["flag"],
                    "counted": r["counted"], "source": r["source"]}
                   for r in sorted(rows, key=lambda x: x["paid_at"], reverse=True)[:60]],
    }


def export_csv():
    with _LOCK:
        con = _db()
        try:
            rows = con.execute("SELECT * FROM income ORDER BY paid_at").fetchall()
        finally:
            con.close()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "sana", "summa", "valyuta", "sanaladi", "chek_raqami", "yuboruvchi", "manba", "izoh", "fayl"])
    for r in rows:
        w.writerow([r["id"], r["paid_at"], r["amount"], r["currency"], r["counted"], r["ref"],
                    r["sender"], r["source"], r["flag"], r["fname"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")


# ------------------------------------------------------------------ Telegram
_H = {}


def _admin(update):
    try:
        return update.effective_user.id == _H["admin_id"]()
    except Exception:  # noqa: BLE001
        return False


async def _fetch(bot, file_id):
    f = await bot.get_file(file_id)
    return bytes(await f.download_as_bytearray())


async def record_approved(bot, topup):
    """Admin tasdiqlagan to'lovni avtomatik daromadga qo'shadi (fon vazifasi)."""
    try:
        tid = topup.get("id")
        amount = int(topup.get("amount") or 0)
        file_id = topup.get("file_id")
        if not file_id:
            full = _H["payments"].get_topup(tid) or {}
            file_id = full.get("file_id")
        raw = None
        if file_id:
            try:
                raw = await _fetch(bot, file_id)
            except Exception:  # noqa: BLE001
                raw = None
        if raw is None:
            raw = ("topup:%s:%s" % (tid, amount)).encode()
            with _LOCK:
                con = _db()
                try:
                    con.execute(
                        "INSERT OR IGNORE INTO income(k,h,topup_id,amount,currency,paid_at,ref,sender,source,counted,flag,fname,created)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("t:%s" % tid, hashlib.md5(raw).hexdigest(), tid, amount, "UZS",
                         _now().strftime("%Y-%m-%d %H:%M"), "", "", "tasdiq", 1,
                         "chek fayli olinmadi, tasdiqlangan summa", "", _now().strftime("%Y-%m-%d %H:%M")))
                    con.commit()
                finally:
                    con.close()
            return
        await asyncio.to_thread(add, raw, "topup_%s" % tid, "tasdiq", tid, amount)
    except Exception:  # noqa: BLE001
        log.exception("Daromadga qo'shishda xato")


def _files_of(msg):
    out = []
    if msg.photo:
        out.append((msg.photo[-1].file_id, "photo.jpg"))
    elif msg.document:
        d = msg.document
        out.append((d.file_id, d.file_name or "file"))
    return out


async def cmd_cheklar(update, context):
    if not _admin(update):
        return
    context.user_data["inc"] = {"new": 0, "dup": 0, "skip": 0, "fail": [], "sum": 0, "pending": 0, "status": None,
                                "low": 0}
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Tugatish", callback_data="inc:done")]])
    await update.effective_message.reply_text(
        "\U0001f4e5 <b>Cheklarni yuboring</b>\n\nRasm (skrinshot), PDF yoki ZIP — ko'p-ko'p tashlayveraring. "
        "Bir xil chek ikki marta sanalmaydi.\nHammasi yuborilgach <b>«Tugatish»</b> tugmasini bosing.",
        reply_markup=kb, parse_mode=ParseMode.HTML)


async def _process(context, st, raw, name, msg):
    kind = "new"
    try:
        names = []
        if name.lower().endswith(".zip") or raw[:2] == b"PK":
            try:
                zf = zipfile.ZipFile(io.BytesIO(raw))
                for zi in zf.infolist()[:400]:
                    if zi.filename.lower().endswith((".jpg", ".jpeg", ".png", ".pdf", ".webp")) \
                            and not os.path.basename(zi.filename).startswith(".") and zi.file_size < 15_000_000:
                        names.append((os.path.basename(zi.filename), zf.read(zi)))
            except Exception:  # noqa: BLE001
                st["fail"].append(name + " (zip ochilmadi)")
                return
        else:
            names.append((name, raw))
        for nm, data in names:
            res, info = await asyncio.to_thread(add, data, nm, "yuklangan")
            if res == "new":
                st["new"] += 1
                if info["counted"]:
                    st["sum"] += info["amount"]
                if info["flag"]:
                    st["low"] += 1
            elif res == "dup":
                st["dup"] += 1
            elif res == "skip":
                st["skip"] += 1
            else:
                st["fail"].append("%s (%s)" % (nm, info.get("why", "")))
    except Exception:  # noqa: BLE001
        log.exception("Chek qayta ishlashda xato")
        st["fail"].append(name)
    finally:
        st["pending"] -= 1


async def on_file(update, context):
    st = context.user_data.get("inc")
    if not st or not _admin(update):
        return
    msg = update.effective_message
    files = _files_of(msg)
    if not files:
        return
    for fid, name in files:
        st["pending"] += 1
        try:
            raw = await _fetch(context.bot, fid)
        except Exception as exc:  # noqa: BLE001
            st["pending"] -= 1
            st["fail"].append("%s (yuklab bo'lmadi: %s)" % (name, str(exc)[:40]))
            continue
        await _process(context, st, raw, name, msg)
    done = st["new"] + st["dup"] + st["skip"] + len(st["fail"])
    if done % 5 == 0 or done <= 2:
        try:
            await msg.reply_text("⏳ %d ta o'qildi — jami hozircha %s so'm" % (done, _m(st["sum"])),
                                 disable_notification=True)
        except Exception:  # noqa: BLE001
            pass
    raise ApplicationHandlerStop


async def cb_done(update, context):
    q = update.callback_query
    if not _admin(update):
        await q.answer("Faqat admin", show_alert=True)
        return
    await q.answer()
    st = context.user_data.get("inc")
    if not st:
        await q.message.reply_text("Rejim yoqilmagan. /cheklar")
        raise ApplicationHandlerStop
    for _ in range(300):                      # tugayotgan fayllarni kutamiz
        if st["pending"] <= 0:
            break
        await asyncio.sleep(2)
    context.user_data.pop("inc", None)
    lines = ["✅ <b>Cheklar o'qildi</b>", "",
             "Yangi qo'shildi: <b>%d</b> ta (+%s so'm)" % (st["new"], _m(st["sum"])),
             "Takroriy (sanalmadi): %d" % st["dup"]]
    if st["skip"]:
        lines.append("Chek emas: %d" % st["skip"])
    if st["low"]:
        lines.append("Tekshirish kerak: %d (/daromad da ko'rinadi)" % st["low"])
    if st["fail"]:
        lines.append("⚠️ O'qilmadi: %d" % len(st["fail"]))
        lines += ["• " + html.escape(x, quote=False) for x in st["fail"][:15]]
        lines.append("Shularni aniqroq qilib qayta yuboring.")
    await q.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
    await q.message.reply_text(report_html(), parse_mode=ParseMode.HTML)
    raise ApplicationHandlerStop


async def cmd_daromad(update, context):
    if not _admin(update):
        return
    await update.effective_message.reply_text(report_html(), parse_mode=ParseMode.HTML)


async def cmd_fayl(update, context):
    if not _admin(update):
        return
    await update.effective_message.reply_document(document=io.BytesIO(export_csv()), filename="daromad.csv",
                                        caption="Barcha yozuvlar (Excel'da ochiladi)")


async def cmd_ochir(update, context):
    if not _admin(update):
        return
    try:
        rid = int(context.args[0])
    except (IndexError, ValueError):
        await update.effective_message.reply_text("Format: /daromad_ochir ID (ID /daromad da ko'rinadi)")
        return
    with _LOCK:
        con = _db()
        try:
            n = con.execute("DELETE FROM income WHERE id=?", (rid,)).rowcount
            con.commit()
        finally:
            con.close()
    await update.effective_message.reply_text("O'chirildi." if n else "Bunday ID yo'q.")


async def cmd_tiklash(update, context):
    """Botda avval tasdiqlangan hamma to'lovlarni (1-chi to'lovdan boshlab) daromadga qo'shadi."""
    if not _admin(update):
        return
    pay = _H["payments"]
    msg = await update.effective_message.reply_text("⏳ Botdagi tasdiqlangan to'lovlar qidirilmoqda...")
    miss, tid, found, added, errs = 0, 0, 0, 0, 0
    while miss < 60 and tid < 20000:
        tid += 1
        try:
            row = pay.get_topup(tid)
        except Exception:  # noqa: BLE001
            row = None
        if not row:
            miss += 1
            continue
        miss = 0
        if row.get("status") != "approved":
            continue
        found += 1
        with _LOCK:
            con = _db()
            try:
                have = con.execute("SELECT 1 FROM income WHERE topup_id=?", (tid,)).fetchone()
            finally:
                con.close()
        if have:
            continue
        await record_approved(context.bot, row)
        added += 1
        if added % 10 == 0:
            try:
                await msg.edit_text("⏳ %d ta qo'shildi..." % added)
            except Exception:  # noqa: BLE001
                pass
    await update.effective_message.reply_text("Botda tasdiqlangan: %d ta, yangi qo'shildi: %d." % (found, added))
    await update.effective_message.reply_text(report_html(), parse_mode=ParseMode.HTML)


# ------------------------------------------------------------------ admin menyu
ADMIN_LABEL = "\U0001f6e1 Admin hisob-kitob"


def _admin_kb():
    site = ""
    try:
        site = (_H.get("site_url") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    rows = [
        [InlineKeyboardButton("\U0001f4ca Daromad hisoboti", callback_data="adm:report"),
         InlineKeyboardButton("\u23f3 Kutilayotgan to'lovlar", callback_data="adm:pending")],
        [InlineKeyboardButton("\U0001f4e5 Cheklarni o'qitish", callback_data="adm:cheklar"),
         InlineKeyboardButton("\U0001f504 Tasdiqlanganlarni olish", callback_data="adm:restore")],
        [InlineKeyboardButton("\U0001f4c4 CSV fayl", callback_data="adm:csv")],
    ]
    if site.startswith("http"):
        rows.append([InlineKeyboardButton("\U0001f310 Sayt admin paneli", url=site)])
    return InlineKeyboardMarkup(rows)


async def cmd_admin(update, context):
    if not _admin(update):
        return
    await update.effective_message.reply_text(
        "\U0001f6e1 <b>Admin hisob-kitob</b>\n\nQuyidagilardan birini tanlang:",
        reply_markup=_admin_kb(), parse_mode=ParseMode.HTML)
    raise ApplicationHandlerStop


async def cb_admin(update, context):
    q = update.callback_query
    if not _admin(update):
        await q.answer("Faqat admin", show_alert=True)
        return
    await q.answer()
    act = q.data.split(":", 1)[1]
    if act == "report":
        await cmd_daromad(update, context)
    elif act == "cheklar":
        await cmd_cheklar(update, context)
    elif act == "csv":
        await cmd_fayl(update, context)
    elif act == "restore":
        await cmd_tiklash(update, context)
    elif act == "pending":
        pay = _H["payments"]
        rows = pay.pending_topups(limit=10)
        if not rows:
            await q.message.reply_text("\u23f3 Kutilayotgan to'lov yo'q.")
        for r in rows:
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("\u2705 Tasdiqlash", callback_data="pay:ok:%d" % r["id"]),
                InlineKeyboardButton("\u274c Rad etish", callback_data="pay:no:%d" % r["id"])]])
            text = "#%d — ID <code>%d</code>, <b>%s so'm</b>" % (r["id"], r["user_id"], _m(r["amount"]))
            try:
                if r.get("file_kind") == "photo":
                    await q.message.reply_photo(photo=r["file_id"], caption=text, reply_markup=kb,
                                                parse_mode=ParseMode.HTML)
                else:
                    await q.message.reply_document(document=r["file_id"], caption=text, reply_markup=kb,
                                                   parse_mode=ParseMode.HTML)
            except Exception:  # noqa: BLE001
                await q.message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
    raise ApplicationHandlerStop


def _patch_menu(admin_id_fn):
    """Admin uchun pastki menyuga «Admin hisob-kitob» tugmasini qo'shadi (boshqalarga ko'rinmaydi)."""
    from telegram import Bot, KeyboardButton, ReplyKeyboardMarkup
    if getattr(Bot, "_inc_menu_patched", False):
        return
    orig = Bot.send_message

    async def send_message(self, chat_id=None, text=None, *a, **kw):
        rm = kw.get("reply_markup")
        try:
            if isinstance(rm, ReplyKeyboardMarkup) and chat_id == admin_id_fn():
                flat = [getattr(b, "text", b) for row in rm.keyboard for b in row]
                if flat and ADMIN_LABEL not in flat and not any(isinstance(x, str) and x.startswith("\U0001f6e1") for x in flat):
                    # faqat asosiy pastki menyu (ichida «Balans» tugmasi bor) uchun
                    if any("Balans" in str(x) or "Баланс" in str(x) or "Балланс" in str(x) for x in flat):
                        rows = [list(r) for r in rm.keyboard] + [[KeyboardButton(ADMIN_LABEL)]]
                        kw["reply_markup"] = ReplyKeyboardMarkup(
                            rows, resize_keyboard=True, is_persistent=True,
                            input_field_placeholder=getattr(rm, "input_field_placeholder", None))
        except Exception:  # noqa: BLE001
            pass
        return await orig(self, chat_id, text, *a, **kw)

    Bot.send_message = send_message
    Bot._inc_menu_patched = True


def install(app, helpers):
    """helpers: admin_id (funksiya), payments (modul)."""
    _H.update(helpers)
    app.add_handler(CommandHandler("cheklar", cmd_cheklar), group=-4)
    app.add_handler(CommandHandler("daromad", cmd_daromad), group=-4)
    app.add_handler(CommandHandler("daromad_fayl", cmd_fayl), group=-4)
    app.add_handler(CommandHandler("daromad_ochir", cmd_ochir), group=-4)
    app.add_handler(CommandHandler("daromad_tiklash", cmd_tiklash), group=-4)
    app.add_handler(CallbackQueryHandler(cb_done, pattern="^inc:done$"), group=-4)
    app.add_handler(CallbackQueryHandler(cb_admin, pattern="^adm:"), group=-4)
    app.add_handler(CommandHandler("admin", cmd_admin), group=-4)
    app.add_handler(MessageHandler(filters.Regex(r"^\U0001f6e1") & filters.TEXT, cmd_admin), group=-4)
    try:
        _patch_menu(_H["admin_id"])
    except Exception:  # noqa: BLE001
        log.exception("Admin tugmasini menyuga qo'shib bo'lmadi")
    app.add_handler(MessageHandler((filters.PHOTO | filters.Document.ALL) & ~filters.COMMAND, on_file), group=-4)
