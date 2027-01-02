# -*- coding: utf-8 -*-
"""🔐 Ixtiyoriy kod parol va biometrik (barmoq izi / Face ID) qulf — botda.

- Kod parol majburiy emas: «🔐 Kod parol» tugmasi orqali yoqiladi va o'chiriladi.
- Yoqilgan bo'lsa, bot 30 daqiqa harakatsiz qolsa yoki qayta ishga tushsa kod so'raydi.
- Biometrik: Telegram Mini App (BiometricManager) orqali. Tekshiruv serverda: qurilma sirni saqlaydi, server faqat uning xeshini biladi.
- Kod 5 marta xato kiritilsa, 15 daqiqaga bloklanadi. Kod xeshlanadi (PBKDF2), o'zi hech qayerda saqlanmaydi.
- Kodni unutgan foydalanuvchini admin `/kodtiklash <ID>` bilan tiklaydi.
"""
import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import threading
import time

log = logging.getLogger("kodparol")
LABEL = "🔐 Kod parol"
IDLE = 30 * 60            # harakatsizlik (soniya)
MAX_FAIL = 5
BLOCK = 15 * 60
_LOCK = threading.RLock()
_S = {"pg": None}
_UNLOCKED = {}            # uid -> oxirgi faollik vaqti
_FAILS = {}               # uid -> (soni, blok_tugashi)
_PROMPTED = set()         # kod so'ralgan foydalanuvchilar
_WAIT = {}                # uid -> ("set1"|"set2"|"off", vaqtinchalik)


class _Conn:
    def __enter__(self):
        if _S["pg"] is not False:
            try:
                import db
                self._cm = db.tx()
                c = self._cm.__enter__()
                c.execute("CREATE TABLE IF NOT EXISTS kod_parol (uid BIGINT PRIMARY KEY, salt TEXT, hash TEXT, bio TEXT)")
                _S["pg"] = True
                self._sq = None
                return c
            except Exception:  # noqa: BLE001
                _S["pg"] = False
        d = "/app/data" if os.path.isdir("/app/data") else "."
        self._cm = None
        self._sq = sqlite3.connect(os.path.join(d, "kodparol.db"), timeout=10)
        self._sq.execute("CREATE TABLE IF NOT EXISTS kod_parol(uid INTEGER PRIMARY KEY, salt TEXT, hash TEXT, bio TEXT)")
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


def _h(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 120_000).hex()


def _row(uid):
    with _LOCK, _Conn() as c:
        r = c.execute("SELECT salt, hash, bio FROM kod_parol WHERE uid=?", (int(uid),)).fetchone()
    return tuple(r) if r else None


def enabled(uid):
    try:
        return _row(uid) is not None
    except Exception:  # noqa: BLE001
        log.warning("Kod parol holati o'qilmadi", exc_info=True)
        return False


def has_bio(uid):
    r = _row(uid)
    return bool(r and r[2])


def set_pin(uid, pin):
    salt = secrets.token_hex(16)
    old = _row(uid)
    with _LOCK, _Conn() as c:
        c.execute("INSERT INTO kod_parol(uid, salt, hash, bio) VALUES(?,?,?,?) ON CONFLICT(uid) DO UPDATE SET salt=excluded.salt, hash=excluded.hash",
                  (int(uid), salt, _h(pin, salt), old[2] if old else None))
    _UNLOCKED[int(uid)] = time.time()


def check_pin(uid, pin):
    r = _row(uid)
    return bool(r) and hmac.compare_digest(_h(pin, r[0]), r[1])


def disable(uid):
    with _LOCK, _Conn() as c:
        c.execute("DELETE FROM kod_parol WHERE uid=?", (int(uid),))
    _UNLOCKED.pop(int(uid), None)
    _PROMPTED.discard(int(uid))


def set_bio(uid, secret_hash):
    with _LOCK, _Conn() as c:
        c.execute("UPDATE kod_parol SET bio=? WHERE uid=?", (secret_hash, int(uid)))


def bio_new_secret(uid):
    """Biometrik sirni yaratadi: qurilmaga beriladi, serverda faqat xeshi qoladi. Faqat kod o'rnatilgan bo'lsa."""
    if not enabled(uid):
        return None
    s = secrets.token_urlsafe(24)
    set_bio(uid, hashlib.sha256(s.encode()).hexdigest())
    return s


def bio_unlock(uid, token):
    r = _row(uid)
    if not r or not r[2] or not token:
        return False
    ok = hmac.compare_digest(hashlib.sha256(str(token).encode()).hexdigest(), r[2])
    if ok:
        unlock(uid)
    return ok


def unlock(uid):
    _UNLOCKED[int(uid)] = time.time()
    _PROMPTED.discard(int(uid))
    _FAILS.pop(int(uid), None)


def lock_now(uid):
    _UNLOCKED.pop(int(uid), None)
    _WAIT.pop(int(uid), None)


def is_unlocked(uid):
    t = _UNLOCKED.get(int(uid))
    if t and time.time() - t < IDLE:
        _UNLOCKED[int(uid)] = time.time()
        return True
    return False


