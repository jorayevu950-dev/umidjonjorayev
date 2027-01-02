# -*- coding: utf-8 -*-
"""
MaximusX sayti bilan ulanish (bot ichida ishlaydi).

 - Saytdan kelgan buyurtmalarni (optimus_jobs, status=pending) oladi, BOT BALANSIDAN pul yechadi
   (payments.reserve/settle), faylni yaratadi, Supabase Storage ga yuklaydi, foydalanuvchiga ham yuboradi.
 - Balans yetmasa buyurtma "need_payment" holatiga o'tadi va foydalanuvchiga Telegramda xabar boradi.
 - Saytga kirish: /start login_123456 -> "Ha, men kirmoqchiman" tugmasi -> kod tasdiqlanadi.
 - Foydalanuvchilar, ishlar, to'lovlar va balans saytga yoziladi.

Railway Variables: SUPABASE_URL, SUPABASE_KEY (service_role), ixtiyoriy SITE_JOBS_PARALLEL (standart 2).
SUPABASE_URL/KEY bo'lmasa modul jim o'chiq turadi (bot odatdagidek ishlayveradi).
"""
import asyncio
import datetime
import json
import logging
import os
import hashlib
import re
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("sitebridge")

SUPABASE_URL = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY") or ""
POLL_SECONDS = 5
PARALLEL = max(1, int(os.environ.get("SITE_JOBS_PARALLEL") or 2))
JOB_TIMEOUT = 480           # bitta ish uchun eng ko'p vaqt (soniya)
STUCK_MINUTES = 25
_LOOP = {}

_cfg = {"today_count": None, "daily_limit": 0, "generate": None, "is_free": None, "paid_kinds": (), "price_for": None,
        "active_orders": None, "send_file": None, "send_text": None, "notify_admin": None,
        "log_work": None}
_inflight = set()
_lock = threading.Lock()

DOC_KINDS = {"referat", "mustaqil", "amaliy", "tezis", "maqola", "konspekt"}
CUSTOM_KINDS = {"misol", "kurs", "test"}      # narxi/hajmi oldindan hisoblanadigan xizmatlar (quote)
KIND_TIMEOUT = {"kurs": 1800, "misol": 420, "test": 300}
SLIDE_KINDS = {"prezentatsiya"}


def enabled():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def configure(**kw):
    """bot.py chaqiradi: generate(kind, topic, info, size, lang)->(path, note), solve(subject, text, lang)->str, ..."""
    _cfg.update(kw)


# ---------------------------------------------------------------------------
# Supabase REST / Storage (faqat standart kutubxona)
# ---------------------------------------------------------------------------
def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _ago(minutes=0, hours=0):
    return (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(minutes=minutes, hours=hours)).isoformat()


def _q(v):
    return urllib.parse.quote(str(v), safe="")


def _call(method, url, body=None, headers=None, raw=None, timeout=30):
    h = {"apikey": SUPABASE_KEY, "Authorization": "Bearer " + SUPABASE_KEY}
    h.update(headers or {})
    data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
    if body is not None:
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError("Supabase %s %s: %s" % (exc.code, url.split("/v1/")[-1][:60], detail))
    return json.loads(text) if text.strip() else None


def rest(table, method="GET", query="", body=None, prefer="return=representation"):
    return _call(method, "%s/rest/v1/%s%s" % (SUPABASE_URL, table, query), body=body,
                 headers={"Prefer": prefer})


def upload(key, data, content_type):
    path = "/".join(_q(p) for p in key.split("/"))
    _call("POST", "%s/storage/v1/object/job-files/%s" % (SUPABASE_URL, path), raw=data,
          headers={"Content-Type": content_type, "x-upsert": "true"}, timeout=120)


# ---------------------------------------------------------------------------
# Foydalanuvchi, ish, to'lov, balans -> sayt
# ---------------------------------------------------------------------------
def _upsert_user(uid, username=None, first_name=None, balance=None):
    row = {"telegram_id": int(uid), "last_seen": _now()}
    if username is not None:
        row["username"] = username or None
    if first_name is not None:
        row["first_name"] = first_name or None
    if balance is not None:
        row["balance"] = int(balance)
    rest("optimus_users", "POST", "?on_conflict=telegram_id", row,
         prefer="return=minimal,resolution=merge-duplicates")


def _safe(fn):
    def run(*a, **kw):
        if not enabled():
            return None
        try:
            return fn(*a, **kw)
        except Exception as exc:  # noqa: BLE001
            log.warning("Sayt sinxroni xatosi (%s): %s", fn.__name__, exc)
            return None
    run.__name__ = fn.__name__
    return run


