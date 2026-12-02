# -*- coding: utf-8 -*-
"""
Umumiy baza qatlami: Railway'da Postgres (DATABASE_URL), kompyuterda SQLite.

DATABASE_URL bo'lsa  -> hamma ma'lumot Postgres'da saqlanadi (deploydan keyin o'chmaydi).
DATABASE_URL yo'q    -> SQLite fayl (faqat kompyuterda sinash uchun).

SQL'ni SQLite uslubida (? belgisi) yozing, Postgres uchun avtomatik o'giriladi.
"""

import contextlib
import os
import sqlite3
import threading

DATABASE_URL = (
    os.environ.get("DATABASE_URL")
    or os.environ.get("DATABASE_PRIVATE_URL")
    or os.environ.get("POSTGRES_URL")
    or ""
).strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]

USE_PG = bool(DATABASE_URL)

# Jadval uchun "avtomatik raqamlanadigan kalit"
ID_PK = "BIGSERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
# Qatorni bloklab o'qish (ikki marta bosishdan himoya). SQLite'da kerak emas.
FOR_UPDATE = " FOR UPDATE" if USE_PG else ""

_ON_RAILWAY = bool(
    os.environ.get("RAILWAY_ENVIRONMENT")
    or os.environ.get("RAILWAY_SERVICE_NAME")
    or os.environ.get("RAILWAY_PROJECT_ID")
)

if USE_PG:
    import psycopg2

    print("Baza: Postgres (DATABASE_URL topildi)")
else:
    print("Baza: SQLite fayl")
    if _ON_RAILWAY:
        print(
            "OGOHLANTIRISH: Railway'da DATABASE_URL yo'q! Ma'lumotlar har deploydan "
            "keyin o'chib ketadi. Variables bo'limiga DATABASE_URL ni qo'shing."
        )

# SQLite fayl yo'li (faqat DATABASE_URL bo'lmaganda ishlatiladi)
_sqlite_path = None


def set_sqlite_path(path):
    global _sqlite_path
    if _sqlite_path is None:
        _sqlite_path = path


# ---------------------------------------------------------------------------
# Qator: row["nom"] ham, row[0] ham ishlaydi, dict(row) ham
# ---------------------------------------------------------------------------
class Row(tuple):
    def __new__(cls, values, keys):
        obj = super().__new__(cls, values)
        obj._keys = tuple(keys)
        return obj

    def keys(self):
        return list(self._keys)

    def __getitem__(self, k):
        if isinstance(k, str):
            return tuple.__getitem__(self, self._keys.index(k))
        return tuple.__getitem__(self, k)

    def get(self, k, default=None):
        try:
            return self[k]
        except (ValueError, IndexError):
            return default


class _PgCursor:
    def __init__(self, cur):
        self._c = cur

    @property
    def rowcount(self):
        return self._c.rowcount

    def _wrap(self, r):
        if r is None:
            return None
        keys = [d[0] for d in self._c.description]
        return Row(r, keys)

    def fetchone(self):
        return self._wrap(self._c.fetchone())

    def fetchall(self):
        return [self._wrap(r) for r in self._c.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class _PgConn:
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        cur = self._conn.cursor()
        cur.execute(sql.replace("?", "%s"), tuple(params))
        return _PgCursor(cur)


class _SqliteConn:
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        return self._conn.execute(sql, tuple(params))


# ---------------------------------------------------------------------------
# Postgres ulanishlari (cheklangan hovuz)
# ---------------------------------------------------------------------------
_MAX_CONN = int(os.environ.get("DB_MAX_CONN", "10"))
_sem = threading.BoundedSemaphore(_MAX_CONN)
_idle = []
_idle_lock = threading.Lock()


def _pg_connect():
    return psycopg2.connect(
        DATABASE_URL,
        connect_timeout=10,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=5,
    )


def _pg_acquire():
    _sem.acquire()
    try:
        while True:
            with _idle_lock:
                conn = _idle.pop() if _idle else None
            if conn is None:
                return _pg_connect()
            try:
                if conn.closed:
                    continue
                cur = conn.cursor()
                cur.execute("SELECT 1")
                conn.rollback()
                return conn
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
    except BaseException:
        _sem.release()
        raise


def _pg_release(conn, broken):
    try:
        if broken or conn.closed:
            try:
                conn.close()
            except Exception:
                pass
        else:
            with _idle_lock:
                _idle.append(conn)
    finally:
        _sem.release()


@contextlib.contextmanager
def tx():
    """
    Bitta tranzaksiya: muvaffaqiyatli tugasa saqlanadi, xato bo'lsa bekor qilinadi.

        with db.tx() as c:
            row = c.execute("SELECT ... WHERE id=?", (1,)).fetchone()
    """
    if USE_PG:
        conn = _pg_acquire()
        broken = False
        try:
            yield _PgConn(conn)
            conn.commit()
        except BaseException as e:
            try:
                conn.rollback()
            except Exception:
                broken = True
            if isinstance(e, (psycopg2.OperationalError, psycopg2.InterfaceError)):
                broken = True
            raise
        finally:
            _pg_release(conn, broken)
    else:
        path = _sqlite_path or os.path.join(os.getcwd(), "bot.db")
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield _SqliteConn(conn)
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()


def ensure_column(c, table, column, coltype):
    """Jadvalda ustun bo'lmasa qo'shadi (eski bazalarni yangilash)."""
    if USE_PG:
        c.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {coltype}")
    else:
        cols = {r["name"] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")
