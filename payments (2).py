# -*- coding: utf-8 -*-
"""
To'lov va balans moduli (qo'lda tasdiqlash).

* Balans: Railway'da DATABASE_URL bo'lsa Postgres'da saqlanadi (deployda o'chmaydi),
  bo'lmasa eski SQLite payments.db ishlatiladi (mahalliy test uchun).
* Postgres uchun requirements.txt ga qo'shing: psycopg2-binary
* Pullik ish turlari: prezentatsiya, referat, mustaqil ish.
* Karta raqami Railway o'zgaruvchisidan olinadi (CARD_NUMBER).
"""

import contextlib
import datetime
import os
import sqlite3
import threading

import config

# ---------------------------------------------------------------------------
# Sozlamalar
# ---------------------------------------------------------------------------
PAID_KINDS = {"prezentatsiya", "referat", "mustaqil"}

# (eng kam bet, eng ko'p bet, narx so'mda). Slayd va mustaqil ish uchun bir xil.
PRICE_TIERS = [
    (10, 11, 3000),
    (12, 17, 4000),
    (18, 24, 5000),
    (25, 30, 6000),
]

TOPUP_MIN = 3000
TOPUP_MAX = 1_000_000

# Railway'da karta raqami qaysi nom bilan saqlangan bo'lsa, shu ro'yxatdan topiladi
_CARD_ENV_NAMES = ("CARD_NUMBER", "CARD", "KARTA", "KARTA_RAQAMI", "PAY_CARD", "CARD_NUM")
_OWNER_ENV_NAMES = ("CARD_OWNER", "CARD_HOLDER", "KARTA_EGASI", "CARD_NAME")


def price_for(size):
    """Bet/slayd soniga qarab narx. 10 dan kam bo'lsa eng arzon narx, 30 dan ko'p bo'lsa eng qimmat."""
    size = int(size)
    for lo, hi, price in PRICE_TIERS:
        if lo <= size <= hi:
            return price
    if size < PRICE_TIERS[0][0]:
        return PRICE_TIERS[0][2]
    return PRICE_TIERS[-1][2]


def fmt(n):
    return f"{int(n):,}".replace(",", " ")


def prices_html():
    lines = ["💵 <b>Narxlar</b> (slayd, referat, mustaqil ish):"]
    for lo, hi, price in PRICE_TIERS:
        lines.append(f"• {lo}-{hi} bet/slayd — <b>{fmt(price)}</b> so'm")
    return "\n".join(lines)


def card_info():
    """(karta_raqami, egasi) — topilmasa ('', '')."""
    card = ""
    owner = ""
    for name in _CARD_ENV_NAMES:
        v = os.environ.get(name) or str(getattr(config, name, "") or "")
        if v.strip():
            card = v.strip()
            break
    for name in _OWNER_ENV_NAMES:
        v = os.environ.get(name) or str(getattr(config, name, "") or "")
        if v.strip():
            owner = v.strip()
            break
    digits = "".join(ch for ch in card if ch.isdigit())
    if len(digits) == 16:
        card = " ".join(digits[i:i + 4] for i in range(0, 16, 4))
    return card, owner


# ---------------------------------------------------------------------------
# Baza
# ---------------------------------------------------------------------------
_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(config.DB_PATH)), "payments.db")
_lock = threading.Lock()
_DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
_USE_PG = bool(_DATABASE_URL)
try:
    import psycopg2 as _pg
    import psycopg2.extras as _pg_extras
except Exception:
    _pg = None
    if _USE_PG:
        raise RuntimeError("DATABASE_URL bor, lekin psycopg2 o'rnatilmagan: requirements.txt ga psycopg2-binary qo'shing")
_PH = "%s" if _USE_PG else "?"