@_safe
def push_user(uid, username=None, first_name=None, balance=None):
    _upsert_user(uid, username, first_name, balance)


@_safe
def push_work(uid, kind, topic, size=None, file_name=None, status="done"):
    if file_name:      # bir xil ish ikki marta yozilmasin (eski sync.py ham yozishi mumkin)
        dup = rest("optimus_works", "GET", "?telegram_id=eq.%d&file_name=eq.%s&select=id&limit=1" % (int(uid), _q(file_name)))
        if dup:
            return
    rest("optimus_works", "POST", "", {
        "telegram_id": int(uid), "kind": kind, "topic": str(topic)[:300],
        "size": str(size) if size is not None else None, "status": status, "file_name": file_name},
        prefer="return=minimal")


@_safe
def push_payment(ext_id, uid, amount, status, method="card", proof=None):
    """status: pending | approved | rejected."""
    rest("optimus_payments", "POST", "?on_conflict=ext_id", {
        "ext_id": str(ext_id), "telegram_id": int(uid), "amount": int(amount),
        "method": method, "status": status, "proof": proof},
        prefer="return=minimal,resolution=merge-duplicates")


def spawn(fn, *args):
    """Sinxron push funksiyasini botni to'xtatmay fonda ishga tushiradi."""
    if not enabled():
        return
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(asyncio.to_thread(fn, *args))
    except RuntimeError:
        threading.Thread(target=fn, args=args, daemon=True).start()


# ---------------------------------------------------------------------------
# Saytga kirish: /start login_123456
# ---------------------------------------------------------------------------
def login_text(code):
    return ("\U0001f510 <b>Saytga kirish so'rovi</b>\n\nKod: <code>%s</code>\n\n"
            "Faqat o'zingiz saytda «Kirish kodini olish» tugmasini bosgan bo'lsangiz tasdiqlang. "
            "Boshqa odam yuborgan bo'lsa — «Yo'q» ni bosing." % code)


@_safe
def confirm_login(code, uid, username, first_name):
    """True - tasdiqlandi; False - kod topilmadi/eskirgan."""
    rows = rest("optimus_auth_codes", "GET",
                "?code=eq.%s&status=eq.pending&expires_at=gt.%s&select=code" % (_q(code), _q(_now())))
    if not rows:
        return False
    done = rest("optimus_auth_codes", "PATCH", "?code=eq.%s&status=eq.pending" % _q(code),
                {"status": "confirmed", "telegram_id": int(uid)})
    if not done:
        return False
    _upsert_user(uid, username or "", first_name or "")
    return True


@_safe
def make_login_link(uid, username, first_name):
    """Botdan to'g'ridan-to'g'ri kirish: bir martalik (5 daqiqa) kod+poll -> '#in=KOD.POLL' bo'lagi."""
    poll = secrets.token_hex(24)
    for _ in range(8):
        code = str(secrets.randbelow(900000) + 100000)
        try:
            rest("optimus_auth_codes", "POST", "", {
                "code": code, "status": "confirmed", "telegram_id": int(uid),
                "poll_hash": hashlib.sha256(poll.encode()).hexdigest(),
                "expires_at": (datetime.datetime.now(datetime.timezone.utc)
                               + datetime.timedelta(minutes=5)).isoformat()})
        except RuntimeError as exc:
            if "409" in str(exc):
                continue
            raise
        _upsert_user(uid, username or "", first_name or "")
        return "%s.%s" % (code, poll)
    return None


# ---------------------------------------------------------------------------
# Buyurtmalarni bajaruvchi
# ---------------------------------------------------------------------------
def _info(meta):
    meta = meta or {}
    out = {}
    if meta.get("student_name"):
        out["fish"] = meta["student_name"]
    if meta.get("group_name"):
        out["guruh"] = meta["group_name"]
    if meta.get("subject"):
        out["fan"] = meta["subject"]
    if meta.get("theme"):
        out["theme"] = str(meta["theme"])
    if meta.get("paper"):
        out["paper"] = str(meta["paper"])
    out["_meta"] = meta
    return out


def _set(job_id, **fields):
    rest("optimus_jobs", "PATCH", "?id=eq.%s" % _q(job_id), fields, prefer="return=minimal")


def _claim(job_id):
    rows = rest("optimus_jobs", "PATCH", "?id=eq.%s&status=eq.pending" % _q(job_id),
                {"status": "working", "started_at": _now(), "error": None})
    return (rows or [None])[0]


