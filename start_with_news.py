"""Mavjud bot.py ni yangilik moduli bilan ishga tushiradi. bot.py o'zgarmaydi."""
import logging
import os

from telegram import Bot, KeyboardButton, ReplyKeyboardMarkup
from telegram.ext import Application

import broadcast
import bot

log = logging.getLogger(__name__)
BUTTON = "📢 Yangilik yuborish"


def _with_button(markup: ReplyKeyboardMarkup) -> ReplyKeyboardMarkup:
    """Mavjud klaviaturaga faqat admin uchun bitta qator qo'shadi."""
    rows = [list(row) for row in (markup.keyboard or [])]
    if any(getattr(btn, "text", "") == BUTTON for row in rows for btn in row):
        return markup
    rows.append([KeyboardButton(BUTTON)])
    return ReplyKeyboardMarkup(
        rows,
        resize_keyboard=markup.resize_keyboard,
        one_time_keyboard=markup.one_time_keyboard,
        selective=markup.selective,
        input_field_placeholder=markup.input_field_placeholder,
        is_persistent=markup.is_persistent,
        api_kwargs=dict(markup.api_kwargs),
    )



def _install_menu_button(admin_id: int) -> None:
    """Admin chati uchun barcha javob klaviaturalariga tugma qo'shadi."""
    original = Bot.send_message
    if getattr(original, "_news_menu", False):
        return

    async def send_message(self, *args, **kwargs):
        try:
            markup = kwargs.get("reply_markup")
            chat_id = kwargs.get("chat_id", args[0] if args else None)
            if (isinstance(markup, ReplyKeyboardMarkup)
                    and str(chat_id) == str(admin_id)):
                kwargs["reply_markup"] = _with_button(markup)
        except Exception:  # noqa: BLE001
            log.exception("Menyu tugmasini qo'shishda xato")
        return await original(self, *args, **kwargs)

    send_message._news_menu = True  # type: ignore[attr-defined]
    Bot.send_message = send_message


def main():
    config = getattr(bot, "config", None)
    admin = int(os.environ.get("ADMIN_ID") or getattr(config, "ADMIN_ID", 0) or 0)
    if admin <= 0:
        raise RuntimeError("Railway Variables da ADMIN_ID ni o'z Telegram raqamli ID ingizga sozlang.")

    _install_menu_button(admin)

    users_db = (os.environ.get("BROADCAST_USERS_DB")
                or getattr(config, "DB_PATH", None))
    original = Application.run_polling

    def with_news(app, *args, **kwargs):
        broadcast.setup(app, admin_id=admin, users_db=users_db)
        return original(app, *args, **kwargs)

    Application.run_polling = with_news
    try:
        if not callable(getattr(bot, "main", None)):
            raise RuntimeError("Mavjud bot.py ichida main() funksiyasi topilmadi.")
        bot.main()
    finally:
        Application.run_polling = original


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
