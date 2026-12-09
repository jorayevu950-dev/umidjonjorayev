# -*- coding: utf-8 -*-
"""
Admin uchun avtomatik hisobotlar: kunlik, haftalik, oylik, yillik.

 - Kunlik: har kuni 21:00 da (bugungi kun).
 - Haftalik: dushanba 09:00 da (o'tgan hafta, dushanba-yakshanba).
 - Oylik: oyning 1-kuni 09:00 da (o'tgan oy).
 - Yillik: 1-yanvar 09:00 da (o'tgan yil).
 - Istalgan vaqtda: /hisobot [kun|kecha|hafta|oy|yil]  (faqat admin; hozirgacha bo'lgan davr)

Pul oqimi uchun alohida jurnal (ledger) yuritiladi: mavjud to'lov kodiga tegmaydi, faqat uning
chaqiruvlarini kuzatadi. Jurnal o'rnatilgan paytdan boshlab to'planadi.
Sozlamalar (Railway Variables, ixtiyoriy): REPORT_TZ_OFFSET (standart 5), REPORT_DAILY_HOUR (21), REPORT_HOUR (9).
"""
import asyncio
import datetime as dt
import functools
import html
import logging
import os
import sqlite3
import threading

log = logging.getLogger("reports")

TZ = dt.timezone(dt.timedelta(hours=int(os.environ.get("REPORT_TZ_OFFSET") or 5)))
DAILY_HOUR = int(os.environ.get("REPORT_DAILY_HOUR") or 21)
MORNING_HOUR = int(os.environ.get("REPORT_HOUR") or 9)
NOON_HOUR = int(os.environ.get("REPORT_NOON_HOUR") or 12)
SERVER_TZ = dt.datetime.now().astimezone().tzinfo      # Storage vaqtlarni shu zonada yozadi (naive)

KIND_NAMES = {
    "referat": "📝 Referat", "mustaqil": "📚 Mustaqil ish", "amaliy": "🔧 Amaliy ish", "tezis": "✍️ Tezis",
    "maqola": "📰 Maqola", "prezentatsiya": "📊 Prezentatsiya", "kurs": "🎓 Kurs ishi", "diplom": "🎓 Diplom",
    "solve": "🧮 Misol yechish", "obyektivka": "📋 Obyektivka", "test": "📝 Test",
}
MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"]

_state = {"db": "", "B": None, "app": None, "lock": threading.Lock(), "installed": False}
_reenter = threading.local()


# ------------------------------------------------------------------ baza
def _conn():
    c = sqlite3.connect(_state["db"], timeout=20)
    c.row_factory = sqlite3.Row
    return c


