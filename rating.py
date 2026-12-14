# -*- coding: utf-8 -*-
"""Ish tayyor bo'lgach 👍/👎 baho so'rash. Yomon baho adminga xabar bo'ladi."""
import asyncio
import datetime
import html
import logging
import os
import sqlite3
import threading

log = logging.getLogger("rating")
_LOCK = threading.Lock()
ENABLED = os.environ.get("BAHO", "1") != "0"


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "baho.db"), timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS baho(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, uid INTEGER, kind TEXT, score INTEGER)")
    return con


def record(uid, kind, score):
    with _LOCK:
        con = _db()
        try:
            con.execute("INSERT INTO baho(ts,uid,kind,score) VALUES(?,?,?,?)",
                        (datetime.datetime.now().isoformat(timespec="seconds"), uid, kind, score))
            con.commit()
        finally:
            con.close()


def summary(days=7):
    """-> (jami_yaxshi, jami_yomon, {kind: (yaxshi, yomon)})"""
    since = (datetime.datetime.now() - datetime.timedelta(days=days)).isoformat(timespec="seconds")
    with _LOCK:
        con = _db()
        try:
            rows = con.execute("SELECT kind, score, COUNT(*) FROM baho WHERE ts>=? GROUP BY kind, score", (since,)).fetchall()
        finally:
            con.close()
    good = bad = 0
    per = {}
    for k, s, n in rows:
        g, b = per.get(k, (0, 0))
        if s:
            good += n
            per[k] = (g + n, b)
        else:
            bad += n
            per[k] = (g, b + n)
    return good, bad, per


def summary_text(days=7):
    try:
        g, b, per = summary(days)
    except Exception:  # noqa: BLE001
        return ""
    if not (g or b):
        return ""
    lines = ["", "⭐ <b>Baholar (%d kun)</b>: 👍 %d · 👎 %d" % (days, g, b)]
    for k, (gg, bb) in sorted(per.items(), key=lambda x: -(x[1][0] + x[1][1]))[:6]:
        lines.append("• %s: 👍 %d · 👎 %d" % (html.escape(str(k)), gg, bb))
    return "\n".join(lines)


async def prompt(bot, chat_id, kind):
    """Ish tayyor bo'lgach baho tugmalarini yuboradi."""
    if not ENABLED:
        return
    try:
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        k = (str(kind or "ish"))[:20]
        await bot.send_message(chat_id, "Tayyor ish yoqdimi? Bahoingiz sifatni yaxshilashga yordam beradi 🙏",
                               reply_markup=InlineKeyboardMarkup([[
                                   InlineKeyboardButton("👍 Yoqdi", callback_data="rate:1:" + k),
                                   InlineKeyboardButton("👎 Yoqmadi", callback_data="rate:0:" + k)]]))
    except Exception:  # noqa: BLE001
        log.warning("Baho so'rovi yuborilmadi", exc_info=True)


def install(app, helpers):
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler
    admin_id = helpers["admin_id"]

    async def on_cb(update, context):
        q = update.callback_query
        try:
            _p, score, kind = q.data.split(":", 2)
            score = int(score)
        except Exception:  # noqa: BLE001
            return
        u = update.effective_user
        await asyncio.to_thread(record, u.id, kind, score)
        try:
            await q.answer("Rahmat!")
            if score:
                await q.message.edit_text("Rahmat! 😊 Yana kerak bo'lsa, menyudan tanlang.")
            else:
                await q.message.edit_text("Rahmat, fikringiz qabul qilindi. Nima yoqmaganini «✍️ Talab va takliflar» orqali yozsangiz, tuzatamiz.")
        except Exception:  # noqa: BLE001
            pass
        if not score:
            try:
                aid = admin_id()
                if aid:
                    uname = ("@" + u.username) if u.username else "username yo'q"
                    await context.bot.send_message(aid, "👎 Yomon baho: %s (%s, ID %d)\nXizmat: %s" % (u.full_name or "-", uname, u.id, kind))
            except Exception:  # noqa: BLE001
                pass
        raise ApplicationHandlerStop

    app.add_handler(CallbackQueryHandler(on_cb, pattern="^rate:"), group=-25)
