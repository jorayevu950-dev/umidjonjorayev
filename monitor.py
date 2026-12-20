# -*- coding: utf-8 -*-
"""Xatolar nazorati va holat hisoboti (faqat admin uchun).

1) Xato ogohlantirish: botda ERROR darajasidagi xato bo'lsa, adminga qisqa xabar boradi
   (bir xil xato 10 daqiqada bir marta, soatiga ko'pi bilan 8 ta).
2) Sayt buyurtmalarini kuzatish (Supabase): muvaffaqiyatsiz tugagan va qotib qolgan ishlar haqida
   har 5 daqiqada tekshirib, adminga xabar beradi.
3) /holat: hozirgi holat — bugungi daromad, xatolar, qotgan ishlar, eng ko'p buyurtma qilingan xizmatlar.
"""
import asyncio
import datetime as dt
import html
import logging
import threading
import time

log = logging.getLogger("monitor")

TRANSIENT = ("networkerror", "readerror", "connecterror", "timedout", "remoteprotocolerror", "readtimeout", "connecttimeout", "connection reset", "server disconnected", "broken pipe", "brokenpipe", "connectionreset", "connectionabort")
COOLDOWN = 600                  # bir xil xato uchun sekund
HOURLY_MAX = 8
STUCK_WORKING_MIN = 30
STUCK_PENDING_MIN = 15
CHECK_EVERY = 300

_st = {"app": None, "loop": None, "admin": None, "seen": {}, "hour": [], "notified": set(), "boot": time.time()}
_lock = threading.Lock()


def _money(n):
    try:
        return "{:,}".format(int(n)).replace(",", " ")
    except Exception:  # noqa: BLE001
        return str(n)


class _AlertHandler(logging.Handler):
    """ERROR va undan yuqori darajadagi yozuvlarni adminga yuboradi."""

    def emit(self, record):
        try:
            if record.levelno < logging.ERROR or record.name.startswith(("monitor", "httpx", "telegram.ext.Updater")):
                return
            msg = record.getMessage()
            exc = ""
            if record.exc_info and record.exc_info[1] is not None:
                exc = "%s: %s" % (type(record.exc_info[1]).__name__, str(record.exc_info[1])[:300])
            key = (record.name, msg[:120], exc[:80])
            now = time.time()
            low = (msg + " " + exc).lower()
            if any(w in low for w in TRANSIENT):          # Telegram bilan qisqa uzilishlar: faqat ko'p takrorlansa xabar beramiz
                with _lock:
                    _st["net"] = [t for t in _st.get("net", []) if now - t < 600] + [now]
                    if len(_st["net"]) < 8 or now - _st.get("net_alert", 0) < 1800:
                        return
                    _st["net_alert"] = now
                    n = len(_st["net"])
                _push("\u26a0\ufe0f <b>Telegram bilan ulanish tez-tez uziladi</b>\n10 daqiqada %d marta. Agar bot javob bermasa, Railway'da Redeploy qiling." % n)
                return
            with _lock:
                if now - _st["boot"] < 60:                     # ishga tushish paytidagi shovqin
                    return
                if now - _st["seen"].get(key, 0) < COOLDOWN:
                    return
                _st["seen"][key] = now
                _st["hour"] = [t for t in _st["hour"] if now - t < 3600]
                if len(_st["hour"]) >= HOURLY_MAX:
                    return
                _st["hour"].append(now)
                if len(_st["seen"]) > 500:
                    _st["seen"] = {k: v for k, v in _st["seen"].items() if now - v < COOLDOWN}
            text = "\u26a0\ufe0f <b>Botda xato</b>\n<code>%s</code>\n%s%s" % (
                html.escape(record.name), html.escape(msg[:500]),
                ("\n<i>%s</i>" % html.escape(exc)) if exc else "")
            _push(text)
        except Exception:  # noqa: BLE001
            pass


