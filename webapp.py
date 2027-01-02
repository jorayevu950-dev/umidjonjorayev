# -*- coding: utf-8 -*-
"""
MaximusX sayti — botning ichida ishlaydi (Netlify kerak emas).

 - Sayt sahifasi (web/index.html) va /api/* shu yerdan beriladi.
 - Ma'lumotlar Supabase'da (sitebridge orqali), bot bilan bir xil jadvallar.
 - Faqat standart kutubxona: qo'shimcha o'rnatish shart emas.

Railway Variables (hammasi ixtiyoriy, bot allaqachon bilganlarini o'zi oladi):
   SESSION_SECRET  - 32+ belgi (bo'lmasa BOT_TOKEN'dan olinadi)
   BOT_USERNAME    - bot nomi (bo'lmasa Telegramdan olinadi)
   SITE_PUBLIC_URL - sayt manzili, masalan https://optimus.up.railway.app (bo'lmasa so'rovdan olinadi)
   PORT            - Railway o'zi beradi
"""
import base64
import hashlib
import hmac
import sys
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sitebridge

log = logging.getLogger("webapp")

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(HERE, "web", "index.html")

TOKEN_TTL = 7 * 24 * 3600
ADMIN_MAX_AGE = 3 * 24 * 3600
CODE_TTL = 10 * 60
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)

JOB_KINDS = {"mustaqil": (10, 30),
             "prezentatsiya": (10, 30), "konspekt": (1, 1000),
             "misol": (1, 1), "kurs": (1, 1), "test": (5, 40)}
SINGLE_KINDS = ("misol", "kurs")
SOLVE_CODES = ("oliymat", "matqar", "nazmex", "fizika", "inform", "other")
ACTIVE = ("pending", "working", "need_payment")
MAX_ACTIVE_JOBS = 25
MAX_JOBS_PER_DAY = 60
MAX_BATCH = 20
PUBLIC_USER = "telegram_id,username,first_name,photo_url,balance"

# Slayd shablonlari botdan olinadi (site_setup.set_themes bilan ulanadi)
THEMES = {"fn": None, "preview_dir": ""}


def set_themes(fn, preview_dir=""):
    THEMES["fn"], THEMES["preview_dir"] = fn, preview_dir


def theme_list():
    try:
        return list(THEMES["fn"]()) if THEMES["fn"] else []
    except Exception:  # noqa: BLE001
        log.exception("Shablonlar ro'yxatini olib bo'lmadi")
        return []


CFG = {"secret": "", "bot_token": "", "admin_id": 0, "bot_username": "Maximus_Xbot", "public_url": "",
       "topup_fn": None, "decide_fn": None, "payinfo_fn": None, "income_fn": None}
MAX_UPLOAD = 5 * 1024 * 1024

SECURITY = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline' https://telegram.org; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: https:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"),
}


# PWA fayllari: yo'l -> (fayl, content-type, qo'shimcha sarlavhalar)
_IMG = {"Cache-Control": "public, max-age=86400"}
STATIC = {
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json", {"Cache-Control": "no-cache"}),
    "/lock.html": ("lock.html", "text/html; charset=utf-8", {"Cache-Control": "no-cache"}),
    "/click_qr.png": ("click_qr.png", "image/png", {"Cache-Control": "public, max-age=3600"}),
    "/i18n.js": ("i18n.js", "text/javascript; charset=utf-8", {"Cache-Control": "no-cache"}),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8", {"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"}),
    "/icons/icon-192.png": ("icons/icon-192.png", "image/png", _IMG),
    "/icons/icon-512.png": ("icons/icon-512.png", "image/png", _IMG),
    "/icons/maskable-512.png": ("icons/maskable-512.png", "image/png", _IMG),
    "/icons/apple-touch-icon.png": ("icons/apple-touch-icon.png", "image/png", _IMG),
}


for _r in ("talaba", "maktab", "oqituvchi"):
    STATIC["/site_%s.mp4" % _r] = ("site_%s.mp4" % _r, "video/mp4", {"Cache-Control": "public, max-age=3600", "Accept-Ranges": "bytes"})
    STATIC["/site_%s.jpg" % _r] = ("site_%s.jpg" % _r, "image/jpeg", {"Cache-Control": "public, max-age=3600"})


# Namunalar: web/namuna/ ichidagi rasm va PDF fayllar avtomatik beriladi
_NAMUNA_DIR = os.path.join(HERE, "web", "namuna")
try:
    for _fn in sorted(os.listdir(_NAMUNA_DIR)):
        _ext = _fn.rsplit(".", 1)[-1].lower()
        _mt = {"jpg": "image/jpeg", "png": "image/png", "pdf": "application/pdf"}.get(_ext)
        if _mt and re.fullmatch(r"[A-Za-z0-9_-]+\.(jpg|png|pdf)", _fn):
            STATIC["/namuna/" + _fn] = ("namuna/" + _fn, _mt, _IMG)
except OSError:
    pass


_TR_HITS = {}


class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


# ---------------------------------------------------------------- yordamchilar
def sb(table, method="GET", query="", body=None, prefer="return=representation"):
    return sitebridge.rest(table, method, query, body, prefer)


def q(v):
    return urllib.parse.quote(str(v), safe="")


def sha256(s):
    return hashlib.sha256(str(s).encode()).hexdigest()


def safe_eq(a, b):
    return hmac.compare_digest(hashlib.sha256(str(a).encode()).digest(),
                               hashlib.sha256(str(b).encode()).digest())


def _b64(s):
    import base64
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def _unb64(s):
    import base64
    s = str(s)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode()


def sign(payload):
    return hmac.new(CFG["secret"].encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_token(tg_id):
    exp = int(time.time()) + TOKEN_TTL
    p = "%s.%s" % (tg_id, exp)
    return _b64("%s.%s" % (p, sign(p)))


def read_token(header):
    """-> (tg_id, age_seconds) yoki None"""
    try:
        tok = re.sub(r"^Bearer\s+", "", str(header or ""), flags=re.I).strip()
        if not tok or len(tok) > 400:
            return None
        tg, exp, sig = _unb64(tok).split(".")
        if not re.fullmatch(r"\d{1,15}", tg) or not re.fullmatch(r"\d{9,12}", exp) or not sig:
            return None
        if int(exp) < time.time() or not safe_eq(sign("%s.%s" % (tg, exp)), sig):
            return None
        return int(tg), time.time() - (int(exp) - TOKEN_TTL)
    except Exception:  # noqa: BLE001
        return None


def make_dl(job_id, tg_id):
    exp = int(time.time()) + 90
    p = "%s.%s.%s" % (job_id, tg_id, exp)
    return _b64("%s.%s" % (p, sign("dl:" + p)))


def read_dl(token, job_id):
    try:
        i, tg, exp, sig = _unb64(token).split(".")
        if i != job_id or int(exp) < time.time():
            return None
        if not safe_eq(sign("dl:%s.%s.%s" % (i, tg, exp)), sig):
            return None
        return int(tg)
    except Exception:  # noqa: BLE001
        return None


def avatar_url(tg):
    """Imzolangan havola: /api/avatar?u=<id>&s=<imzo>. Rasmni Telegram profilidan bot orqali olamiz."""
    try:
        tg = int(tg)
    except (TypeError, ValueError):
        return None
    if not CFG.get("bot_token"):
        return None
    return "/api/avatar?u=%d&s=%s" % (tg, sign("av:%d" % tg)[:32])


def public_user(u):
    return {"telegram_id": u.get("telegram_id"), "username": u.get("username"),
            "first_name": u.get("first_name"), "photo_url": u.get("photo_url") or avatar_url(u.get("telegram_id")), "avatar": avatar_url(u.get("telegram_id")),
            "balance": u.get("balance") or 0}


_AV_CACHE = {}
_AV_LOCK = threading.Lock()


def _tg_api(method, params):
    url = "https://api.telegram.org/bot%s/%s?%s" % (CFG["bot_token"], method, urllib.parse.urlencode(params))
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def avatar_bytes(tg):
    """Telegram profil rasmi (kichik o'lcham). Topilmasa None. 6 soat keshlanadi."""
    now = time.time()
    with _AV_LOCK:
        hit = _AV_CACHE.get(tg)
        if hit and hit[0] > now:
            return hit[1]
    data = None
    try:
        r = _tg_api("getUserProfilePhotos", {"user_id": tg, "limit": 1})
        photos = (r.get("result") or {}).get("photos") or []
        if not photos:
            log.warning("AVATAR: %s uchun profil rasmi topilmadi (Telegram maxfiylik sozlamasi yoki rasm yo'q)", tg)
        if photos:
            sizes = photos[0]
            pick = sizes[1] if len(sizes) > 1 else sizes[0]
            f = _tg_api("getFile", {"file_id": pick["file_id"]})
            path = (f.get("result") or {}).get("file_path")
            if path:
                with urllib.request.urlopen("https://api.telegram.org/file/bot%s/%s" % (CFG["bot_token"], path), timeout=10) as rr:
                    data = rr.read(2_000_000)
    except Exception:  # noqa: BLE001
        log.warning("AVATAR: profil rasmini olib bo'lmadi: %s", sys.exc_info()[1])
    with _AV_LOCK:
        if len(_AV_CACHE) > 500:
            _AV_CACHE.clear()
        _AV_CACHE[tg] = (now + (6 * 3600 if data else 600), data)
    return data


def _iso(delta_seconds=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=delta_seconds)).isoformat()


