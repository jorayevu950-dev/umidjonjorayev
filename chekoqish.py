# -*- coding: utf-8 -*-
"""Chekni tizim o'qib, kichik summalarni avtomatik tasdiqlaydi.
Shartlar: summa so'ralgan summaga teng (yoki bank komissiyasi qadar ko'proq, standart +2%), <= CHEK_AVTO_LIMIT (standart 50 000), qabul qiluvchi karta bizniki,
chek yangi (36 soat ichida), holati muvaffaqiyatli, takrorlanmagan, tahrirlangan ko'rinmaydi.
Aks holda hech narsa o'zgarmaydi - chek avvalgidek adminga tasdiqlashga qoladi."""
import asyncio
import base64
import datetime
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import threading

log = logging.getLogger("chekoqish")

ENABLED = os.environ.get("CHEK_AVTO", "1") != "0"
LIMIT = int(os.environ.get("CHEK_AVTO_LIMIT", "50000"))
KOM_PCT = float(os.environ.get("CHEK_KOMISSIYA_FOIZ", "2"))   # bank komissiyasi uchun yo'l qo'yiladigan ortiqcha foiz
QABUL_ISM = os.environ.get("CHEK_QABUL_ISM", "Jo'rayev Umidjon")   # Click QR cheklarida karta ko'rinmaydi: qabul qiluvchi ismi bo'yicha tekshiriladi
MAX_AGE_H = float(os.environ.get("CHEK_AVTO_SOAT", "36"))
_DB_LOCK = threading.Lock()
TZ = datetime.timezone(datetime.timedelta(hours=5))

SYSTEM = ("Sen to'lov cheklarini o'qiydigan tekshiruvchisan. Faqat JSON qaytarasan, izoh yozmaysan. "
          "Rasmda ko'rinmagan narsani o'ylab topmaysan: ko'rinmasa null yoz.")
PROMPT = """Bugungi sana: {today} (Toshkent vaqti). Bu rasm yoki matn to'lov (pul o'tkazma) cheki bo'lsa, quyidagi JSON ni qaytar:
{{"is_receipt": true/false,            // Click/Payme/Paynet/Beepul/Anorbank/Humo/Uzum kabi ilova cheki (skrinshot yoki PDF)
 "success": true/false/null,          // holati muvaffaqiyatli: Muvaffaqiyatli, Успешно, Operatsiya bajarildi, O'tkazma yuborildi, Pul jo'natildi / Egasiga yetib bordi / O'tdi, Bajarildi
 "amount": butun son yoki null,       // QABUL QILUVCHI OLADIGAN summa so'mda (komissiyasiz). Masalan "Jami 5 040" va "Summa 5 000" bo'lsa 5000; "4 028" va "Qabul qiluvchi oladi 4 000" bo'lsa 4000
 "date": "YYYY-MM-DD" yoki null,      // yil yozilmagan bo'lsa bugungi yilni qo'y; sana umuman ko'rinmasa null
 "time": "HH:MM" yoki null,
 "recipient_card": "qabul qiluvchi karta raqami/niqobi, rasmda qanday bo'lsa shunday (masalan **2442, ··2442, 561468******2442)" yoki null,
 "recipient_name": "qabul qiluvchi ismi" yoki null,
 "sender_card": "yuboruvchi karta niqobi" yoki null,
 "tx_id": "tranzaksiya / kvitansiya / to'lov kodi raqami" yoki null,
 "edited_suspicion": true/false,      // raqamlar tahrirlangan, shrift yoki joylashuv bir xil emas, qirqilgan ko'rinsa true
 "confidence": 0..1}}"""


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "chek_avto.db"), timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS seen(key TEXT PRIMARY KEY, tid INTEGER, ts TEXT)")
    return con


def _seen(keys):
    with _DB_LOCK:
        con = _db()
        try:
            for k in keys:
                if con.execute("SELECT 1 FROM seen WHERE key=?", (k,)).fetchone():
                    return True
            return False
        finally:
            con.close()


def _remember(keys, tid):
    with _DB_LOCK:
        con = _db()
        try:
            now = datetime.datetime.now(TZ).isoformat(timespec="seconds")
            for k in keys:
                con.execute("INSERT OR IGNORE INTO seen(key,tid,ts) VALUES(?,?,?)", (k, tid, now))
            con.commit()
        finally:
            con.close()


