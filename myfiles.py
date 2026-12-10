"""📦 Buyurtmalarim: foydalanuvchiga yuborilgan HAMMA tayyor fayllar doimiy saqlanadi (Supabase Storage).

 - Bot foydalanuvchiga hujjat yuborganda nusxasi avtomatik saqlanadi (Bot.send_document o'rab olinadi).
 - Bot: «📦 Buyurtmalarim» tugmasi — ro'yxat, bosilsa fayl qayta yuboriladi.
 - Sayt/ilova: /api/my-files va /api/myfiles/<id>/download-link (webapp.py).
Supabase sozlanmagan bo'lsa jim o'chiq turadi. Saqlash joyi: job-files bucket, u/<uid>/...
"""
import asyncio
import contextvars
import hashlib
import io
import json
import logging
import os
import re
import threading
import time

import sitebridge

log = logging.getLogger(__name__)
LABEL = "📦 Buyurtmalarim"
KEEP_EXT = (".docx", ".pptx", ".pdf", ".zip", ".xlsx", ".dxf", ".doc", ".txt")
SKIP_WORDS = ("chek", "daromad", "rasmtest", "check")
MAX_BYTES = 45 * 1024 * 1024
MAX_INDEX = 300
_LOCK = threading.Lock()
_SKIP = contextvars.ContextVar("myfiles_skip", default=False)


def enabled():
    return sitebridge.enabled()


def _safe(name):
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:80] or "file"


def _index_key(uid):
    return "u/%d/index.json" % int(uid)


def _read_index(uid):
    try:
        url = "%s/storage/v1/object/job-files/%s" % (sitebridge.SUPABASE_URL, _index_key(uid))
        import urllib.request
        req = urllib.request.Request(url, headers={"apikey": sitebridge.SUPABASE_KEY,
                                                   "Authorization": "Bearer " + sitebridge.SUPABASE_KEY})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _write_index(uid, items):
    sitebridge.upload(_index_key(uid), json.dumps(items[:MAX_INDEX], ensure_ascii=False).encode("utf-8"),
                      "application/json")


def list_files(uid):
    return _read_index(uid)


def save(uid, name, data, title=""):
    """Faylni saqlaydi, yozuv (dict) yoki None qaytaradi. Sinxron."""
    if not enabled() or not data or len(data) > MAX_BYTES:
        return None
    h = hashlib.md5(data).hexdigest()
    fid = h[:10]
    key = "u/%d/%s_%s" % (int(uid), fid, _safe(name))
    with _LOCK:
        items = _read_index(uid)
        if any(it.get("id") == fid for it in items):
            return None
        sitebridge.upload(key, data, "application/octet-stream")
        entry = {"id": fid, "name": name, "title": (title or name)[:120], "key": key, "size": len(data),
                 "ts": int(time.time())}
        items.insert(0, entry)
        _write_index(uid, items)
    return entry


def signed_url(key, seconds=120):
    q = sitebridge._q
    path = "/".join(q(p) for p in key.split("/"))
    res = sitebridge._call("POST", "%s/storage/v1/object/sign/job-files/%s" % (sitebridge.SUPABASE_URL, path),
                           body={"expiresIn": seconds})
    signed = (res or {}).get("signedURL")
    if not signed:
        raise RuntimeError("Havola yaratilmadi")
    signed = re.sub(r"^/?(storage/v1/)?", "", str(signed))
    return "%s/storage/v1/%s" % (sitebridge.SUPABASE_URL, signed)


def download(key):
    import urllib.request
    req = urllib.request.Request(signed_url(key, 120))
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def find(uid, fid):
    for it in list_files(uid):
        if it.get("id") == fid:
            return it
    return None


# ------------------------------------------------------------------ Bot.send_document ilgagi
def _grab(document):
    """(bayt, fayl nomi) yoki (None, None)."""
    try:
        from telegram import InputFile
        if isinstance(document, InputFile):
            return bytes(document.input_file_content), document.filename
        if isinstance(document, (bytes, bytearray)):
            return bytes(document), None
        if isinstance(document, (str, os.PathLike)) and os.path.isfile(str(document)):
            with open(str(document), "rb") as f:
                return f.read(), os.path.basename(str(document))
        if hasattr(document, "read") and hasattr(document, "seek"):
            pos = document.tell()
            data = document.read()
            document.seek(pos)
            if isinstance(data, str):
                return None, None
            return data, os.path.basename(getattr(document, "name", "") or "")
    except Exception:  # noqa: BLE001
        pass
    return None, None


def _title(caption, name):
    t = re.sub(r"<[^>]+>", "", str(caption or "")).strip().split("\n")[0]
    t = re.sub(r"^[^\w]+", "", t, flags=re.U).strip()
    return t[:100] or name


