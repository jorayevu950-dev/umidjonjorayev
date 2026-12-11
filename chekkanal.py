# -*- coding: utf-8 -*-
"""Botga (va saytga) yuborilgan cheklarni avtomatik yopiq kanalga ko'chiradi; tasdiqlansa/rad etilsa holati yangilanadi.
Sozlash: Railway Variables -> CHEK_KANALI = kanal ID (masalan -1001234567890)."""
import asyncio
import html
import logging
import os
import time

from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import ChatMemberHandler

log = logging.getLogger("chekkanal")
_MSG = {}            # tid -> (chat_id, message_id, caption)
_STATE = {"admin": None}


def channel():
    v = (os.environ.get("CHEK_KANALI") or "").strip()
    if not v:
        return None
    if v.lstrip("-").isdigit():
        return int(v)
    return v if v.startswith("@") else "@" + v


def _money(n):
    return "{:,}".format(int(n)).replace(",", " ")


async def post(bot, uid, tid, amount, file_id, kind, source="bot", user=None):
    ch = channel()
    if not ch:
        return
    try:
        name = username = ""
        if user is not None:
            name, username = (user.full_name or ""), (user.username or "")
        else:
            try:
                c = await bot.get_chat(uid)
                name, username = (c.full_name or ""), (c.username or "")
            except TelegramError:
                pass
        cap = ("🧾 <b>Chek #%s</b> (%s)\n👤 %s%s\n🆔 <code>%s</code>\n💰 <b>%s so'm</b>\n🕒 %s\n\nHolat: ⏳ kutilmoqda"
               % (tid, "sayt" if source == "sayt" else "bot", html.escape(name or "—"),
                  (" @" + html.escape(username)) if username else "", uid, _money(amount), time.strftime("%Y-%m-%d %H:%M")))
        if kind == "photo":
            m = await bot.send_photo(ch, file_id, caption=cap, parse_mode=ParseMode.HTML)
        else:
            m = await bot.send_document(ch, file_id, caption=cap, parse_mode=ParseMode.HTML)
        _MSG[tid] = (m.chat_id, m.message_id, cap)
    except Exception:  # noqa: BLE001
        log.warning("Chek kanalga yuborilmadi", exc_info=True)


async def mark(bot, tid, ok):
    info = _MSG.get(tid)
    ch = channel()
    if not ch:
        return
    status = "✅ Tasdiqlandi" if ok else "❌ Rad etildi"
    try:
        if info:
            chat_id, mid, cap = info
            await bot.edit_message_caption(chat_id, mid, caption=cap.replace("⏳ kutilmoqda", status), parse_mode=ParseMode.HTML)
        else:
            await bot.send_message(ch, "Chek #%s: %s" % (tid, status))
    except Exception:  # noqa: BLE001
        log.warning("Kanaldagi holat yangilanmadi", exc_info=True)


def install(app, helpers):
    admin_id = helpers["admin_id"]

    async def on_member(update, context):
        m = update.my_chat_member
        if not m or m.chat.type != "channel":
            return
        if m.new_chat_member.status in ("administrator", "member"):
            try:
                await context.bot.send_message(
                    int(admin_id()),
                    "📣 Bot kanalga qo'shildi: <b>%s</b>\nKanal ID: <code>%s</code>\n\nCheklar shu kanalga tushishi uchun Railway Variables'ga "
                    "<code>CHEK_KANALI</code> = <code>%s</code> deb yozing." % (html.escape(m.chat.title or ""), m.chat.id, m.chat.id),
                    parse_mode=ParseMode.HTML)
            except TelegramError:
                pass

    app.add_handler(ChatMemberHandler(on_member, ChatMemberHandler.MY_CHAT_MEMBER), group=-14)