def _money(n):
    return "{:,}".format(int(n)).replace(",", " ")


async def _say(uid, text):
    fn = _cfg.get("send_text")
    if fn:
        try:
            await fn(uid, text)
        except Exception:  # noqa: BLE001
            log.warning("Foydalanuvchiga xabar yuborilmadi: %s", uid)


async def _process(job):
    jid = job["id"]
    row = await asyncio.to_thread(_claim, jid)
    if not row:
        return                                   # boshqa nusxa oldi yoki holat o'zgargan
    job = row
    uid = int(job["telegram_id"])
    kind = str(job.get("kind") or "")
    topic = str(job.get("topic") or "")
    lang = job.get("lang") if job.get("lang") in ("uz", "ru") else "uz"
    info = _info(job.get("meta"))
    bot_kind = kind
    is_xz = kind.startswith("xz_")
    if kind not in DOC_KINDS and kind not in SLIDE_KINDS and kind not in CUSTOM_KINDS and not is_xz:
        await asyncio.to_thread(_set, jid, status="failed", finished_at=_now(),
                                error="Bu xizmat saytda mavjud emas. Botdan foydalaning.")
        return
    is_kons = bot_kind == "konspekt"
    is_custom = bot_kind in CUSTOM_KINDS or is_xz
    kto = (int(_cfg["xz_timeout"](bot_kind[3:])) + 120) if (is_xz and _cfg.get("xz_timeout")) else KIND_TIMEOUT.get(bot_kind, 420)
    paid = is_kons or is_custom or bot_kind in set(_cfg.get("paid_kinds") or ())
    free = bool(_cfg["is_free"](uid)) if _cfg.get("is_free") else False
    try:
        size = int(job.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if is_custom:
        size = max(1, size or 1)
    elif is_kons:
        size = max(1, min(1000, size or 3))
    elif paid:
        size = max(10, min(30, size or 10))      # botdagi pullik ishlar 10–30
    order = ""
    price = 0
    delivered = 0
    path = None
    # Bepul turlar (referat, amaliy, tezis...): botdagi kabi kunlik limit
    if not paid and not free and _cfg.get("today_count") and _cfg.get("daily_limit"):
        try:
            used = int(await asyncio.to_thread(_cfg["today_count"], uid))
        except Exception:  # noqa: BLE001
            used = 0
        if used >= int(_cfg["daily_limit"]):
            msg = "Bugungi bepul limit tugadi (%d ta). Ertaga urinib ko'ring yoki pullik xizmatdan foydalaning." % int(_cfg["daily_limit"])
            await asyncio.to_thread(_set, jid, status="failed", finished_at=_now(), error=msg)
            _inflight.discard(jid)
            return
    try:
        if is_custom:
            if not _cfg.get("quote"):
                raise RuntimeError("quote hook yo'q")
            price_c, state = await asyncio.wait_for(
                asyncio.to_thread(_cfg["quote"], bot_kind, topic, info, lang), kto)
            info["_state"] = state
            paid = int(price_c or 0) > 0
        if paid and not free:
            if is_custom:
                price = int(price_c)
            else:
                price = (int(_cfg["konspekt_price"](size) if callable(_cfg["konspekt_price"]) else _cfg["konspekt_price"])
                         if is_kons and _cfg.get("konspekt_price") else int(_cfg["price_for"](size)))
            order = _cfg["reserve"](uid, price, 1)
            if order is None:
                try:
                    bal = int(_cfg["get_balance"](uid))
                except Exception:  # noqa: BLE001
                    bal = 0
                msg = ("Balans yetarli emas: kerak %s so'm, balansda %s so'm. Botda «💰 Balansim» orqali "
                       "to'ldiring, so'ng «Qayta urinish» ni bosing." % (_money(price), _money(bal)))
                await asyncio.to_thread(_set, jid, status="need_payment", price=price, error=msg,
                                        size=size, finished_at=_now())
                await _say(uid, "\U0001f4b3 Saytdagi buyurtmangiz uchun balans yetarli emas.\n"
                                "Kerak: %s so'm, balansda: %s so'm.\nBotda «💰 Balansim» → «Hisobni to'ldirish» "
                                "orqali to'ldiring, keyin saytda «Qayta urinish» ni bosing." % (_money(price), _money(bal)))
                return
            if _cfg.get("active_orders") is not None and order:
                _cfg["active_orders"].add(order)
            try:
                await asyncio.to_thread(sync_balance_of, uid)      # sayt balansi darhol kamaysin
            except Exception:  # noqa: BLE001
                pass
        await asyncio.to_thread(_set, jid, price=price, order_id=order or None, size=size)

        path, _note = await asyncio.wait_for(
            asyncio.to_thread(_cfg["generate"], bot_kind, topic, info, size, lang),
            kto if is_xz else (900 + size * 8 if is_kons else KIND_TIMEOUT.get(bot_kind, JOB_TIMEOUT)))
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(path))[:80] or "ish"
        ctype = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if name.lower().endswith(".xlsx") else
                 "application/octet-stream" if name.lower().endswith((".dxf", ".drawio")) else
                 "application/zip" if name.lower().endswith(".zip") else
                 "application/pdf" if name.lower().endswith(".pdf") else
                 "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                 if name.lower().endswith(".pptx") else
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        with open(path, "rb") as f:
            data = f.read()
        await asyncio.to_thread(upload, "jobs/%s/%s" % (jid, name), data, ctype)
        extra = [x for x in (info.get("_parts") or []) if x and os.path.exists(x)]
        names = [name]
        for xp in extra:                      # katta konspekt: bir nechta PDF bo'lagi
            xn = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(xp))[:80]
            with open(xp, "rb") as xf:
                await asyncio.to_thread(upload, "jobs/%s/%s" % (jid, xn), xf.read(), "application/pdf")
            names.append(xn)
        upd = dict(status="done", file_name=name, finished_at=_now())
        if len(names) > 1:
            m_ = dict(job.get("meta") or {})
            m_["parts"] = names
            upd["meta"] = m_
        await asyncio.to_thread(lambda: _set(jid, **upd))
        delivered = 1
        fn = _cfg.get("send_file")
        if fn:
            try:
                for i_, pp in enumerate([path] + extra, 1):
                    await fn(uid, pp, "✅ Saytdan buyurtma qilgan ishingiz tayyor: %s%s" % (
                        topic[:100], (" (%d/%d qism)" % (i_, len(extra) + 1)) if extra else ""))
            except Exception:  # noqa: BLE001
                log.info("Faylni Telegramga yuborib bo'lmadi (sayt orqali yuklab olinadi)")
        if _cfg.get("log_work"):
            try:
                _cfg["log_work"](uid, bot_kind, topic, size, os.path.basename(path))
            except Exception:  # noqa: BLE001
                log.warning("Ish tarixiga yozilmadi", exc_info=True)
    except asyncio.TimeoutError:
        log.warning("Sayt buyurtmasi vaqtida tugamadi: %s", jid)
        await asyncio.to_thread(_set, jid, status="failed", finished_at=_now(),
                                error="Vaqt tugadi. Pul qaytarildi, qayta urinib ko'ring.")
        await _admin(jid, "vaqt tugadi")
        if order:
            await _say(uid, "❌ Saytdan buyurtma qilgan ishingiz vaqtida tayyor bo'lmadi: %s\n💰 %s so'm balansingizga qaytariladi. Saytda «Qayta urinish» ni bosing." % (topic[:80], _money(price)))
    except Exception as exc:  # noqa: BLE001
        log.exception("Sayt buyurtmasi bajarilmadi: %s", jid)
        try:
            await asyncio.to_thread(_set, jid, status="failed", finished_at=_now(),
                                    error="Tayyorlab bo'lmadi. Pul qaytarildi, qayta urinib ko'ring.")
        except Exception:  # noqa: BLE001
            log.warning("Xato holatini yozib bo'lmadi")
        await _admin(jid, "%s: %s" % (exc.__class__.__name__, str(exc)[:200]))
        if order:
            await _say(uid, "❌ Saytdan buyurtma qilgan ishingiz tayyorlanmadi: %s\n💰 %s so'm balansingizga qaytariladi. Saytda «Qayta urinish» ni bosing." % (topic[:80], _money(price)))
    finally:
        if order:
            if _cfg.get("active_orders") is not None:
                _cfg["active_orders"].discard(order)
            try:
                _cfg["settle"](order, delivered)
            except Exception:  # noqa: BLE001
                log.exception("Hisob-kitob xatosi: %s", order)
        for pp in [path] + list(info.get("_parts") or []):
            if pp and os.path.exists(pp):
                try:
                    os.remove(pp)
                except OSError:
                    pass
        _inflight.discard(jid)
        try:
            await asyncio.to_thread(sync_balance_of, uid)
        except Exception:  # noqa: BLE001
            pass


