# -*- coding: utf-8 -*-
"""🎮 Bonuslar: omad g'ildiragi, kunlik viktorina, reyting, yutuqlar kartasi, do'stga sovg'a va pul ulashish.

Hammasi foydalanuvchi o'zi tugmani bosganda ishlaydi (umumiy xabar yuborilmaydi).
Bonus pul faqat kuniga bir marta; to'lov qilmagan foydalanuvchi umrida jami FREE_CAP so'mgacha oladi (ko'p akkaunt ochib suiiste'mol qilinmasin).
"""
import asyncio
import datetime
import io
import logging
import os
import random
import re
import sqlite3
import threading
import time

log = logging.getLogger("oyin")
LABEL = "🎮 Bonuslar"
TZ = datetime.timezone(datetime.timedelta(hours=5))
FREE_CAP = int(os.environ.get("BONUS_FREE_CAP", "2000"))     # to'lov qilmaganlar uchun umumiy bonus chegarasi
QUIZ_PRIZE = int(os.environ.get("BONUS_QUIZ", "200"))
WHEEL = [(100, 40), (200, 30), (500, 18), (1000, 9), (3000, 2), (0, 1)]   # (so'm, og'irlik)
STREAK_PRIZE = {7: 1000, 14: 2000, 30: 5000}
SHARE_MAX_DAY, SHARE_MAX_AMOUNT = 3, 50000
BADGES = [(0, "Yangi boshlovchi"), (1, "Tanishuvchi"), (5, "Faol talaba"), (15, "Usta"), (40, "Legenda")]
_LOCK = threading.RLock()
_S = {"pg": None}
_WAIT = {}


class _Conn:
    DDL = ["CREATE TABLE IF NOT EXISTS oyin_user (uid BIGINT PRIMARY KEY, nick TEXT, rating_on INTEGER DEFAULT 0, streak INTEGER DEFAULT 0, "
           "best INTEGER DEFAULT 0, last_day TEXT, bonus_total BIGINT DEFAULT 0)",
           "CREATE TABLE IF NOT EXISTS oyin_log (id %s, uid BIGINT, kind TEXT, day TEXT, amount BIGINT, ok INTEGER DEFAULT 0)"]

    def __enter__(self):
        if _S["pg"] is not False:
            try:
                import db
                self._cm = db.tx()
                c = self._cm.__enter__()
                c.execute(self.DDL[0])
                c.execute(self.DDL[1] % db.ID_PK)
                _S["pg"] = True
                self._sq = None
                return c
            except Exception:  # noqa: BLE001
                _S["pg"] = False
        d = "/app/data" if os.path.isdir("/app/data") else "."
        self._cm = None
        self._sq = sqlite3.connect(os.path.join(d, "oyin.db"), timeout=10)
        self._sq.execute(self.DDL[0])
        self._sq.execute(self.DDL[1] % "INTEGER PRIMARY KEY AUTOINCREMENT")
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


def today():
    return datetime.datetime.now(TZ).date().isoformat()


def _pay():
    import payments
    return payments


# ---------------------------------------------------------------- foydalanuvchi va streak
def user(uid):
    with _LOCK, _Conn() as c:
        r = c.execute("SELECT nick, rating_on, streak, best, last_day, bonus_total FROM oyin_user WHERE uid=?", (int(uid),)).fetchone()
    if not r:
        return {"nick": "", "rating_on": 0, "streak": 0, "best": 0, "last_day": "", "bonus_total": 0}
    return dict(zip(("nick", "rating_on", "streak", "best", "last_day", "bonus_total"), tuple(r)))


