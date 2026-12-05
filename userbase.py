# -*- coding: utf-8 -*-
"""
Botdan foydalangan odamlar ro'yxati (admin "Foydalanuvchilarim" tugmasi uchun).

* Har bir foydalanuvchi botga yozganda/tugma bosganda track() bilan yangilanadi.
* backfill() - to'lov jadvallarida (balans, chek, buyurtma) bor, lekin bu ro'yxatda yo'q
  foydalanuvchilarni qo'shadi.
Ma'lumot db.py orqali saqlanadi: Railway'da Postgres, kompyuterda SQLite.
Telegramga bog'liq emas.
"""

import datetime

import config
import db
import payments  # jadvallar (balances, topups, ...) yaratilishi va SQLite yo'li o'rnatilishi uchun

db.set_sqlite_path(config.DB_PATH)

TZ = datetime.timezone(datetime.timedelta(hours=5))  # O'zbekiston vaqti (UTC+5)


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def init():
    with db.tx() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS bot_users ("
            "user_id BIGINT PRIMARY KEY, username TEXT, full_name TEXT, "
            "first_seen TEXT, last_seen TEXT)"
        )


def track(user_id, username, full_name):
    """Foydalanuvchini qo'shadi yoki oxirgi faolligini yangilaydi."""
    now = _now()
    with db.tx() as c:
        c.execute(
            "INSERT INTO bot_users(user_id, username, full_name, first_seen, last_seen) VALUES(?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, "
            "full_name=excluded.full_name, last_seen=excluded.last_seen",
            (int(user_id), username or "", full_name or "", now, now),
        )


def backfill():
    """To'lov jadvallaridagi foydalanuvchilarni qo'shadi (mavjudlariga tegmaydi). Qo'shilgan sonini qaytaradi."""
    before = count()
    now = _now()
    with db.tx() as c:
        c.execute(
            "INSERT INTO bot_users(user_id, first_seen, last_seen) "
            "SELECT user_id, ?, ? FROM ("
            "SELECT user_id FROM balances UNION SELECT user_id FROM topups "
            "UNION SELECT user_id FROM orders UNION SELECT user_id FROM ledger"
            ") AS u WHERE user_id > 0 ON CONFLICT(user_id) DO NOTHING",
            (now, now),
        )
    return count() - before


def count():
    with db.tx() as c:
        return int(c.execute("SELECT COUNT(*) FROM bot_users").fetchone()[0])


def active_today():
    """Bugun (O'zbekiston vaqti bilan) faol bo'lganlar soni."""
    start = datetime.datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    since = start.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")
    with db.tx() as c:
        return int(c.execute("SELECT COUNT(*) FROM bot_users WHERE last_seen >= ?", (since,)).fetchone()[0])


def page(offset=0, limit=15):
    """Oxirgi faol bo'yicha tartiblangan ro'yxat: [{user_id, username, full_name, last_seen}]."""
    with db.tx() as c:
        rows = c.execute(
            "SELECT user_id, username, full_name, last_seen FROM bot_users "
            "ORDER BY last_seen DESC, user_id DESC LIMIT ? OFFSET ?",
            (int(limit), int(offset)),
        ).fetchall()
    return [{"user_id": int(r["user_id"]), "username": r["username"] or "",
             "full_name": r["full_name"] or "", "last_seen": r["last_seen"] or ""} for r in rows]


def local_time(iso):
    """ISO (UTC) vaqtni 'kk.oo ss:dd' (UTC+5) ko'rinishiga o'giradi."""
    try:
        dt = datetime.datetime.fromisoformat(iso).astimezone(TZ)
        return dt.strftime("%d.%m %H:%M")
    except (TypeError, ValueError):
        return "-"


init()
