# -*- coding: utf-8 -*-
"""Titul varaq ma'lumotlarini (universitet, fakultet, kafedra, ism, guruh...) eslab qoladi: keyingi buyurtmada qayta yozilmaydi."""
import json
import logging
import os
import sqlite3
import threading

log = logging.getLogger("profil")
_LOCK = threading.Lock()
_S = {"pg": None}


class _Conn:
    def __enter__(self):
        if _S["pg"] is not False:
            try:
                import db
                self._cm = db.tx()
                c = self._cm.__enter__()
                c.execute("CREATE TABLE IF NOT EXISTS titul_profil (uid BIGINT PRIMARY KEY, data TEXT)")
                _S["pg"] = True
                self._sq = None
                return c
            except Exception:  # noqa: BLE001
                _S["pg"] = False
        d = "/app/data" if os.path.isdir("/app/data") else "."
        self._cm = None
        self._sq = sqlite3.connect(os.path.join(d, "profil.db"), timeout=10)
        self._sq.execute("CREATE TABLE IF NOT EXISTS titul_profil(uid INTEGER PRIMARY KEY, data TEXT)")
        return self._sq

    def __exit__(self, *exc):
        if self._cm is not None:
            return self._cm.__exit__(*exc)
        try:
            if exc[0] is None:
                self._sq.commit()
        finally:
            self._sq.close()
        return False


def load(uid):
    try:
        with _LOCK, _Conn() as c:
            row = c.execute("SELECT data FROM titul_profil WHERE uid=?", (int(uid),)).fetchone()
        d = json.loads(row[0]) if row and row[0] else {}
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        log.warning("Profil o'qilmadi", exc_info=True)
        return {}


def save(uid, fields):
    data = {k: str(v)[:80] for k, v in (fields or {}).items() if k != "mavzu" and str(v or "").strip()}
    if not data:
        return
    try:
        with _LOCK, _Conn() as c:
            c.execute("INSERT INTO titul_profil(uid, data) VALUES(?, ?) ON CONFLICT(uid) DO UPDATE SET data=excluded.data",
                      (int(uid), json.dumps(data, ensure_ascii=False)))
    except Exception:  # noqa: BLE001
        log.warning("Profil saqlanmadi", exc_info=True)