def _norm_name(s):
    s = str(s or "").lower()
    for ch in "'`’ʻʼ‘´":
        s = s.replace(ch, "")
    return re.sub(r"[^a-zа-яё ]+", " ", s)


def _name_ok(name):
    need = [w for w in _norm_name(QABUL_ISM).split() if w]
    have = _norm_name(name).split()
    return bool(need) and all(w in have for w in need)


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


def _to_image(raw, kind):
    """Rasm yoki PDF birinchi bet -> JPEG baytlari. Bo'lmasa None."""
    from PIL import Image
    if raw[:4] == b"%PDF":
        try:
            import fitz
            doc = fitz.open(stream=raw, filetype="pdf")
            pix = doc[0].get_pixmap(dpi=150)
            raw = pix.tobytes("png")
            doc.close()
        except Exception:  # noqa: BLE001
            return None
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        if max(w, h) > 1800:
            k = 1800 / max(w, h)
            im = im.resize((int(w * k), int(h * k)), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=90)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return None


def _pdf_text(raw):
    """PDF matn qatlami (bo'lsa)."""
    try:
        import fitz
        doc = fitz.open(stream=raw, filetype="pdf")
        t = "\n".join(p.get_text() for p in doc)
        doc.close()
        return t.strip()
    except Exception:  # noqa: BLE001
        pass
    try:
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(raw)).pages).strip()
    except Exception:  # noqa: BLE001
        return ""


def read_receipt(jpeg, text=""):
    """Vision (yoki PDF matni) orqali chekni o'qiydi -> dict yoki None."""
    import ai_engine
    import config
    if not getattr(config, "ANTHROPIC_API_KEY", ""):
        return None
    today = datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    content = [{"type": "text", "text": PROMPT.format(today=today) + (("\n\nChek matni:\n" + text[:3000]) if text else "")}]
    if jpeg:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(jpeg).decode("ascii")}})
    models = ai_engine._models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""), [config.ANTHROPIC_MODEL])
    for model in models:
        try:
            txt = ai_engine._anthropic_raw(model, content, 700, SYSTEM, 60) or ""
        except Exception:  # noqa: BLE001
            log.warning("chek o'qish xatosi (%s)", model, exc_info=True)
            continue
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            continue
        try:
            return json.loads(m.group(0))
        except Exception:  # noqa: BLE001
            continue
    return None