def _parse_ts(s):
    try:
        s = str(s).replace("Z", "+00:00")
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except Exception:  # noqa: BLE001
        return 0


# ---------------------------------------------------------------- API mantiqi
def handle_api(method, path, query, headers, body_bytes, ip):
    """-> (status, dict) yoki (302, {"location": url})"""
    def jbody(limit=20000):
        if not body_bytes:
            return {}
        if len(body_bytes) > limit:
            raise ApiError(413, "So'rov juda katta")
        try:
            v = json.loads(body_bytes.decode("utf-8"))
            return v if isinstance(v, dict) else {}
        except Exception:  # noqa: BLE001
            raise ApiError(400, "Noto'g'ri so'rov")

    qs = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}

    # ---- ochiq ma'lumot: aksiya va foydalanuvchilar soni (saytning bosh sahifasi uchun)
    if path == "/public" and method == "GET":
        out = {"aksiya": None, "users": None}
        try:
            import aksiya
            pct, until = aksiya.active()
            if pct:
                out["aksiya"] = {"pct": pct, "until": until.strftime("%d.%m.%Y")}
        except Exception:  # noqa: BLE001
            pass
        try:
            import reports
            ov = reports.overall() or {}
            out["users"] = int(ov.get("users") or 0) or None
        except Exception:  # noqa: BLE001
            pass
        return 200, out

    # ---- kod olish
    if path == "/auth/code" and method == "POST":
        ip_hash = sha256(ip + CFG["secret"])[:24]
        recent = sb("optimus_auth_codes", "GET", "?ip_hash=eq.%s&created_at=gte.%s&select=code"
                    % (q(ip_hash), q(_iso(-600))))
        if len(recent or []) >= 6:
            raise ApiError(429, "Juda ko'p urinish. Bir necha daqiqadan keyin qayta urinib ko'ring.")
        poll = secrets.token_hex(24)
        for _ in range(8):
            code = str(secrets.randbelow(900000) + 100000)
            try:
                sb("optimus_auth_codes", "POST", "", {
                    "code": code, "status": "pending", "poll_hash": sha256(poll), "ip_hash": ip_hash,
                    "expires_at": _iso(CODE_TTL)})
                return 200, {"code": code, "poll": poll, "expires_in": CODE_TTL,
                             "bot": "https://t.me/%s?start=login_%s" % (CFG["bot_username"], code)}
            except RuntimeError as exc:
                if "Supabase 409" not in str(exc):
                    raise
        raise ApiError(500, "Kod yaratilmadi")

    # ---- Bot qulfi: biometrik (Mini App initData imzosi bilan)
    if path in ("/lock/bio-setup", "/lock/bio-unlock") and method == "POST":
        b = jbody(limit=4000)
        init = str(b.get("initData") or "")
        if not init or not CFG.get("bot_token"):
            raise ApiError(400, "Noto'g'ri so'rov")
        pairs = dict(urllib.parse.parse_qsl(init, keep_blank_values=True))
        got = pairs.pop("hash", "")
        check = "\n".join("%s=%s" % (k, pairs[k]) for k in sorted(pairs))
        skey = hmac.new(b"WebAppData", CFG["bot_token"].encode(), hashlib.sha256).digest()
        if not got or not safe_eq(hmac.new(skey, check.encode(), hashlib.sha256).hexdigest(), got):
            raise ApiError(403, "Telegram imzosi noto'g'ri")
        try:
            if time.time() - int(pairs.get("auth_date", "0")) > 3600:
                raise ApiError(403, "Seans eskirgan, tugmani qayta bosing")
            luid = int(json.loads(pairs.get("user", "{}")).get("id"))
        except (ValueError, TypeError):
            raise ApiError(400, "Noto'g'ri so'rov")
        import kodparol
        if path == "/lock/bio-setup":
            sec = kodparol.bio_new_secret(luid)
            if not sec:
                raise ApiError(400, "Avval botda kod parolni yoqing")
            return 200, {"secret": sec}
        if kodparol.blocked_left(luid):
            raise ApiError(429, "Bloklangan. Birozdan keyin urinib ko'ring.")
        if not kodparol.bio_unlock(luid, b.get("token")):
            raise ApiError(403, "Biometrik tasdiq mos kelmadi. Kodni chatga yozing.")
        try:
            _tg_api("sendMessage", {"chat_id": luid, "text": "🔓 Ochildi. Davom etishingiz mumkin. Asosiy menyu uchun /start bosing."})
        except Exception:  # noqa: BLE001
            pass
        return 200, {"ok": True}

    # ---- Telegram Mini App ichidan avtomatik kirish (initData imzosi tekshiriladi)
    if path == "/auth/webapp" and method == "POST":
        init = str((jbody() or {}).get("initData") or "")
        if not init or not CFG.get("bot_token"):
            raise ApiError(400, "Noto'g'ri so'rov")
        pairs = dict(urllib.parse.parse_qsl(init, keep_blank_values=True))
        got = pairs.pop("hash", "")
        check = "\n".join("%s=%s" % (k, pairs[k]) for k in sorted(pairs))
        skey = hmac.new(b"WebAppData", CFG["bot_token"].encode(), hashlib.sha256).digest()
        calc = hmac.new(skey, check.encode(), hashlib.sha256).hexdigest()
        if not got or not safe_eq(calc, got):
            raise ApiError(403, "Telegram imzosi noto'g'ri")
        try:
            if time.time() - int(pairs.get("auth_date", "0")) > 86400:
                raise ApiError(403, "Seans eskirgan, botdan qayta oching")
            tg = int(json.loads(pairs.get("user", "{}")).get("id"))
        except (ValueError, TypeError):
            raise ApiError(400, "Noto'g'ri so'rov")
        users = sb("optimus_users", "GET", "?telegram_id=eq.%d&select=%s" % (tg, PUBLIC_USER))
        u = (users or [{"telegram_id": tg}])[0]
        return 200, {"token": make_token(tg), "user": public_user(u), "is_admin": tg == CFG["admin_id"]}

    # ---- kod tasdiqlandimi
    if path == "/auth/status" and method == "GET":
        code, poll = str(qs.get("code", "")), str(qs.get("poll", ""))
        if not re.fullmatch(r"\d{6}", code) or not re.fullmatch(r"[0-9a-f]{48}", poll):
            raise ApiError(400, "Noto'g'ri so'rov")
        rows = sb("optimus_auth_codes", "GET", "?code=eq.%s&select=*" % code)
        r = (rows or [None])[0]
        if not r or not r.get("poll_hash") or not safe_eq(r["poll_hash"], sha256(poll)):
            raise ApiError(404, "Kod topilmadi")
        if _parse_ts(r.get("expires_at")) < time.time():
            raise ApiError(410, "Kod eskirgan")
        if r.get("status") != "confirmed" or not r.get("telegram_id"):
            return 200, {"confirmed": False}
        taken = sb("optimus_auth_codes", "PATCH", "?code=eq.%s&status=eq.confirmed" % code, {"status": "used"})
        if not taken:
            raise ApiError(409, "Kod allaqachon ishlatilgan")
        tg = int(r["telegram_id"])
        users = sb("optimus_users", "GET", "?telegram_id=eq.%d&select=%s" % (tg, PUBLIC_USER))
        u = (users or [{"telegram_id": tg}])[0]
        return 200, {"confirmed": True, "token": make_token(tg), "user": public_user(u),
                     "is_admin": tg == CFG["admin_id"]}

    # ---- yuklab olish (qisqa havola bilan)
    m = re.fullmatch(r"/jobs/([^/]+)/download", path)
    if m and method == "GET":
        jid = m.group(1)
        if not UUID_RE.match(jid):
            raise ApiError(400, "Noto'g'ri ID")
        tg = read_dl(str(qs.get("dl", "")), jid)
        if not tg:
            raise ApiError(401, "Havola eskirgan. Sahifadan qayta bosing.")
        rows = sb("optimus_jobs", "GET", "?id=eq.%s&select=telegram_id,status,file_name,meta" % jid)
        job = (rows or [None])[0]
        if not job or (job["telegram_id"] != tg and tg != CFG["admin_id"]):
            raise ApiError(404, "Topilmadi")
        if job.get("status") != "done":
            raise ApiError(400, "Fayl hali tayyor emas")
        name = job.get("file_name") or ""
        parts_ = ((job.get("meta") or {}).get("parts") or []) if isinstance(job.get("meta"), dict) else []
        pi = str(qs.get("p", ""))
        if pi.isdigit() and int(pi) < len(parts_):
            name = str(parts_[int(pi)])
        if not name or ".." in name or "/" in name:
            raise ApiError(404, "Fayl topilmadi")
        key = "/".join(q(p) for p in ("jobs", jid, name))
        res = sitebridge._call("POST", "%s/storage/v1/object/sign/job-files/%s" % (sitebridge.SUPABASE_URL, key),
                               body={"expiresIn": 120})
        signed = (res or {}).get("signedURL")
        if not signed:
            raise ApiError(500, "Yuklash havolasini yaratib bo'lmadi")
        signed = re.sub(r"^/?(storage/v1/)?", "", str(signed))
        return 302, {"location": "%s/storage/v1/%s" % (sitebridge.SUPABASE_URL, signed)}

    m = re.fullmatch(r"/myfiles/([0-9a-f]{10})/download", path)
    if m and method == "GET":
        import myfiles
        fid = m.group(1)
        tg = read_dl(str(qs.get("dl", "")), fid)
        if not tg:
            raise ApiError(401, "Havola eskirgan. Sahifadan qayta bosing.")
        it = myfiles.find(tg, fid)
        if not it:
            raise ApiError(404, "Fayl topilmadi")
        try:
            return 302, {"location": myfiles.signed_url(it["key"], 120)}
        except Exception:  # noqa: BLE001
            raise ApiError(500, "Yuklash havolasini yaratib bo'lmadi")

    if path == "/xz/schema" and method == "GET":
        fn = CFG.get("xz_schema_fn")
        return 200, {"services": fn() if fn else []}

    if path == "/reviews" and method == "GET":
        import reviews
        return 200, reviews.summary()

    if path == "/themes" and method == "GET":
        return 200, {"themes": theme_list()}

    # ---- quyidagilar uchun kirish shart
    auth = read_token(headers.get("authorization"))
    if not auth:
        raise ApiError(401, "Kirish kerak")
    tg, age = auth
    is_admin = tg == CFG["admin_id"]

    if path == "/me" and method == "GET":
        rows = sb("optimus_users", "GET", "?telegram_id=eq.%d&select=%s" % (tg, PUBLIC_USER))
        if not rows:
            raise ApiError(404, "Foydalanuvchi topilmadi")
        return 200, {"user": public_user(rows[0]), "is_admin": is_admin}

    if path == "/reviews" and method == "POST":
        import reviews
        b = jbody(limit=3000)
        done = sb("optimus_jobs", "GET", "?telegram_id=eq.%d&status=eq.done&select=id&limit=1" % tg)
        if not done and not is_admin:
            raise ApiError(403, "Fikr yozish uchun kamida bitta tayyor ishingiz bo'lishi kerak")
        rows = sb("optimus_users", "GET", "?telegram_id=eq.%d&select=first_name" % tg) or [{}]
        nm = str(rows[0].get("first_name") or "Mijoz").strip().split(" ")[0]
        try:
            reviews.put(tg, nm, b.get("stars") or 5, b.get("text"))
        except ValueError as e:
            raise ApiError(400, str(e))
        return 200, {"ok": True}

    if path == "/reviews/delete" and method == "POST":
        if not is_admin:
            raise ApiError(403, "Faqat admin")
        import reviews
        reviews.remove(str(jbody(limit=500).get("id") or ""))
        return 200, {"ok": True}

    if path.startswith("/bonus"):
        import oyin
        def _run(fn, *a):
            try:
                r = fn(*a)
            except Exception:  # noqa: BLE001
                log.warning("Bonus xatosi", exc_info=True)
                raise ApiError(500, "Bonuslar hozircha ishlamayapti")
            if isinstance(r, dict) and r.get("error"):
                raise ApiError(400, r["error"])
            return 200, r
        if path == "/bonus" and method == "GET":
            return _run(oyin.site_state, tg)
        if path == "/bonus/wheel" and method == "POST":
            return _run(oyin.site_wheel, tg)
        if path == "/bonus/quiz" and method == "POST":
            try:
                idx = int(jbody(limit=500).get("idx"))
            except (TypeError, ValueError):
                raise ApiError(400, "Noto'g'ri so'rov")
            return _run(oyin.site_quiz_answer, tg, idx)
        if path == "/bonus/rank" and method == "GET":
            return _run(oyin.site_rank, tg)
        if path == "/bonus/nick" and method == "POST":
            b = jbody(limit=500)
            return _run(oyin.site_set_nick, tg, b.get("nick"), bool(b.get("on", True)))
        if path == "/bonus/share" and method == "POST":
            b = jbody(limit=500)
            try:
                return _run(oyin.site_share, tg, int(b.get("to")), int(b.get("amount")))
            except (TypeError, ValueError):
                raise ApiError(400, "Noto'g'ri so'rov")
        if path == "/bonus/card" and method == "GET":
            import base64
            st = oyin.site_state(tg)
            rows = sb("optimus_users", "GET", "?telegram_id=eq.%d&select=first_name" % tg) or [{}]
            nm = st["nick"] or str(rows[0].get("first_name") or "Foydalanuvchi")
            buf = oyin.make_card(nm, st["orders"], st["streak"], st["points"])
            return 200, {"png": "data:image/png;base64," + base64.b64encode(buf.read()).decode()}

    if path == "/role":
        try:
            import roles as _roles
        except Exception:  # noqa: BLE001
            raise ApiError(503, "Rollar hozircha ishlamaydi")
        if method == "GET":
            return 200, {"role": _roles.get(tg), "is_admin": is_admin, "roles": list(_roles.ROLES.keys())}
        if method == "POST":
            b = jbody(limit=2000)
            r = str(b.get("role") or "")
            if is_admin:
                return 200, {"role": None, "is_admin": True}
            if _roles.get(tg):
                raise ApiError(403, "Rolni faqat botda o'zgartirish mumkin")
            if not _roles.set_role(tg, r):
                raise ApiError(400, "Noto'g'ri rol")
            return 200, {"role": r}

    if path == "/ref" and method == "GET":
        import referral
        a, b = referral.stats(tg)
        return 200, {"link": "https://t.me/%s?start=ref_%d" % (CFG["bot_username"], tg), "invited": a, "paid": b,
                     "bonus": referral.BONUS, "limit": referral.MAX_PAID}

    if path == "/my-files" and method == "GET":
        import myfiles
        items = myfiles.list_files(tg) if myfiles.enabled() else []
        return 200, {"files": [{"id": i["id"], "name": i["name"], "title": i.get("title") or i["name"],
                                "size": i.get("size"), "ts": i.get("ts")} for i in items[:200]]}

    m = re.fullmatch(r"/myfiles/([0-9a-f]{10})/download-link", path)
    if m and method == "POST":
        import myfiles
        if not myfiles.find(tg, m.group(1)):
            raise ApiError(404, "Fayl topilmadi")
        return 200, {"url": "/api/myfiles/%s/download?dl=%s" % (m.group(1), make_dl(m.group(1), tg))}

    if path == "/my-works" and method == "GET":
        works = sb("optimus_works", "GET", "?telegram_id=eq.%d&select=id,kind,topic,size,status,created_at"
                   "&order=created_at.desc&limit=100" % tg)
        return 200, {"works": works or []}

    if path.startswith("/admin/"):
        if not is_admin:
            raise ApiError(403, "Faqat admin")
        if age > ADMIN_MAX_AGE:
            raise ApiError(401, "Admin uchun qayta kiring (sessiya eskirgan)")

        def rows_of(table, cols="*", limit=500):
            for qq in ("?select=%s&order=created_at.desc&limit=%d" % (cols, limit),
                       "?select=%s&limit=%d" % (cols, limit)):
                try:
                    return sb(table, "GET", qq) or []
                except RuntimeError as exc:
                    last = str(exc)[:160]
            log.warning("Admin: %s o'qilmadi: %s", table, last)
            raise ApiError(502, "«%s» jadvalini o'qib bo'lmadi: %s" % (table, last))

        if path == "/admin/summary" and method == "GET":
            out = {"users": len(rows_of("optimus_users", "telegram_id", 10000)),
                   "works": len(rows_of("optimus_works", "id", 10000)),
                   "jobs": len(rows_of("optimus_jobs", "id", 10000))}
            pay = rows_of("optimus_payments", "amount,status", 10000)
            ok = [p for p in pay if p.get("status") in ("approved", "paid")]
            out.update(paid=len(ok), paid_sum=sum(int(p.get("amount") or 0) for p in ok),
                       pending=sum(1 for p in pay if p.get("status") == "pending"))
            return 200, out
        if path == "/admin/analytics" and method == "GET":
            return 200, build_analytics(rows_of)
        if path == "/admin/income" and method == "GET":
            fn = CFG.get("income_fn")
            if not fn:
                raise ApiError(503, "Daromad hisobi ulanmagan")
            return 200, fn()
        m2 = re.fullmatch(r"/admin/payments/(\d{1,12})/(approve|reject)", path)
        if m2 and method == "POST":
            fn = CFG.get("decide_fn")
            if not fn:
                raise ApiError(503, "Tasdiqlash hozircha ishlamaydi")
            ok_, msg_ = fn(int(m2.group(1)), m2.group(2) == "approve")
            if not ok_:
                raise ApiError(409, msg_)
            return 200, {"ok": True, "message": msg_}
        lists = {"/admin/users": ("optimus_users", "users"), "/admin/works": ("optimus_works", "works"),
                 "/admin/payments": ("optimus_payments", "payments"), "/admin/jobs": ("optimus_jobs", "jobs")}
        hit = lists.get(path)
        if not hit or method != "GET":
            raise ApiError(404, "Topilmadi")
        return 200, {hit[1]: rows_of(hit[0], "*", 300)}

    # ---- to'lov: ma'lumot, chek yuklash, tarix
    if path == "/pay-info" and method == "GET":
        fn = CFG.get("payinfo_fn")
        if not fn:
            raise ApiError(503, "To'lov ma'lumoti hozircha yo'q")
        return 200, fn()

    if path == "/my-payments" and method == "GET":
        rows = sb("optimus_payments", "GET", "?telegram_id=eq.%d&select=ext_id,amount,status,method,created_at"
                  "&order=created_at.desc&limit=30" % tg)
        return 200, {"payments": rows or []}

    if path == "/topup" and method == "POST":
        b = jbody(limit=8_000_000)
        try:
            amount = int(float(b.get("amount")))
        except (TypeError, ValueError):
            raise ApiError(400, "Summani raqam bilan yozing")
        info = (CFG.get("payinfo_fn") or (lambda: {}))()
        lo, hi = int(info.get("min") or 3000), int(info.get("max") or 1000000)
        if not lo <= amount <= hi:
            raise ApiError(400, "Summa %d — %d so'm oralig'ida bo'lsin" % (lo, hi))
        try:
            raw = base64.b64decode(str(b.get("data") or ""), validate=False)
        except Exception:  # noqa: BLE001
            raise ApiError(400, "Fayl o'qilmadi")
        if not raw:
            raise ApiError(400, "Chekni (rasm yoki PDF) yuklang")
        if len(raw) > MAX_UPLOAD:
            raise ApiError(413, "Fayl 5 MB dan oshmasin")
        if raw[:4] == b"%PDF":
            mime = "application/pdf"
        elif raw[:3] == b"\xff\xd8\xff":
            mime = "image/jpeg"
        elif raw[:8] == b"\x89PNG\r\n\x1a\n":
            mime = "image/png"
        else:
            raise ApiError(400, "Chek JPG, PNG yoki PDF bo'lsin")
        fn = CFG.get("topup_fn")
        if not fn:
            raise ApiError(503, "To'lov qabul qilish hozircha ishlamaydi")
        pend = sb("optimus_payments", "GET", "?telegram_id=eq.%d&status=eq.pending&select=id" % tg)
        if len(pend or []) >= 3:
            raise ApiError(429, "Sizda 3 ta tasdiqlanmagan chek bor. Admin tasdiqlashini kuting.")
        try:
            tid = fn(tg, amount, raw, mime)
        except ValueError as exc:
            raise ApiError(409, str(exc))
        return 200, {"ok": True, "id": tid}

    # ---- bepul perevodchik (qisqa matn), soatiga 25 ta so'rov
    if path == "/translate" and method == "POST":
        fn = CFG.get("translate_fn")
        if not fn:
            raise ApiError(503, "Perevodchik hozircha ishlamaydi")
        b = jbody(limit=20000)
        now = time.time()
        hist = [t for t in _TR_HITS.get(tg, []) if now - t < 3600]
        if len(hist) >= 25:
            raise ApiError(429, "Soatiga 25 ta tarjima mumkin. Birozdan keyin urinib ko'ring.")
        try:
            out = fn(str(b.get("text") or ""), str(b.get("to") or ""))
        except ValueError as exc:
            raise ApiError(400, str(exc))
        except Exception:  # noqa: BLE001
            log.exception("Perevodchik xatosi")
            raise ApiError(502, "Tarjima bo'lmadi. Birozdan keyin qayta urinib ko'ring.")
        hist.append(now)
        _TR_HITS[tg] = hist
        return 200, {"text": out}

    # ---- botdagi barcha xizmatlar (xizmat.py) — forma sxemadan avtomatik quriladi
    if path in ("/xz/quote", "/xz/order") and method == "POST":
        clean = CFG.get("xz_clean_fn")
        if not clean:
            raise ApiError(503, "Xizmat hozircha ishlamaydi")
        b = jbody(limit=21_000_000)
        key = str(b.get("key") or "")
        fraw, fname = None, str(b.get("file_name") or "")[:150]
        if b.get("file"):
            try:
                fraw = base64.b64decode(str(b.get("file")), validate=False)
            except Exception:  # noqa: BLE001
                raise ApiError(400, "Fayl o'qilmadi")
            if len(fraw) > 15 * 1024 * 1024:
                raise ApiError(413, "Fayl 15 MB dan oshmasin")
        try:
            v, price = clean(key, b.get("v") or {}, fraw, fname)
        except ValueError as exc:
            raise ApiError(400, str(exc))
        if path == "/xz/quote":
            return 200, {"price": price}
        meta = {"xz": v, "xz_key": key}
        if fraw:
            up = CFG.get("upload_fn")
            if not up:
                raise ApiError(503, "Fayl yuklash hozircha ishlamaydi")
            fkey = "in/%d/%s.bin" % (tg, secrets.token_hex(8))
            up(fkey, fraw, "application/octet-stream")
            meta.update(file_key=fkey, file_name=fname)
        active = sb("optimus_jobs", "GET", "?telegram_id=eq.%d&status=in.(%s)&select=id" % (tg, ",".join(ACTIVE)))
        if len(active or []) >= MAX_ACTIVE_JOBS:
            raise ApiError(429, "Tugallanmagan buyurtmalar ko'p. Avval oldingilari tugasin.")
        topic = str(v.get("jtitle") or v.get("topic") or v.get("fan") or v.get("fan1") or key)
        topic = (topic if len(topic) >= 3 else topic + "   ")[:300]
        lang = v.get("lang") if v.get("lang") in ("uz", "ru") else "uz"
        created = sb("optimus_jobs", "POST", "", {"telegram_id": tg, "kind": "xz_" + key, "topic": topic, "size": 1,
                                                  "lang": lang, "meta": meta, "status": "pending"})
        return 200, {"job": (created or [None])[0], "price": price}

    if path == "/jobs" and method == "POST":
        b = jbody(limit=21_000_000)
        kind = str(b.get("kind") or "")
        if kind not in JOB_KINDS:
            raise ApiError(400, "Noto'g'ri xizmat turi")
        lo, hi = JOB_KINDS[kind]
        topics = b.get("topics")
        if isinstance(topics, list):
            topics = [str(t).strip() for t in topics if str(t).strip()]
        else:
            topics = [str(b.get("topic") or "").strip()]
        seen, uniq = set(), []
        for t in topics:
            if t.lower() not in seen:
                seen.add(t.lower())
                uniq.append(t)
        topics = uniq[:1] if kind in SINGLE_KINDS else uniq[:MAX_BATCH]
        if not topics:
            raise ApiError(400, "Mavzuni yozing")
        for t in topics:
            if not 3 <= len(t) <= 2000:
                raise ApiError(400, "Har bir mavzu 3 dan 2000 belgigacha bo'lishi kerak")
        try:
            size = int(float(b.get("size")))
        except (TypeError, ValueError):
            size = lo
        size = max(lo, min(hi, size))
        lang = b.get("lang") if b.get("lang") in ("uz", "ru") else "uz"
        meta = {k: (str(b.get(k) or "")[:100] or None) for k in ("student_name", "group_name", "subject")}
        if kind == "konspekt":
            meta["paper"] = "katak" if b.get("paper") == "katak" else "chiziq"
            if b.get("book"):
                try:
                    braw = base64.b64decode(str(b.get("book")), validate=False)
                except Exception:  # noqa: BLE001
                    raise ApiError(400, "Kitob fayli o'qilmadi")
                bname = str(b.get("book_name") or "kitob")[:150]
                if len(braw) > 15 * 1024 * 1024:
                    raise ApiError(413, "Kitob 15 MB dan oshmasin")
                if not (bname.lower().endswith((".pdf", ".docx", ".txt")) or braw[:5] == b"%PDF-"):
                    raise ApiError(400, "Kitob PDF, Word (.docx) yoki .txt bo'lsin")
                up = CFG.get("upload_fn")
                if not up:
                    raise ApiError(503, "Fayl yuklash hozircha ishlamaydi")
                bkey = "in/%d/%s.bin" % (tg, secrets.token_hex(8))
                up(bkey, braw, "application/octet-stream")
                meta.update(book_key=bkey, book_name=bname)
                topics = topics[:1]
        if kind == "test":
            meta["mode"] = "ochiq" if b.get("mode") == "ochiq" else "test"
        if kind == "misol":
            code = str(b.get("solve_code") or "")
            if code not in SOLVE_CODES:
                raise ApiError(400, "Fanni tanlang")
            if code == "other" and not meta.get("subject"):
                raise ApiError(400, "Fan nomini yozing")
            prob = str(b.get("problem") or "").strip()[:4000]
            meta.update(solve_code=code, problem=prob or None, tool=str(b.get("tool") or "auto")[:20],
                        sample=str(b.get("sample") or "").strip()[:4000] or None)
            photo = b.get("photo")
            if photo:
                try:
                    raw = base64.b64decode(str(photo), validate=False)
                except Exception:  # noqa: BLE001
                    raise ApiError(400, "Rasm o'qilmadi")
                if len(raw) > MAX_UPLOAD:
                    raise ApiError(413, "Rasm 5 MB dan oshmasin")
                if raw[:3] == b"\xff\xd8\xff":
                    mime, ext = "image/jpeg", "jpg"
                elif raw[:8] == b"\x89PNG\r\n\x1a\n":
                    mime, ext = "image/png", "png"
                else:
                    raise ApiError(400, "Rasm JPG yoki PNG bo'lsin")
                up = CFG.get("upload_fn")
                if not up:
                    raise ApiError(503, "Rasm yuklash hozircha ishlamaydi")
                key = "in/%d/%s.%s" % (tg, secrets.token_hex(8), ext)
                up(key, raw, mime)
                meta["photo_key"] = key
            if not prob and not meta.get("photo_key"):
                raise ApiError(400, "Masalani yozing yoki rasmini yuklang")
        if kind == "kurs":
            fan = str(b.get("subject") or "").strip()
            sample = str(b.get("sample") or "").strip()[:6000]
            if len(fan) < 2:
                raise ApiError(400, "Fan nomini yozing")
            if sample and len(sample) < 20:
                raise ApiError(400, "Namuna juda qisqa. To'liqroq yozing yoki bo'sh qoldiring.")
            meta.update(kurs_kind="loyiha" if b.get("kurs_kind") == "loyiha" else "ish",
                        area=b.get("area") if b.get("area") in ("calc", "it", "theory") else "calc",
                        task=str(b.get("task") or "").strip()[:8000] or None, sample=sample or None)
        theme = str(b.get("theme") or "")
        keys = [t["key"] for t in theme_list()]
        if kind == "prezentatsiya" and theme and theme not in keys:
            raise ApiError(400, "Noto'g'ri slayd dizayni")
        active = sb("optimus_jobs", "GET", "?telegram_id=eq.%d&status=in.(%s)&select=id" % (tg, ",".join(ACTIVE)))
        if len(active or []) + len(topics) > MAX_ACTIVE_JOBS:
            raise ApiError(429, "Bir vaqtda %d tadan ortiq tugallanmagan buyurtma bo'lmasin. "
                                "Avval oldingilari tugasin." % MAX_ACTIVE_JOBS)
        today = sb("optimus_jobs", "GET", "?telegram_id=eq.%d&created_at=gte.%s&select=id" % (tg, q(_iso(-86400))))
        if len(today or []) + len(topics) > MAX_JOBS_PER_DAY:
            raise ApiError(429, "Kunlik buyurtma chegarasi tugadi. Ertaga urinib ko'ring.")
        cycle = []
        if kind == "prezentatsiya" and keys:
            rest_ = [k for k in keys if k != theme]
            secrets.SystemRandom().shuffle(rest_)
            cycle = ([theme] if theme else []) + rest_
        made = []
        for i, t in enumerate(topics):
            m_ = dict(meta)
            if cycle:
                m_["theme"] = cycle[i % len(cycle)]
            created = sb("optimus_jobs", "POST", "", {"telegram_id": tg, "kind": kind, "topic": t, "size": size,
                                                      "lang": lang, "meta": m_, "status": "pending"})
            made.append((created or [None])[0])
        return 200, {"job": made[0], "jobs": made, "count": len(made)}

    if path == "/jobs" and method == "GET":
        jobs = sb("optimus_jobs", "GET", "?telegram_id=eq.%d&select=id,kind,topic,size,status,price,error,"
                  "result_text,file_name,meta,created_at&order=created_at.desc&limit=100" % tg)
        return 200, {"jobs": jobs or []}

    m = re.fullmatch(r"/jobs/([^/]+)(?:/(download-link|retry))?", path)
    if m:
        jid, action = m.group(1), m.group(2)
        if not UUID_RE.match(jid):
            raise ApiError(400, "Noto'g'ri ID")
        rows = sb("optimus_jobs", "GET", "?id=eq.%s&select=*" % jid)
        job = (rows or [None])[0]
        if not job or (job["telegram_id"] != tg and not is_admin):
            raise ApiError(404, "Buyurtma topilmadi")
        if action == "download-link" and method == "POST":
            if job.get("status") != "done" or not job.get("file_name"):
                raise ApiError(400, "Fayl hali tayyor emas")
            pq = ""
            try:
                pn = int((jbody() or {}).get("part"))
                if pn >= 0:
                    pq = "&p=%d" % pn
            except (TypeError, ValueError):
                pass
            return 200, {"url": "/api/jobs/%s/download?dl=%s%s" % (jid, make_dl(jid, tg), pq)}
        if action == "retry" and method == "POST":
            if job["telegram_id"] != tg:
                raise ApiError(403, "Ruxsat yo'q")
            if job.get("status") not in ("need_payment", "failed"):
                raise ApiError(400, "Bu buyurtmani qayta ishga tushirib bo'lmaydi")
            upd = sb("optimus_jobs", "PATCH", "?id=eq.%s&status=in.(need_payment,failed)" % jid,
                     {"status": "pending", "error": None})
            return 200, {"job": (upd or [None])[0]}
        if not action and method == "GET":
            return 200, {"job": job}

    raise ApiError(404, "Topilmadi")