@contextlib.contextmanager
def _conn():
    """Ulanish ochadi, muvaffaqiyatli bo'lsa saqlaydi, oxirida albatta yopadi."""
    if _USE_PG:
        con = _pg.connect(_DATABASE_URL)
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
    else:
        con = sqlite3.connect(_DB_PATH, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()


def _rows(cur):
    if _USE_PG:
        return cur.fetchall()
    return [dict(r) for r in cur.fetchall()]


def _one(cur):
    rows = _rows(cur)
    return rows[0] if rows else None


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init():
    with _lock, _conn() as con:
        cur = con.cursor()
        if _USE_PG:
            cur.execute("CREATE TABLE IF NOT EXISTS balances (user_id BIGINT PRIMARY KEY, balance BIGINT NOT NULL DEFAULT 0)")
            cur.execute("CREATE TABLE IF NOT EXISTS topups (id SERIAL PRIMARY KEY, user_id BIGINT NOT NULL, amount BIGINT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', file_id TEXT, file_kind TEXT, created_at TEXT)")
            cur.execute("CREATE TABLE IF NOT EXISTS ledger (id SERIAL PRIMARY KEY, user_id BIGINT NOT NULL, delta BIGINT NOT NULL, reason TEXT, created_at TEXT)")
        else:
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS balances (
                    user_id INTEGER PRIMARY KEY,
                    balance INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS topups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    amount INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    file_id TEXT,
                    file_kind TEXT,
                    created_at TEXT
                );
                CREATE TABLE IF NOT EXISTS ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    delta INTEGER NOT NULL,
                    reason TEXT,
                    created_at TEXT
                );
                """
            )

init()


def get_balance(user_id):
    with _lock, _conn() as con:
        cur = con.cursor(cursor_factory=_pg_extras.RealDictCursor) if _USE_PG else con.cursor()
        cur.execute(f"SELECT balance FROM balances WHERE user_id={_PH}", (int(user_id),))
        row = _one(cur)
    return int(row["balance"]) if row else 0


def add_balance(user_id, amount, reason="topup"):
    """Balansga pul qo'shadi, yangi balansni qaytaradi."""
    uid, amount = int(user_id), int(amount)
    with _lock, _conn() as con:
        cur = con.cursor(cursor_factory=_pg_extras.RealDictCursor) if _USE_PG else con.cursor()
        cur.execute(
            f"INSERT INTO balances(user_id, balance) VALUES({_PH}, {_PH}) "
            "ON CONFLICT(user_id) DO UPDATE SET balance = balances.balance + excluded.balance",
            (uid, amount),
        )
        cur.execute(
            f"INSERT INTO ledger(user_id, delta, reason, created_at) VALUES({_PH},{_PH},{_PH},{_PH})",
            (uid, amount, reason, _now()),
        )
        cur.execute(f"SELECT balance FROM balances WHERE user_id={_PH}", (uid,))
        row = _one(cur)
    return int(row["balance"])


def charge(user_id, amount, reason="ish"):
    """Balansdan yechadi. Pul yetmasa hech narsa yechmaydi va False qaytaradi."""
    uid, amount = int(user_id), int(amount)
    if amount <= 0:
        return True
    with _lock, _conn() as con:
        cur = con.cursor() if _USE_PG else con.cursor()
        cur.execute(
            f"UPDATE balances SET balance = balance - {_PH} WHERE user_id={_PH} AND balance >= {_PH}",
            (amount, uid, amount),
        )
        if cur.rowcount != 1:
            return False
        cur.execute(
            f"INSERT INTO ledger(user_id, delta, reason, created_at) VALUES({_PH},{_PH},{_PH},{_PH})",
            (uid, -amount, reason, _now()),
        )
    return True


def refund(user_id, amount, reason="qaytarildi"):
    if int(amount) > 0:
        return add_balance(user_id, amount, reason)
    return get_balance(user_id)


# ---------------------------------------------------------------------------
# To'ldirish so'rovlari
# ---------------------------------------------------------------------------
def create_topup(user_id, amount, file_id, file_kind):
    with _lock, _conn() as con:
        cur = con.cursor(cursor_factory=_pg_extras.RealDictCursor) if _USE_PG else con.cursor()
        if _USE_PG:
            cur.execute(
                "INSERT INTO topups(user_id, amount, status, file_id, file_kind, created_at) "
                "VALUES(%s,%s,%s,%s,%s,%s) RETURNING id",
                (int(user_id), int(amount), "pending", file_id, file_kind, _now()),
            )
            return int(_one(cur)["id"])
        cur.execute(
            "INSERT INTO topups(user_id, amount, status, file_id, file_kind, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (int(user_id), int(amount), "pending", file_id, file_kind, _now()),
        )
        return cur.lastrowid


def get_topup(topup_id):
    with _lock, _conn() as con:
        cur = con.cursor(cursor_factory=_pg_extras.RealDictCursor) if _USE_PG else con.cursor()
        cur.execute(f"SELECT * FROM topups WHERE id={_PH}", (int(topup_id),))
        row = _one(cur)
    return dict(row) if row else None


def set_topup_status(topup_id, status):
    """Faqat 'pending' holatdagi so'rovni o'zgartiradi (ikki marta tasdiqlanib ketmasin)."""
    with _lock, _conn() as con:
        cur = con.cursor() if _USE_PG else con.cursor()
        cur.execute(
            f"UPDATE topups SET status={_PH} WHERE id={_PH} AND status='pending'",
            (status, int(topup_id)),
        )
        return cur.rowcount == 1
