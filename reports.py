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
import re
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
        c.execute("CREATE TABLE IF NOT EXISTS ev_users (user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, ts TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS ev_works (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user_id INTEGER, kind TEXT, topic TEXT)")
        c.execute("CREATE INDEX IF NOT EXISTS ev_works_ts ON ev_works(ts)")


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


def _now_sql():
    return dt.datetime.now(SERVER_TZ).replace(tzinfo=None).isoformat(timespec="seconds")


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
        st = _state["B"].storage
    except Exception as exc:  # noqa: BLE001
        _state["diag"] = "B.storage yo'q: %r" % exc
        return cs
    for attr in ("conn", "_conn", "db", "_db", "connection"):
        c = getattr(st, attr, None)
        if c is not None and hasattr(c, "execute"):
            cs.append(("storage." + attr, c))
    if not cs:
        _state["diag"] = "storage=%s.%s, atributlar: %s" % (
            type(st).__module__, type(st).__name__,
            ",".join(a for a in dir(st) if not a.startswith("__"))[:600])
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
    raise RuntimeError("Foydalanuvchi/ishlar jadvali topilmadi. Bazalar -> " + " | ".join(seen)
                       + " || " + str(_state.get("diag", "")))


def overall():
    """Botning o'z statistikasi (storage.stats()) — sxemaga bog'liq emas. Xato bo'lsa None."""
    try:
        d = _state["B"].storage.stats()
    except Exception:  # noqa: BLE001
        log.warning("storage.stats() ishlamadi", exc_info=True)
        return None

    def g(r, k, i):
        try:
            return r[k]
        except Exception:  # noqa: BLE001
            return r[i]
    out = dict(d)
    out["kinds"] = [(g(r, "kind", 0), g(r, "c", 1)) for r in (d.get("kinds") or [])]
    out["top_users"] = [((g(r, "full_name", 0) or "").strip() or ("@" + (g(r, "username", 1) or "")), g(r, "works", 2))
                        for r in (d.get("top_users") or [])]
    return out


def collect(start, end):
    """[start, end) davr uchun ko'rsatkichlar. start/end — aware datetime."""
    s, e = _sql_time(start), _sql_time(end)
    out = {}
    with _state["lock"], _conn() as lc:
        try:
            c, U, W, sch = _stat_source()
        except RuntimeError as exc:      # bot bazasi topilmadi -> o'z jurnalimiz (o'rnatilgandan boshlab)
            log.warning("Hisobot: %s", str(exc)[:300])
            c, U, W = lc, "ev_users", "ev_works"
            sch = {"ev_users": ["user_id", "username", "full_name", "ts"],
                   "ev_works": ["user_id", "kind", "topic", "ts"]}
            out["own_log"] = True
            _ov = overall()
            if _ov:
                out["overall"] = _ov
        uc = next(x for x in ("created_at", "joined_at", "first_seen", "ts", "date") if x in sch[U])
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
        if out.get("own_log"):
            ts_all = [x for x in (
                (c.execute("SELECT MIN(ts) FROM ev_users").fetchone() or [None])[0],
                (c.execute("SELECT MIN(ts) FROM ev_works").fetchone() or [None])[0]) if x]
            out["log_since"] = min(ts_all) if ts_all else None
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
    if cur.get("own_log"):
        L.append("<i>Davrlar bo'yicha son %s dan yuritiladi.</i>" % (str(cur["log_since"])[:10] if cur.get("log_since") else "hozirgi paytdan"))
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
    if word in ("hammasi", "all", "barcha"):
        s = dt.datetime(2020, 1, 1, tzinfo=TZ)
        return "Butun vaqt hisoboti", s, nl, s, s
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


# ------------------------------------------------------------------ PDF
_EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200d]+")


def _plain(t):
    return _EMOJI.sub("", html.unescape(re.sub(r"<[^>]+>", "", str(t)))).strip()


def _pdf_fonts():
    import glob
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    names = pdfmetrics.getRegisteredFontNames()
    if "RepReg" in names:
        return "RepReg", "RepBold"
    reg = bold = None
    for path in glob.glob("/usr/share/fonts/**/DejaVuSans.ttf", recursive=True) + \
            glob.glob("/usr/local/share/fonts/**/DejaVuSans.ttf", recursive=True):
        reg = path
        b = path.replace("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")
        bold = b if os.path.exists(b) else path
        break
    if not reg:
        return "Helvetica", "Helvetica-Bold"
    pdfmetrics.registerFont(TTFont("RepReg", reg))
    pdfmetrics.registerFont(TTFont("RepBold", bold))
    return "RepReg", "RepBold"