def evaluate(data, amount, card, now=None):
    """-> (ok, sabablar[], kalitlar[]). Sof funksiya (sinash uchun)."""
    now = now or datetime.datetime.now(TZ)
    why = []
    if not isinstance(data, dict):
        return False, ["chekni o'qib bo'lmadi"], []
    if not data.get("is_receipt"):
        why.append("bu to'lov cheki emasga o'xshaydi")
    if data.get("success") not in (True, "true", "True"):
        why.append("holati muvaffaqiyatli deb ko'rinmadi")
    try:
        got = int(round(float(data.get("amount"))))
    except (TypeError, ValueError):
        got = None
    if got is None:
        why.append("summa o'qilmadi")
    elif not (int(amount) <= got <= int(amount) + int(-(-int(amount) * KOM_PCT // 100)) + 1):
        # kam bo'lsa — rad; bir oz ko'p bo'lsa (bank komissiyasi, masalan 3000 -> 3033) — qabul
        why.append("summa mos emas (chekda %s, so'ralgan %s)" % (got, int(amount)))
    last4 = _digits(card)[-4:]
    rc = _digits(data.get("recipient_card"))
    if not last4:
        why.append("bot kartasi sozlanmagan")
    elif rc:
        if not (rc.endswith(last4) or last4 in rc):
            why.append("qabul qiluvchi karta mos emas")
    elif _name_ok(data.get("recipient_name")):
        # Click QR cheki: karta ko'rinmaydi, qabul qiluvchi ismi mos; summa aniq teng bo'lishi shart
        if got is not None and got != int(amount):
            why.append("summa aniq mos emas (chekda %s, so'ralgan %s)" % (got, int(amount)))
    else:
        why.append("qabul qiluvchi karta yoki ism mos emas yoki ko'rinmadi")
    # sana
    dt = None
    try:
        d = data.get("date")
        t = data.get("time") or "12:00"
        dt = datetime.datetime.strptime("%s %s" % (d, t), "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    except Exception:  # noqa: BLE001
        why.append("sana o'qilmadi")
    if dt is not None:
        age = (now - dt).total_seconds() / 3600
        if age > MAX_AGE_H or age < -2:
            why.append("chek sanasi mos emas (%s)" % dt.strftime("%d.%m %H:%M"))
        elif not data.get("time") and (now.date() - dt.date()).days > 1:
            why.append("chek sanasi eski")
    if data.get("edited_suspicion"):
        why.append("chek tahrirlangan ko'rinadi")
    try:
        if float(data.get("confidence") or 0) < 0.8:
            why.append("o'qish ishonchi past")
    except (TypeError, ValueError):
        why.append("o'qish ishonchi noma'lum")
    keys = []
    if data.get("tx_id"):
        keys.append("tx:" + re.sub(r"\s", "", str(data["tx_id"])).lower())
    keys.append("sig:%s|%s|%s|%s" % (got, data.get("date"), data.get("time"), _digits(data.get("sender_card"))[-4:]))
    return (not why), why, keys


async def review(bot, tid, uid, amount, file_id, kind, admin_id):
    """Fon vazifa: chekni tekshirib, shartlar bajarilsa tasdiqlaydi."""
    try:
        if not ENABLED or not admin_id or int(amount) > LIMIT:
            return
        import payments
        card = payments.card_info()[0]
        f = await bot.get_file(file_id)
        raw = bytes(await f.download_as_bytearray())
        jpeg = await asyncio.to_thread(_to_image, raw, kind)
        text = await asyncio.to_thread(_pdf_text, raw) if raw[:4] == b"%PDF" else ""
        if jpeg is None and not text:
            await _note(bot, admin_id, tid, ["fayl o'qilmadi (PDF bo'lishi mumkin)"])
            return
        data = await asyncio.wait_for(asyncio.to_thread(read_receipt, jpeg, text), timeout=120)
        ok, why, keys = evaluate(data, amount, card)
        keys.append("h:" + hashlib.sha1(raw).hexdigest())
        if ok and await asyncio.to_thread(_seen, keys):
            ok, why = False, ["bu chek avval ishlatilgan"]
        if not ok:
            await _note(bot, admin_id, tid, why)
            return
        res = payments.decide_topup(tid, admin_id, True)
        if res is None:
            return                                    # admin allaqachon ko'rgan
        await asyncio.to_thread(_remember, keys, tid)
        log.info("Chek #%s avtomatik tasdiqlandi (%s so'm)", tid, amount)
        try:
            import income
            asyncio.create_task(income.record_approved(bot, dict(res)))
        except Exception:  # noqa: BLE001
            log.warning("Daromadga qo'shilmadi", exc_info=True)
        try:
            import referral
            asyncio.create_task(referral.paid(bot, res["user_id"]))
        except Exception:  # noqa: BLE001
            pass
        try:
            import aksiya
            asyncio.create_task(aksiya.applied(bot, res["user_id"], res["amount"]))
        except Exception:  # noqa: BLE001
            pass
        try:
            import chekkanal
            asyncio.create_task(chekkanal.mark(bot, tid, True))
        except Exception:  # noqa: BLE001
            pass
        bal = payments.get_balance(res["user_id"])
        await bot.send_message(
            chat_id=res["user_id"],
            text="✅ <b>To'lov tasdiqlandi</b>\nSumma: <b>%s so'm</b>\nBalansingiz: <b>%s so'm</b>\n\nEndi ishni boshlashingiz mumkin."
                 % (_fmt(res["amount"]), _fmt(bal)), parse_mode="HTML")
        await bot.send_message(chat_id=admin_id, text="🤖 Tizim chekni avtomatik tasdiqladi: #%s, %s so'm (ID %s)."
                               % (tid, _fmt(res["amount"]), res["user_id"]))
    except Exception:  # noqa: BLE001
        log.warning("Chekni avtomatik tekshirishda xato (#%s)", tid, exc_info=True)


def _fmt(n):
    try:
        return "{:,}".format(int(n)).replace(",", " ")
    except Exception:  # noqa: BLE001
        return str(n)


async def _note(bot, admin_id, tid, why):
    try:
        await bot.send_message(chat_id=admin_id, text="⚠️ Chek #%s avtomatik tasdiqlanmadi, o'zingiz tekshiring:\n• %s"
                               % (tid, "\n• ".join(why)))
    except Exception:  # noqa: BLE001
        pass