def install_hook(admin_id_fn=None):
    from telegram import Bot
    if getattr(Bot, "_myfiles_patched", False) or not enabled():
        return
    orig = Bot.send_document

    async def send_document(self, chat_id=None, document=None, *a, **kw):
        keep = None
        try:
            if not _SKIP.get() and isinstance(chat_id, int) and chat_id > 0:
                data, nm = _grab(document)
                nm = kw.get("filename") or nm or ""
                low = nm.lower()
                if data and low.endswith(KEEP_EXT) and not any(w in low for w in SKIP_WORDS) \
                        and len(data) <= MAX_BYTES:
                    keep = (chat_id, nm, data, _title(kw.get("caption"), nm))
        except Exception:  # noqa: BLE001
            keep = None
        msg = await orig(self, chat_id, document, *a, **kw)
        if keep:
            async def _bg():
                try:
                    await asyncio.to_thread(save, *keep)
                except Exception:  # noqa: BLE001
                    log.warning("Fayl saqlanmadi", exc_info=True)
            try:
                asyncio.get_running_loop().create_task(_bg())
            except RuntimeError:
                pass
        return msg

    Bot.send_document = send_document
    Bot._myfiles_patched = True


# ------------------------------------------------------------------ Bot menyusi
PAGE = 8


def _fmt_date(ts):
    return time.strftime("%d.%m.%Y", time.gmtime(int(ts) + 5 * 3600))


def _kb(items, page):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    chunk = items[page * PAGE:(page + 1) * PAGE]
    rows = [[InlineKeyboardButton("%s · %s" % (_fmt_date(it["ts"]), (it.get("title") or it["name"])[:34]),
                                  callback_data="mf:g:%s" % it["id"])] for it in chunk]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Oldingi", callback_data="mf:p:%d" % (page - 1)))
    if (page + 1) * PAGE < len(items):
        nav.append(InlineKeyboardButton("Keyingi ➡️", callback_data="mf:p:%d" % (page + 1)))
    if nav:
        rows.append(nav)
    return InlineKeyboardMarkup(rows)


def install(app, helpers):
    from telegram.constants import ParseMode
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters
    from telegram import InputFile
    H = helpers

    async def show(msg, uid, page=0, edit=False):
        if not enabled():
            await msg.reply_text("📦 Fayllarni saqlash hozircha o'chiq (administrator Supabase'ni ulashi kerak).")
            return
        items = await asyncio.to_thread(list_files, uid)
        if not items:
            await msg.reply_text(
                "📦 <b>Buyurtmalarim</b>\n\nHozircha saqlangan fayl yo'q. Bundan buyin tayyor bo'lgan har bir ishingiz "
                "shu yerda doimiy saqlanadi — kerak bo'lsa istalgan vaqt qayta yuklab olasiz.",
                parse_mode=ParseMode.HTML)
            return
        text = "📦 <b>Buyurtmalarim</b> (%d ta)\n\nKerakli faylni bosing — qayta yuboraman." % len(items)
        if edit:
            try:
                await msg.edit_text(text, reply_markup=_kb(items, page), parse_mode=ParseMode.HTML)
                return
            except Exception:  # noqa: BLE001
                pass
        await msg.reply_text(text, reply_markup=_kb(items, page), parse_mode=ParseMode.HTML)

    async def on_msg(update, context):
        msg = update.effective_message
        text = (msg.text or "").strip() if msg else ""
        if text == LABEL or text.split("@")[0] == "/buyurtmalarim":
            await show(msg, update.effective_user.id)
            raise ApplicationHandlerStop

    async def on_cb(update, context):
        q = update.callback_query
        await H["safe_answer"](q)
        uid = update.effective_user.id
        parts = q.data.split(":")
        if parts[1] == "p":
            await show(q.message, uid, int(parts[2]), edit=True)
        elif parts[1] == "g":
            it = await asyncio.to_thread(find, uid, parts[2])
            if not it:
                await q.message.reply_text("Fayl topilmadi.")
            else:
                try:
                    data = await asyncio.to_thread(download, it["key"])
                    tok = _SKIP.set(True)
                    try:
                        await context.bot.send_document(
                            update.effective_chat.id, InputFile(io.BytesIO(data), filename=it["name"]),
                            caption="📦 %s" % (it.get("title") or it["name"])[:200])
                    finally:
                        _SKIP.reset(tok)
                except Exception:  # noqa: BLE001
                    log.warning("Faylni qaytarib bo'lmadi", exc_info=True)
                    await q.message.reply_text("❌ Faylni olib bo'lmadi. Keyinroq urinib ko'ring.")
        raise ApplicationHandlerStop

    app.add_handler(CallbackQueryHandler(on_cb, pattern="^mf:"), group=-4)
    app.add_handler(MessageHandler(filters.TEXT, on_msg), group=-4)
    install_hook()
