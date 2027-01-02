# -*- coding: utf-8 -*-
"""Zaxira nusxa: balanslar, to'lovlar va hisob daftari (ledger) CSV zip ko'rinishida faqat adminga Telegram orqali keladi.
Har kuni 03:00 (Toshkent) avtomatik, va admin /zaxira yozsa darhol. Foydalanuvchilarga hech narsa yuborilmaydi."""
import asyncio
import csv
import datetime
import io
import logging
import zipfile

log = logging.getLogger("zaxira")
TABLES = [("balances", "SELECT * FROM balances"),
          ("topups", "SELECT id,user_id,amount,status,file_kind,created_at,decided_at,admin_id FROM topups"),
          ("ledger", "SELECT * FROM ledger ORDER BY id DESC LIMIT 20000"),
          ("orders", "SELECT * FROM orders ORDER BY created_at DESC LIMIT 5000")]


def build_zip():
    import payments
    buf = io.BytesIO()
    counts = {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, sql in TABLES:
            try:
                with payments._lock, payments._conn() as c:
                    cur = c.execute(sql)
                    rows = [dict(r) for r in cur.fetchall()]
            except Exception:  # noqa: BLE001
                log.warning("Zaxira: %s o'qilmadi", name, exc_info=True)
                continue
            counts[name] = len(rows)
            out = io.StringIO()
            if rows:
                w = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
            z.writestr(name + ".csv", out.getvalue())
    return buf.getvalue(), counts


async def send(bot, admin_id):
    data, counts = await asyncio.to_thread(build_zip)
    stamp = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5))).strftime("%Y%m%d_%H%M")
    from telegram import InputFile
    await bot.send_document(admin_id, InputFile(io.BytesIO(data), filename="zaxira_%s.zip" % stamp),
                            caption="💾 Zaxira nusxa: " + ", ".join("%s %d" % kv for kv in counts.items()))


def install(app, helpers):
    from telegram.ext import ApplicationHandlerStop, MessageHandler, filters
    admin_id = helpers["admin_id"]

    async def on_msg(update, context):
        m = update.effective_message
        if m and m.text and m.text.split("@")[0] == "/zaxira" and update.effective_user.id == admin_id():
            try:
                await send(context.bot, update.effective_user.id)
            except Exception:  # noqa: BLE001
                log.warning("Zaxira yuborilmadi", exc_info=True)
                await m.reply_text("❌ Zaxira tayyorlanmadi.")
            raise ApplicationHandlerStop

    async def daily(context):
        aid = admin_id()
        if aid:
            try:
                await send(context.bot, aid)
            except Exception:  # noqa: BLE001
                log.warning("Kunlik zaxira yuborilmadi", exc_info=True)

    app.add_handler(MessageHandler(filters.TEXT, on_msg), group=-27)
    try:
        app.job_queue.run_daily(daily, time=datetime.time(22, 0, tzinfo=datetime.timezone.utc))
    except Exception:  # noqa: BLE001
        log.warning("Kunlik zaxira rejasi ulanmadi")
