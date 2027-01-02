# -*- coding: utf-8 -*-
"""⏰ Eslatma: topshiriq muddatini yozasiz, bot 1 kun oldin va o'sha kuni ertalab eslatadi.

Tugmalar bilan ishlaydi: ➕ Yangi eslatma -> nomini yozasiz -> muddatni tugmadan tanlaysiz.
Saqlash: sqlite (roles.db kabi /app/data ichida).
"""
import datetime
import logging
import os
import sqlite3
import threading
import time

log = logging.getLogger("eslatma")
LABEL = "⏰ Eslatma"
TZ = datetime.timezone(datetime.timedelta(hours=5))   # Toshkent
HOUR = 9                                              # eslatma soati
_LOCK = threading.Lock()
MAX_PER_USER = 20


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "eslatma.db"), timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS e(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, title TEXT, "
                "due TEXT, s1 INTEGER DEFAULT 0, s0 INTEGER DEFAULT 0, ts INTEGER)")
    return con


def add(uid, title, due):
    with _LOCK:
        con = _db()
        try:
            n = con.execute("SELECT COUNT(*) FROM e WHERE uid=?", (uid,)).fetchone()[0]
            if n >= MAX_PER_USER:
                return None
            cur = con.execute("INSERT INTO e(uid,title,due,ts) VALUES(?,?,?,?)", (uid, title[:120], due, int(time.time())))
            con.commit()
            return cur.lastrowid
        finally:
            con.close()


def items(uid):
    with _LOCK:
        con = _db()
        try:
            return con.execute("SELECT id,title,due FROM e WHERE uid=? ORDER BY due", (uid,)).fetchall()
        finally:
            con.close()


def delete(uid, eid):
    with _LOCK:
        con = _db()
        try:
            con.execute("DELETE FROM e WHERE uid=? AND id=?", (uid, eid))
            con.commit()
        finally:
            con.close()


def due_now(now=None):
    """[(id, uid, title, due, qolgan_kun, belgi)] — hozir yuborilishi kerak bo'lganlar."""
    now = now or datetime.datetime.now(TZ)
    out = []
    if now.hour < HOUR:
        return out
    today = now.date()
    with _LOCK:
        con = _db()
        try:
            rows = con.execute("SELECT id,uid,title,due,s1,s0 FROM e").fetchall()
            old = (today - datetime.timedelta(days=3)).isoformat()
            con.execute("DELETE FROM e WHERE due < ?", (old,))
            con.commit()
        finally:
            con.close()
    for eid, uid, title, due, s1, s0 in rows:
        try:
            d = datetime.date.fromisoformat(due)
        except ValueError:
            continue
        left = (d - today).days
        if left == 1 and not s1:
            out.append((eid, uid, title, due, 1, "s1"))
        elif left == 0 and not s0:
            out.append((eid, uid, title, due, 0, "s0"))
        elif left < 0 and not s0:
            out.append((eid, uid, title, due, left, "s0"))
    return out


def mark(eid, col):
    if col not in ("s1", "s0"):
        return
    with _LOCK:
        con = _db()
        try:
            con.execute("UPDATE e SET %s=1 WHERE id=?" % col, (eid,))
            con.commit()
        finally:
            con.close()


def _fmt(due):
    try:
        d = datetime.date.fromisoformat(due)
        return d.strftime("%d.%m.%Y")
    except ValueError:
        return due


def _left_txt(due):
    try:
        n = (datetime.date.fromisoformat(due) - datetime.datetime.now(TZ).date()).days
    except ValueError:
        return ""
    return "bugun" if n == 0 else "ertaga" if n == 1 else "%d kun qoldi" % n if n > 0 else "muddati o'tgan"