async def _admin(jid, why):
    fn = _cfg.get("notify_admin")
    if fn:
        try:
            await fn("⚠️ Sayt buyurtmasi bajarilmadi: <code>%s</code>\n%s" % (jid, why))
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Balans sinxroni va tozalash
# ---------------------------------------------------------------------------
@_safe
def sync_balance_of(uid):
    bal = int(_cfg["get_balance"](uid))
    rest("optimus_users", "PATCH", "?telegram_id=eq.%d" % int(uid), {"balance": bal}, prefer="return=minimal")


@_safe
def sync_all_balances():
    rows = rest("optimus_users", "GET", "?select=telegram_id,balance&limit=1000") or []
    for r in rows:
        try:
            bal = int(_cfg["get_balance"](int(r["telegram_id"])))
        except Exception:  # noqa: BLE001
            continue
        if bal != int(r.get("balance") or 0):
            rest("optimus_users", "PATCH", "?telegram_id=eq.%d" % int(r["telegram_id"]),
                 {"balance": bal}, prefer="return=minimal")


@_safe
def housekeeping():
    rest("optimus_auth_codes", "DELETE", "?expires_at=lt.%s" % _q(_ago(hours=1)), prefer="return=minimal")
    stuck = rest("optimus_jobs", "GET",
                 "?status=eq.working&started_at=lt.%s&select=id,telegram_id,order_id,topic" % _q(_ago(minutes=STUCK_MINUTES))) or []
    for r in stuck:
        if r["id"] not in _inflight:
            back = 0
            oid = r.get("order_id")
            if oid and _cfg.get("settle"):
                try:
                    back = int(_cfg["settle"](oid, 0) or 0)      # faqat 'held' bo'lsa qaytaradi (ikki marta emas)
                    if _cfg.get("active_orders") is not None:
                        _cfg["active_orders"].discard(oid)
                except Exception:  # noqa: BLE001
                    log.warning("Qotgan ish pulini qaytarib bo'lmadi: %s", oid, exc_info=True)
            _set(r["id"], status="failed", finished_at=_now(),
                 error="Ish to'xtab qoldi. Pul balansga qaytarildi, qayta urinib ko'ring." if back else
                       "Ish to'xtab qoldi. Qayta urinib ko'ring.")
            if back and r.get("telegram_id"):
                try:
                    fut = asyncio.run_coroutine_threadsafe(
                        _say(int(r["telegram_id"]), "❌ Saytdan buyurtma qilgan ishingiz to'xtab qoldi: %s\n💰 %s so'm balansingizga qaytarildi. Saytda «Qayta urinish» ni bosing." % (str(r.get("topic") or "")[:80], _money(back))),
                        _LOOP["l"]) if _LOOP.get("l") else None
                except Exception:  # noqa: BLE001
                    pass


