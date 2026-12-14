# -*- coding: utf-8 -*-
"""Referal tizimi: do'stini taklif qilgan foydalanuvchiga bonus.
Bonus do'st birinchi marta to'lov qilib, to'lov tasdiqlangandan keyin beriladi (soxta akkauntlardan himoya)."""
import asyncio
import datetime
import logging
import os
import sqlite3
import threading

log = logging.getLogger("referral")

LABEL = "🎁 Do'st taklif qilish"
BONUS = int(os.environ.get("REF_BONUS", "3000"))            # taklif qilganga (so'm)
BONUS_NEW = int(os.environ.get("REF_BONUS_YANGI", "0"))     # taklif qilingan do'stga (so'm), standart 0
MAX_PAID = int(os.environ.get("REF_LIMIT", "30"))           # bitta foydalanuvchi olishi mumkin bo'lgan bonuslar soni
_LOCK = threading.Lock()


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "referral.db"), timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS refs(referred INTEGER PRIMARY KEY, referrer INTEGER, ts TEXT, paid INTEGER DEFAULT 0)")
    return con


def register(referrer, referred):
    """Yangi foydalanuvchini taklif qiluvchiga bog'laydi. True - yangi bog'landi."""
    if not referrer or not referred or referrer == referred:
        return False
    with _LOCK:
        con = _db()
        try:
            cur = con.execute("INSERT OR IGNORE INTO refs(referred, referrer, ts) VALUES(?,?,?)",
                              (referred, referrer, datetime.datetime.now().isoformat(timespec="seconds")))
            con.commit()
            return cur.rowcount > 0
        finally:
            con.close()


def stats(referrer):
    with _LOCK:
        con = _db()
        try:
            a = con.execute("SELECT COUNT(*) FROM refs WHERE referrer=?", (referrer,)).fetchone()[0]
            b = con.execute("SELECT COUNT(*) FROM refs WHERE referrer=? AND paid=1", (referrer,)).fetchone()[0]
            return a, b
        finally:
            con.close()


def _claim(referred):
    """Birinchi tasdiqlangan to'lovda: taklif qiluvchi ID sini qaytaradi (bir marta)."""
    with _LOCK:
        con = _db()
        try:
            row = con.execute("SELECT referrer, paid FROM refs WHERE referred=?", (referred,)).fetchone()
            if not row or row[1]:
                return None
            referrer = row[0]
            paid = con.execute("SELECT COUNT(*) FROM refs WHERE referrer=? AND paid=1", (referrer,)).fetchone()[0]
            con.execute("UPDATE refs SET paid=1 WHERE referred=?", (referred,))
            con.commit()
            return referrer if paid < MAX_PAID else None
        finally:
            con.close()


def _fmt(n):
    return "{:,}".format(int(n)).replace(",", " ")


async def paid(bot, user_id):
    """Foydalanuvchining to'lovi tasdiqlanganda chaqiriladi."""
    try:
        if BONUS <= 0 and BONUS_NEW <= 0:
            return
        referrer = await asyncio.to_thread(_claim, user_id)
        if not referrer:
            return
        import payments
        if BONUS > 0:
            payments.add_balance(referrer, BONUS, "referral:%d" % user_id)
            try:
                await bot.send_message(referrer, "🎁 Taklif qilgan do'stingiz birinchi to'lovini qildi!\nBalansingizga <b>%s so'm</b> bonus qo'shildi." % _fmt(BONUS), parse_mode="HTML")
            except Exception:  # noqa: BLE001
                pass
        if BONUS_NEW > 0:
            payments.add_balance(user_id, BONUS_NEW, "referral_new:%d" % referrer)
            try:
                await bot.send_message(user_id, "🎁 Do'stingiz taklifi bilan kelganingiz uchun balansingizga <b>%s so'm</b> bonus qo'shildi." % _fmt(BONUS_NEW), parse_mode="HTML")
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        log.warning("Referal bonusi berilmadi", exc_info=True)


def install(app, helpers):
    from telegram.ext import ApplicationHandlerStop, MessageHandler, filters
    import re

    async def on_label(update, context):
        msg = update.effective_message
        u = update.effective_user
        link = "https://t.me/%s?start=ref_%d" % (context.bot.username, u.id)
        a, b = await asyncio.to_thread(stats, u.id)
        await msg.reply_text(
            "🎁 <b>Do'stlaringizni taklif qiling — bonus oling!</b>\n\n"
            "Do'stingiz sizning havolangiz orqali botga kirib, birinchi to'lovini qilganda, "
            "balansingizga <b>%s so'm</b> qo'shiladi.\n\n"
            "🔗 Sizning havolangiz:\n<code>%s</code>\n\n"
            "👥 Taklif qilinganlar: <b>%d</b>\n✅ To'lov qilganlar: <b>%d</b>" % (_fmt(BONUS), link, a, b),
            parse_mode="HTML", disable_web_page_preview=True)
        raise ApplicationHandlerStop

    app.add_handler(MessageHandler(filters.TEXT & filters.Regex("^" + re.escape(LABEL) + "$"), on_label), group=-24)
