# -*- coding: utf-8 -*-
"""Menyu avtomatik yangilanishi.

Telegramdagi pastki tugmalar (ReplyKeyboard) foydalanuvchida saqlanib qoladi: botga yangi xizmat yoki tugma qo'shilsa,
eski foydalanuvchi /start bosmaguncha eski menyuni ko'radi. Bu modul menyuning "izi" (hash) ni hisoblaydi va foydalanuvchi
botga biror narsa yozganda izi o'zgargan bo'lsa, yangi menyuni o'zi yuboradi. Dasturchi hech narsa qilmaydi:
menyu o'zgarsa, iz o'zi o'zgaradi.
"""
import hashlib
import logging
import os
import sqlite3
import threading

from telegram.ext import MessageHandler, filters

log = logging.getLogger("menusync")
_LOCK = threading.Lock()
_STATE = {"ver": None}
NEWS = (os.environ.get("MENU_NEWS") or "").strip()      # ixtiyoriy: yangilik matni (Railway Variables)


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "menusync.db"), timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS ver(uid INTEGER PRIMARY KEY, ver TEXT)")
    return con


def _get(uid):
    with _LOCK:
        con = _db()
        try:
            row = con.execute("SELECT ver FROM ver WHERE uid=?", (uid,)).fetchone()
            return row[0] if row else None
        finally:
            con.close()


def _set(uid, ver):
    with _LOCK:
        con = _db()
        try:
            con.execute("INSERT INTO ver(uid, ver) VALUES(?, ?) ON CONFLICT(uid) DO UPDATE SET ver=excluded.ver", (uid, ver))
            con.commit()
        finally:
            con.close()


def _labels(markup):
    try:
        return [[getattr(b, "text", str(b)) for b in row] for row in markup.keyboard]
    except Exception:  # noqa: BLE001
        return []


def version(H):
    """Barcha menyularning izi. Menyu o'zgarsa, iz ham o'zgaradi."""
    parts = []
    track = H.get("track")
    tok = track.set(0) if track is not None else None          # admin emas, oddiy foydalanuvchi menyusi
    try:
        for name in H["menus"]:
            try:
                parts.append(repr(_labels(H["menus"][name]())))
            except Exception:  # noqa: BLE001
                parts.append(name + ":err")
    finally:
        if tok is not None:
            track.reset(tok)
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]


async def on_msg(update, context, H):
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat or chat.type != "private" or user.is_bot:
        return
    try:
        ver = _STATE["ver"]
        if ver is None:
            ver = _STATE["ver"] = version(H)
        last = _get(user.id)
        if last == ver:
            return
        _set(user.id, ver)
        text = (msg.text or "")
        if text.startswith("/start"):
            return                                   # /start o'zi menyuni yuboradi
        track = H.get("track")
        if track is not None:
            track.set(user.id)                      # admin uchun to'g'ri menyu
        note = "🔄 <b>Menyu yangilandi.</b> Yangi xizmatlar «🧰 Qo'shimcha xizmatlar» va asosiy menyuda."
        if NEWS:
            note += "\n\n" + NEWS
        if H.get("reply"):
            await H["reply"](msg, user.id, note)
        else:
            await msg.reply_text(note, reply_markup=H["menus"]["main"](), parse_mode="HTML")
    except Exception:  # noqa: BLE001
        log.warning("Menyuni yangilab bo'lmadi", exc_info=True)      # hech qachon foydalanuvchining so'rovini to'sib qo'ymasin


def install(app, H):
    """H: {"menus": {"main": fn, "extra": fn, ...}, "track": ContextVar}. Birinchi menyu ("main") foydalanuvchiga yuboriladi."""
    async def _h(update, context):
        await on_msg(update, context, H)
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~filters.StatusUpdate.ALL, _h), group=-30)