def blocked_left(uid):
    n, until = _FAILS.get(int(uid), (0, 0))
    return max(0, int(until - time.time()))


def register_fail(uid):
    n, until = _FAILS.get(int(uid), (0, 0))
    n += 1
    if n >= MAX_FAIL:
        _FAILS[int(uid)] = (0, time.time() + BLOCK)
        return True
    _FAILS[int(uid)] = (n, 0)
    return False


def install(app, helpers):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    from telegram.constants import ParseMode
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, TypeHandler, filters
    from telegram import Update
    admin_id = helpers["admin_id"]
    site = lambda: (helpers.get("site_url") or "").rstrip("/")
    labels = set(helpers.get("labels") or ())
    PIN_RE = re.compile(r"^\d{4,8}$")

    async def _del(msg):
        try:
            await msg.delete()
        except Exception:  # noqa: BLE001
            pass

    def _bio_button(mode, text):
        u = site()
        if not u.startswith("https://"):
            return []
        return [InlineKeyboardButton(text, web_app=WebAppInfo(url="%s/lock.html?mode=%s" % (u, mode)))]

    async def panel(msg, uid, edit=False):
        if enabled(uid):
            txt = ("🔐 <b>Kod parol yoqilgan.</b>\nBot %d daqiqa harakatsiz qolsa, kod so'raydi.%s"
                   % (IDLE // 60, "\n👆 Barmoq izi / Face ID yoqilgan." if has_bio(uid) else ""))
            kb = [[InlineKeyboardButton("🔒 Hozir qulflash", callback_data="kp:lock")]]
            b = _bio_button("setup", "👆 Barmoq izi / Face ID ni yoqish" if not has_bio(uid) else "👆 Biometrikni qayta sozlash")
            if b:
                kb.append(b)
            kb.append([InlineKeyboardButton("🗑 Kod parolni o'chirish", callback_data="kp:off")])
        else:
            txt = ("🔐 <b>Kod parol (ixtiyoriy)</b>\nYoqsangiz, boshqa odam telefoningizdan botni ochsa ham, balans va fayllaringizni "
                   "ko'ra olmaydi. Kodni o'zingiz belgilaysiz (4–8 raqam).")
            kb = [[InlineKeyboardButton("🔑 Kod o'rnatish", callback_data="kp:new")]]
        if edit:
            try:
                await msg.edit_text(txt, reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
                return
            except Exception:  # noqa: BLE001
                pass
        await msg.reply_text(txt, reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)

    async def ask_pin(msg, uid, extra=""):
        _PROMPTED.add(uid)
        kb = []
        if has_bio(uid):
            kb = [_bio_button("unlock", "👆 Barmoq izi / Face ID bilan ochish")]
            kb = [kb] if kb[0] else []
        kb.append([InlineKeyboardButton("🆘 Kodni unutdim", callback_data="kp:forgot")])
        await msg.reply_text("🔐 <b>Bot qulflangan.</b>%s\nKod parolni yozing (4–8 raqam). Yozgan kodingiz darhol o'chiriladi."
                             % extra, reply_markup=InlineKeyboardMarkup(kb) if kb else None, parse_mode=ParseMode.HTML)

    async def gate(update, context):
        u = update.effective_user
        chat = update.effective_chat
        if not u or not chat or chat.type != "private":
            return
        uid = u.id
        msg = update.effective_message
        text = (msg.text or "").strip() if (msg and msg.text) else ""
        # Sozlash bosqichlari (qulf ochiq paytida)
        wait = _WAIT.get(uid)
        if wait and enabled(uid) and not is_unlocked(uid):
            _WAIT.pop(uid, None)         # qulf yopilgach eski so'rov kuchini yo'qotadi
            wait = None
        if wait and msg and text:
            if not PIN_RE.match(text):
                if text in labels or text.startswith("/"):
                    _WAIT.pop(uid, None)
                    return
                await _del(msg)
                await msg.reply_text("Faqat 4–8 ta raqam yozing. Bekor qilish uchun boshqa tugmani bosing.")
                raise ApplicationHandlerStop
            await _del(msg)
            if wait[0] in ("new", "set1"):
                _WAIT[uid] = ("set2", text)
                await msg.reply_text("Tasdiqlash uchun kodni yana bir marta yozing:")
            elif wait[0] == "set2":
                _WAIT.pop(uid, None)
                if text == wait[1]:
                    set_pin(uid, text)
                    await msg.reply_text("✅ Kod parol yoqildi. Endi botni %d daqiqa ishlatmasangiz, kod so'raydi." % (IDLE // 60))
                    await panel(msg, uid)
                else:
                    await msg.reply_text("❌ Kodlar mos kelmadi. «🔐 Kod parol» dan qayta boshlang.")
            elif wait[0] == "off":
                _WAIT.pop(uid, None)
                if check_pin(uid, text):
                    disable(uid)
                    await msg.reply_text("🗑 Kod parol o'chirildi.")
                else:
                    await msg.reply_text("❌ Kod noto'g'ri. O'chirilmadi.")
            raise ApplicationHandlerStop
        if not enabled(uid):
            return
        if is_unlocked(uid):
            return
        # Qulflangan
        left = blocked_left(uid)
        if left:
            if update.callback_query:
                try:
                    await update.callback_query.answer("Bloklangan. %d daqiqadan keyin urining." % (left // 60 + 1), show_alert=True)
                except Exception:  # noqa: BLE001
                    pass
            elif msg:
                await msg.reply_text("⛔ Ko'p xato urinish. %d daqiqadan keyin qayta urinib ko'ring." % (left // 60 + 1))
            raise ApplicationHandlerStop
        if msg and text and uid in _PROMPTED and PIN_RE.match(text):
            await _del(msg)
            if check_pin(uid, text):
                unlock(uid)
                await msg.reply_text("🔓 Ochildi. Davom etishingiz mumkin. Asosiy menyu uchun /start bosing.")
            else:
                blocked = register_fail(uid)
                await msg.reply_text("⛔ Ko'p xato. 15 daqiqaga bloklandi." if blocked else "❌ Kod noto'g'ri. Qayta urinib ko'ring.")
            raise ApplicationHandlerStop
        if update.callback_query and (update.callback_query.data or "") == "kp:forgot":
            return                      # «Kodni unutdim» qulfda ham ishlaydi
        if update.callback_query:
            try:
                await update.callback_query.answer("🔐 Bot qulflangan. Chatga kodni yozing.", show_alert=True)
            except Exception:  # noqa: BLE001
                pass
            if uid not in _PROMPTED and update.callback_query.message:
                await ask_pin(update.callback_query.message, uid)
            raise ApplicationHandlerStop
        if msg:
            await ask_pin(msg, uid)
        raise ApplicationHandlerStop

    async def on_msg(update, context):
        m = update.effective_message
        t = (m.text or "").strip() if m else ""
        if t == LABEL or t.split("@")[0] in ("/parol", "/kodparol"):
            _WAIT.pop(update.effective_user.id, None)
            await panel(m, update.effective_user.id)
            raise ApplicationHandlerStop
        if t.split("@")[0] == "/kodtiklash" and update.effective_user.id == admin_id():
            parts = t.split()
            if len(parts) == 2 and parts[1].isdigit():
                disable(int(parts[1]))
                await m.reply_text("✅ %s uchun kod parol o'chirildi." % parts[1])
            else:
                await m.reply_text("Ishlatish: /kodtiklash <foydalanuvchi ID>")
            raise ApplicationHandlerStop

    async def on_cb(update, context):
        q = update.callback_query
        uid = update.effective_user.id
        try:
            await q.answer()
        except Exception:  # noqa: BLE001
            pass
        a = q.data.split(":")[1]
        if a == "new":
            if enabled(uid):
                await panel(q.message, uid, edit=True)
            else:
                _WAIT[uid] = ("new", "")
                await q.message.reply_text("Yangi kod yozing (4–8 ta raqam):")
        elif a == "lock":
            lock_now(uid)
            _PROMPTED.discard(uid)
            await q.message.reply_text("🔒 Qulflandi.")
        elif a == "off":
            _WAIT[uid] = ("off", "")
            await q.message.reply_text("O'chirish uchun joriy kodni yozing:")
        elif a == "forgot":
            aid = admin_id()
            u = update.effective_user
            if aid:
                try:
                    await context.bot.send_message(
                        aid, "🆘 Kod parolni unutgan foydalanuvchi:\n%s (@%s)\nID: %d\n\nKodni o'chirib, botni ochib bersinmi?"
                        % (u.full_name, u.username or "—", uid),
                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Kodni o'chirish", callback_data="kp:reset:%d" % uid)],
                                                           [InlineKeyboardButton("❌ Rad etish", callback_data="kp:deny:%d" % uid)]]))
                except Exception:  # noqa: BLE001
                    log.warning("Adminga so'rov yuborilmadi", exc_info=True)
            await q.message.reply_text("📨 So'rovingiz adminga yuborildi. Tasdiqlangach botga xabar keladi.")
        elif a in ("reset", "deny") and uid == admin_id():
            target = int(q.data.split(":")[2])
            if a == "reset":
                disable(target)
                txt, note = "✅ %d uchun kod parol o'chirildi." % target, "🔓 Admin kod parolingizni o'chirdi. Botdan erkin foydalanishingiz mumkin. Xohlasangiz, «🔐 Kod parol» dan qayta o'rnating."
            else:
                txt, note = "❌ Rad etildi.", "Admin so'rovni rad etdi."
            try:
                await q.message.edit_text(txt)
                await context.bot.send_message(target, note)
            except Exception:  # noqa: BLE001
                pass
        raise ApplicationHandlerStop

    app.add_handler(TypeHandler(Update, gate), group=-40)   # boshqa modullar guruhlari bilan to'qnashmasin
    app.add_handler(CallbackQueryHandler(on_cb, pattern="^kp:"), group=-29)
    app.add_handler(MessageHandler(filters.TEXT, on_msg), group=-29)
