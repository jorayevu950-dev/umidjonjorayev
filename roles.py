# -*- coding: utf-8 -*-
"""Foydalanuvchi roli: talaba / maktab o'quvchisi / o'qituvchi / ota-ona. Rol bo'yicha menyu va xizmatlar ajratiladi."""
import logging
import os
import sqlite3
import threading

log = logging.getLogger("roles")
_LOCK = threading.Lock()
ROLES = {
    "talaba": ("🎓 Talaba", "Talaba"),
    "maktab": ("🎒 Maktab o'quvchisi", "Maktab o'quvchisi"),
    "oqituvchi": ("👩‍🏫 O'qituvchi", "O'qituvchi"),
}
ASK_TEXT = ("<b>Assalomu alaykum!</b> 👋\n\nBot yangilandi: endi har kim o'ziga mos xizmatlarni ko'radi.\n"
            "<b>Siz kimsiz?</b> Tanlang (keyinroq «🔄 Rolni almashtirish» tugmasi bilan o'zgartirasiz):")


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "roles.db"), timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS r(uid INTEGER PRIMARY KEY, role TEXT)")
    return con


_DB_OK = {"v": None}


def _pg():
    """Asosiy (doimiy) baza: payments bilan bir xil db.tx. Bo'lmasa None."""
    if _DB_OK["v"] is False:
        return None
    try:
        import db
        with db.tx() as c:
            c.execute("CREATE TABLE IF NOT EXISTS user_roles (uid BIGINT PRIMARY KEY, role TEXT)")
        _DB_OK["v"] = True
        return db
    except Exception:  # noqa: BLE001
        _DB_OK["v"] = False
        return None


def _migrate(db):
    """Eski roles.db (sqlite) dagi rollarni bir marta doimiy bazaga ko'chiradi."""
    if _DB_OK.get("m"):
        return
    _DB_OK["m"] = True
    try:
        con = _db()
        rows = con.execute("SELECT uid, role FROM r").fetchall()
        con.close()
        with db.tx() as c:
            for uid, role in rows:
                c.execute("INSERT INTO user_roles(uid, role) VALUES(?, ?) ON CONFLICT(uid) DO NOTHING", (int(uid), role))
    except Exception:  # noqa: BLE001
        log.warning("Eski rollarni ko'chirib bo'lmadi", exc_info=True)


def get(uid):
    d = _pg()
    if d:
        try:
            _migrate(d)
            with _LOCK, d.tx() as c:
                row = c.execute("SELECT role FROM user_roles WHERE uid=?", (int(uid),)).fetchone()
            role = row[0] if row else None
            return role if role in ROLES else None
        except Exception:  # noqa: BLE001
            log.warning("Rol bazadan o'qilmadi", exc_info=True)
    try:
        with _LOCK:
            con = _db()
            try:
                row = con.execute("SELECT role FROM r WHERE uid=?", (int(uid),)).fetchone()
            finally:
                con.close()
        return row[0] if row and row[0] in ROLES else None
    except Exception:  # noqa: BLE001
        log.warning("Rol o'qilmadi", exc_info=True)
        return None


def set_role(uid, role):
    if role not in ROLES:
        return False
    d = _pg()
    if d:
        try:
            with _LOCK, d.tx() as c:
                c.execute("INSERT INTO user_roles(uid, role) VALUES(?, ?) ON CONFLICT(uid) DO UPDATE SET role=excluded.role",
                          (int(uid), role))
            return True
        except Exception:  # noqa: BLE001
            log.warning("Rol bazaga yozilmadi, sqlite'ga yoziladi", exc_info=True)
    with _LOCK:
        con = _db()
        try:
            con.execute("INSERT INTO r(uid, role) VALUES(?, ?) ON CONFLICT(uid) DO UPDATE SET role=excluded.role", (int(uid), role))
            con.commit()
        finally:
            con.close()
    return True


def counts():
    d = _pg()
    if d:
        try:
            with _LOCK, d.tx() as c:
                return {row[0]: row[1] for row in c.execute("SELECT role, COUNT(*) FROM user_roles GROUP BY role").fetchall()}
        except Exception:  # noqa: BLE001
            pass
    with _LOCK:
        con = _db()
        try:
            return dict(con.execute("SELECT role, COUNT(*) FROM r GROUP BY role").fetchall())
        finally:
            con.close()