def _push(text):
    app, loop, admin = _st["app"], _st["loop"], _st["admin"]
    if not (app and loop and admin and loop.is_running()):
        return
    coro = app.bot.send_message(chat_id=admin, text=text[:3900], parse_mode="HTML")
    try:
        asyncio.run_coroutine_threadsafe(coro, loop)
    except Exception:  # noqa: BLE001
        coro.close()


def _since(minutes):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _jobs_state(hours=24):
    """Saytdagi buyurtmalar: muvaffaqiyatsiz, qotgan va jami. Supabase bo'lmasa None."""
    import sitebridge as sbr
    if not sbr.enabled():
        return None
    since = _since(hours * 60)
    rows = sbr.rest("optimus_jobs", "GET",
                    "?created_at=gte.%s&select=id,kind,status,error,created_at,started_at,finished_at,telegram_id&order=created_at.desc&limit=2000"
                    % since) or []
    now = dt.datetime.now(dt.timezone.utc)

    def age_min(ts):
        try:
            return (now - dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))).total_seconds() / 60
        except Exception:  # noqa: BLE001
            return 0
    failed = [r for r in rows if r.get("status") == "failed"]
    stuck = [r for r in rows if (r.get("status") == "working" and age_min(r.get("started_at") or r.get("created_at")) > STUCK_WORKING_MIN)
             or (r.get("status") == "pending" and age_min(r.get("created_at")) > STUCK_PENDING_MIN)]
    return {"rows": rows, "failed": failed, "stuck": stuck}


def _kinds(rows, n=5):
    d = {}
    for r in rows:
        k = str(r.get("kind") or "?")
        d[k] = d.get(k, 0) + 1
    return sorted(d.items(), key=lambda x: -x[1])[:n]


def status_text():
    lines = ["\U0001f4ca <b>Holat</b> \u2014 %s" % dt.datetime.now(dt.timezone(dt.timedelta(hours=5))).strftime("%d.%m.%Y %H:%M")]
    try:
        import reports
        now = dt.datetime.now(reports.TZ)
        c = reports.collect(reports._midnight(now.date()), now + dt.timedelta(minutes=1))
        lines += ["", "<b>Bugun</b>",
                  "Yangi foydalanuvchi: %s" % c.get("new_users", 0),
                  "Bajarilgan ish: %s (faol: %s)" % (c.get("works", 0), c.get("active_users", 0)),
                  "Sotuv: %s so'm | To'ldirish: %s so'm" % (_money(c.get("sales", 0)), _money(c.get("topup", 0))),
                  "Qaytarilgan: %s so'm | Sof tushum: %s so'm" % (_money(c.get("refund", 0)), _money(c.get("revenue", 0)))]
        kinds = c.get("kinds") or []
        if kinds:
            lines.append("Eng ko'p: " + ", ".join("%s \u2014 %s" % (html.escape(str(k)), n) for k, n in kinds[:5]))
    except Exception:  # noqa: BLE001
        log.warning("Holat: kunlik ko'rsatkichlar olinmadi", exc_info=True)
        lines.append("\nBugungi ko'rsatkichlarni olib bo'lmadi.")
    try:
        js = _jobs_state(24)
        if js is None:
            lines.append("\nSayt buyurtmalari: ulanmagan.")
        else:
            lines += ["", "<b>Sayt buyurtmalari (24 soat)</b>",
                      "Jami: %d | Xato bilan tugagan: %d | Qotib qolgan: %d" % (len(js["rows"]), len(js["failed"]), len(js["stuck"]))]
            if js["failed"]:
                lines.append("Xato turlari: " + ", ".join("%s \u2014 %s" % (html.escape(k), n) for k, n in _kinds(js["failed"])))
                for r in js["failed"][:3]:
                    lines.append("\u2022 %s: %s" % (html.escape(str(r.get("kind"))), html.escape(str(r.get("error") or "")[:120])))
            if js["stuck"]:
                lines.append("Qotganlar: " + ", ".join("%s \u2014 %s" % (html.escape(k), n) for k, n in _kinds(js["stuck"])))
    except Exception:  # noqa: BLE001
        log.warning("Holat: sayt buyurtmalari olinmadi", exc_info=True)
        lines.append("\nSayt buyurtmalarini olib bo'lmadi.")
    with _lock:
        n = sum(1 for t in _st["hour"] if time.time() - t < 3600)
    lines.append("\nOxirgi soatdagi xato ogohlantirishlari: %d" % n)
    return "\n".join(lines)


