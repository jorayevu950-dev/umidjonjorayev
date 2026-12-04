"""Mavjud bot.py ni yangilik moduli bilan ishga tushiradi. bot.py o'zgarmaydi."""
import logging
import os

from telegram.ext import Application
import broadcast
import bot


def main():
    original = Application.run_polling

    def with_news(app, *args, **kwargs):
        config = getattr(bot, 'config', None)
        user_db = os.environ.get('BROADCAST_USERS_DB') or getattr(config, 'DB_PATH', None)
        explicit_admin = os.environ.get('ADMIN_ID') or getattr(config, 'ADMIN_ID', 0)
        admin = int(explicit_admin or 0)
        broadcast.setup(app, admin_id=admin, users_db=user_db)
        return original(app, *args, **kwargs)

    Application.run_polling = with_news
    try:
        if not callable(getattr(bot, 'main', None)):
            raise RuntimeError('Mavjud bot.py ichida main() funksiyasi topilmadi.')
        bot.main()
    finally:
        Application.run_polling = original


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    main()
