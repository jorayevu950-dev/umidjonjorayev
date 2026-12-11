# -*- coding: utf-8 -*-
"""Tayyor testlar bazasi: shaxsiy chatda quiz (Telegram quiz-so'rovnoma) va guruhda ommaviy musobaqa (reyting bilan).
Banklar testbank/*.json da: {"id","title","questions":[{"q","o":[...],"a":index,"t":izoh?}]}"""
import asyncio
import glob
import html
import json
import logging
import os
import random
import sqlite3
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Poll
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (ApplicationHandlerStop, CallbackQueryHandler, ChatMemberHandler, CommandHandler,
                          MessageHandler, PollAnswerHandler, filters)

import config

log = logging.getLogger("testbank")
LABEL = "🧠 Tayyor testlar"
DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testbank")
ORDER = ["eng_lugat", "eng_gramm", "law_en"]
_BANKS = {}
POLLS = {}                 # poll_id -> ("p", uid) | ("g", chat_id)
PRIV = {}                  # uid -> sessiya
GRP = {}                   # chat_id -> sessiya
MENU = {}                  # chat_id -> {"uid":..., "bank":..., "n":...}
ANYONE = os.environ.get("TB_ANYONE", "").strip() in ("1", "true", "yes")


def banks():
    if not _BANKS:
        for fp in glob.glob(os.path.join(DIR, "*.json")):
            try:
                with open(fp, encoding="utf-8") as fh:
                    d = json.load(fh)
                if d.get("questions"):
                    _BANKS[d["id"]] = d
            except Exception:  # noqa: BLE001
                log.warning("Bank o'qilmadi: %s", fp, exc_info=True)
    return _BANKS


def bank_ids():
    b = banks()
    return [i for i in ORDER if i in b] + [i for i in b if i not in ORDER]


# ------------------------------------------------------------------ baza (guruh reytingi)
def _db():
    os.makedirs(config.DATA_DIR, exist_ok=True)
    con = sqlite3.connect(os.path.join(config.DATA_DIR, "testbank.db"), timeout=20)
    con.execute("CREATE TABLE IF NOT EXISTS gscore(chat_id INTEGER, user_id INTEGER, name TEXT, correct INTEGER DEFAULT 0, "
                "answered INTEGER DEFAULT 0, games INTEGER DEFAULT 0, secs REAL DEFAULT 0, PRIMARY KEY(chat_id,user_id))")
    return con


def save_scores(chat_id, rows):
    """rows: [(uid, name, correct, answered, secs)]"""
    try:
        con = _db()
        try:
            for uid, name, c, a, s in rows:
                con.execute("INSERT INTO gscore(chat_id,user_id,name,correct,answered,games,secs) VALUES(?,?,?,?,?,1,?) "
                            "ON CONFLICT(chat_id,user_id) DO UPDATE SET name=excluded.name, correct=correct+excluded.correct, "
                            "answered=answered+excluded.answered, games=games+1, secs=secs+excluded.secs",
                            (chat_id, uid, name, c, a, s))
            con.commit()
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        log.warning("Reyting saqlanmadi", exc_info=True)


def top_scores(chat_id, limit=10):
    con = _db()
    try:
        return con.execute("SELECT name, correct, answered, games FROM gscore WHERE chat_id=? ORDER BY correct DESC, "
                           "secs ASC LIMIT ?", (chat_id, limit)).fetchall()
    finally:
        con.close()


# ------------------------------------------------------------------ savol yuborish
LET = "ABCDEFGHIJ"


def esc(s):
    return html.escape(str(s), quote=False)


def _short(s, n):
    s = str(s)
    return s if len(s) <= n else s[:n - 1] + "…"


async def send_question(bot, chat_id, q, idx, total, secs, markup=None):
    """Quiz-so'rovnomani yuboradi; uzun matnlarda savolni alohida xabar qilib, variantlarni A/B/C/D qiladi."""
    opts = q["o"][:10]
    head = "%d/%d. " % (idx, total)
    long_mode = len(head + q["q"]) > 290 or any(len(o) > 95 for o in opts)
    if long_mode:
        body = "❓ <b>%d/%d</b>\n%s\n\n" % (idx, total, esc(q["q"])) + "\n".join(
            "<b>%s)</b> %s" % (LET[i], esc(o)) for i, o in enumerate(opts))
        await bot.send_message(chat_id, _short(body, 4000), parse_mode=ParseMode.HTML)
        question = "%d/%d — to'g'ri javobni tanlang" % (idx, total)
        options = [LET[i] for i in range(len(opts))]
        expl = _short("To'g'ri javob: %s) %s" % (LET[q["a"]], opts[q["a"]]), 195)
    else:
        question = head + q["q"]
        options = [_short(o, 100) for o in opts]
        expl = _short(q.get("t") or "", 195) or None
    msg = await bot.send_poll(chat_id, question, options, type=Poll.QUIZ, correct_option_id=q["a"], is_anonymous=False,
                              open_period=secs, explanation=expl, reply_markup=markup)
    return msg