def _day(x):
    return str(x or "")[:10]


def build_analytics(rows_of):
    """Admin analitikasi: foydalanuvchilar, buyurtmalar, to'lovlar, xizmatlar kesimida."""
    import datetime as _dt
    today = _dt.datetime.now(_dt.timezone.utc).date()
    days = [(today - _dt.timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
    users = rows_of("optimus_users", "*", 10000)
    jobs = rows_of("optimus_jobs", "*", 10000)
    pays = rows_of("optimus_payments", "*", 10000)
    d7, d30 = (today - _dt.timedelta(days=7)).isoformat(), (today - _dt.timedelta(days=30)).isoformat()
    td = today.isoformat()
    out = {"days": days}
    sign = {d: 0 for d in days}
    for u in users:
        d = _day(u.get("created_at"))
        if d in sign:
            sign[d] += 1
    out["signups"] = [sign[d] for d in days]
    out["users"] = {"total": len(users),
                    "today": sum(1 for u in users if _day(u.get("created_at")) == td),
                    "d7": sum(1 for u in users if _day(u.get("created_at")) >= d7),
                    "d30": sum(1 for u in users if _day(u.get("created_at")) >= d30),
                    "active7": sum(1 for u in users if _day(u.get("last_seen")) >= d7),
                    "balance_sum": sum(int(u.get("balance") or 0) for u in users)}
    st = {}
    for j in jobs:
        st[j.get("status") or "?"] = st.get(j.get("status") or "?", 0) + 1
    done = [j for j in jobs if j.get("status") == "done"]
    out["jobs"] = {"total": len(jobs), "status": st, "today": sum(1 for j in jobs if _day(j.get("created_at")) == td),
                   "d7": sum(1 for j in jobs if _day(j.get("created_at")) >= d7),
                   "revenue": sum(int(j.get("price") or 0) for j in done),
                   "revenue7": sum(int(j.get("price") or 0) for j in done if _day(j.get("created_at")) >= d7),
                   "revenue_today": sum(int(j.get("price") or 0) for j in done if _day(j.get("created_at")) == td),
                   "ok_rate": round(100.0 * len(done) / len(jobs), 1) if jobs else 0}
    jd = {d: 0 for d in days}
    rv = {d: 0 for d in days}
    for j in jobs:
        d = _day(j.get("created_at"))
        if d in jd:
            jd[d] += 1
            if j.get("status") == "done":
                rv[d] += int(j.get("price") or 0)
    out["jobs_daily"] = [jd[d] for d in days]
    out["revenue_daily"] = [rv[d] for d in days]
    kinds = {}
    for j in jobs:
        k = j.get("kind") or "?"
        e = kinds.setdefault(k, {"kind": k, "count": 0, "done": 0, "sum": 0})
        e["count"] += 1
        if j.get("status") == "done":
            e["done"] += 1
            e["sum"] += int(j.get("price") or 0)
    out["kinds"] = sorted(kinds.values(), key=lambda x: -x["count"])
    ok = [p for p in pays if p.get("status") in ("approved", "paid")]
    pd_ = {d: 0 for d in days}
    for p in ok:
        d = _day(p.get("created_at"))
        if d in pd_:
            pd_[d] += int(p.get("amount") or 0)
    out["topup_daily"] = [pd_[d] for d in days]
    out["pay"] = {"count": len(ok), "sum": sum(int(p.get("amount") or 0) for p in ok),
                  "sum30": sum(int(p.get("amount") or 0) for p in ok if _day(p.get("created_at")) >= d30),
                  "pending": sum(1 for p in pays if p.get("status") == "pending"),
                  "rejected": sum(1 for p in pays if p.get("status") == "rejected")}
    names = {u["telegram_id"]: (u.get("first_name") or ("@" + u["username"] if u.get("username") else str(u["telegram_id"])))
             for u in users}
    cnt = {}
    for j in jobs:
        e = cnt.setdefault(j.get("telegram_id"), [0, 0])
        e[0] += 1
        e[1] += int(j.get("price") or 0) if j.get("status") == "done" else 0
    out["top_users"] = [{"id": k, "name": names.get(k, str(k)), "jobs": v[0], "sum": v[1]}
                        for k, v in sorted(cnt.items(), key=lambda kv: -kv[1][0])[:8]]
    out["failed"] = [{"kind": j.get("kind"), "error": (j.get("error") or "")[:120], "at": j.get("created_at")}
                     for j in jobs if j.get("status") == "failed"][:8]
    fn = CFG.get("stats_fn")
    if fn:
        try:
            out["bot"] = fn()
        except Exception:  # noqa: BLE001
            log.warning("Bot statistikasi olinmadi", exc_info=True)
    return out


# ---------------------------------------------------------------- HTTP qatlami
def client_ip(headers, peer):
    ip = headers.get("x-real-ip") or ""
    if not ip:
        xff = [p.strip() for p in (headers.get("x-forwarded-for") or "").split(",") if p.strip()]
        ip = xff[-1] if xff else peer
    return ip or "unknown"


CORE_SEO = {
    "prezentatsiya": ("Prezentatsiya buyurtma berish", "Chiroyli dizayndagi tayyor slaydlar (.pptx). Mavzuni yozasiz, bir necha daqiqada tayyor bo'ladi.", 3000,
                      ["Mavzuni yozing", "Slayd sonini tanlang (10–30)", "Dizayn uslubini tanlang", "Tayyor .pptx faylni yuklab oling"]),
    "mustaqil-ish": ("Mustaqil ish tayyorlash", "Reja, kirish, asosiy qism va xulosa bilan mustaqil ta'lim ishi (.docx, PDF).", 3000,
                     ["Mavzuni yozing", "Betlar sonini tanlang (10–30)", "Buyurtma bering", "Word va PDF faylni yuklab oling"]),
    "kurs-ishi": ("Kurs ishi va loyiha", "Hisob-kitobli, dasturlash yoki nazariy kurs ishi.", 60000,
                  ["Kurs ishi turini tanlang", "Mavzuni yozing", "Buyurtma bering", "Tayyor faylni yuklab oling"]),
    "misol-yechish": ("Misol yechish", "Matematika, fizika, informatika va boshqa fanlardan masala yechimi, bosqichma-bosqich.", 8000,
                      ["Masala matnini yoki rasmini yuboring", "Fanni tanlang", "Yechimni oling"]),
    "konspekt": ("Qo'l konspekti", "Daftarga qo'lda yozilgandek chiroyli konspekt (PDF).", 2000,
                 ["Mavzuni yozing", "Betlar sonini tanlang", "PDF faylni yuklab oling"]),
}


SEO_TEXT = {
    "mustaqil-ish": [
        ("Mustaqil ish nima?", "Mustaqil ish — talaba fan bo'yicha mavzuni o'zi o'rganib, reja, kirish, asosiy qism, xulosa va adabiyotlar ro'yxati bilan yozadigan ta'lim ishi. MaximusX mavzuni yozishingiz bilan shu tuzilishda tayyor Word (.docx) va PDF fayl beradi."),
        ("Bet sonini qanday tanlayman?", "10 dan 30 betgacha tanlanadi. 10–11 bet 3 000 so'm, 12–17 bet 4 000 so'm, 18–24 bet 5 000 so'm, 25–30 bet 6 000 so'm."),
        ("Titul varaq bormi?", "Ha. Universitet, fakultet, kafedra, ism va guruhni bir marta yozasiz — keyingi buyurtmalarda bot o'zi eslab qoladi."),
        ("Qancha vaqtda tayyor bo'ladi?", "Odatda bir necha daqiqada. Tayyor bo'lgach fayl Telegramga keladi va saytdagi «Mening ishlarim» bo'limida saqlanadi."),
    ],
    "prezentatsiya": [
        ("Qanday dizaynlar bor?", "9 xil professional dizayn uslubi: har birida o'z ranglari, shriftlari va shakllari bor. Buyurtma berayotganda o'zingizga yoqqanini tanlaysiz."),
        ("Slayd soni va narx?", "10–30 slayd. 10–11 slayd 3 000 so'm, 12–17 slayd 4 000 so'm, 18–24 slayd 5 000 so'm, 25–30 slayd 6 000 so'm."),
        ("Faylni tahrirlash mumkinmi?", "Ha, fayl .pptx formatida — PowerPoint va Google Slides'da erkin tahrirlanadi."),
    ],
}


def _seo_services():
    out = {}
    for k, v in CORE_SEO.items():
        out[k] = {"title": v[0], "about": v[1], "price": v[2], "steps": v[3]}
    fn = CFG.get("xz_schema_fn")
    try:
        for s in (fn() if fn else []):
            if s["key"] in out or s["key"] in ("hujjat_r",):
                continue
            out[s["key"]] = {"title": s["title"], "about": s["about"], "price": s.get("from_price") or 0,
                             "steps": [f["label"] for f in s["fields"] if f.get("label")][:5] + ["Tayyor faylni yuklab oling"]}
    except Exception:  # noqa: BLE001
        pass
    return out


def service_pages():
    return list(_seo_services().keys())


def render_service_page(slug, host_hint):
    import html as _h
    sv = _seo_services().get(slug)
    if not sv:
        return None
    base = (CFG["public_url"] or (("https://" + host_hint) if host_hint else "")).rstrip("/")
    e = _h.escape
    price = ("%s so'mdan" % "{:,}".format(sv["price"]).replace(",", " ")) if sv["price"] else "Narxi hajmga qarab"
    title = "%s | MaximusX" % sv["title"]
    desc = "%s %s. Telegram bot va saytda." % (sv["about"], price)
    ld = json.dumps({"@context": "https://schema.org", "@type": "Service", "name": sv["title"], "description": sv["about"],
                     "provider": {"@type": "Organization", "name": "MaximusX", "url": base + "/"},
                     "areaServed": "UZ", "inLanguage": "uz"}, ensure_ascii=False)
    steps = "".join("<li>%s</li>" % e(x) for x in sv["steps"])
    faq = SEO_TEXT.get(slug) or [
        ("Fayl qanday formatda keladi?", "Tayyor fayl Word (.docx), PDF yoki PowerPoint (.pptx) ko'rinishida Telegramga va saytga keladi."),
        ("Narxi qancha?", price + ". To'lov kartaga o'tkazma yoki Click orqali, balans bot va saytda bitta."),
        ("Qancha vaqt ketadi?", "Odatda bir necha daqiqa."),
    ]
    faq_html = "".join("<div class='c'><b>%s</b><p style='margin:6px 0 0'>%s</p></div>" % (e(q_), e(a_)) for q_, a_ in faq)
    ld_faq = json.dumps({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q_, "acceptedAnswer": {"@type": "Answer", "text": a_}} for q_, a_ in faq]}, ensure_ascii=False)
    others = "".join('<a href="/x/%s">%s</a>' % (k, e(v["title"])) for k, v in list(_seo_services().items())[:14] if k != slug)
    return ("<!doctype html><html lang=\"uz\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>%s</title><meta name=\"description\" content=\"%s\"><link rel=\"canonical\" href=\"%s/x/%s\">"
            "<meta property=\"og:title\" content=\"%s\"><meta property=\"og:description\" content=\"%s\">"
            "<meta property=\"og:image\" content=\"%s/icons/icon-512.png\"><link rel=\"icon\" href=\"/icons/icon-192.png\">"
            "<script type=\"application/ld+json\">%s</script><script type=\"application/ld+json\">%s</script>"
            "<style>body{font:16px/1.6 system-ui,Segoe UI,Arial;margin:0;background:#f4f6ff;color:#0f1530}main{max-width:720px;margin:0 auto;padding:28px 18px}"
            "h1{font-size:30px;line-height:1.2}.c{background:#fff;border:1px solid #dfe4f7;border-radius:18px;padding:20px;margin:16px 0}"
            ".b{display:inline-block;background:linear-gradient(135deg,#2347d9,#6b3cf0);color:#fff;text-decoration:none;font-weight:800;padding:14px 26px;border-radius:999px}"
            ".o a{display:inline-block;margin:4px 6px 4px 0;padding:6px 12px;border:1px solid #dfe4f7;border-radius:999px;color:#2347d9;text-decoration:none;font-size:14px;background:#fff}"
            "</style></head><body><main><p><a href=\"/\">&larr; MaximusX</a></p><h1>%s</h1><p>%s</p>"
            "<div class=\"c\"><b>%s</b><ol>%s</ol></div>%s"
            "<p><a class=\"b\" href=\"/\">Saytda buyurtma berish</a> &nbsp; <a href=\"https://t.me/Maximus_Xbot\">yoki Telegram bot</a></p>"
            "<h2 style=\"font-size:18px;margin-top:28px\">Boshqa xizmatlar</h2><div class=\"o\">%s</div></main></body></html>"
            % (e(title), e(desc), base, e(slug), e(title), e(desc), base, ld.replace("</", "<\\/"), ld_faq.replace("</", "<\\/"), e(sv["title"]), e(sv["about"]),
               e(price), steps, faq_html, others))