def install(app, helpers):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.constants import ParseMode
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters
    labels = set(helpers.get("labels") or ())
    esc = helpers.get("esc") or (lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    async def show(msg, uid, edit=False):
        rows = items(uid)
        text = "⏰ <b>Eslatmalarim</b>\n\n"
        if rows:
            text += "\n".join("• %s — <b>%s</b> (%s)" % (esc(t), _fmt(d), _left_txt(d)) for _i, t, d in rows)
            text += "\n\nBot muddatdan 1 kun oldin va o'sha kuni soat %d:00 da eslatadi." % HOUR
        else:
            text += "Hozircha eslatma yo'q. Topshiriq muddatini qo'shing — bot oldindan eslatadi."
        kb = [[InlineKeyboardButton("➕ Yangi eslatma", callback_data="es:new")]]
        for eid, t, _d in rows[:10]:
            kb.append([InlineKeyboardButton("🗑 " + t[:30], callback_data="es:del:%d" % eid)])
        if edit:
            try:
                await msg.edit_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)
                return
            except Exception:  # noqa: BLE001
                pass
        await msg.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)

    async def on_msg(update, context):
        msg = update.effective_message
        text = (msg.text or "").strip() if msg else ""
        if not text:
            return
        if text == LABEL or text.split("@")[0] == "/eslatma":
            context.user_data.pop("es_wait", None)
            await show(msg, update.effective_user.id)
            raise ApplicationHandlerStop
        if context.user_data.get("es_wait") == "title":
            if text in labels or text.startswith("/"):
                context.user_data.pop("es_wait", None)
                return
            context.user_data["es_title"] = text[:120]
            context.user_data["es_wait"] = "due"
            today = datetime.datetime.now(TZ).date()
            days = [1, 2, 3, 4, 5, 7, 10, 14, 21, 30]
            btns = [InlineKeyboardButton("%s (%s)" % (("Ertaga" if n == 1 else "%d kun" % n), (today + datetime.timedelta(days=n)).strftime("%d.%m")),
                                         callback_data="es:d:%d" % n) for n in days]
            kb = [btns[i:i + 2] for i in range(0, len(btns), 2)]
            kb.append([InlineKeyboardButton("❌ Bekor", callback_data="es:x")])
            await msg.reply_text("Muddati qachon? Tugmani bosing:", reply_markup=InlineKeyboardMarkup(kb))
            raise ApplicationHandlerStop

    async def on_cb(update, context):
        q = update.callback_query
        try:
            await q.answer()
        except Exception:  # noqa: BLE001
            pass
        uid = update.effective_user.id
        p = q.data.split(":")
        if p[1] == "new":
            context.user_data["es_wait"] = "title"
            await q.message.reply_text("Nima uchun eslatay? Qisqa yozing. Masalan: «Fizika mustaqil ishi»")
        elif p[1] == "d":
            title = context.user_data.pop("es_title", None)
            context.user_data.pop("es_wait", None)
            if not title:
                await q.message.reply_text("Eslatma eskirgan. «⏰ Eslatma» dan qayta boshlang.")
            else:
                due = (datetime.datetime.now(TZ).date() + datetime.timedelta(days=int(p[2]))).isoformat()
                ok = add(uid, title, due)
                if ok:
                    await q.message.reply_text("✅ Saqlandi: <b>%s</b> — %s" % (esc(title), _fmt(due)), parse_mode=ParseMode.HTML)
                else:
                    await q.message.reply_text("Eslatmalar soni %d tadan oshdi. Eskisini o'chiring." % MAX_PER_USER)
        elif p[1] == "del":
            delete(uid, int(p[2]))
            await show(q.message, uid, edit=True)
        elif p[1] == "x":
            context.user_data.pop("es_wait", None)
            context.user_data.pop("es_title", None)
            await q.message.reply_text("Bekor qilindi.")
        raise ApplicationHandlerStop

    async def tick(context):
        try:
            due = due_now()
        except Exception:  # noqa: BLE001
            log.warning("Eslatma tekshiruvi", exc_info=True)
            return
        for eid, uid, title, d, left, col in due:
            txt = ("⏰ <b>Eslatma</b>: %s — muddati %s (%s, %s).\nTayyorlab qo'yganmisiz? Vaqt bo'lmasa, bot yordam beradi 🙂"
                   % (esc(title), _fmt(d), _left_txt(d), "bugun tugaydi" if left <= 0 else "ertaga tugaydi"))
            try:
                await context.bot.send_message(uid, txt, parse_mode=ParseMode.HTML)
            except Exception:  # noqa: BLE001
                log.info("Eslatma yuborilmadi: %s", uid)
            mark(eid, col)

    app.add_handler(CallbackQueryHandler(on_cb, pattern="^es:"), group=-4)
    app.add_handler(MessageHandler(filters.TEXT, on_msg), group=-4)
    try:
        app.job_queue.run_repeating(tick, interval=900, first=60)
    except Exception:  # noqa: BLE001
        log.warning("Eslatma vaqt rejasi ulanmadi (job_queue yo'q)")