def make_pdf(title, start, end, cur, prev, pending, partial, path):
    """Hisobotni PDF faylga yozadi. Qaytaradi: path."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    F, FB = _pdf_fonts()
    prev = prev or {}
    esc = lambda x: html.escape(_plain(x))  # noqa: E731
    H1 = ParagraphStyle("h1", fontName=FB, fontSize=20, leading=24, textColor=colors.HexColor("#16325c"))
    SUB = ParagraphStyle("sub", fontName=F, fontSize=10, leading=14, textColor=colors.HexColor("#667085"))
    H2 = ParagraphStyle("h2", fontName=FB, fontSize=13, leading=16, textColor=colors.HexColor("#16325c"),
                        spaceBefore=12, spaceAfter=5)
    NOTE = ParagraphStyle("n", fontName=F, fontSize=8.5, leading=12, textColor=colors.HexColor("#667085"))

    def delta(a, b):
        if b is None:
            return ""
        d = a - b
        return ("+%s" % _money(d)) if d > 0 else ("%s" % _money(d)) if d < 0 else "0"

    def table(rows, widths, head=True):
        t = Table(rows, colWidths=widths)
        st = [("FONTNAME", (0, 0), (-1, -1), F), ("FONTSIZE", (0, 0), (-1, -1), 10),
              ("ROWBACKGROUNDS", (0, 1 if head else 0), (-1, -1), [colors.white, colors.HexColor("#f4f7fb")]),
              ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#d5dbe5")),
              ("ALIGN", (1, 0), (-1, -1), "RIGHT"), ("TOPPADDING", (0, 0), (-1, -1), 5),
              ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]
        if head:
            st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#16325c")),
                   ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTNAME", (0, 0), (-1, 0), FB)]
        t.setStyle(TableStyle(st))
        return t

    W = [90 * mm, 42 * mm, 38 * mm]
    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=16 * mm, title=_plain(title))
    S = [Paragraph(esc(title), H1),
         Paragraph("%s — %s" % (start.astimezone(TZ).strftime("%d.%m.%Y %H:%M"),
                                end.astimezone(TZ).strftime("%d.%m.%Y %H:%M")), SUB),
         Paragraph("Tayyorlangan: %s" % dt.datetime.now(TZ).strftime("%d.%m.%Y %H:%M"), SUB),
         Paragraph("Foydalanuvchilar", H2)]
    S.append(table([["Ko'rsatkich", "Qiymat", "O'zgarish"],
                    ["Yangi foydalanuvchilar", _money(cur["new_users"]), delta(cur["new_users"], prev.get("new_users"))],
                    ["Ish buyurtma qilganlar", _money(cur["active_users"]), ""],
                    ["Jami a'zolar", _money(cur["overall"]["users"] if cur.get("overall") else cur["total_users"]), ""]], W))
    S.append(Paragraph("Ishlar: %s" % _money(cur["works"]), H2))
    rows = [["Turi", "Soni", ""]] + [[esc(_kind_label(k)), _money(n), ""] for k, n in cur["kinds"][:12]]
    if len(rows) == 1:
        rows.append(["Bu davrda ish bo'lmagan", "0", ""])
    rows.append(["Jami", _money(cur["works"]), delta(cur["works"], prev.get("works"))])
    S.append(table(rows, W))
    S.append(Paragraph("Pul (so'm)", H2))
    prow = [["Ko'rsatkich", "Summa", "O'zgarish"],
            ["Hisob to'ldirildi (%d ta)" % cur["topup_n"], _money(cur["topup"]), ""],
            ["Xizmatlar bo'yicha tushum (%d ta)" % cur["sales_n"], _money(cur["sales"]), ""]]
    if cur["refund"]:
        prow.append(["Qaytarilgan", _money(cur["refund"]), ""])
    prow.append(["Sof tushum", _money(cur["revenue"]), delta(cur["revenue"], prev.get("revenue"))])
    if cur["admin_plus"] or cur["admin_minus"]:
        prow.append(["Admin qo'lda (+ / -)", "%s / %s" % (_money(cur["admin_plus"]), _money(cur["admin_minus"])), ""])
    S.append(table(prow, W))
    if cur["top"]:
        S.append(Paragraph("Eng faol foydalanuvchilar", H2))
        trows = [["Foydalanuvchi", "Ishlar", ""]]
        for name, uname, uid, c in cur["top"]:
            who = (name or "").strip() or (("@" + uname) if uname else str(uid))
            trows.append([esc(who), str(c), ""])
        S.append(table(trows, W))
    ov = cur.get("overall")
    if ov:
        S.append(Paragraph("Bot umumiy statistikasi (butun vaqt)", H2))
        orows = [["Ko'rsatkich", "Qiymat", ""],
                 ["Jami a'zolar", _money(ov.get("users", 0)), ""],
                 ["Bugun yangi a'zolar", _money(ov.get("new_today", 0)), ""],
                 ["Bugun faol", _money(ov.get("active_today", 0)), ""],
                 ["So'nggi 24 soatda faol", _money(ov.get("active_24h", 0)), ""],
                 ["Hafta davomida faol", _money(ov.get("active_week", 0)), ""],
                 ["Jami ishlar", _money(ov.get("works", 0)), ""],
                 ["Bugungi ishlar", _money(ov.get("works_today", 0)), ""],
                 ["Haftalik ishlar", _money(ov.get("works_week", 0)), ""]]
        S.append(table(orows, W))
        if ov.get("kinds"):
            S.append(Paragraph("Ish turlari (butun vaqt)", H2))
            S.append(table([["Turi", "Soni", ""]] + [[esc(_kind_label(k)), _money(n), ""] for k, n in ov["kinds"][:12]], W))
        if ov.get("top_users"):
            S.append(Paragraph("Eng faol foydalanuvchilar (butun vaqt)", H2))
            S.append(table([["Foydalanuvchi", "Ishlar", ""]] + [[esc(n), str(c), ""] for n, c in ov["top_users"]], W))
    S.append(Spacer(1, 8))
    if pending:
        S.append(Paragraph("Kutilayotgan to'lovlar: %d ta" % pending, NOTE))
    since = cur.get("ledger_since")
    S.append(Paragraph(("Pul hisoboti %s dan yuritiladi." % since[:10]) if since else
                       "Pul hisoboti hozirgina yoqildi.", NOTE))
    if cur.get("own_log"):
        S.append(Paragraph("Davrlar bo'yicha foydalanuvchi/ish soni %s dan yuritiladi (bot bazasiga ulanib bo'lmadi)." %
                           (str(cur["log_since"])[:10] if cur.get("log_since") else "hozirgi paytdan"), NOTE))
    if partial:
        S.append(Paragraph("Davr hali tugamagan: hozirgacha bo'lgan natija.", NOTE))
    doc.build(S)
    return path


def build_pdf(title, start, end, pstart, pend, partial=False, with_pending=True):
    import tempfile
    cur = collect(start, end)
    prev = collect(pstart, pend) if pend > pstart else {}
    fd, path = tempfile.mkstemp(prefix="hisobot_", suffix=".pdf")
    os.close(fd)
    return make_pdf(title, start, end, cur, prev, _pending_count() if with_pending else None, partial, path)


PERIODS = [("kun", "Bugun"), ("kecha", "Kecha"), ("hafta", "Shu hafta"), ("oy", "Shu oy"),
           ("yil", "Shu yil"), ("hammasi", "Butun vaqt")]


def menu_markup():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    rows = [[InlineKeyboardButton(PERIODS[i][1], callback_data="rep:" + PERIODS[i][0]),
             InlineKeyboardButton(PERIODS[i + 1][1], callback_data="rep:" + PERIODS[i + 1][0])]
            for i in range(0, len(PERIODS), 2)]
    return InlineKeyboardMarkup(rows)


MENU_TEXT = "📊 <b>Hisobot</b>\nQaysi davr uchun PDF hisobot kerak?"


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
            text = "⚠️ Hisobot v3 xatosi: %s: %s" % (type(exc).__name__, html.escape(str(exc)[:900]))
        for i in range(0, len(text), 3900):
            await update.message.reply_text(text[i:i + 3900], parse_mode="HTML")
        raise ApplicationHandlerStop

    from telegram.ext import CallbackQueryHandler

    async def hisobot_menu(update, context):
        if update.effective_user.id != B._admin_id():
            return
        await update.message.reply_text(MENU_TEXT, parse_mode="HTML", reply_markup=menu_markup())
        raise ApplicationHandlerStop

    async def rep_cb(update, context):
        q = update.callback_query
        if update.effective_user.id != B._admin_id():
            await q.answer("Bu faqat admin uchun", show_alert=True)
            raise ApplicationHandlerStop
        word = (q.data or "rep:menu").split(":", 1)[1]
        if word == "menu":
            await q.answer()
            await q.message.reply_text(MENU_TEXT, parse_mode="HTML", reply_markup=menu_markup())
            raise ApplicationHandlerStop
        await q.answer("PDF tayyorlanmoqda...")
        now = dt.datetime.now(TZ)
        title, s, e, ps, pe = period_to_date(word, now)
        path = None
        try:
            path = await asyncio.to_thread(build_pdf, title, s, e, ps, pe, e > now, True)
            name = "Hisobot_%s_%s.pdf" % (word, now.strftime("%Y%m%d_%H%M"))
            with open(path, "rb") as fh:
                await context.bot.send_document(chat_id=q.message.chat_id, document=fh, filename=name,
                                                caption="📊 " + title)
        except Exception as exc:  # noqa: BLE001
            log.exception("PDF hisobot xatosi")
            await q.message.reply_text("⚠️ Hisobot PDF xatosi: %s: %s" % (type(exc).__name__, str(exc)[:600]))
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        raise ApplicationHandlerStop

    async def hisobot_pdf(update, context):
        """/hisobot [kun|kecha|hafta|oy|yil|hammasi] - argument bo'lsa darrov PDF, bo'lmasa menyu."""
        if update.effective_user.id != B._admin_id():
            return
        if not context.args:
            return await hisobot_menu(update, context)
        word = context.args[0].lower()
        now = dt.datetime.now(TZ)
        title, s, e, ps, pe = period_to_date(word, now)
        path = None
        try:
            path = await asyncio.to_thread(build_pdf, title, s, e, ps, pe, e > now, True)
            with open(path, "rb") as fh:
                await update.message.reply_document(document=fh, filename="Hisobot_%s.pdf" % word,
                                                    caption="📊 " + title)
        except Exception as exc:  # noqa: BLE001
            log.exception("PDF hisobot xatosi")
            await update.message.reply_text("⚠️ Hisobot PDF xatosi: %s: %s" % (type(exc).__name__, str(exc)[:600]))
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        raise ApplicationHandlerStop

    # o'z jurnalimiz: yangi foydalanuvchi va ishlar (bot bazasi sxemasiga bog'liq emas)
    try:
        st = B.storage
        o_add, o_log = st.add_user, st.log_work

        @functools.wraps(o_add)
        def w_add(user_id, username=None, full_name=None, *a, **k):
            res = o_add(user_id, username, full_name, *a, **k)
            try:
                if res:
                    with _state["lock"], _conn() as c:
                        c.execute("INSERT OR IGNORE INTO ev_users (user_id, username, full_name, ts) VALUES (?,?,?,?)",
                                  (user_id, username or "", full_name or "", _now_sql()))
            except Exception:  # noqa: BLE001
                log.warning("ev_users yozilmadi", exc_info=True)
            return res

        @functools.wraps(o_log)
        def w_log(user_id, kind, topic="", *a, **k):
            res = o_log(user_id, kind, topic, *a, **k)
            try:
                with _state["lock"], _conn() as c:
                    c.execute("INSERT INTO ev_works (ts, user_id, kind, topic) VALUES (?,?,?,?)",
                              (_now_sql(), user_id, kind, str(topic or "")[:200]))
            except Exception:  # noqa: BLE001
                log.warning("ev_works yozilmadi", exc_info=True)
            return res
        st.add_user, st.log_work = w_add, w_log
    except Exception:  # noqa: BLE001
        log.warning("Jurnal kuzatuvchisini ulab bo'lmadi", exc_info=True)

    application.add_handler(CommandHandler("hisobot", hisobot_pdf), group=-3)
    application.add_handler(CallbackQueryHandler(rep_cb, pattern="^rep:"), group=-3)
    if os.environ.get("REPORT_AUTO", "0") == "1":      # avtomatik matnli hisobotlar (standart: o'chiq)
        application.create_task(_loop())
    _state["installed"] = True
    log.info("Admin hisobotlari yoqildi")