def _save(uid, **kw):
    cur = user(uid)
    cur.update(kw)
    with _LOCK, _Conn() as c:
        c.execute("INSERT INTO oyin_user(uid,nick,rating_on,streak,best,last_day,bonus_total) VALUES(?,?,?,?,?,?,?) "
                  "ON CONFLICT(uid) DO UPDATE SET nick=excluded.nick, rating_on=excluded.rating_on, streak=excluded.streak, "
                  "best=excluded.best, last_day=excluded.last_day, bonus_total=excluded.bonus_total",
                  (int(uid), cur["nick"], int(cur["rating_on"]), int(cur["streak"]), int(cur["best"]), cur["last_day"], int(cur["bonus_total"])))


def touch(uid):
    """Bugungi faollikni hisoblaydi. (streak, streak_bonusi) qaytaradi; bir kunda bir marta oshadi."""
    u = user(uid)
    t = today()
    if u["last_day"] == t:
        return u["streak"], 0
    y = (datetime.date.fromisoformat(t) - datetime.timedelta(days=1)).isoformat()
    streak = u["streak"] + 1 if u["last_day"] == y else 1
    _save(uid, streak=streak, best=max(u["best"], streak), last_day=t)
    return streak, STREAK_PRIZE.get(streak, 0)


def is_admin(uid):
    try:
        return int(uid) == int(os.environ.get("ADMIN_ID") or 0)
    except (TypeError, ValueError):
        return False


def done_today(uid, kind):
    if is_admin(uid):      # admin uchun kunlik cheklov yo'q
        return False
    with _LOCK, _Conn() as c:
        return c.execute("SELECT COUNT(*) FROM oyin_log WHERE uid=? AND kind=? AND day=?", (int(uid), kind, today())).fetchone()[0] > 0


def _log(uid, kind, amount, ok=1):
    with _LOCK, _Conn() as c:
        c.execute("INSERT INTO oyin_log(uid,kind,day,amount,ok) VALUES(?,?,?,?,?)", (int(uid), kind, today(), int(amount), int(ok)))


def has_paid(uid):
    try:
        return any(r.get("status") == "approved" for r in _pay().user_topups(uid, 50))
    except Exception:  # noqa: BLE001
        return False


def credit(uid, amount, reason):
    """Bonus pulni beradi (chegaralar bilan). Haqiqatda berilgan summani qaytaradi."""
    amount = int(amount)
    if amount <= 0:
        return 0
    u = user(uid)
    if not is_admin(uid) and not has_paid(uid):
        amount = max(0, min(amount, FREE_CAP - u["bonus_total"]))
    if amount <= 0:
        return 0
    _pay().add_balance(uid, amount, "bonus:" + reason)
    _save(uid, bonus_total=u["bonus_total"] + amount)
    return amount


def spin_prize():
    return random.choices([p for p, _ in WHEEL], weights=[w for _, w in WHEEL])[0]


def _ref_bonus():
    try:
        import referral
        return referral.BONUS
    except Exception:  # noqa: BLE001
        return 3000


def badge(n):
    name = BADGES[0][1]
    lvl = 0
    for i, (need, nm) in enumerate(BADGES):
        if n >= need:
            name, lvl = nm, i
    return lvl, name


# ---------------------------------------------------------------- reyting va statistika
def orders_count(uid=None, days=None):
    """Yakunlangan buyurtmalar soni (yechilgan pul harakatlari minus qaytarishlar). uid=None -> {uid: soni}."""
    p = _pay()
    since = ""
    if days:
        since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).isoformat(timespec="seconds")
    sql, args = "SELECT user_id, delta, reason FROM ledger WHERE created_at >= ?", [since]
    if uid is not None:
        sql += " AND user_id=?"
        args.append(int(uid))
    with p._lock, p._conn() as c:
        rows = [tuple(r) for r in c.execute(sql, tuple(args)).fetchall()]
    res = {}
    for u, delta, reason in rows:
        r = str(reason or "")
        if r.startswith(("admin", "bonus", "ulash", "topup")):
            continue
        if int(delta) < 0:
            res[int(u)] = res.get(int(u), 0) + 1
        elif "refund" in r:
            res[int(u)] = res.get(int(u), 0) - 1
    res = {k: max(0, v) for k, v in res.items()}
    return res if uid is None else res.get(int(uid), 0)


