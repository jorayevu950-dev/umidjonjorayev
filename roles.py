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
    "otaona": ("👨‍👩‍👧 Ota-ona", "Ota-ona"),
}
ASK_TEXT = ("<b>Assalomu alaykum!</b> 👋\n\nBot yangilandi: endi har kim o'ziga mos xizmatlarni ko'radi.\n"
            "<b>Siz kimsiz?</b> Tanlang (keyinroq «🔄 Rolni almashtirish» tugmasi bilan o'zgartirasiz):")


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "roles.db"), timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS r(uid INTEGER PRIMARY KEY, role TEXT)")
    return con


def get(uid):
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
    with _LOCK:
        con = _db()
        try:
            con.execute("INSERT INTO r(uid, role) VALUES(?, ?) ON CONFLICT(uid) DO UPDATE SET role=excluded.role", (int(uid), role))
            con.commit()
        finally:
            con.close()
    return True


def counts():
    with _LOCK:
        con = _db()
        try:
            return dict(con.execute("SELECT role, COUNT(*) FROM r GROUP BY role").fetchall())
        finally:
            con.close()