def pick(bank_id, n):
    qs = list(banks()[bank_id]["questions"])
    random.shuffle(qs)
    return qs[:max(1, min(n, len(qs)))]


# ------------------------------------------------------------------ shaxsiy chat
def _bank_kb(prefix):
    rows = []
    for bid in bank_ids():
        b = banks()[bid]
        rows.append([InlineKeyboardButton("%s (%d ta)" % (b["title"], len(b["questions"])), callback_data="%s:b:%s" % (prefix, bid))])
    return rows


def _count_kb(bid, prefix, opts):
    tot = len(banks()[bid]["questions"])
    row = [InlineKeyboardButton(str(n), callback_data="%s:n:%s:%d" % (prefix, bid, n)) for n in opts if n <= tot]
    if tot not in opts and tot <= max(opts) * 2:
        row.append(InlineKeyboardButton("Hammasi (%d)" % tot, callback_data="%s:n:%s:%d" % (prefix, bid, tot)))
    return InlineKeyboardMarkup([row, [InlineKeyboardButton("⬅️ Orqaga", callback_data="%s:menu" % prefix)]])


async def priv_next(bot, uid):
    s = PRIV.get(uid)
    if not s:
        return
    if s["i"] >= len(s["qs"]):
        await priv_finish(bot, uid)
        return
    q = s["qs"][s["i"]]
    stop = InlineKeyboardMarkup([[InlineKeyboardButton("⛔ To'xtatish", callback_data="tb:stop")]])
    try:
        msg = await send_question(bot, s["chat"], q, s["i"] + 1, len(s["qs"]), s["secs"], stop)
    except TelegramError:
        log.warning("Savol yuborilmadi", exc_info=True)
        PRIV.pop(uid, None)
        return
    s["poll"] = msg.poll.id
    s["answered"] = False
    POLLS[msg.poll.id] = ("p", uid)
    idx = s["i"]

    async def waiter():
        await asyncio.sleep(s["secs"] + 2)
        cur = PRIV.get(uid)
        if cur is s and s["i"] == idx and not s["answered"]:
            s["skipped"] += 1
            s["wrong"].append(q)
            s["i"] += 1
            POLLS.pop(s["poll"], None)
            await priv_next(bot, uid)

    s["task"] = asyncio.create_task(waiter())


async def priv_finish(bot, uid):
    s = PRIV.pop(uid, None)
    if not s:
        return
    n = len(s["qs"])
    pct = int(round(100.0 * s["ok"] / n)) if n else 0
    mark = "🏆" if pct >= 85 else "👍" if pct >= 60 else "📚"
    txt = "%s <b>Natija: %d / %d</b> (%d%%)\n" % (mark, s["ok"], n, pct)
    if s["skipped"]:
        txt += "⏭ Javobsiz qoldi: %d\n" % s["skipped"]
    if s["wrong"]:
        txt += "\n<b>Xatolar:</b>\n"
        for q in s["wrong"][:8]:
            txt += "❌ %s\n✅ <b>%s</b>\n\n" % (esc(_short(q["q"], 140)), esc(_short(q["o"][q["a"]], 120)))
        if len(s["wrong"]) > 8:
            txt += "…va yana %d ta xato.\n" % (len(s["wrong"]) - 8)
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔁 Yana shu test", callback_data="tb:n:%s:%d" % (s["bank"], n))],
                               [InlineKeyboardButton("📚 Boshqa test", callback_data="tb:menu")]])
    try:
        await bot.send_message(s["chat"], _short(txt, 4000), parse_mode=ParseMode.HTML, reply_markup=kb)
    except TelegramError:
        log.warning("Natija yuborilmadi", exc_info=True)


# ------------------------------------------------------------------ guruh
async def is_admin(bot, chat_id, uid, extra_admin=None):
    if extra_admin and int(uid) == int(extra_admin):
        return True
    try:
        m = await bot.get_chat_member(chat_id, uid)
        return m.status in ("administrator", "creator")
    except TelegramError:
        return False


def _name(u):
    return (u.full_name or u.username or str(u.id))[:40]