def _init_db():
    with _state["lock"], _conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user_id INTEGER, kind TEXT, amount INTEGER, ref TEXT)""")
        c.execute("CREATE INDEX IF NOT EXISTS ledger_ts ON ledger(ts)")
        c.execute("CREATE TABLE IF NOT EXISTS report_sent (key TEXT PRIMARY KEY, sent_at TEXT)")


def record(user_id, kind, amount, ref=""):
    """Pul harakatini jurnalga yozadi (xato bo'lsa jim o'tadi: asosiy ishga to'sqinlik qilmaydi)."""
    try:
        amount = int(amount or 0)
        if amount <= 0:
            return
        now = dt.datetime.now().isoformat(timespec="seconds")
        with _state["lock"], _conn() as c:
            c.execute("INSERT INTO ledger (ts, user_id, kind, amount, ref) VALUES (?,?,?,?,?)",
                      (now, int(user_id or 0), kind, amount, str(ref or "")[:80]))
    except Exception:  # noqa: BLE001
        log.warning("Jurnalga yozib bo'lmadi", exc_info=True)


def _sql_time(aware):
    """Aware vaqt -> Storage formatidagi (server mahalliy, naive) satr."""
    return aware.astimezone(SERVER_TZ).replace(tzinfo=None).isoformat(timespec="seconds")


# ------------------------------------------------------------------ hisob-kitob
def _schema(c):
    """{jadval: [ustunlar]} — hamma jadvallar."""
    out = {}
    for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        try:
            out[name] = [r[1] for r in c.execute('PRAGMA table_info("%s")' % name.replace('"', ""))]
        except Exception:  # noqa: BLE001
            pass
    return out


def _find_tables(sch):
    """Foydalanuvchi va ishlar jadvallarini ustunlariga qarab topadi: (users, ucol, works, wcol)."""
    def pick(cols, opts):
        for o in opts:
            if o in cols:
                return o
        return None
    users = works = None
    for name, cols in sch.items():
        if name in ("ledger", "report_sent", "meta") or name.startswith("sqlite_"):
            continue
        if "user_id" in cols and pick(cols, ("kind", "work_type", "type")) and pick(cols, ("created_at", "ts", "date")):
            if works is None or name == "works":
                works = name
        if "user_id" in cols and ("username" in cols or "full_name" in cols) and pick(cols, ("created_at", "joined_at", "first_seen", "date")):
            if users is None or name == "users":
                users = name
    return users, works


def _candidate_conns():
    cs = []
    try:
        cs.append(("storage", _state["B"].storage.conn))
    except Exception:  # noqa: BLE001
        pass
    return cs


def _stat_source():
    """Foydalanuvchi/ishlar jadvallari bor ulanishni topadi. -> (conn, users, works, sch)"""
    cands = _candidate_conns()
    own = _conn()
    cands.append(("own", own))
    seen = []
    for label, c in cands:
        try:
            sch = _schema(c)
        except Exception as exc:  # noqa: BLE001
            seen.append("%s: %s" % (label, exc))
            continue
        users, works = _find_tables(sch)
        if users and works:
            return c, users, works, sch
        seen.append("%s: %s" % (label, "; ".join("%s(%s)" % (k, ",".join(v[:6])) for k, v in sch.items()) or "bo'sh"))
    raise RuntimeError("Foydalanuvchi/ishlar jadvali topilmadi. Bazalar -> " + " | ".join(seen))


def collect(start, end):
    """[start, end) davr uchun ko'rsatkichlar. start/end — aware datetime."""
    s, e = _sql_time(start), _sql_time(end)
    out = {}
    with _state["lock"], _conn() as lc:
        c, U, W, sch = _stat_source()
        uc = next(x for x in ("created_at", "joined_at", "first_seen", "date") if x in sch[U])
        wc = next(x for x in ("created_at", "ts", "date") if x in sch[W])
        kc = next(x for x in ("kind", "work_type", "type") if x in sch[W])
        prev_rf = getattr(c, "row_factory", None)
        c.row_factory = sqlite3.Row

        def one(sql, args=()):
            r = c.execute(sql, args).fetchone()
            return (r[0] if r else 0) or 0
        out["new_users"] = one("SELECT COUNT(*) FROM %s WHERE %s>=? AND %s<?" % (U, uc, uc), (s, e))
        out["total_users"] = one("SELECT COUNT(*) FROM %s WHERE %s<?" % (U, uc), (e,))
        out["works"] = one("SELECT COUNT(*) FROM %s WHERE %s>=? AND %s<?" % (W, wc, wc), (s, e))
        out["active_users"] = one(
            "SELECT COUNT(DISTINCT user_id) FROM %s WHERE %s>=? AND %s<?" % (W, wc, wc), (s, e))
        out["kinds"] = [(r["k"], r["c"]) for r in c.execute(
            "SELECT %s AS k, COUNT(*) AS c FROM %s WHERE %s>=? AND %s<? GROUP BY %s ORDER BY c DESC"
            % (kc, W, wc, wc, kc), (s, e)).fetchall()]
        fn = "u.full_name" if "full_name" in sch[U] else "''"
        un = "u.username" if "username" in sch[U] else "''"
        out["top"] = [(r["fn"] or "", r["un"] or "", r["user_id"], r["c"]) for r in c.execute(
            "SELECT %s AS fn, %s AS un, w.user_id AS user_id, COUNT(*) AS c FROM %s w "
            "LEFT JOIN %s u ON u.user_id = w.user_id WHERE w.%s>=? AND w.%s<? "
            "GROUP BY w.user_id ORDER BY c DESC LIMIT 3" % (fn, un, W, U, wc, wc), (s, e)).fetchall()]
        c.row_factory = prev_rf
        c = lc
        led = {}
        for r in c.execute("SELECT kind, COUNT(*) AS n, SUM(amount) AS a FROM ledger WHERE ts>=? AND ts<? GROUP BY kind",
                           (s, e)).fetchall():
            led[r["kind"]] = (r["n"], r["a"] or 0)
        out["ledger"] = led
        out["ledger_since"] = (c.execute("SELECT MIN(ts) FROM ledger").fetchone() or [None])[0]
    n = led.get
    out["topup_n"], out["topup"] = n("topup", (0, 0))
    out["sales"] = n("sale", (0, 0))[1] + n("solve", (0, 0))[1]
    out["sales_n"] = n("sale", (0, 0))[0] + n("solve", (0, 0))[0]
    out["refund"] = n("refund", (0, 0))[1]
    out["revenue"] = out["sales"] - out["refund"]
    out["admin_plus"] = n("admin_plus", (0, 0))[1]
    out["admin_minus"] = n("admin_minus", (0, 0))[1]
    return out


def _money(v):
    return "{:,}".format(int(v or 0)).replace(",", " ")


def _delta(cur, prev):
    if not prev:
        return "" if not cur else " (yangi)"
    d = (cur - prev) * 100.0 / prev
    return " (%s%d%%)" % ("▲ +" if d > 0 else ("▼ " if d < 0 else "• "), round(d))


def _kind_label(k):
    return KIND_NAMES.get(str(k), html.escape(str(k) or "boshqa"))


def format_report(title, start, end, cur, prev=None, pending=None, partial=False):
    prev = prev or {}
    L = ["📊 <b>%s</b>" % title, "<i>%s — %s</i>" % (start.astimezone(TZ).strftime("%d.%m.%Y %H:%M"),
                                                 end.astimezone(TZ).strftime("%d.%m.%Y %H:%M")), ""]
    L.append("👥 <b>Foydalanuvchilar</b>")
    L.append("• Yangi: <b>%d</b>%s" % (cur["new_users"], _delta(cur["new_users"], prev.get("new_users"))))
    L.append("• Ish buyurtma qilganlar: <b>%d</b>" % cur["active_users"])
    L.append("• Jami a'zolar: <b>%s</b>" % _money(cur["total_users"]))
    L.append("")
    L.append("📦 <b>Ishlar: %d</b>%s" % (cur["works"], _delta(cur["works"], prev.get("works"))))
    for k, n in cur["kinds"][:8]:
        L.append("• %s: %d" % (_kind_label(k), n))
    if not cur["kinds"]:
        L.append("• Bu davrda ish bo'lmagan")
    L.append("")
    L.append("💰 <b>Pul</b>")
    L.append("• Hisob to'ldirildi: <b>%s so'm</b> (%d ta)" % (_money(cur["topup"]), cur["topup_n"]))
    L.append("• Xizmatlar bo'yicha tushum: <b>%s so'm</b> (%d ta)" % (_money(cur["sales"]), cur["sales_n"]))
    if cur["refund"]:
        L.append("• Qaytarilgan: %s so'm" % _money(cur["refund"]))
    L.append("• <b>Sof tushum: %s so'm</b>%s" % (_money(cur["revenue"]), _delta(cur["revenue"], prev.get("revenue"))))
    if cur["admin_plus"] or cur["admin_minus"]:
        L.append("• Admin qo'lda: +%s / -%s so'm" % (_money(cur["admin_plus"]), _money(cur["admin_minus"])))
    if cur["top"]:
        L.append("")
        L.append("🏆 <b>Eng faollar</b>")
        for i, (name, uname, uid, c) in enumerate(cur["top"], start=1):
            who = html.escape(name.strip() or (("@" + uname) if uname else str(uid)))
            L.append("%d. %s — %d ta" % (i, who, c))
    if pending:
        L.append("")
        L.append("⏳ Kutilayotgan to'lovlar: <b>%d</b> (/tolovlar)" % pending)
    since = cur.get("ledger_since")
    if since:
        L.append("")
        L.append("<i>Pul hisoboti %s dan yuritiladi.</i>" % since[:10])
    elif not (cur["topup"] or cur["sales"]):
        L.append("")
        L.append("<i>Pul hisoboti hozirgina yoqildi, ma'lumot keyingi to'lovlardan to'planadi.</i>")
    if partial:
        L.append("<i>Davr hali tugamagan: hozirgacha bo'lgan natija.</i>")
    return "\n".join(L)


# ------------------------------------------------------------------ davrlar
def _midnight(d):
    return dt.datetime(d.year, d.month, d.day, tzinfo=TZ)


def _add_months(d, m):
    y, mo = divmod(d.year * 12 + d.month - 1 + m, 12)
    return d.replace(year=y, month=mo + 1, day=1)


def period_for(kind, now):
    """kind: d|w|m|y -> (title, start, end, key, prev_start, prev_end). Faqat YAKUNLANGAN davr (jadval bo'yicha)."""
    today = now.astimezone(TZ).date()
    mh = dt.timedelta(hours=MORNING_HOUR)
    if kind == "d":
        day = today if now.astimezone(TZ) >= _midnight(today) + dt.timedelta(hours=DAILY_HOUR) else today - dt.timedelta(days=1)
        start = _midnight(day)
        end = start + dt.timedelta(days=1)
        title = "Kunlik hisobot — %d-%s" % (day.day, MONTHS[day.month - 1])
        return title, start, end, "d:%s" % day, start - dt.timedelta(days=1), start
    if kind == "n":   # kunduzgi: kun boshidan NOON_HOUR gacha
        nl = now.astimezone(TZ)
        day = today if nl >= _midnight(today) + dt.timedelta(hours=NOON_HOUR) else today - dt.timedelta(days=1)
        start = _midnight(day)
        end = start + dt.timedelta(hours=NOON_HOUR)
        title = "Kunduzgi hisobot — %d-%s (00:00–%02d:00)" % (day.day, MONTHS[day.month - 1], NOON_HOUR)
        pstart = start - dt.timedelta(days=1)
        return title, start, end, "n:%s" % day, pstart, pstart + dt.timedelta(hours=NOON_HOUR)
    if kind == "w":
        monday = today - dt.timedelta(days=today.weekday())
        b = _midnight(monday)
        if now.astimezone(TZ) < b + mh:
            b -= dt.timedelta(days=7)
        start = b - dt.timedelta(days=7)
        title = "Haftalik hisobot — %s – %s" % (start.strftime("%d.%m"), (b - dt.timedelta(days=1)).strftime("%d.%m"))
        return title, start, b, "w:%s" % start.date(), start - dt.timedelta(days=7), start
    if kind == "m":
        first = today.replace(day=1)
        b = _midnight(first)
        if now.astimezone(TZ) < b + mh:
            b = _midnight(_add_months(first, -1))
        start = _midnight(_add_months(b.date(), -1))
        title = "Oylik hisobot — %s %d" % (MONTHS[start.month - 1], start.year)
        return title, start, b, "m:%d-%02d" % (start.year, start.month), _midnight(_add_months(start.date(), -1)), start
    first = today.replace(month=1, day=1)
    b = _midnight(first)
    if now.astimezone(TZ) < b + mh:
        b = _midnight(first.replace(year=first.year - 1))
    start = _midnight(b.date().replace(year=b.year - 1))
    title = "Yillik hisobot — %d" % start.year
    return title, start, b, "y:%d" % start.year, _midnight(start.date().replace(year=start.year - 1)), start


def period_to_date(word, now):
    """/hisobot uchun: hozirgacha bo'lgan davr. -> (title, start, end, prev_start, prev_end)"""
    nl = now.astimezone(TZ) + dt.timedelta(seconds=1)   # shu soniyadagi yozuvlar ham kirsin
    today = nl.date()
    if word in ("kecha",):
        s = _midnight(today - dt.timedelta(days=1))
        return "Kechagi hisobot", s, s + dt.timedelta(days=1), s - dt.timedelta(days=1), s
    if word in ("hafta", "week", "h"):
        s = _midnight(today - dt.timedelta(days=today.weekday()))
        e = nl
        span = e - s
        return "Joriy hafta", s, e, s - dt.timedelta(days=7), s - dt.timedelta(days=7) + span
    if word in ("oy", "month", "o"):
        s = _midnight(today.replace(day=1))
        ps = _midnight(_add_months(today.replace(day=1), -1))
        return "Joriy oy", s, nl, ps, min(ps + (nl - s), s)
    if word in ("yil", "year", "y"):
        s = _midnight(today.replace(month=1, day=1))
        ps = _midnight(today.replace(year=today.year - 1, month=1, day=1))
        return "Joriy yil", s, nl, ps, min(ps + (nl - s), s)
    s = _midnight(today)
    return "Bugungi hisobot", s, nl, s - dt.timedelta(days=1), s - dt.timedelta(days=1) + (nl - s)


# ------------------------------------------------------------------ yuborish
def _pending_count():
    try:
        return len(_state["B"].payments.pending_topups() or [])
    except Exception:  # noqa: BLE001
        return 0


def build(title, start, end, pstart, pend, partial=False, with_pending=False):
    cur = collect(start, end)
    prev = collect(pstart, pend)
    return format_report(title, start, end, cur, prev, _pending_count() if with_pending else None, partial)


async def _send(text):
    admin = _state["B"]._admin_id()
    if not admin:
        return False
    bot = _state["app"].bot
    for i in range(0, len(text), 3900):
        await bot.send_message(chat_id=admin, text=text[i:i + 3900], parse_mode="HTML")
    return True


def _is_sent(key):
    with _conn() as c:
        return c.execute("SELECT 1 FROM report_sent WHERE key=?", (key,)).fetchone() is not None


def _mark_sent(key):
    with _state["lock"], _conn() as c:
        c.execute("INSERT OR REPLACE INTO report_sent (key, sent_at) VALUES (?,?)",
                  (key, dt.datetime.now().isoformat(timespec="seconds")))


def _any_sent():
    with _conn() as c:
        return c.execute("SELECT 1 FROM report_sent LIMIT 1").fetchone() is not None


async def tick(now=None):
    """Vaqti kelgan hisobotlarni yuboradi. Yangi o'rnatishda eskilarini yubormaydi."""
    now = now or dt.datetime.now(TZ)
    due = [period_for(k, now) for k in ("n", "d", "w", "m", "y")]
    if not _any_sent():
        for p in due:           # birinchi ishga tushirish: hafta/oy/yil eskilarini belgilab qo'yamiz,
            if p[3].startswith("d:"):   # kunlik hisobot esa baribir yuboriladi (baza o'chib ketgan bo'lishi mumkin)
                continue
            _mark_sent(p[3])
    sent = []
    for title, start, end, key, ps, pe in due:
        if _is_sent(key):
            continue
        try:
            text = await asyncio.to_thread(build, title, start, end, ps, pe, False, key.startswith(("d:", "n:")))
            if await _send(text):
                _mark_sent(key)
                sent.append(key)
        except Exception:  # noqa: BLE001
            log.exception("Hisobot yuborilmadi: %s", key)
    return sent


async def _loop():
    await asyncio.sleep(20)
    while True:
        try:
            await tick()
        except Exception:  # noqa: BLE001
            log.exception("Hisobot sikli xatosi")
        await asyncio.sleep(120)


# ------------------------------------------------------------------ buyruq va o'rnatish
def install(B, application):
    """bot.py (site_setup orqali) chaqiradi. To'lov funksiyalarini kuzatuvchi bilan o'raydi va hisobotlarni ishga tushiradi."""
    if _state["installed"]:
        return
    _state.update(db=B.config.DB_PATH, B=B, app=application)
    _init_db()
    P = B.payments

    def guarded(name, after):
        orig = getattr(P, name, None)
        if orig is None:
            return

        @functools.wraps(orig)
        def wrapper(*a, **k):
            inside = getattr(_reenter, name, False)
            setattr(_reenter, name, True)
            try:
                res = orig(*a, **k)
            finally:
                setattr(_reenter, name, inside)
            try:
                if not inside:
                    after(res, a, k)
            except Exception:  # noqa: BLE001
                log.warning("Kuzatuvchi xatosi (%s)", name, exc_info=True)
            return res
        setattr(P, name, wrapper)

    def arg(a, k, i, name, default=None):
        return a[i] if len(a) > i else k.get(name, default)

    def after_reserve(res, a, k):
        if res:     # buyurtma ID
            price, qty = arg(a, k, 1, "price", 0), arg(a, k, 2, "count", 1) or 1
            record(arg(a, k, 0, "uid", 0), "sale", int(price) * int(qty), res)

    def after_settle(res, a, k):
        if isinstance(res, (int, float)) and res > 0:
            record(0, "refund", res, arg(a, k, 0, "order", ""))

    def after_take(res, a, k):
        if res:
            reason = str(arg(a, k, 2, "reason", "") or "")
            amount = arg(a, k, 1, "amount", 0)
            if reason == "solve":
                record(arg(a, k, 0, "uid", 0), "solve", amount, reason)
            elif reason.startswith("admin:"):
                record(arg(a, k, 0, "uid", 0), "admin_minus", amount, reason)

    def after_decide(res, a, k):
        approve = arg(a, k, 2, "ok", arg(a, k, 2, "approve", False))
        if res is not None and approve:
            record(res["user_id"], "topup", res["amount"], "topup:%s" % arg(a, k, 0, "tid", ""))

    def after_add(res, a, k):
        if getattr(_reenter, "decide_topup", False):
            return
        reason = str(arg(a, k, 2, "reason", "") or "")
        if reason.startswith("admin:"):
            record(arg(a, k, 0, "uid", 0), "admin_plus", arg(a, k, 1, "amount", 0), reason)

    guarded("reserve", after_reserve)
    guarded("settle", after_settle)
    guarded("take_balance", after_take)
    guarded("decide_topup", after_decide)
    guarded("add_balance", after_add)

    from telegram.ext import CommandHandler, ApplicationHandlerStop  # noqa: F401

    async def hisobot(update, context):
        if update.effective_user.id != B._admin_id():
            return
        word = ((context.args or ["kun"])[0] or "kun").lower()
        now = dt.datetime.now(TZ)
        title, s, e, ps, pe = period_to_date(word, now)
        try:
            text = await asyncio.to_thread(build, title, s, e, ps, pe, e > now, True)
        except Exception as exc:  # noqa: BLE001
            log.exception("/hisobot xatosi")
            text = "⚠️ Hisobot v3 xatosi: %s: %s" % (type(exc).__name__, html.escape(str(exc)[:300]))
        for i in range(0, len(text), 3900):
            await update.message.reply_text(text[i:i + 3900], parse_mode="HTML")
        raise ApplicationHandlerStop

    application.add_handler(CommandHandler("hisobot", hisobot), group=-3)
    application.create_task(_loop())
    _state["installed"] = True
    log.info("Admin hisobotlari yoqildi")