def render_index(host_hint):
    with open(INDEX_PATH, "rb") as f:
        html = f.read().decode("utf-8")
    base = CFG["public_url"] or (("https://" + host_hint) if host_hint else "")
    html = html.replace("__SITE__", base.rstrip("/"))
    metas = []
    for env, name in (("GOOGLE_VERIF", "google-site-verification"), ("YANDEX_VERIF", "yandex-verification"),
                      ("BING_VERIF", "msvalidate.01")):
        raw = (os.environ.get(env) or "").strip()
        m = re.search(r'content\s*=\s*["\']([^"\']+)["\']', raw)
        code = (m.group(1) if m else raw).strip()
        if re.fullmatch(r"[A-Za-z0-9_\-]{8,120}", code):
            metas.append('<meta name="%s" content="%s">' % (name, code))
    if metas:
        html = html.replace("</head>", "\n".join(metas) + "\n</head>", 1)
    return html.encode("utf-8")


def _verif_file(path):
    """Google/Yandex fayl orqali tasdiqlash. Faqat ruxsat etilgan nomlar (aks holda boshqalar ham tasdiqlab olishi mumkin)."""
    name = path.lstrip("/")
    ok_g = {"google015f5f788143cbc9.html"} | {x.strip() for x in (os.environ.get("GOOGLE_FILE") or "").split(",") if x.strip()}
    ok_y = {"yandex_c81849c31668269d.html"} | {x.strip() for x in (os.environ.get("YANDEX_FILE") or "").split(",") if x.strip()}
    if re.fullmatch(r"google[0-9a-f]{16}\.html", name) and name in ok_g:
        return ("google-site-verification: %s" % name).encode("utf-8"), "text/html; charset=utf-8"
    m = re.fullmatch(r"yandex_([0-9a-f]{8,32})\.html", name)
    if m and name in ok_y:
        return ('<html>\n   <head>\n      <meta http-equiv="Content-Type" content="text/html; charset=UTF-8">\n   </head>\n'
                '   <body>Verification: %s</body>\n</html>' % m.group(1)).encode("utf-8"), "text/html; charset=utf-8"
    return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MaximusX"
    sys_version = ""

    def log_message(self, fmt, *args):   # standart access-log o'chirilgan (shovqin)
        pass

    def _send(self, status, body=b"", ctype="application/json; charset=utf-8", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (extra or {}):
            self.send_header("Cache-Control", "no-store")
        for k, v in SECURITY.items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, obj, extra=None):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), extra=extra)

    def _dispatch(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        method = "GET" if self.command == "HEAD" else self.command
        hdrs = {k.lower(): v for k, v in self.headers.items()}
        # O'z domenimizda (maximusx.uz) http ochilsa, https ga o'tkazish
        proto = (hdrs.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        fhost = (hdrs.get("x-forwarded-host") or hdrs.get("host") or "").split(",")[0].split(":")[0].strip().lower()
        if (proto == "http" and self.command in ("GET", "HEAD") and path != "/healthz" and fhost
                and not fhost.endswith((".railway.app", ".internal", ".localhost")) and fhost not in ("localhost", "127.0.0.1")):
            return self._send(301, b"", extra={"Location": "https://%s%s" % (fhost, self.path), "Cache-Control": "public, max-age=3600"})
        try:
            if path in ("/", "/index.html"):
                return self._send(200, render_index(hdrs.get("x-forwarded-host") or hdrs.get("host")),
                                  "text/html; charset=utf-8")
            vf = _verif_file(path)
            if vf:
                return self._send(200, vf[0], vf[1], extra={"Cache-Control": "no-cache"})
            if path == "/optimus.apk":
                fp = os.path.join(HERE, "web", "optimus.apk")
                if not os.path.isfile(fp):
                    return self._json(404, {"error": "Topilmadi"})
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), "application/vnd.android.package-archive",
                                      extra={"Content-Disposition": 'attachment; filename="MaximusX.apk"',
                                             "Cache-Control": "no-cache"})
            if path == "/.well-known/assetlinks.json":
                fp = os.path.join(HERE, "web", ".well-known", "assetlinks.json")
                if not os.path.isfile(fp):
                    return self._json(404, {"error": "Topilmadi"})
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), "application/json", extra={"Cache-Control": "no-cache"})
            mp = re.fullmatch(r"/previews/([a-z0-9_]{2,24})\.jpg", path)
            if mp:
                fp = os.path.join(THEMES["preview_dir"] or "", mp.group(1) + ".jpg")
                if mp.group(1) not in {t["key"] for t in theme_list()} or not os.path.isfile(fp):
                    return self._json(404, {"error": "Topilmadi"})
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), "image/jpeg", extra=_IMG)
            static = STATIC.get(path)
            if static:
                fp = os.path.join(HERE, "web", static[0])
                with open(fp, "rb") as f:
                    data = f.read()
                rng = hdrs.get("range", "")
                if static[1] == "video/mp4" and rng.startswith("bytes="):
                    # Video uchun Range (iPhone/Safari talab qiladi)
                    try:
                        a, _, b = rng[6:].split(",")[0].partition("-")
                        start = int(a) if a else max(0, len(data) - int(b))
                        end = int(b) if (a and b) else len(data) - 1
                        end = min(end, len(data) - 1)
                        if start > end:
                            raise ValueError
                    except ValueError:
                        return self._send(416, b"", extra={"Content-Range": "bytes */%d" % len(data)})
                    ex = dict(static[2])
                    ex["Content-Range"] = "bytes %d-%d/%d" % (start, end, len(data))
                    return self._send(206, data[start:end + 1], static[1], extra=ex)
                return self._send(200, data, static[1], extra=static[2])
            if path == "/api/avatar":
                q = dict(urllib.parse.parse_qsl(parsed.query))
                try:
                    tg = int(q.get("u", ""))
                except ValueError:
                    return self._json(400, {"error": "Noto'g'ri so'rov"})
                if not CFG.get("bot_token") or not safe_eq(sign("av:%d" % tg)[:32], str(q.get("s", ""))):
                    return self._json(403, {"error": "Ruxsat yo'q"})
                img = avatar_bytes(tg)
                if not img:
                    return self._json(404, {"error": "Rasm yo'q"})
                ctype = "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"
                return self._send(200, img, ctype, extra={"Cache-Control": "private, max-age=3600"})
            if path == "/healthz":
                return self._json(200, {"ok": True})
            if path == "/robots.txt":
                base = (CFG["public_url"] or (("https://" + (hdrs.get("x-forwarded-host") or hdrs.get("host") or "")) if (hdrs.get("x-forwarded-host") or hdrs.get("host")) else "")).rstrip("/")
                txt = "User-agent: *\nAllow: /\nDisallow: /api/\n" + (("Sitemap: %s/sitemap.xml\n" % base) if base else "")
                return self._send(200, txt.encode("utf-8"), "text/plain; charset=utf-8")
            if path == "/sitemap.xml":
                host = hdrs.get("x-forwarded-host") or hdrs.get("host") or ""
                base = (CFG["public_url"] or (("https://" + host) if host else "")).rstrip("/")
                urls = "".join('<url><loc>%s/x/%s</loc><changefreq>monthly</changefreq><priority>0.7</priority></url>' % (base, k)
                               for k in service_pages())
                xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                       '<url><loc>%s/</loc><changefreq>weekly</changefreq><priority>1.0</priority></url>%s</urlset>' % (base, urls))
                return self._send(200, xml.encode("utf-8"), "application/xml; charset=utf-8",
                                  extra={"Cache-Control": "public, max-age=3600"})
            if path.startswith("/x/") and method == "GET":
                host = hdrs.get("x-forwarded-host") or hdrs.get("host") or ""
                page = render_service_page(path[3:].strip("/"), host)
                if page:
                    return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8",
                                      extra={"Cache-Control": "public, max-age=3600"})
                return self._json(404, {"error": "Topilmadi"})
            if not path.startswith("/api/"):
                return self._json(404, {"error": "Topilmadi"})
            body = b""
            if method == "POST":
                n = int(hdrs.get("content-length") or 0)
                if n > (21_000_000 if path in ("/api/xz/order", "/api/xz/quote", "/api/jobs") else 8_000_000 if path in ("/api/topup",) else 20000):
                    return self._json(413, {"error": "So'rov juda katta"})
                body = self.rfile.read(n) if n else b""
            ip = client_ip(hdrs, self.client_address[0])
            status, data = handle_api(method, path[4:], parsed.query, hdrs, body, ip)
            if status == 302:
                return self._send(302, b"", extra={"Location": data["location"]})
            return self._json(status, data)
        except ApiError as exc:
            return self._json(exc.status, {"error": exc.msg})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return None          # mijoz javobni kutmasdan uzilib ketdi (yopilgan oyna, uzilgan internet): xato emas
        except Exception:  # noqa: BLE001
            log.exception("API xatosi: %s %s", self.command, path)
            return self._json(500, {"error": "Ichki xatolik. Keyinroq urinib ko'ring."})

    do_GET = do_POST = do_HEAD = _dispatch

    def do_OPTIONS(self):
        self._send(204, b"", extra={"Allow": "GET, POST, HEAD, OPTIONS"})


