# -*- coding: utf-8 -*-
"""
Baza: foydalanuvchilar, yaratilgan ishlar, kunlik limit va sozlamalar.
Railway'da Postgres (DATABASE_URL), kompyuterda SQLite fayl.
"""

import datetime

import db


def _sync_to_site(fn_name, *args, **kwargs):
    """Saytga sinxronlash — botni hech qachon to'xtatmaydi."""
    try:
        import sync as _sync_mod
        getattr(_sync_mod, fn_name)(*args, **kwargs)
    except Exception:
        pass


class Storage:
    def __init__(self, db_path):
        db.set_sqlite_path(db_path)
        self._init_db()

    def _init_db(self):
        with db.tx() as c:
            c.execute(
                """CREATE TABLE IF NOT EXISTS users (
                    user_id BIGINT PRIMARY KEY,
                    username TEXT,
                    full_name TEXT,
                    created_at TEXT,
                    last_seen TEXT,
                    lang TEXT DEFAULT 'uz',
                    works INTEGER DEFAULT 0
                )"""
            )
            c.execute(
                """CREATE TABLE IF NOT EXISTS works (
                    id %s,
                    user_id BIGINT,
                    kind TEXT,
                    topic TEXT,
                    file_name TEXT,
                    created_at TEXT
                )""" % db.ID_PK
            )
            c.execute(
                """CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )"""
            )
            # Eski bazalarga ustun qo'shish (migratsiya)
            db.ensure_column(c, "users", "last_seen", "TEXT")
            db.ensure_column(c, "users", "lang", "TEXT DEFAULT 'uz'")
            c.execute("CREATE INDEX IF NOT EXISTS works_user_idx ON works(user_id)")

    # ------------------------------------------------------------------
    # Foydalanuvchilar
    # ------------------------------------------------------------------
    def add_user(self, user_id, username, full_name):
        """Yangi foydalanuvchi bo'lsa True, eskisi bo'lsa False qaytaradi."""
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with db.tx() as c:
            cur = c.execute(
                "INSERT INTO users (user_id, username, full_name, created_at, last_seen) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id) DO NOTHING",
                (user_id, username or "", full_name or "", now, now),
            )
            is_new = cur.rowcount > 0
            if not is_new:
                c.execute(
                    "UPDATE users SET username = ?, full_name = ?, last_seen = ? WHERE user_id = ?",
                    (username or "", full_name or "", now, user_id),
                )
        _sync_to_site("sync_user", user_id, username, full_name)
        return is_new

    def touch(self, user_id):
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with db.tx() as c:
            c.execute("UPDATE users SET last_seen = ? WHERE user_id = ?", (now, user_id))

    def set_lang(self, user_id, lang):
        with db.tx() as c:
            c.execute("UPDATE users SET lang = ? WHERE user_id = ?", (lang, user_id))

    def get_lang(self, user_id):
        with db.tx() as c:
            row = c.execute("SELECT lang FROM users WHERE user_id = ?", (user_id,)).fetchone()
        val = (row["lang"] if row else "") or "uz"
        return val if val in ("uz", "ru", "en") else "uz"

    def today_count(self, user_id):
        today = datetime.date.today().isoformat()
        with db.tx() as c:
            row = c.execute(
                "SELECT COUNT(*) AS c FROM works WHERE user_id = ? AND substr(created_at, 1, 10) = ?",
                (user_id, today),
            ).fetchone()
        return row["c"] if row else 0

    # ------------------------------------------------------------------
    # Ishlar
    # ------------------------------------------------------------------
    def log_work(self, user_id, kind, topic, file_name):
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with db.tx() as c:
            c.execute(
                "INSERT INTO works (user_id, kind, topic, file_name, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, kind, topic, file_name, now),
            )
            c.execute("UPDATE users SET works = works + 1 WHERE user_id = ?", (user_id,))
        # Ish topshirildi — saytdagi "Mening ishlarim" da ham paydo bo'ladi.
        _sync_to_site("sync_work", user_id, kind, topic, None, "done", file_name)

    def user_works(self, user_id, limit=10):
        with db.tx() as c:
            rows = c.execute(
                "SELECT kind, topic, created_at FROM works WHERE user_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return rows

    # ------------------------------------------------------------------
    # Statistika
    # ------------------------------------------------------------------
    def stats(self):
        """Admin uchun to'liq statistika."""
        today = datetime.date.today()
        today_s = today.isoformat()
        week_s = (today - datetime.timedelta(days=6)).isoformat()
        day_ago = (datetime.datetime.now() - datetime.timedelta(hours=24)).isoformat(
            timespec="seconds"
        )

        with db.tx() as c:
            def one(sql, args=()):
                row = c.execute(sql, args).fetchone()
                return (row[0] if row else 0) or 0

            users = one("SELECT COUNT(*) FROM users")
            new_today = one("SELECT COUNT(*) FROM users WHERE substr(created_at, 1, 10) = ?", (today_s,))
            active_today = one(
                "SELECT COUNT(*) FROM users WHERE substr(last_seen, 1, 10) = ?", (today_s,)
            )
            active_24h = one("SELECT COUNT(*) FROM users WHERE last_seen >= ?", (day_ago,))
            active_week = one(
                "SELECT COUNT(DISTINCT user_id) FROM users WHERE last_seen >= ?", (week_s,)
            )
            works = one("SELECT COUNT(*) FROM works")
            works_today = one(
                "SELECT COUNT(*) FROM works WHERE substr(created_at, 1, 10) = ?", (today_s,)
            )
            works_week = one(
                "SELECT COUNT(*) FROM works WHERE substr(created_at, 1, 10) >= ?", (week_s,)
            )
            kinds = c.execute(
                "SELECT kind, COUNT(*) AS c FROM works GROUP BY kind ORDER BY c DESC"
            ).fetchall()
            top_users = c.execute(
                "SELECT u.full_name, u.username, u.works FROM users u "
                "WHERE u.works > 0 ORDER BY u.works DESC LIMIT 5"
            ).fetchall()
        return {
            "users": users,
            "new_today": new_today,
            "active_today": active_today,
            "active_24h": active_24h,
            "active_week": active_week,
            "works": works,
            "works_today": works_today,
            "works_week": works_week,
            "today": works_today,
            "kinds": kinds,
            "top_users": top_users,
        }

    def all_user_ids(self):
        with db.tx() as c:
            rows = c.execute("SELECT user_id FROM users").fetchall()
        return [r["user_id"] for r in rows]

    def recent_users(self, limit=5):
        with db.tx() as c:
            return c.execute(
                "SELECT user_id, username, full_name, created_at FROM users "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

    # ------------------------------------------------------------------
    # Sozlamalar (admin ID va h.k.)
    # ------------------------------------------------------------------
    def set_meta(self, key, value):
        with db.tx() as c:
            c.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )

    def get_meta(self, key, default=""):
        with db.tx() as c:
            row = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default