def leaderboard(limit=10):
    with _LOCK, _Conn() as c:
        rows = c.execute("SELECT uid, nick, streak FROM oyin_user WHERE rating_on=1 AND nick<>''").fetchall()
    cnt = orders_count(days=30)
    board = [(r[1], cnt.get(int(r[0]), 0) * 10 + int(r[2] or 0), int(r[0])) for r in rows]
    board.sort(key=lambda x: -x[1])
    return board


# ---------------------------------------------------------------- yutuq kartasi
def make_card(name, orders, streak, points):
    from PIL import Image, ImageDraw, ImageFont
    W, H = 1080, 1350
    img = Image.new("RGB", (W, H))
    px = img.load()
    for y in range(H):
        for x in range(0, W):
            t = (x * 0.35 + y * 0.65) / (W * 0.35 + H * 0.65)
            px[x, y] = (int(27 + (0 - 27) * t), int(47 + (184 - 47) * t), int(143 + (230 - 143) * t))
    d = ImageDraw.Draw(img)
    fdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
    F = lambda s: ImageFont.truetype(os.path.join(fdir, "DejaVuSans.ttf"), s)
    d.rounded_rectangle((70, 100, W - 70, H - 80), 56, fill=(255, 255, 255))
    lvl, bname = badge(orders)
    cx, cy = W // 2, 400
    colors = [(176, 123, 72), (160, 170, 185), (240, 190, 40), (214, 152, 40), (60, 200, 230)]
    col = colors[min(lvl, len(colors) - 1)]
    d.ellipse((cx - 150, cy - 150, cx + 150, cy + 150), fill=col)
    d.ellipse((cx - 118, cy - 118, cx + 118, cy + 118), fill=(255, 255, 255))
    d.text((cx, cy), str(lvl + 1), font=F(150), fill=col, anchor="mm")
    d.text((cx, 620), bname, font=F(60), fill=(27, 47, 143), anchor="mm")
    d.text((cx, 705), name[:22], font=F(46), fill=(90, 100, 130), anchor="mm")
    boxes = [("Ishlar", str(orders)), ("Ketma-ket kun", str(streak)), ("Ball", str(points))]
    bw = (W - 200 - 60) // 3
    for i, (lab, val) in enumerate(boxes):
        x0 = 100 + i * (bw + 30)
        d.rounded_rectangle((x0, 790, x0 + bw, 980), 30, fill=(238, 242, 255))
        d.text((x0 + bw // 2, 855), val, font=F(64), fill=(35, 71, 217), anchor="mm")
        d.text((x0 + bw // 2, 930), lab, font=F(28), fill=(90, 100, 130), anchor="mm")
    d.text((cx, 1165), "MAXIMUSX", font=F(54), fill=(27, 47, 143), anchor="mm")
    d.text((cx, 1218), "Talaba yordamchisi  |  @Maximus_Xbot", font=F(28), fill=(90, 100, 130), anchor="mm")
    try:
        logo = Image.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "icons", "icon-192.png")).convert("RGBA").resize((96, 96))
        img.paste(logo, (cx - 48, 1040), logo)
    except Exception:  # noqa: BLE001
        pass
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    buf.seek(0)
    return buf


# ---------------------------------------------------------------- sayt uchun sof funksiyalar (bot bilan bir xil ma'lumot va qoidalar)
def quiz_today(uid):
    from oyin_savollar import quiz_for
    return quiz_for(uid, today())


def site_state(uid):
    u = user(uid)
    t = today()
    y = (datetime.date.fromisoformat(t) - datetime.timedelta(days=1)).isoformat()
    n = orders_count(uid)
    lvl, bname = badge(n)
    nxt = next((need for need, _ in BADGES if need > n), None)
    out = {"streak": u["streak"] if u["last_day"] in (t, y) else 0, "best": u["best"], "wheel_done": done_today(uid, "wheel"),
           "quiz_done": done_today(uid, "quiz"), "nick": u["nick"], "rating_on": bool(u["rating_on"]), "orders": n,
           "points": n * 10 + u["streak"], "badge": bname, "level": lvl + 1, "next_in": (nxt - n) if nxt else 0,
           "quiz_prize": QUIZ_PRIZE, "streak_prizes": STREAK_PRIZE}
    if not out["quiz_done"]:
        q = quiz_today(uid)
        out["quiz"] = {"text": q[0], "options": q[1]}
    return out


def _streak_bonus(uid):
    streak, prize = touch(uid)
    got = credit(uid, prize, "streak%d" % streak) if prize else 0
    return streak, prize, got


def site_wheel(uid):
    if done_today(uid, "wheel"):
        return {"error": "Bugungi aylantirish ishlatilgan. Ertaga qayting!"}
    _log(uid, "wheel", 0)
    prize = spin_prize()
    got = credit(uid, prize, "wheel") if prize else 0
    streak, sp, sgot = _streak_bonus(uid)
    return {"prize": prize, "got": got, "streak": streak, "streak_prize": sgot}


def site_quiz_answer(uid, idx):
    if done_today(uid, "quiz"):
        return {"error": "Bugun javob bergansiz. Ertaga yangi savol bor!"}
    text, opts, correct, fact = quiz_today(uid)
    ok = int(idx) == correct
    _log(uid, "quiz", 0, 1 if ok else 0)
    got = credit(uid, QUIZ_PRIZE, "quiz") if ok else 0
    streak, sp, sgot = _streak_bonus(uid)
    return {"ok": ok, "got": got, "correct": opts[correct], "fact": fact, "streak": streak, "streak_prize": sgot}


def site_set_nick(uid, nick, on=True):
    nick = str(nick or "").strip()
    if on and not re.fullmatch(r"[\w' ]{3,16}", nick, re.U):
        return {"error": "Taxallus 3–16 belgi, faqat harf, raqam va bo'shliq bo'lsin."}
    _save(uid, nick=nick if on else user(uid)["nick"], rating_on=1 if on else 0)
    return {"ok": True}


def site_rank(uid):
    board = leaderboard()
    return {"top": [{"nick": n, "points": p, "me": u == uid} for n, p, u in board[:10]],
            "my_pos": next((i + 1 for i, b in enumerate(board) if b[2] == uid), None)}


def site_share(uid, to, amount):
    pay = _pay()
    if amount not in (1000, 2000, 3000, 5000, 10000, 20000):
        return {"error": "Noto'g'ri summa"}
    if to == uid or to <= 0:
        return {"error": "Noto'g'ri ID"}
    with _LOCK, _Conn() as c:
        r = c.execute("SELECT COUNT(*), COALESCE(SUM(amount),0) FROM oyin_log WHERE uid=? AND kind='share' AND day=?", (int(uid), today())).fetchone()
    if not is_admin(uid) and (int(r[0]) >= SHARE_MAX_DAY or int(r[1]) + amount > SHARE_MAX_AMOUNT):
        return {"error": "Bugungi ulashish chegarasi tugadi. Ertaga urinib ko'ring."}
    if not pay.take_balance(uid, amount, "ulash:to:%d" % to):
        return {"error": "Balansingizda mablag' yetarli emas."}
    pay.add_balance(to, amount, "ulash:from:%d" % uid)
    _log(uid, "share", amount)
    return {"ok": True}


# ---------------------------------------------------------------- Telegram
def install(app, helpers):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.constants import ParseMode
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters
    esc = helpers["esc"]
    fmt = lambda n: "{:,}".format(int(n)).replace(",", " ")
    labels = set(helpers.get("labels") or ())
    from oyin_savollar import BANK

    def kb_main():
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("🎰 Omad g'ildiragi", callback_data="oy:wheel"), InlineKeyboardButton("🧠 Viktorina", callback_data="oy:quiz")],
            [InlineKeyboardButton("🏆 Reyting", callback_data="oy:rank"), InlineKeyboardButton("🎓 Yutuqlarim", callback_data="oy:card")],
            [InlineKeyboardButton("🎁 Do'stga sovg'a", callback_data="oy:gift"), InlineKeyboardButton("🤝 Pul ulashish", callback_data="oy:share")],
            [InlineKeyboardButton("🆔 Mening ID", callback_data="oy:myid")],
        ])

    async def home(msg, uid, edit=False):
        u = user(uid)
        t = today()
        streak = u["streak"] if u["last_day"] in (t, (datetime.date.fromisoformat(t) - datetime.timedelta(days=1)).isoformat()) else 0
        txt = ("🎮 <b>Bonuslar</b>\n\n🔥 Ketma-ket kunlar: <b>%d</b>\n"
               "Har kuni g'ildirak aylantiring yoki viktorinaga javob bering. 7 kun ketma-ket: +1 000 so'm, 14 kun: +2 000, 30 kun: +5 000 so'm.\n\n"
               "🎰 G'ildirak: %s\n🧠 Viktorina: %s"
               % (streak, "bugun aylantirildi ✅" if done_today(uid, "wheel") else "tayyor", "bugun javob berildi ✅" if done_today(uid, "quiz") else "tayyor"))
        if edit:
            try:
                await msg.edit_text(txt, reply_markup=kb_main(), parse_mode=ParseMode.HTML)
                return
            except Exception:  # noqa: BLE001
                pass
        await msg.reply_text(txt, reply_markup=kb_main(), parse_mode=ParseMode.HTML)

    async def streak_note(msg, uid):
        streak, prize = touch(uid)
        out = ""
        if prize:
            got = await asyncio.to_thread(credit, uid, prize, "streak%d" % streak)
            out = "\n🔥 %d kun ketma-ket! Qo'shimcha bonus: <b>+%s so'm</b>" % (streak, fmt(got)) if got else "\n🔥 %d kun ketma-ket!" % streak
        elif streak > 1:
            out = "\n🔥 Ketma-ket: %d kun" % streak
        return out

    async def wheel(q, uid):
        if await asyncio.to_thread(done_today, uid, "wheel"):
            await q.message.reply_text("🎰 Bugungi aylantirish ishlatilgan. Ertaga qayting!")
            return
        await asyncio.to_thread(_log, uid, "wheel", 0)     # avval belgilaymiz — qayta bosib ko'paytirib bo'lmaydi
        m = await q.message.reply_text("🎰 Aylanmoqda...")
        for frame in ("🎰 💰 ❔ ❔", "🎰 💰 🎁 ❔", "🎰 💰 🎁 ⭐"):
            await asyncio.sleep(0.7)
            try:
                await m.edit_text(frame)
            except Exception:  # noqa: BLE001
                pass
        prize = spin_prize()
        got = await asyncio.to_thread(credit, uid, prize, "wheel") if prize else 0
        extra = await streak_note(q.message, uid)
        if prize == 0:
            res = "😅 Bu safar bo'sh chiqdi. Ertaga yana urinib ko'ring!"
        elif got == 0:
            res = "🎁 Siz <b>%s so'm</b> yutdingiz, lekin bonus chegarasiga yetgansiz. Balansni bir marta to'ldirsangiz, bonuslar cheksiz beriladi." % fmt(prize)
        else:
            res = "🎉 Tabriklaymiz! <b>+%s so'm</b> balansingizga tushdi." % fmt(got)
        try:
            await m.edit_text(res + extra, parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            await q.message.reply_text(res + extra, parse_mode=ParseMode.HTML)

    def quiz_q(uid):
        return quiz_today(uid)

    async def quiz(q, uid):
        if await asyncio.to_thread(done_today, uid, "quiz"):
            await q.message.reply_text("🧠 Bugungi savolga javob bergansiz. Ertaga yangi savol bor!")
            return
        text, opts, _c, _f = quiz_q(uid)
        kb = [[InlineKeyboardButton(o, callback_data="oy:ans:%d" % i)] for i, o in enumerate(opts)]
        await q.message.reply_text("🧠 <b>Kunlik viktorina</b>\n\n%s\n\nTo'g'ri javobga +%d so'm." % (esc(text), QUIZ_PRIZE),
                                   reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.HTML)

    async def answer(q, uid, idx):
        if await asyncio.to_thread(done_today, uid, "quiz"):
            await q.answer("Bugun allaqachon javob berdingiz", show_alert=True)
            return
        text, opts, correct, fact = quiz_q(uid)
        ok = idx == correct
        await asyncio.to_thread(_log, uid, "quiz", 0, 1 if ok else 0)
        got = await asyncio.to_thread(credit, uid, QUIZ_PRIZE, "quiz") if ok else 0
        extra = await streak_note(q.message, uid)
        head = ("✅ <b>To'g'ri!</b>" + (" +%s so'm" % fmt(got) if got else "")) if ok else "❌ <b>Noto'g'ri.</b> To'g'ri javob: <b>%s</b>" % esc(opts[correct])
        try:
            await q.message.edit_text("🧠 %s\n\n%s\n\n💡 %s%s" % (esc(text), head, esc(fact), extra), parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            pass

    async def rank(q, uid):
        u = user(uid)
        if not u["rating_on"] or not u["nick"]:
            _WAIT[uid] = "nick"
            await q.message.reply_text("🏆 <b>Reyting</b>\nReytingda faqat taxallus ko'rinadi, ismingiz emas. O'zingizga taxallus yozing (3–16 belgi, harf va raqam):",
                                       parse_mode=ParseMode.HTML)
            return
        board = await asyncio.to_thread(leaderboard)
        lines = ["🏆 <b>Oylik reyting</b> (oxirgi 30 kun)", "Ball = ishlar × 10 + ketma-ket kunlar", ""]
        medals = ["🥇", "🥈", "🥉"]
        for i, (nick, pts, u_id) in enumerate(board[:10]):
            lines.append("%s %s — <b>%d</b> ball%s" % (medals[i] if i < 3 else "%d." % (i + 1), esc(nick), pts, "  ← siz" if u_id == uid else ""))
        mine = [i for i, b in enumerate(board) if b[2] == uid]
        if mine and mine[0] >= 10:
            lines += ["", "Sizning o'rningiz: %d" % (mine[0] + 1)]
        if not board:
            lines.append("Hozircha hech kim yo'q. Birinchi bo'ling!")
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✏️ Taxallusni o'zgartirish", callback_data="oy:nick")],
                                   [InlineKeyboardButton("🚪 Reytingdan chiqish", callback_data="oy:rankoff")]])
        await q.message.reply_text("\n".join(lines), reply_markup=kb, parse_mode=ParseMode.HTML)

    async def card(q, uid):
        u = user(uid)
        n = await asyncio.to_thread(orders_count, uid)
        pts = n * 10 + u["streak"]
        nm = u["nick"] or (q.from_user.first_name or "Foydalanuvchi")
        try:
            buf = await asyncio.to_thread(make_card, nm, n, u["streak"], pts)
        except Exception:  # noqa: BLE001
            log.warning("Kartochka yaratilmadi", exc_info=True)
            await q.message.reply_text("Kartochkani tayyorlab bo'lmadi. Keyinroq urinib ko'ring.")
            return
        lvl, bname = badge(n)
        nxt = next((need for need, _ in BADGES if need > n), None)
        cap = "🎓 <b>%s</b>\nIshlar: %d · Ketma-ket: %d kun · Ball: %d%s\n\nUlashing: do'stlaringiz ham sinab ko'rsin 👉 @Maximus_Xbot" % (
            esc(bname), n, u["streak"], pts, ("\nKeyingi nishonga: %d ta ish" % (nxt - n)) if nxt else "\nEng yuqori nishon!")
        await q.message.reply_photo(buf, caption=cap, parse_mode=ParseMode.HTML)

    async def gift(q, uid, bot):
        link = "https://t.me/%s?start=ref_%d" % (bot.username, uid)
        txt = ("🎁 <b>Do'stingizga sovg'a</b>\n\nHavolangiz:\n%s\n\nDo'stingiz shu havola orqali kirib, birinchi marta balansini to'ldirsa, "
               "sizga <b>%s so'm</b> bonus tushadi. Quyidagi tugma bilan do'stingizga tayyor xabar yuboring 👇" % (link, fmt(_ref_bonus())))
        share_text = "Men MaximusX bilan mustaqil ish va slaydlarni bir necha daqiqada tayyorlayapman. Sinab ko'r:"
        import urllib.parse
        url = "https://t.me/share/url?url=%s&text=%s" % (urllib.parse.quote(link), urllib.parse.quote(share_text))
        await q.message.reply_text(txt, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📤 Do'stga yuborish", url=url)]]),
                                   parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    async def share_start(q, uid):
        _WAIT[uid] = "share_id"
        await q.message.reply_text(
            "🤝 <b>Pul ulashish</b>\nBalansingizdan do'stingizga pul o'tkazasiz (masalan, guruh bilan birga buyurtma uchun). "
            "Kuniga %d tagacha, jami %s so'mgacha.\n\nDo'stingizning <b>ID raqamini</b> yozing. U botda «🎮 Bonuslar» → «🆔 Mening ID» "
            "orqali o'z raqamini ko'radi. Sizning ID: <code>%d</code>" % (SHARE_MAX_DAY, fmt(SHARE_MAX_AMOUNT), uid), parse_mode=ParseMode.HTML)

    def _shared_today(uid):
        with _LOCK, _Conn() as c:
            r = c.execute("SELECT COUNT(*), COALESCE(SUM(amount),0) FROM oyin_log WHERE uid=? AND kind='share' AND day=?", (int(uid), today())).fetchone()
        return int(r[0]), int(r[1])

    async def on_cb(update, context):
        q = update.callback_query
        uid = update.effective_user.id
        try:
            await q.answer()
        except Exception:  # noqa: BLE001
            pass
        p = q.data.split(":")
        a = p[1]
        if a == "wheel":
            await wheel(q, uid)
        elif a == "quiz":
            await quiz(q, uid)
        elif a == "ans":
            await answer(q, uid, int(p[2]))
        elif a == "rank":
            await rank(q, uid)
        elif a == "nick":
            _WAIT[uid] = "nick"
            await q.message.reply_text("Yangi taxallusni yozing (3–16 belgi):")
        elif a == "rankoff":
            _save(uid, rating_on=0)
            await q.message.reply_text("Reytingdan chiqdingiz. Istagan vaqt «🏆 Reyting» orqali qaytishingiz mumkin.")
        elif a == "card":
            await card(q, uid)
        elif a == "gift":
            await gift(q, uid, context.bot)
        elif a == "share":
            await share_start(q, uid)
        elif a == "sa":     # summa tanlandi: oy:sa:<to>:<amount>
            to, amt = int(p[2]), int(p[3])
            if amt not in (1000, 2000, 3000, 5000, 10000, 20000):
                return
            try:
                await q.message.edit_reply_markup(reply_markup=None)      # qayta bosib takrorlab bo'lmasin
            except Exception:  # noqa: BLE001
                pass
            pay = _pay()
            n, s = await asyncio.to_thread(_shared_today, uid)
            if not is_admin(uid) and (n >= SHARE_MAX_DAY or s + amt > SHARE_MAX_AMOUNT):
                await q.message.reply_text("Bugungi ulashish chegarasi tugadi. Ertaga urinib ko'ring.")
            elif to == uid:
                await q.message.reply_text("O'zingizga pul o'tkazib bo'lmaydi.")
            elif not await asyncio.to_thread(pay.take_balance, uid, amt, "ulash:to:%d" % to):
                await q.message.reply_text("Balansingizda mablag' yetarli emas.")
            else:
                await asyncio.to_thread(pay.add_balance, to, amt, "ulash:from:%d" % uid)
                await asyncio.to_thread(_log, uid, "share", amt)
                await q.message.reply_text("✅ %s so'm do'stingizga o'tkazildi." % fmt(amt))
                try:
                    await context.bot.send_message(to, "🤝 Do'stingiz sizga <b>%s so'm</b> ulashdi. Balansingizga tushdi." % fmt(amt), parse_mode=ParseMode.HTML)
                except Exception:  # noqa: BLE001
                    await q.message.reply_text("Do'stingiz botni hali ochmagan, shuning uchun xabar bormadi. Pul balansida turibdi.")
        elif a == "myid":
            await q.message.reply_text("🆔 Sizning ID raqamingiz: <code>%d</code>\nDo'stingiz shu raqam bilan sizga pul ulasha oladi." % uid, parse_mode=ParseMode.HTML)
        elif a == "home":
            await home(q.message, uid, edit=True)
        raise ApplicationHandlerStop

    async def share_amount(msg, uid, to, name=""):
        await msg.reply_text("Qabul qiluvchi: <b>%s</b>" % esc(name), parse_mode=ParseMode.HTML) if name else None
        kb = [[InlineKeyboardButton(fmt(x) + " so'm", callback_data="oy:sa:%d:%d" % (to, x)) for x in row] for row in ((1000, 2000, 3000), (5000, 10000, 20000))]
        await msg.reply_text("Qancha ulashamiz?", reply_markup=InlineKeyboardMarkup(kb))

    async def on_msg(update, context):
        m = update.effective_message
        uid = update.effective_user.id
        t = (m.text or "").strip() if m else ""
        if not t:
            return
        if t == LABEL or t.split("@")[0] == "/bonus":
            _WAIT.pop(uid, None)
            await home(m, uid)
            raise ApplicationHandlerStop
        w = _WAIT.get(uid)
        if w == "nick":
            if t in labels or t.startswith("/"):
                _WAIT.pop(uid, None)
                return
            if not re.fullmatch(r"[\w' ]{3,16}", t, re.U):
                await m.reply_text("Taxallus 3–16 belgi, faqat harf, raqam va bo'shliq bo'lsin. Qayta yozing:")
                raise ApplicationHandlerStop
            _WAIT.pop(uid, None)
            _save(uid, nick=t, rating_on=1)
            await m.reply_text("✅ Taxallus: <b>%s</b>. Reytingga qo'shildingiz." % esc(t), parse_mode=ParseMode.HTML)
            raise ApplicationHandlerStop
        if w == "share_id":
            if t in labels or t.startswith("/"):
                _WAIT.pop(uid, None)
                return
            _WAIT.pop(uid, None)
            if not t.isdigit() or int(t) == uid:
                await m.reply_text("ID faqat raqamlardan iborat bo'lishi kerak (o'zingizniki emas). «🎮 Bonuslar» dan qayta boshlang.")
                raise ApplicationHandlerStop
            try:
                ch = await context.bot.get_chat(int(t))
                nm = (ch.full_name if hasattr(ch, "full_name") else ch.first_name) or str(t)
            except Exception:  # noqa: BLE001
                await m.reply_text("Bu ID botda topilmadi. Do'stingiz avval botni ochishi (/start) kerak.")
                raise ApplicationHandlerStop
            await share_amount(m, uid, int(t), nm)
            raise ApplicationHandlerStop

    app.add_handler(CallbackQueryHandler(on_cb, pattern="^oy:"), group=-31)
    app.add_handler(MessageHandler(filters.TEXT, on_msg), group=-31)