@_safe
def _reset_working_on_start():
    """Bot qayta ishga tushganda yarim qolgan ishlar qayta navbatga qo'yiladi (pul payments.recover_orders bilan qaytadi)."""
    rest("optimus_jobs", "PATCH", "?status=eq.working", {"status": "pending", "order_id": None},
         prefer="return=minimal")


@_safe
def _fetch_pending():
    return rest("optimus_jobs", "GET", "?status=eq.pending&select=id&order=created_at.asc&limit=10") or []


async def worker():
    _LOOP["l"] = asyncio.get_running_loop()
    if not enabled():
        log.info("Sayt ulanishi o'chiq (SUPABASE_URL/SUPABASE_KEY yo'q)")
        return
    if not (_cfg.get("generate") and _cfg.get("reserve")):
        log.error("sitebridge.configure() chaqirilmagan")
        return
    log.info("Sayt buyurtmalari bajaruvchisi ishga tushdi (parallel: %d)", PARALLEL)
    await asyncio.to_thread(_reset_working_on_start)
    sem = asyncio.Semaphore(PARALLEL)
    tick = 0

    async def run(job):
        try:
            async with sem:
                await _process(job)
        finally:
            _inflight.discard(job["id"])

    while True:
        try:
            for j in await asyncio.to_thread(_fetch_pending) or []:
                if j["id"] in _inflight:
                    continue
                _inflight.add(j["id"])
                asyncio.create_task(run(j))
            tick += 1
            if tick % 6 == 0:                    # ~30 soniyada
                await asyncio.to_thread(sync_all_balances)
            if tick % 120 == 0:                  # ~10 daqiqada
                await asyncio.to_thread(housekeeping)
        except Exception:  # noqa: BLE001
            log.exception("Sayt bajaruvchisi xatosi")
        await asyncio.sleep(POLL_SECONDS)
