# -*- coding: utf-8 -*-
"""Bot interfeysi tili: O'zbekcha (lotin) / Ўзбекча (кирилл) / Yangi alifbo (Ö Ğ Ş Ç) / Русский.

- Birinchi /start da til tanlash menyusi chiqadi (keyin /til bilan o'zgartiriladi).
- Botning HAMMA chiquvchi matni (xabar, tugma, izoh, so'rovnoma) foydalanuvchi tanlagan yozuvga o'giriladi.
- Pastki tugma matnlari qaytib kelganda asl (lotin) matnga qaytariladi, shuning uchun eski ishlov beruvchilar o'zgarmaydi.
- Rus tili: tugmalar tayyor lug'at bilan, boshqa matnlar tarjima qilinib keshlanadi (xato bo'lsa o'zbekcha qoladi).
"""
import asyncio
import json
import logging
import os
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters)

import telegram
import telegram.error
import uzscript

log = logging.getLogger(__name__)
SCRIPTS = ("uz", "uzc", "uzn", "ru")
NAMES = {"uz": "🇺🇿 O'zbekcha (lotin)", "uzc": "🇺🇿 Ўзбекча (кирилл)",
         "uzn": "🇺🇿 Yangi alifbo (Ö Ğ Ş Ç)", "ru": "🇷🇺 Русский"}

STATIC_RU = {
    "💳 Balans va to'lov": "💳 Баланс и оплата", "🔵 📊 Prezentatsiya": "🔵 📊 Презентация",
    "🔵 📝 Mustaqil ish": "🔵 📝 Самостоятельная работа", "📝 Savol va test": "📝 Вопросы и тест",
    "🔵 🧮 Misol yechish": "🔵 🧮 Решение задач", "🔵 🎓 Kurs ishi / loyiha": "🔵 🎓 Курсовая / проект",
    "🧰 Qo'shimcha xizmatlar": "🧰 Доп. услуги", "🌐 Sayt": "🌐 Сайт", "📱 Ilova (Android)": "📱 Приложение (Android)",
    "✍️ Talab va takliflar": "✍️ Отзывы и предложения", "🖼 Rasmdan matn": "🖼 Текст с фото",
    "🖼 Rasmdan PDF": "🖼 PDF из фото", "🗜 Arxiv (ZIP)": "🗜 Архив (ZIP)", "📁 Mening ishlarim": "📁 Мои работы",
    "ℹ️ Yordam": "ℹ️ Помощь", "📋 Obyektivka": "📋 Объективка", "⬅️ Orqaga": "⬅️ Назад",
    "❌ Bekor qilish": "❌ Отмена", "✅ Tasdiqlash": "✅ Подтвердить", "⏭ O'tkazib yuborish": "⏭ Пропустить",
    "✅ Davom etish": "✅ Продолжить", "🧮 Hisob-kitobli": "🧮 С расчётами", "💻 Dasturlash (IT)": "💻 Программирование (IT)",
    "📖 Nazariy": "📖 Теоретическая", "✅ Bor": "✅ Есть", "➖ Yo'q": "➖ Нет", "📘 Kurs ishi": "📘 Курсовая работа",
    "📐 Kurs loyihasi": "📐 Курсовой проект", "📐 Chizmali": "📐 С чертежами", "📄 Chizmasiz": "📄 Без чертежей",
}

_APP = [None]
_REV = {}            # o'girilgan tugma matni -> asl matn
_CACHE = {}
_CACHE_FILE = os.environ.get("UI_RU_CACHE") or "/tmp/ui_ru_cache.json"
_LOCK = None


def _load_cache():
    try:
        _CACHE.update(json.load(open(_CACHE_FILE, encoding="utf-8")))
    except Exception:  # noqa: BLE001
        pass


