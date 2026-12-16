# -*- coding: utf-8 -*-
"""Admin uchun ommaviy xabar: /yangilik -> xabarni yuboring (matn, rasm, ...) -> ko'rib chiqing -> tasdiqlang.
Xabar copy_message bilan hamma foydalanuvchiga ko'chiriladi (format va rasm saqlanadi)."""
import asyncio
import logging
import sqlite3

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import Forbidden, BadRequest, RetryAfter, TelegramError
from telegram.ext import (ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters)

import sitebridge

log = logging.getLogger("broadcast")
_H = {}
_RUN = {"on": False}
_PANEL_TEXTS = {"📈 Bugun", "🎉 Aksiya", "💰 Kassa (/plus)", "⬅️ Asosiy menyu", "🧾 Hisob-kitob", "📊 Hisobot (PDF)", "📣 Yangilik yuborish", "👥 Foydalanuvchilarim", "🛠 Admin panel"}


def _users():
    ids = set()
    try:
        if sitebridge.enabled():
            off = 0
            while True:
                rows = sitebridge.rest("optimus_users", "GET", "?select=telegram_id&order=telegram_id&limit=1000&offset=%d" % off) or []
                for r in rows:
                    ids.add(int(r["telegram_id"]))
                if len(rows) < 1000:
                    break
                off += 1000
    except Exception:  # noqa: BLE001
        log.warning("Supabase foydalanuvchilari o'qilmadi", exc_info=True)
    try:
        import reports
        db = reports._state.get("db")
        if db:
            c = sqlite3.connect(db, timeout=20)
            try:
                for (u,) in c.execute("SELECT user_id FROM ev_users"):
                    ids.add(int(u))
            finally:
                c.close()
    except Exception:  # noqa: BLE001
        log.warning("Bot bazasidan foydalanuvchilar o'qilmadi", exc_info=True)
    try:
        src = _H.get("src")
        if src:
            for u in (src() or []):
                try:
                    ids.add(int(u))
                except (TypeError, ValueError):
                    pass
    except Exception:  # noqa: BLE001
        log.warning("user_source o'qilmadi", exc_info=True)
    return sorted(ids)


def _kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("✅ Hammaga yuborish", callback_data="bc:go"),
                                  InlineKeyboardButton("🧪 Faqat menga", callback_data="bc:me")],
                                 [InlineKeyboardButton("📢 Faqat kanalga", callback_data="bc:ch")],
                                 [InlineKeyboardButton("❌ Bekor", callback_data="bc:no")]])


async def _send_all(bot, admin, src_chat, src_msg, ids):
    ok = blocked = fail = 0
    for i, uid in enumerate(ids, 1):
        for attempt in range(3):
            try:
                await bot.copy_message(chat_id=uid, from_chat_id=src_chat, message_id=src_msg)
                ok += 1
                break
            except RetryAfter as e:
                await asyncio.sleep(float(e.retry_after) + 1)
            except (Forbidden, BadRequest):
                blocked += 1
                break
            except TelegramError:
                if attempt == 2:
                    fail += 1
                await asyncio.sleep(1)
        await asyncio.sleep(0.05)
        if i % 100 == 0:
            try:
                await bot.send_message(admin, "📣 Yuborilmoqda: %d / %d" % (i, len(ids)))
            except Exception:  # noqa: BLE001
                pass
    _RUN["on"] = False
    await bot.send_message(admin, "📣 <b>Yuborish tugadi</b>\n✅ Yetkazildi: %d\n🚫 Botni to'xtatgan: %d\n⚠️ Xato: %d" % (ok, blocked, fail),
                           parse_mode="HTML")


def install(app, helpers):
    if _H.get("installed"):
        return
    _H["installed"] = True
    admin_id = helpers["admin_id"]

    def is_admin(update):
        u = update.effective_user
        return bool(u) and int(u.id) == int(admin_id() or 0)

    async def cmd(update, context):
        if not is_admin(update):
            return
        context.user_data["bc"] = {"stage": "wait"}
        await update.message.reply_text("📣 Foydalanuvchilarga yuboriladigan xabarni shu yerga yuboring (matn, rasm yoki video — izohi bilan).\nBekor qilish: /cancel")
        raise ApplicationHandlerStop

    async def on_msg(update, context):
        st = context.user_data.get("bc")
        if not st or st.get("stage") != "wait" or not is_admin(update):
            return
        msg = update.effective_message
        if (msg.text or "").strip() in _PANEL_TEXTS:       # admin paneldagi tugma bosildi: yuborish rejimidan chiqamiz
            context.user_data.pop("bc", None)
            return
        if (msg.text or "").strip().split("@")[0] == "/cancel":
            context.user_data.pop("bc", None)
            await msg.reply_text("Bekor qilindi.")
            raise ApplicationHandlerStop
        st.update(stage="ready", chat=msg.chat_id, mid=msg.message_id)
        n = len(await asyncio.to_thread(_users))
        st["n"] = n
        await msg.reply_text("👆 Xabar shunday ko'rinadi.\nQabul qiluvchilar: <b>%d</b> ta foydalanuvchi.\nYuboraymi?" % n,
                             reply_markup=_kb(), parse_mode="HTML")
        raise ApplicationHandlerStop

    async def on_cb(update, context):
        q = update.callback_query
        if not is_admin(update):
            await q.answer("Faqat admin uchun", show_alert=True)
            return
        st = context.user_data.get("bc")
        await q.answer()
        if not st or st.get("stage") != "ready":
            await q.message.edit_text("Seans tugagan. /yangilik ni qayta bosing.")
            return
        act = q.data.split(":")[1]
        if act == "no":
            context.user_data.pop("bc", None)
            await q.message.edit_text("Bekor qilindi.")
        elif act == "ch":
            import os
            ch = os.environ.get("KANAL_ID", "@MaximusXkanal")
            try:
                await context.bot.copy_message(chat_id=ch, from_chat_id=st["chat"], message_id=st["mid"])
                await q.message.reply_text("✅ Kanalga joylandi: %s" % ch)
            except Exception as exc:  # noqa: BLE001
                await q.message.reply_text("❌ Kanalga joylab bo'lmadi: %s\nBotni kanalga administrator qilib qo'shing (xabar yuborish huquqi bilan)." % str(exc)[:200])
        elif act == "me":
            await context.bot.copy_message(chat_id=q.from_user.id, from_chat_id=st["chat"], message_id=st["mid"])
        elif act == "go":
            if _RUN["on"]:
                await q.message.edit_text("Oldingi yuborish hali tugamagan.")
                return
            ids = await asyncio.to_thread(_users)
            _RUN["on"] = True
            context.user_data.pop("bc", None)
            await q.message.edit_text("🚀 Yuborish boshlandi: %d ta foydalanuvchi. Tugagach xabar beraman." % len(ids))
            asyncio.create_task(_send_all(context.bot, q.from_user.id, st["chat"], st["mid"], ids))

    app.add_handler(CommandHandler("yangilik", cmd), group=-7)
    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, on_msg), group=-7)
    app.add_handler(CallbackQueryHandler(on_cb, pattern="^bc:"), group=-7)



def setup(app, admin_id=None, users_db=None, user_source=None, **kw):
    """start_with_news.py bilan moslik: qo'shimcha foydalanuvchi manbasini ulaydi (handlerlar bir marta o'rnatiladi)."""
    _H["src"] = user_source
    _H["db"] = users_db
    if not _H.get("installed"):
        install(app, {"admin_id": (admin_id if callable(admin_id) else (lambda: admin_id))})
