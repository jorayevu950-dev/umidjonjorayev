# -*- coding: utf-8 -*-
"""
To'lov va balans moduli (qo'lda tasdiqlash).

* Balans alohida SQLite faylida saqlanadi: payments.db (asosiy bazangiz yoniga yoziladi).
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


@contextlib.contextmanager
def _conn():
    """Ulanish ochadi, muvaffaqiyatli bo'lsa saqlaydi, oxirida albatta yopadi."""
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


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init():
    with _lock, _conn() as con:
        con.executescript(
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
        row = con.execute(
            "SELECT balance FROM balances WHERE user_id=?", (int(user_id),)
        ).fetchone()
    return int(row["balance"]) if row else 0


def add_balance(user_id, amount, reason="topup"):
    """Balansga pul qo'shadi, yangi balansni qaytaradi."""
    uid, amount = int(user_id), int(amount)
    with _lock, _conn() as con:
        con.execute(
            "INSERT INTO balances(user_id, balance) VALUES(?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET balance = balance + excluded.balance",
            (uid, amount),
        )
        con.execute(
            "INSERT INTO ledger(user_id, delta, reason, created_at) VALUES(?,?,?,?)",
            (uid, amount, reason, _now()),
        )
        row = con.execute("SELECT balance FROM balances WHERE user_id=?", (uid,)).fetchone()
    return int(row["balance"])


def charge(user_id, amount, reason="ish"):
    """Balansdan yechadi. Pul yetmasa hech narsa yechmaydi va False qaytaradi."""
    uid, amount = int(user_id), int(amount)
    if amount <= 0:
        return True
    with _lock, _conn() as con:
        cur = con.execute(
            "UPDATE balances SET balance = balance - ? WHERE user_id=? AND balance >= ?",
            (amount, uid, amount),
        )
        if cur.rowcount != 1:
            return False
        con.execute(
            "INSERT INTO ledger(user_id, delta, reason, created_at) VALUES(?,?,?,?)",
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
        cur = con.execute(
            "INSERT INTO topups(user_id, amount, status, file_id, file_kind, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (int(user_id), int(amount), "pending", file_id, file_kind, _now()),
        )
        return cur.lastrowid


def get_topup(topup_id):
    with _lock, _conn() as con:
        row = con.execute("SELECT * FROM topups WHERE id=?", (int(topup_id),)).fetchone()
    return dict(row) if row else None


def set_topup_status(topup_id, status):
    """Faqat 'pending' holatdagi so'rovni o'zgartiradi (ikki marta tasdiqlanib ketmasin)."""
    with _lock, _conn() as con:
        cur = con.execute(
            "UPDATE topups SET status=? WHERE id=? AND status='pending'",
            (status, int(topup_id)),
        )
        return cur.rowcount == 1
