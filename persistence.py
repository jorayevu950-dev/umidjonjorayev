# -*- coding: utf-8 -*-
"""
Telegram suhbat holati va foydalanuvchi vaqtinchalik ma'lumotlarini bazada saqlaydi
(Railway'da Postgres). Shu sababli bot yangilansa yoki qayta ishga tushsa:

* foydalanuvchi qaysi bosqichda turgan bo'lsa, o'sha yerda qoladi (/start shart emas);
* tanlangan til, mavzu, hajm, reja kabi ma'lumotlar yo'qolmaydi.

Katta fayllar (rasm, zip baytlari) bazaga yozilmaydi - ular 20 KB dan katta bo'lsa tashlab ketiladi.
"""

import asyncio
import base64
import json
import logging
import pickle

from telegram.ext import BasePersistence, PersistenceInput

import db

log = logging.getLogger("persistence")

MAX_VALUE_BYTES = 20_000


def _dump(obj):
    return base64.b64encode(pickle.dumps(obj, protocol=4)).decode("ascii")


def _load(text):
    return pickle.loads(base64.b64decode(text.encode("ascii")))


def _light(data):
    """Faqat kichik va saqlanadigan qiymatlarni qoldiradi."""
    out = {}
    for key, value in dict(data).items():
        try:
            raw = pickle.dumps(value, protocol=4)
        except Exception:  # noqa: BLE001
            continue
        if len(raw) <= MAX_VALUE_BYTES:
            out[key] = value
    return out


class DBPersistence(BasePersistence):
    def __init__(self, signature=""):
        super().__init__(
            store_data=PersistenceInput(
                bot_data=False, chat_data=False, callback_data=False, user_data=True
            ),
            update_interval=60,
        )
        self._written = {}
        self._init_tables(signature)

    # ---------------------------------------------------------------- jadvallar
    def _init_tables(self, signature):
        with db.tx() as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS ptb_user_data "
                "(user_id BIGINT PRIMARY KEY, data TEXT NOT NULL)"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS ptb_conversations "
                "(name TEXT NOT NULL, ckey TEXT NOT NULL, state TEXT NOT NULL, "
                "PRIMARY KEY (name, ckey))"
            )
            c.execute("CREATE TABLE IF NOT EXISTS ptb_meta (key TEXT PRIMARY KEY, value TEXT)")
            row = c.execute("SELECT value FROM ptb_meta WHERE key = 'state_signature'").fetchone()
            if signature and (not row or row["value"] != signature):
                # Bot kodidagi bosqichlar o'zgargan: eski raqamli holatlar boshqa bosqichga
                # to'g'ri kelib qolmasin. Faqat suhbat bosqichi tozalanadi, ma'lumotlar qoladi.
                c.execute("DELETE FROM ptb_conversations")
                c.execute(
                    "INSERT INTO ptb_meta(key, value) VALUES('state_signature', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (signature,),
                )
                log.info("Suhbat bosqichlari yangilandi (kod o'zgargan).")

    # ------------------------------------------------------------ foydalanuvchi
    async def get_user_data(self):
        def work():
            with db.tx() as c:
                return c.execute("SELECT user_id, data FROM ptb_user_data").fetchall()

        rows = await asyncio.to_thread(work)
        result = {}
        for row in rows:
            try:
                result[int(row["user_id"])] = _load(row["data"])
            except Exception:  # noqa: BLE001
                log.warning("Foydalanuvchi ma'lumotini o'qib bo'lmadi: %s", row["user_id"])
        return result

    async def update_user_data(self, user_id, data):
        light = _light(data)
        blob = _dump(light) if light else ""
        uid = int(user_id)
        if self._written.get(uid) == blob:
            return

        def work():
            with db.tx() as c:
                if blob:
                    c.execute(
                        "INSERT INTO ptb_user_data(user_id, data) VALUES(?, ?) "
                        "ON CONFLICT(user_id) DO UPDATE SET data = excluded.data",
                        (uid, blob),
                    )
                else:
                    c.execute("DELETE FROM ptb_user_data WHERE user_id = ?", (uid,))

        try:
            await asyncio.to_thread(work)
            self._written[uid] = blob
        except Exception:  # noqa: BLE001
            log.exception("Foydalanuvchi ma'lumoti saqlanmadi: %s", uid)

    async def drop_user_data(self, user_id):
        uid = int(user_id)
        self._written.pop(uid, None)

        def work():
            with db.tx() as c:
                c.execute("DELETE FROM ptb_user_data WHERE user_id = ?", (uid,))

        await asyncio.to_thread(work)

    async def refresh_user_data(self, user_id, user_data):
        return None

    # ------------------------------------------------------------------ suhbat
    async def get_conversations(self, name):
        def work():
            with db.tx() as c:
                return c.execute(
                    "SELECT ckey, state FROM ptb_conversations WHERE name = ?", (name,)
                ).fetchall()

        rows = await asyncio.to_thread(work)
        result = {}
        for row in rows:
            try:
                result[tuple(json.loads(row["ckey"]))] = _load(row["state"])
            except Exception:  # noqa: BLE001
                continue
        return result

    async def update_conversation(self, name, key, new_state):
        ckey = json.dumps(list(key))

        def work():
            with db.tx() as c:
                if new_state is None:
                    c.execute(
                        "DELETE FROM ptb_conversations WHERE name = ? AND ckey = ?", (name, ckey)
                    )
                else:
                    c.execute(
                        "INSERT INTO ptb_conversations(name, ckey, state) VALUES(?, ?, ?) "
                        "ON CONFLICT(name, ckey) DO UPDATE SET state = excluded.state",
                        (name, ckey, _dump(new_state)),
                    )

        try:
            await asyncio.to_thread(work)
        except Exception:  # noqa: BLE001
            log.exception("Suhbat bosqichi saqlanmadi")

    # -------------------------------------------- saqlanmaydigan (talab qilinadi)
    async def get_bot_data(self):
        return {}

    async def update_bot_data(self, data):
        return None

    async def refresh_bot_data(self, bot_data):
        return None

    async def get_chat_data(self):
        return {}

    async def update_chat_data(self, chat_id, data):
        return None

    async def refresh_chat_data(self, chat_id, chat_data):
        return None

    async def drop_chat_data(self, chat_id):
        return None

    async def get_callback_data(self):
        return None

    async def update_callback_data(self, data):
        return None

    async def flush(self):
        return None