async def grp_run(bot, chat_id, s):
    try:
        await bot.send_message(chat_id, "🏁 <b>Test boshlanadi!</b>\n📚 %s\n❓ %d ta savol · ⏱ har biriga %d soniya\n"
                                        "Variantni tanlang: to'g'ri va tez javob berganlar yuqori o'rinni oladi.\n\n⏳ 5 soniyadan so'ng..."
                               % (esc(banks()[s["bank"]]["title"]), len(s["qs"]), s["secs"]), parse_mode=ParseMode.HTML)
        await asyncio.sleep(5)
        for i, q in enumerate(s["qs"], 1):
            if s.get("stop"):
                break
            msg = await send_question(bot, chat_id, q, i, len(s["qs"]), s["secs"])
            s["cur"] = {"poll": msg.poll.id, "t": time.time(), "q": q}
            POLLS[msg.poll.id] = ("g", chat_id)
            await asyncio.sleep(s["secs"] + 2)
            POLLS.pop(msg.poll.id, None)
            s["cur"] = None
        await grp_finish(bot, chat_id, s)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        log.warning("Guruh testi xatosi", exc_info=True)
        GRP.pop(chat_id, None)


async def grp_finish(bot, chat_id, s):
    GRP.pop(chat_id, None)
    rows = []
    for uid, d in s["users"].items():
        rows.append((uid, d["name"], d["ok"], d["n"], d["secs"]))
    rows.sort(key=lambda r: (-r[2], r[4]))
    if not rows:
        await bot.send_message(chat_id, "🏁 Test tugadi. Hech kim qatnashmadi 🙂")
        return
    medals = ["🥇", "🥈", "🥉"]
    total = len(s["qs"])
    txt = "🏁 <b>Test tugadi!</b> %s\n\n" % esc(banks()[s["bank"]]["title"])
    for i, (uid, name, ok, n, secs) in enumerate(rows[:10]):
        avg = (" · ⏱ %.1f s" % (secs / ok)) if ok else ""
        txt += "%s <b>%s</b> — %d/%d%s\n" % (medals[i] if i < 3 else "%d." % (i + 1), esc(name), ok, total, avg)
    if len(rows) > 10:
        txt += "…va yana %d ishtirokchi\n" % (len(rows) - 10)
    txt += "\nYana o'ynash: /quiz · Guruh reytingi: /reyting"
    await bot.send_message(chat_id, _short(txt, 4000), parse_mode=ParseMode.HTML)
    await asyncio.to_thread(save_scores, chat_id, rows)