async def _tools_check():
    """Serverda kerakli dasturlar bormi (fayl vositalari uchun) - yo'q bo'lsa adminga bir marta aytadi."""
    import shutil
    await asyncio.sleep(75)
    miss = []
    if not (shutil.which("soffice") or shutil.which("libreoffice")):
        miss.append("LibreOffice (Fayl konvertor, PDF vositalari, PDF shrifti ishlamaydi)")
    if not shutil.which("pdftoppm"):
        miss.append("poppler-utils (PDF rasmga/matnga o'tkazish ishlamaydi)")
    if miss:
        _push("\u26a0\ufe0f <b>Serverda dastur yo'q</b>\n" + "\n".join("\u2022 " + html.escape(x) for x in miss)
              + "\nRailway Variables'ga RAILPACK_DEPLOY_APT_PACKAGES va NIXPACKS_APT_PKGS qo'shing.")


async def _watch():
    _st["loop"] = asyncio.get_running_loop()
    await asyncio.sleep(120)
    while True:
        try:
            js = await asyncio.to_thread(_jobs_state, 1)
            if js:
                new = [r for r in js["failed"] + js["stuck"] if r.get("id") not in _st["notified"]]
                if new:
                    for r in new:
                        _st["notified"].add(r.get("id"))
                    if len(_st["notified"]) > 3000:
                        _st["notified"] = set(r.get("id") for r in js["rows"])
                    f = [r for r in new if r.get("status") == "failed"]
                    s = [r for r in new if r.get("status") != "failed"]
                    parts = ["\u26a0\ufe0f <b>Sayt buyurtmalarida muammo</b>"]
                    if f:
                        parts.append("Xato bilan tugagan: %d (%s)" % (len(f), ", ".join("%s \u2014 %s" % (html.escape(k), n) for k, n in _kinds(f))))
                        parts.append("Oxirgi xato: " + html.escape(str(f[0].get("error") or "")[:200]))
                        parts.append("Pul avtomatik qaytariladi (sayt hisobi).")
                    if s:
                        parts.append("Qotib qolgan: %d (%s)" % (len(s), ", ".join("%s \u2014 %s" % (html.escape(k), n) for k, n in _kinds(s))))
                    _push("\n".join(parts))
        except Exception:  # noqa: BLE001
            log.warning("Buyurtmalar nazorati xatosi", exc_info=True)
        await asyncio.sleep(CHECK_EVERY)


def install(application, helpers):
    from telegram import Update  # noqa: F401
    from telegram.ext import CommandHandler, ApplicationHandlerStop

    admin_fn = helpers.get("admin_id")
    _st["app"] = application
    _st["admin"] = admin_fn() if callable(admin_fn) else None
    try:
        _st["loop"] = asyncio.get_running_loop()
    except RuntimeError:
        _st["loop"] = None

    async def cmd_holat(update, context):
        uid = update.effective_user.id if update.effective_user else 0
        if not uid or uid != (admin_fn() if callable(admin_fn) else None):
            return
        text = await asyncio.to_thread(status_text)
        await update.effective_message.reply_text(text[:4000], parse_mode="HTML")
        raise ApplicationHandlerStop

    application.add_handler(CommandHandler("holat", cmd_holat), group=-26)
    root = logging.getLogger()
    if not any(isinstance(h, _AlertHandler) for h in root.handlers):
        h = _AlertHandler(level=logging.ERROR)
        root.addHandler(h)
    application.create_task(_watch())
    application.create_task(_tools_check())
    log.info("Xatolar nazorati yoqildi (/holat)")
