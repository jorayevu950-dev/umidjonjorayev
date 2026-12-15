# -*- coding: utf-8 -*-
"""Kassa: /plus orqali qo'lda qo'shilgan pullar hisobi va «yechib olindi» belgisi (faqat admin).

/puls (yoki /kassa) - hisobot: jami /plus, /minus, yechilgan, yechishga qolgan.
Tugmalar: «Hammasini yechdim», «Oxirgisini bekor», «Ro'yxat (CSV)».
/yechdim SUMMA - qisman yechilganini yozish.
/puls_qosh SUMMA - kassa ishga tushmasidan oldingi /plus lar yig'indisini qo'shish (bir marta).
Chek orqali tasdiqlangan to'lovlar bu yerga kirmaydi (ular «Hisob-kitob»da).
"""
import asyncio
import csv
import datetime
import html
import io
import logging
import os
import re
import sqlite3
import threading

log = logging.getLogger("kassa")
_LOCK = threading.Lock()
TZ = datetime.timezone(datetime.timedelta(hours=5))
B_KASSA = "💰 Kassa (/plus)"


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "kassa.db"), timeout=10)
    con.execute("""CREATE TABLE IF NOT EXISTS kassa(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, uid INTEGER, amount INTEGER, kind TEXT, note TEXT)""")
    return con


def _now():
    return datetime.datetime.now(TZ)


def _m(n):
    return "{:,}".format(int(n or 0)).replace(",", " ")


def log_entry(uid, amount, kind, note=""):
    """kind: plus (+), minus (-), yechish (-), qosh (+). amount har doim musbat beriladi."""
    sign = 1 if kind in ("plus", "qosh") else -1
    try:
        with _LOCK:
            con = _db()
            try:
                con.execute("INSERT INTO kassa(ts,uid,amount,kind,note) VALUES(?,?,?,?,?)",
                            (_now().isoformat(timespec="seconds"), int(uid or 0), sign * abs(int(amount)), kind, note))
                con.commit()
            finally:
                con.close()
    except Exception:  # noqa: BLE001
        log.exception("Kassaga yozilmadi")


def _ledger():
    """Hisobot jurnalidan (reports.ledger) eski va yangi /plus, /minus yozuvlarini oladi."""
    try:
        import reports
        path = reports._state.get("db")
        if not path or not os.path.exists(path):
            return []
        con = sqlite3.connect(path, timeout=10)
        try:
            q = con.execute("SELECT id, ts, user_id, kind, amount FROM ledger "
                            "WHERE kind IN ('admin_plus','admin_minus') ORDER BY id").fetchall()
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        log.exception("Jurnalni o'qib bo'lmadi")
        return []
    out = []
    for i, ts, uid, kind, amount in q:
        plus = kind == "admin_plus"
        out.append(("L%d" % i, str(ts or ""), int(uid or 0), int(amount or 0) * (1 if plus else -1),
                    "plus" if plus else "minus", ""))
    return out


def rows():
    with _LOCK:
        con = _db()
        try:
            own = con.execute("SELECT id,ts,uid,amount,kind,note FROM kassa WHERE kind IN ('qosh','yechish')").fetchall()
        finally:
            con.close()
    allr = list(_ledger()) + [("K%d" % r[0],) + tuple(r[1:]) for r in own]
    allr.sort(key=lambda x: str(x[1])[:19])
    return allr


def totals():
    r = rows()
    plus = sum(x[3] for x in r if x[4] in ("plus", "qosh"))
    minus = -sum(x[3] for x in r if x[4] == "minus")
    out = -sum(x[3] for x in r if x[4] == "yechish")
    return {"plus": plus, "minus": minus, "out": out, "left": plus - minus - out, "rows": r}


def report_text():
    t = totals()
    r = t["rows"]
    today = _now().strftime("%Y-%m-%d")
    month = today[:7]

    def s(f):
        return sum(x[3] for x in r if x[4] in ("plus", "qosh", "minus") and f(x[1]))

    led = [x for x in r if x[4] in ("plus", "minus")]
    since = min((str(x[1])[:10] for x in led), default="")
    lines = ["\U0001f4b0 <b>Kassa (/plus orqali)</b>", "",
             "Yechishga qolgan: <b>%s so'm</b>" % _m(t["left"]), "",
             "Jami /plus: %s so'm" % _m(t["plus"]),
             "Ayirilgan (/minus): %s so'm" % _m(t["minus"]),
             "Yechib olingan: %s so'm" % _m(t["out"]), "",
             "Bugun (sof): %s so'm" % _m(s(lambda d: d[:10] == today)),
             "Shu oy (sof): %s so'm" % _m(s(lambda d: d[:7] == month))]
    if since:
        lines += ["", "Jurnal %s dan boshlab yuritilgan" % since]
    last = [x for x in r][-10:]
    if last:
        lines += ["", "<b>Oxirgi yozuvlar</b>"]
        names = {"plus": "+", "minus": "−", "yechish": "yechildi", "qosh": "+ (oldingi)"}
        for x in reversed(last):
            who = "" if not x[2] else " · <code>%d</code>" % x[2]
            lines.append("%s %s %s so'm%s" % (x[1][5:16].replace("T", " "), names.get(x[4], x[4]), _m(abs(x[3])), who))
    lines += ["", "Pulni yechib olgach «Hammasini yechdim»ni bosing. Qisman: <code>/yechdim 150000</code>"]
    return "\n".join(lines)