# ------------------------------------------------------------------ o'rnatish
def install(app, helpers):
    H = helpers
    admin_id = H.get("admin_id") or (lambda: 0)

    async def ans(q, text=None, alert=False):
        try:
            await q.answer(text, show_alert=alert)
        except TelegramError:
            pass

    def private_menu_text():
        return ("🧠 <b>Tayyor testlar</b>\n\nTestni tanlang. Savollar Telegram'ning test (quiz) shaklida keladi: "
                "variantni bosasiz, to'g'ri/noto'g'riligi darhol ko'rinadi. Oxirida natija va xatolar ro'yxati beriladi.")

    async def show_menu(msg, edit=False):
        rows = _bank_kb("tb")
        rows.append([InlineKeyboardButton("👥 Guruhda o'ynash", callback_data="tb:grp")])
        text = private_menu_text()
        if edit:
            await msg.edit_text(text, reply_markup=InlineKeyboardMarkup(rows), parse_mode=ParseMode.HTML)
        else:
            await msg.reply_text(text, reply_markup=InlineKeyboardMarkup(rows), parse_mode=ParseMode.HTML)

    async def on_text(update, context):
        msg = update.effective_message
        if msg and (msg.text or "").strip() == LABEL:
            await show_menu(msg)
            raise ApplicationHandlerStop

    async def cmd_quiz(update, context):
        msg = update.effective_message
        chat = update.effective_chat
        if chat.type == "private":
            await show_menu(msg)
            return
        uid = update.effective_user.id
        if not (ANYONE or await is_admin(context.bot, chat.id, uid, admin_id())):
            await msg.reply_text("Testni guruh adminlari boshlay oladi.")
            return
        if chat.id in GRP:
            await msg.reply_text("Bu guruhda test hozir davom etyapti. To'xtatish: /stop_quiz")
            return
        MENU[chat.id] = {"uid": uid}
        rows = _bank_kb("tg")
        rows.append([InlineKeyboardButton("❌ Yopish", callback_data="tg:x")])
        await msg.reply_text("🧠 <b>Guruh testi</b>\nQaysi testni o'ynaymiz?", reply_markup=InlineKeyboardMarkup(rows), parse_mode=ParseMode.HTML)

    async def cmd_stop(update, context):
        chat = update.effective_chat
        s = GRP.get(chat.id)
        if not s:
            await update.effective_message.reply_text("Hozir test yo'q.")
            return
        if not (await is_admin(context.bot, chat.id, update.effective_user.id, admin_id())):
            await update.effective_message.reply_text("Faqat guruh adminlari to'xtata oladi.")
            return
        s["stop"] = True
        await update.effective_message.reply_text("⛔ Test to'xtatilmoqda — joriy savoldan keyin natijalar chiqadi.")

    async def cmd_top(update, context):
        chat = update.effective_chat
        if chat.type == "private":
            await update.effective_message.reply_text("Reyting guruhlarda ishlaydi: botni guruhga qo'shib /quiz yozing.")
            return
        rows = await asyncio.to_thread(top_scores, chat.id, 10)
        if not rows:
            await update.effective_message.reply_text("Hali natijalar yo'q. Boshlash: /quiz")
            return
        medals = ["🥇", "🥈", "🥉"]
        txt = "🏆 <b>Guruh reytingi</b> (to'g'ri javoblar)\n\n"
        for i, (name, ok, n, games) in enumerate(rows):
            txt += "%s <b>%s</b> — %d ta (%d o'yin)\n" % (medals[i] if i < 3 else "%d." % (i + 1), esc(name), ok, games)
        await update.effective_message.reply_text(txt, parse_mode=ParseMode.HTML)

    async def on_cb(update, context):
        q = update.callback_query
        data = q.data.split(":")
        uid = q.from_user.id
        pre = data[0]
        if pre == "tb":
            act = data[1]
            if act == "menu":
                await ans(q)
                await show_menu(q.message, edit=True)
            elif act == "b":
                await ans(q)
                bid = data[2]
                await q.message.edit_text("<b>%s</b>\nNechta savol?" % esc(banks()[bid]["title"]),
                                          reply_markup=_count_kb(bid, "tb", [10, 20, 30, 50]), parse_mode=ParseMode.HTML)
            elif act == "n":
                await ans(q)
                bid, n = data[2], int(data[3])
                if bid not in banks():
                    return
                old = PRIV.pop(uid, None)
                if old and old.get("task"):
                    old["task"].cancel()
                PRIV[uid] = {"qs": pick(bid, n), "i": 0, "ok": 0, "skipped": 0, "wrong": [], "bank": bid,
                             "chat": q.message.chat_id, "secs": 40, "answered": False}
                await q.message.edit_text("▶️ Boshlandi! %d ta savol. Har biriga 40 soniya." % len(PRIV[uid]["qs"]))
                await priv_next(context.bot, uid)
            elif act == "stop":
                await ans(q, "To'xtatildi")
                s = PRIV.get(uid)
                if s and s.get("task"):
                    s["task"].cancel()
                if s:
                    s["qs"] = s["qs"][:s["i"]] or s["qs"][:1]
                    await priv_finish(context.bot, uid)
            elif act == "grp":
                await ans(q)
                uname = context.bot.username
                kb = InlineKeyboardMarkup([[InlineKeyboardButton("➕ Botni guruhga qo'shish", url="https://t.me/%s?startgroup=true" % uname)],
                                           [InlineKeyboardButton("⬅️ Orqaga", callback_data="tb:menu")]])
                await q.message.edit_text(
                    "👥 <b>Guruhda o'ynash</b>\n\n1) «➕ Botni guruhga qo'shish» tugmasini bosib, guruhingizni tanlang.\n"
                    "2) Guruhda <b>/quiz</b> yozing (guruh admini boshlaydi).\n"
                    "3) Testni, savollar sonini va vaqtni tanlang. Hamma qatnashadi, oxirida reyting chiqadi.\n\n"
                    "Buyruqlar: /quiz — boshlash · /stop_quiz — to'xtatish · /reyting — guruh reytingi.",
                    reply_markup=kb, parse_mode=ParseMode.HTML)
            raise ApplicationHandlerStop
        if pre == "tg":
            chat_id = q.message.chat_id
            st = MENU.get(chat_id)
            if not st or not (uid == st["uid"] or await is_admin(context.bot, chat_id, uid, admin_id())):
                await ans(q, "Bu menyuni testni boshlagan admin boshqaradi.", True)
                raise ApplicationHandlerStop
            act = data[1]
            if act == "x":
                MENU.pop(chat_id, None)
                await q.message.edit_text("Yopildi.")
            elif act == "b":
                await ans(q)
                bid = data[2]
                await q.message.edit_text("<b>%s</b>\nNechta savol?" % esc(banks()[bid]["title"]),
                                          reply_markup=_count_kb(bid, "tg", [10, 20, 30]), parse_mode=ParseMode.HTML)
            elif act == "menu":
                await ans(q)
                rows = _bank_kb("tg") + [[InlineKeyboardButton("❌ Yopish", callback_data="tg:x")]]
                await q.message.edit_text("🧠 <b>Guruh testi</b>\nQaysi testni o'ynaymiz?", reply_markup=InlineKeyboardMarkup(rows),
                                          parse_mode=ParseMode.HTML)
            elif act == "n":
                await ans(q)
                st.update(bank=data[2], n=int(data[3]))
                kb = InlineKeyboardMarkup([[InlineKeyboardButton("%d s" % s_, callback_data="tg:t:%d" % s_) for s_ in (15, 20, 30)],
                                           [InlineKeyboardButton("⬅️ Orqaga", callback_data="tg:menu")]])
                await q.message.edit_text("Har bir savolga necha soniya beramiz?", reply_markup=kb)
            elif act == "t":
                await ans(q)
                if chat_id in GRP:
                    return
                secs = int(data[2])
                s = {"qs": pick(st["bank"], st["n"]), "bank": st["bank"], "secs": secs, "users": {}, "cur": None, "stop": False}
                MENU.pop(chat_id, None)
                GRP[chat_id] = s
                await q.message.delete()
                s["task"] = asyncio.create_task(grp_run(context.bot, chat_id, s))
            raise ApplicationHandlerStop

    async def on_poll_answer(update, context):
        pa = update.poll_answer
        info = POLLS.get(pa.poll_id)
        if not info or not pa.user:
            return
        kind, key = info
        if kind == "p":
            s = PRIV.get(key)
            if not s or s.get("poll") != pa.poll_id or s["answered"]:
                return
            s["answered"] = True
            q = s["qs"][s["i"]]
            if pa.option_ids and pa.option_ids[0] == q["a"]:
                s["ok"] += 1
            else:
                s["wrong"].append(q)
            s["i"] += 1
            POLLS.pop(pa.poll_id, None)
            if s.get("task"):
                s["task"].cancel()
            await asyncio.sleep(1.5)
            if PRIV.get(key) is s:
                await priv_next(context.bot, key)
        else:
            s = GRP.get(key)
            cur = s and s.get("cur")
            if not cur or cur["poll"] != pa.poll_id:
                return
            d = s["users"].setdefault(pa.user.id, {"name": _name(pa.user), "ok": 0, "n": 0, "secs": 0.0, "seen": set()})
            if pa.poll_id in d["seen"]:
                return
            d["seen"].add(pa.poll_id)
            d["n"] += 1
            if pa.option_ids and pa.option_ids[0] == cur["q"]["a"]:
                d["ok"] += 1
                d["secs"] += max(0.0, time.time() - cur["t"])

    async def on_my_chat_member(update, context):
        m = update.my_chat_member
        if not m or m.chat.type not in ("group", "supergroup"):
            return
        if m.new_chat_member.status in ("member", "administrator") and m.old_chat_member.status in ("left", "kicked"):
            try:
                await context.bot.send_message(
                    m.chat.id, "👋 Salom! Men guruhda <b>test musobaqalari</b> o'tkazaman.\n\n"
                               "• <b>/quiz</b> — testni boshlash (guruh admini)\n• <b>/reyting</b> — guruh reytingi\n"
                               "• <b>/stop_quiz</b> — to'xtatish\n\nIngliz tili va boshqa tayyor testlar bor.", parse_mode=ParseMode.HTML)
            except TelegramError:
                pass

    app.add_handler(MessageHandler(filters.TEXT & filters.ChatType.PRIVATE, on_text), group=-11)
    app.add_handler(CommandHandler(["quiz", "test"], cmd_quiz), group=-11)
    app.add_handler(CommandHandler("stop_quiz", cmd_stop, filters=~filters.ChatType.PRIVATE), group=-11)
    app.add_handler(CommandHandler(["reyting", "top"], cmd_top), group=-11)
    app.add_handler(CallbackQueryHandler(on_cb, pattern="^t[bg]:"), group=-11)
    app.add_handler(PollAnswerHandler(on_poll_answer), group=-11)
    app.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER), group=-11)