def _save_cache():
    try:
        json.dump(_CACHE, open(_CACHE_FILE, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass


def user_ui(uid):
    app = _APP[0]
    try:
        ud = app.user_data.get(uid) if app else None
        v = (ud or {}).get("ui")
        return v if v in SCRIPTS else "uz"
    except Exception:  # noqa: BLE001
        return "uz"


def _tr_ru_sync(text):
    import ai_engine
    p = ("Quyidagi o'zbek tilidagi Telegram bot matnini rus tiliga tarjima qil. HTML teglar (<b>, <i>, <code>, <a href>), "
         "emoji, /buyruqlar, raqamlar, havolalar, {} va % belgilari, qator uzilishlari O'ZGARMASIN. Faqat tarjimani qaytar, izohsiz.\n\n" + text)
    out = ai_engine._call(p, 2500, False, "Sen professional tarjimonsan. Faqat tarjimani yoz.", 0.1)
    return str(out or "").strip()


async def to_ui(text, ui):
    """Matnni foydalanuvchi interfeys tiliga o'giradi. Hech qachon xato bermaydi."""
    if not text or ui == "uz":
        return text
    try:
        if ui in ("uzc", "uzn"):
            return uzscript.convert(text, ui)
        if ui == "ru":
            if text in STATIC_RU:
                return STATIC_RU[text]
            if not re.search(r"[A-Za-z]{3,}", re.sub(r"<[^>]+>", "", text)):
                return text
            if text in _CACHE:
                return _CACHE[text]
            if len(text) > 3800:
                return text
            tr = await asyncio.wait_for(asyncio.to_thread(_tr_ru_sync, text), timeout=25)
            if tr and len(tr) > 1:
                _CACHE[text] = tr
                if len(_CACHE) % 10 == 0:
                    _save_cache()
                return tr
    except Exception:  # noqa: BLE001
        log.debug("UI tarjima xatosi", exc_info=True)
    return text


async def _label(text, ui):
    if ui == "ru" and text in STATIC_RU:
        return STATIC_RU[text]
    if ui in ("uzc", "uzn"):
        return uzscript.convert(text, ui)
    if ui == "ru":
        return await to_ui(text, ui)
    return text


async def conv_markup(markup, ui):
    """Tugma matnlarini o'giradi; pastki tugmalar uchun teskari xaritani yozib qo'yadi."""
    if markup is None or ui == "uz":
        return markup
    try:
        if isinstance(markup, InlineKeyboardMarkup):
            rows = []
            for row in markup.inline_keyboard:
                nr = []
                for b in row:
                    nr.append(InlineKeyboardButton(await _label(b.text, ui), callback_data=b.callback_data, url=b.url,
                                                   switch_inline_query=b.switch_inline_query,
                                                   switch_inline_query_current_chat=b.switch_inline_query_current_chat,
                                                   web_app=b.web_app))
                rows.append(nr)
            return InlineKeyboardMarkup(rows)
        if isinstance(markup, ReplyKeyboardMarkup):
            rows = []
            for row in markup.keyboard:
                nr = []
                for b in row:
                    orig = b.text if hasattr(b, "text") else str(b)
                    new = await _label(orig, ui)
                    _REV[new] = orig
                    nr.append(KeyboardButton(new, request_contact=getattr(b, "request_contact", None),
                                             request_location=getattr(b, "request_location", None)))
                rows.append(nr)
            return ReplyKeyboardMarkup(rows, resize_keyboard=markup.resize_keyboard, one_time_keyboard=markup.one_time_keyboard,
                                       is_persistent=getattr(markup, "is_persistent", None),
                                       input_field_placeholder=await _label(markup.input_field_placeholder, ui)
                                       if markup.input_field_placeholder else None)
    except Exception:  # noqa: BLE001
        log.debug("Tugma o'girish xatosi", exc_info=True)
    return markup


def _ui_for(chat_id):
    try:
        return user_ui(int(chat_id))
    except Exception:  # noqa: BLE001
        return "uz"


def _patch_bot():
    B = telegram.Bot
    orig = {n: getattr(B, n) for n in ("send_message", "edit_message_text", "send_document", "send_photo", "send_video",
                                         "send_audio", "edit_message_caption", "edit_message_reply_markup",
                                         "answer_callback_query", "send_poll")}

    def wrap(name, text_keys, markup=True):
        fn = orig[name]

        async def w(self, *a, **kw):
            try:
                a = list(a)
                cid = kw.get("chat_id")
                if cid is None and a and name.startswith("send"):
                    cid = a[0]
                ui = _ui_for(cid) if cid is not None else "uz"
                if ui != "uz":
                    if name == "send_message" and "text" not in kw and len(a) >= 2:
                        a[1] = await to_ui(a[1], ui)
                    for k in text_keys:
                        if kw.get(k):
                            kw[k] = await to_ui(kw[k], ui)
                    if name == "send_poll" and kw.get("options"):
                        kw["options"] = [await to_ui(str(o), ui) for o in kw["options"]]
                    if markup and kw.get("reply_markup") is not None:
                        kw["reply_markup"] = await conv_markup(kw["reply_markup"], ui)
            except Exception:  # noqa: BLE001
                log.debug("Chiquvchi xabarni o'girish xatosi", exc_info=True)
            # ulanish o'rnatilmasa (ConnectError) so'rov umuman yuborilmagan: xavfsiz qayta urinamiz
            for attempt in range(4):
                try:
                    return await fn(self, *a, **kw)
                except telegram.error.NetworkError as exc:
                    if isinstance(exc, telegram.error.TimedOut) or "ConnectError" not in str(exc) or attempt == 3:
                        raise
                    await asyncio.sleep(0.7 * (attempt + 1))
        w.__name__ = name
        return w
    B.send_message = wrap("send_message", ("text",))
    B.edit_message_text = wrap("edit_message_text", ("text",))
    B.send_document = wrap("send_document", ("caption",))
    B.send_photo = wrap("send_photo", ("caption",))
    B.send_video = wrap("send_video", ("caption",))
    B.send_audio = wrap("send_audio", ("caption",))
    B.edit_message_caption = wrap("edit_message_caption", ("caption",))
    B.edit_message_reply_markup = wrap("edit_message_reply_markup", ())
    B.send_poll = wrap("send_poll", ("question", "explanation"), markup=False)

    def retry_only(name):
        fn = getattr(B, name)

        async def w(self, *a, **kw):
            for attempt in range(4):
                try:
                    return await fn(self, *a, **kw)
                except telegram.error.NetworkError as exc:
                    if isinstance(exc, telegram.error.TimedOut) or "ConnectError" not in str(exc) or attempt == 3:
                        raise
                    await asyncio.sleep(0.7 * (attempt + 1))
        w.__name__ = name
        setattr(B, name, w)
    for n_ in ("get_file", "delete_message", "send_chat_action", "answer_callback_query", "edit_message_media"):
        try:
            retry_only(n_)
        except Exception:  # noqa: BLE001
            pass


def _set_text(msg, value):
    try:
        object.__setattr__(msg, "text", value)
        return True
    except Exception:  # noqa: BLE001
        pass
    try:
        u = msg._unfreeze()
        if hasattr(u, "__enter__"):
            with u:
                msg.text = value
        else:
            msg.text = value
            msg._freeze()
        return True
    except Exception:  # noqa: BLE001
        return False


async def _incoming(update, context):
    """Pastki tugma bosilganda kelgan o'girilgan matnni asl lotin matniga qaytaradi."""
    msg = update.effective_message
    if not msg or not msg.text:
        return
    orig = _REV.get(msg.text)
    if orig and orig != msg.text:
        _set_text(msg, orig)


def _picker(uid_ui=None):
    rows = [[InlineKeyboardButton(NAMES[c], callback_data="ui:" + c)] for c in SCRIPTS]
    return InlineKeyboardMarkup(rows)


async def _ask(update, context):
    await context.bot.send_message(update.effective_chat.id,
                                   "🌐 Tilni tanlang / Тилни танланг / Выберите язык / Tilni tanlang:",
                                   reply_markup=_picker())


async def _on_start(update, context):
    if context.user_data.get("ui") not in SCRIPTS:
        await _ask(update, context)
    # /start odatdagidek davom etadi


async def _on_til(update, context):
    await _ask(update, context)
    raise ApplicationHandlerStop


async def _on_pick(update, context):
    q = update.callback_query
    code = q.data.split(":", 1)[1]
    if code not in SCRIPTS:
        return
    context.user_data["ui"] = code
    try:
        await q.answer()
    except Exception:  # noqa: BLE001
        pass
    try:
        await q.message.delete()
    except Exception:  # noqa: BLE001
        pass
    # rus tili uchun ish tilini ham ruscha qilib qo'yamiz (agar storage.set_lang bo'lsa)
    helpers = _H[0] or {}
    try:
        if code == "ru" and helpers.get("set_lang"):
            helpers["set_lang"](update.effective_user.id, "ru")
        elif code in ("uz", "uzc", "uzn") and helpers.get("set_lang"):
            helpers["set_lang"](update.effective_user.id, "uz")
    except Exception:  # noqa: BLE001
        pass
    hello = {"uz": "✅ Til tanlandi. Pastdagi tugmalardan foydalaning 👇", "uzc": "✅ Til tanlandi. Pastdagi tugmalardan foydalaning 👇",
             "uzn": "✅ Til tanlandi. Pastdagi tugmalardan foydalaning 👇", "ru": "✅ Язык выбран. Пользуйтесь кнопками внизу 👇"}[code]
    kb = helpers["bottom_menu"]() if helpers.get("bottom_menu") else None
    await context.bot.send_message(update.effective_chat.id, hello if code == "ru" else "✅ Til tanlandi. Pastdagi tugmalardan foydalaning 👇", reply_markup=kb)
    raise ApplicationHandlerStop


_H = [None]


def install(app, helpers):
    """helpers: bottom_menu, labels (iterable of canonical reply-button labels), set_lang (ixtiyoriy)."""
    _APP[0] = app
    _H[0] = helpers
    _load_cache()
    _patch_bot()
    # pastki tugmalar uchun teskari xarita (qayta ishga tushgandan keyin ham ishlashi uchun)
    for lab in helpers.get("labels") or []:
        for ui in ("uzc", "uzn", "ru"):
            if ui == "ru":
                new = STATIC_RU.get(lab, lab)
            else:
                new = uzscript.convert(lab, ui)
            _REV[new] = lab
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _incoming), group=-12)
    app.add_handler(CommandHandler("start", _on_start), group=-5)
    app.add_handler(CommandHandler("til", _on_til), group=-5)
    app.add_handler(CallbackQueryHandler(_on_pick, pattern="^ui:"), group=-5)