def _kb(left):
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M
    rows_ = []
    if left > 0:
        rows_.append([B("✅ Hammasini yechdim (%s)" % _m(left), callback_data="kq:all")])
    rows_.append([B("↩️ Oxirgi yechishni bekor", callback_data="kq:undo"), B("📄 Ro'yxat (CSV)", callback_data="kq:csv")])
    return M(rows_)


def _csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "vaqt", "user_id", "summa", "turi", "izoh"])
    for x in rows():
        w.writerow(x)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def install(app, helpers):
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler
    from telegram.constants import ParseMode
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M
    admin_id = helpers["admin_id"]

    def is_admin(update):
        u = update.effective_user
        return bool(u and u.id == admin_id())

    async def show(update, context):
        if not is_admin(update):
            return
        t = await asyncio.to_thread(totals)
        await update.effective_message.reply_text(report_text(), parse_mode=ParseMode.HTML, reply_markup=_kb(t["left"]))
        raise ApplicationHandlerStop

    async def cmd_yechdim(update, context):
        if not is_admin(update):
            return
        msg = update.effective_message
        try:
            amount = int(re.sub(r"[^0-9]", "", context.args[0]))
            if amount <= 0:
                raise ValueError
        except (IndexError, ValueError):
            await msg.reply_text("Format: /yechdim SUMMA\nMasalan: /yechdim 150000")
            raise ApplicationHandlerStop
        t = await asyncio.to_thread(totals)
        if amount > t["left"]:
            await msg.reply_text("Yechishga qolgan pul atigi %s so'm. Shundan ko'p yozib bo'lmaydi." % _m(t["left"]))
            raise ApplicationHandlerStop
        await asyncio.to_thread(log_entry, 0, amount, "yechish", "qisman")
        await show(update, context)

    async def cmd_qosh(update, context):
        if not is_admin(update):
            return
        msg = update.effective_message
        try:
            amount = int(re.sub(r"[^0-9]", "", context.args[0]))
            if not 0 < amount <= 1_000_000_000:
                raise ValueError
        except (IndexError, ValueError):
            await msg.reply_text("Format: /puls_qosh SUMMA\nKassa ishga tushishidan oldin /plus bilan qo'shgan jami summangizni yozing.")
            raise ApplicationHandlerStop
        await asyncio.to_thread(log_entry, 0, amount, "qosh", "oldingi /plus lar")
        await show(update, context)

    async def on_cb(update, context):
        q = update.callback_query
        if not is_admin(update):
            await q.answer()
            return
        act = q.data.split(":", 1)[1]
        if act == "all":
            t = await asyncio.to_thread(totals)
            if t["left"] <= 0:
                await q.answer("Yechishga pul yo'q", show_alert=True)
                return
            await q.answer()
            await q.message.reply_text(
                "%s so'm yechib olinganini tasdiqlaysizmi?" % _m(t["left"]),
                reply_markup=M([[B("✅ Ha, yechdim", callback_data="kq:yes:%d" % t["left"]), B("Yo'q", callback_data="kq:no")]]))
        elif act.startswith("yes"):
            try:
                amount = int(act.split(":")[1])
            except Exception:  # noqa: BLE001
                await q.answer()
                return
            t = await asyncio.to_thread(totals)
            if amount > t["left"] or amount <= 0:
                await q.answer("Summa o'zgargan. /puls ni qayta oching.", show_alert=True)
                return
            await asyncio.to_thread(log_entry, 0, amount, "yechish", "hammasi")
            await q.answer("Yozildi")
            try:
                await q.message.edit_text("✅ %s so'm yechib olingan deb yozildi." % _m(amount))
            except Exception:  # noqa: BLE001
                pass
            t = await asyncio.to_thread(totals)
            await q.message.reply_text(report_text(), parse_mode=ParseMode.HTML, reply_markup=_kb(t["left"]))
        elif act == "no":
            await q.answer()
            try:
                await q.message.delete()
            except Exception:  # noqa: BLE001
                pass
        elif act == "undo":
            def _undo():
                with _LOCK:
                    con = _db()
                    try:
                        r = con.execute("SELECT id,amount FROM kassa WHERE kind='yechish' ORDER BY id DESC LIMIT 1").fetchone()
                        if not r:
                            return None
                        con.execute("DELETE FROM kassa WHERE id=?", (r[0],))
                        con.commit()
                        return -r[1]
                    finally:
                        con.close()
            res = await asyncio.to_thread(_undo)
            if res is None:
                await q.answer("Bekor qilinadigan yechish yo'q", show_alert=True)
                return
            await q.answer("Bekor qilindi")
            t = await asyncio.to_thread(totals)
            await q.message.reply_text("↩️ %s so'm yechish yozuvi o'chirildi.\n\n%s" % (_m(res), report_text()),
                                       parse_mode=ParseMode.HTML, reply_markup=_kb(t["left"]))
        elif act == "csv":
            await q.answer()
            data = await asyncio.to_thread(_csv)
            await q.message.reply_document(document=io.BytesIO(data), filename="kassa.csv",
                                           caption="Barcha /plus, /minus va yechish yozuvlari (Excel'da ochiladi)")
        raise ApplicationHandlerStop

    app.add_handler(CommandHandler(["puls", "kassa"], show), group=-18)
    app.add_handler(CommandHandler("yechdim", cmd_yechdim), group=-18)
    app.add_handler(CommandHandler("puls_qosh", cmd_qosh), group=-18)
    app.add_handler(CallbackQueryHandler(on_cb, pattern="^kq:"), group=-18)
    helpers["show"] = show
    return show