_server = {"srv": None}


def start(admin_id, bot_token="", bot_username=None, port=None):
    """Botdan chaqiriladi. Server alohida oqimda ishlaydi, botni to'xtatmaydi."""
    if _server["srv"] is not None:
        return
    secret = os.environ.get("SESSION_SECRET") or ""
    if len(secret) < 32:
        base = bot_token or os.environ.get("BOT_TOKEN") or ""
        secret = hashlib.sha256(("optimus-session:" + base).encode()).hexdigest() if base else ""
    if len(secret) < 32:
        raise RuntimeError("SESSION_SECRET (32+ belgi) yoki BOT_TOKEN kerak")
    CFG.update(secret=secret, bot_token=(bot_token or os.environ.get("BOT_TOKEN") or ""), admin_id=int(admin_id or 0),
               bot_username=(os.environ.get("BOT_USERNAME") or bot_username or CFG["bot_username"]).lstrip("@"),
               public_url=(os.environ.get("SITE_PUBLIC_URL") or "").strip())
    port = int(port or os.environ.get("PORT") or 8080)
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    srv.daemon_threads = True
    _server["srv"] = srv
    threading.Thread(target=srv.serve_forever, name="webapp", daemon=True).start()
    log.info("Sayt serveri ishga tushdi: port %d", port)
    return srv
