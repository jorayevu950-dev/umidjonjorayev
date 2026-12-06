# -*- coding: utf-8 -*-
"""
AI mazmun generatori (aqlli rejim) - 3-versiya.

Muhim yaxshilanishlar:
  * Matn BO'LIM-BO'LIM yoziladi (bitta katta javob emas) - shu sababli
    matn to'liq, chuqur va mavzuga xos chiqadi, kesilib qolmaydi.
  * Har bir bo'lim sifat tekshiruvidan o'tadi: mavzu atamalari bormi,
    hajm yetarlimi. Yetishmasa - avtomatik qayta yoziladi.
  * Gemini 2.5 da "o'ylash" (thinking) tokenlari o'chiriladi - javob
    to'liq sig'adi (avval shu sababli javob kesilib, oflayn shablonga
    tushib qolardi).
  * 429/503 xatolarida kutib qayta urinish, model topilmasa - zaxira model.

Kalit bo'lmasa yoki internet ishlamasa - content_engine (oflayn) ishlatiladi.
"""

import contextvars
import base64
import random
import json
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import config
import i18n


class AIError(Exception):
    """AI bilan aloqadagi xatolik. status - HTTP kodi (bo'lsa)."""

    def __init__(self, message, status=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


# Oxirgi xatolik va statistika ( /ai buyrug'i uchun )
_STATE = {"error": "", "model": "", "calls": 0, "last_ok": ""}
_LOCK = threading.Lock()

# "Avtomatik o'chirgich": ketma-ket uzilishlarda AI ni bir muddat chetlab o'tamiz
_BREAKER = {"fails": 0, "until": 0.0}


def _breaker_open():
    return time.time() < _BREAKER["until"]


def _breaker_fail():
    with _LOCK:
        _BREAKER["fails"] += 1
        if _BREAKER["fails"] >= 3:
            _BREAKER["until"] = time.time() + 45
            _BREAKER["fails"] = 0


def _breaker_success():
    with _LOCK:
        _BREAKER["fails"] = 0
        _BREAKER["until"] = 0.0


# Jarayon ko'rsatkichi: bot "qotib qolmagan"ini foydalanuvchiga ko'rsatish uchun
# ---------------------------------------------------------------------------
# Har bir generatsiya (foydalanuvchi so'rovi) uchun ALOHIDA holat:
# jarayon ko'rsatkichi, vaqt byudjeti va bekor qilish belgisi.
# contextvars orqali oqimlarga (thread) uzatiladi - shuning uchun bir nechta
# foydalanuvchi bir vaqtda ishlaganda bir-biriga xalaqit bermaydi.
# ---------------------------------------------------------------------------
_CTX = contextvars.ContextVar("ai_ctx", default=None)


def _new_ctx():
    return {
        "progress": {"stage": "", "done": 0, "total": 0, "started": 0.0, "note": ""},
        "deadline": 0.0,
        "cancel": threading.Event(),
    }


def progress_new():
    """Yangi generatsiya boshida (bot handlerida, vazifalar yaratilishidan OLDIN) chaqiriladi."""
    ctx = _new_ctx()
    _CTX.set(ctx)
    return ctx


def _ctx():
    ctx = _CTX.get()
    if ctx is None:
        ctx = _new_ctx()
        _CTX.set(ctx)
    return ctx


def cancel_current():
    """Joriy generatsiyani bekor qiladi (yangi AI so'rovlari yuborilmaydi)."""
    ctx = _CTX.get()
    if ctx is not None:
        ctx["cancel"].set()


def _cancelled():
    ctx = _CTX.get()
    return bool(ctx is not None and ctx["cancel"].is_set())


def set_doc_hint(**kwargs):
    """Hujjat uchun ko'rsatmalar (no_title, img_n): shu so'rov kontekstiga yoziladi."""
    _ctx()["hint"] = dict(kwargs)


def _doc_hint():
    return dict(_ctx().get("hint") or {})


def _pmap(func, items, workers):
    """ThreadPoolExecutor.map, lekin joriy kontekstni (byudjet, jarayon) oqimlarga uzatadi."""
    ctx = contextvars.copy_context()
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(lambda item: ctx.copy().run(func, item), items))


def progress_reset(stage="", total=0):
    p = _ctx()["progress"]
    with _LOCK:
        p.update(stage=stage, done=0, total=total, started=time.time(), note="")


def progress_step(plus=1, stage=None, total=None):
    p = _ctx()["progress"]
    with _LOCK:
        if stage is not None:
            p["stage"] = stage
        if total is not None:
            p["total"] = total
        p["done"] += plus


def progress_snapshot():
    ctx = _CTX.get()
    with _LOCK:
        if ctx is not None:
            snap = dict(ctx["progress"])
        else:
            snap = {"stage": "", "done": 0, "total": 0, "started": 0.0, "note": ""}
    if snap.get("started"):
        snap["elapsed"] = time.time() - snap["started"]
    else:
        snap["elapsed"] = 0
    return snap


# Umumiy vaqt byudjeti (ai_document / ai_presentation ichida tekshiriladi)
def set_budget(seconds):
    """Shu so'rov (kontekst) uchun matn yozish byudjetini belgilaydi (ommaviy rejimda katta)."""
    _ctx()["budget"] = int(seconds)


def _start_budget(seconds=None):
    ctx = _ctx()
    sec = seconds or ctx.get("budget") or config.AI_BUDGET
    ctx["deadline"] = time.time() + max(30, int(sec))


def _stop_budget():
    _ctx()["deadline"] = 0.0


def _remaining():
    ctx = _CTX.get()
    if ctx is None or not ctx["deadline"]:
        return None
    return ctx["deadline"] - time.time()


def _budget_over():
    rem = _remaining()
    return rem is not None and rem <= 0


def _guard():
    """Bekor qilingan yoki vaqt tugagan bo'lsa - yangi so'rov yubormaymiz."""
    if _cancelled():
        raise AIError("Bekor qilindi")
    if _budget_over():
        raise AIError("AI vaqti tugadi")


def _can_retry():
    """Ixtiyoriy qayta yozish uchun vaqt yetarlimi (yana bitta to'liq so'rov sig'sa)."""
    rem = _remaining()
    return rem is None or rem > 35


def _req_timeout(t):
    """Bitta so'rovning kutish vaqti qolgan byudjetdan oshib ketmasin."""
    rem = _remaining()
    if rem is None:
        return t
    return max(10, min(t, int(rem) + 3))


def last_error():
    return _STATE["error"]


def _remember(**kwargs):
    with _LOCK:
        _STATE.update(kwargs)


def _bump_calls():
    with _LOCK:
        _STATE["calls"] += 1


SYSTEM = (
    "Sen O'zbekiston oliy o'quv yurtlari uchun akademik ishlar (referat, "
    "mustaqil ish, prezentatsiya) yozadigan mutaxassissan. "
    "Har bir gap mavzuga oid bo'lishi shart: aniq atama, texnologiya nomi, "
    "jarayon yoki amaliy misol keltiriladi. "
    "Umumiy, bo'sh gaplar (\"katta ahamiyatga ega\", \"dolzarb hisoblanadi\") "
    "yozilmaydi. "
    "MA'LUMOT ANIQLIGI QOIDALARI (eng muhim): "
    "1) Faqat keng ma'lum, ishonchli faktlarni yoz. "
    "2) Uydirma statistika, foiz, o'lchov, sana, reyting va raqam YOZMA. "
    "3) Uydirma tadqiqot, universitet, muassasa yoki olim nomini YOZMA; "
    "faqat dunyoga mashhur, aniq mavjud nomlarni ishlat. "
    "4) Aniq raqam o'rniga sifat ifodasini ishlat: \"sezilarli darajada\", "
    "\"ko'plab tadbirlar\", \"amaliyotda keng qo'llanadi\". "
    "5) Ishonching komil bo'lmasa - mavzuning umumiy, tekshirilgan "
    "tomonlarini yoz, to'qima. "
    "FORMULA QOIDASI: matematika, fizika, kimyo va texnika fanlarida formula kerak bo'lsa, "
    "uni gap ichiga YOZMA. Formulani alohida, ikkita dollar belgisi orasida LaTeX ko'rinishida yoz, "
    "lekin teskari chiziq o'rniga '@' belgisini ishlat, masalan: "
    "$$S=@int_{a}^{b}@left(f(x)-g(x)@right)dx$$ yoki $$x=@frac{-b@pm@sqrt{b^{2}-4ac}}{2a}$$. "
    "Formuladan keyin yangi gapda belgilarini tushuntir («bu yerda ...»). "
    "Faqat haqiqatan kerakli formulalarni yoz, har bir kichik bo'limda ko'pi bilan 1-2 ta. "
    "Formula bo'lmagan fanlarda formula yozma. "
    "RASM SO'ROVI (image_query) QOIDASI: ingliz tilida, 2-5 so'z; shu bo'limga xos aniq obyekt, "
    "hodisa yoki qurilmani ko'rsat (masalan «hydroelectric dam turbine», «soil erosion terraces»); "
    "«student», «book», «business», «office», «technology», «people» kabi umumiy so'zlarni yozma; "
    "bir ish ichida har bir image_query boshqa-boshqa va mavzuga o'ziga xos bo'lsin. "
    "Faqat so'ralgan JSON ni qaytarasan, hech qanday izoh qo'shmaysan."
)

# O'zbekcha mavzudan mazmunli so'zlarni ajratish uchun to'xtatuvchi so'zlar
_STOP = set(
    "va bilan uchun ham bu shu shunday ammo lekin yoki yana har bir kabi "
    "bo'yicha orqali emas eng juda ko'p o'z uning ular biz siz men deb esa "
    "chunki agar keyin oldin hozir yil yillarda asosiy masala muammo "
    "nima qanday qaysi necha sifat natija jarayon tizim soha rivoj "
    "shuningdek jami yana zarur kerak lozim".split()
)


# ---------------------------------------------------------------------------
# 1. Holat
# ---------------------------------------------------------------------------
def ai_available():
    return bool(config.AI_ENABLED)


def provider_name():
    if getattr(config, "ANTHROPIC_API_KEY", ""):
        return f"Claude ({config.ANTHROPIC_MODEL})"
    if config.GEMINI_API_KEY:
        return f"Gemini ({config.GEMINI_MODEL})"
    if config.OPENAI_API_KEY:
        return f"OpenAI-mos ({config.AI_MODEL})"
    return "Oflayn"


def mask_key(key):
    if not key:
        return "—"
    return key[:6] + "…" + key[-4:] if len(key) > 12 else "…"


def status_info():
    """ /ai buyrug'i uchun batafsil holat. """
    return {
        "enabled": ai_available(),
        "provider": provider_name(),
        "key": mask_key(getattr(config, "ANTHROPIC_API_KEY", "") or config.GEMINI_API_KEY or config.OPENAI_API_KEY),
        "model": _STATE["model"] or config.GEMINI_MODEL,
        "calls": _STATE["calls"],
        "last_error": _STATE["error"],
        "last_ok": _STATE["last_ok"],
    }


# ---------------------------------------------------------------------------
# 2. HTTP
# ---------------------------------------------------------------------------
def _http_json(url, payload, headers, timeout=None):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout or config.AI_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:500]
        try:
            _ra = float(exc.headers.get("retry-after")) if exc.headers.get("retry-after") else None
        except (TypeError, ValueError):
            _ra = None
        if exc.code in (401, 403) and (
            "ACCESS_TOKEN_TYPE_UNSUPPORTED" in detail or "API_KEY_INVALID" in detail
        ):
            raise AIError(
                "AI kaliti qabul qilinmadi. Yangi \"AQ.\" turidagi kalit hozircha "
                "Gemini API'da ishlamayapti - keys.txt ichida OpenRouter "
                "(OPENAI_API_KEY + OPENAI_BASE_URL) dan foydalanib ko'ring.",
                status=exc.code,
            ) from exc
        raise AIError(f"API xatosi {exc.code}: {detail}", status=exc.code, retry_after=_ra) from exc
    except urllib.error.URLError as exc:
        raise AIError(f"Internetga ulanmadi: {exc.reason}") from exc
    except Exception as exc:  # noqa: BLE001
        raise AIError(f"Ulanish xatosi: {exc}") from exc


def _gemini_models():
    models = [config.GEMINI_MODEL] + list(config.GEMINI_MODEL_FALLBACKS)
    out = []
    for m in models:
        m = (m or "").strip()
        if m and m not in out:
            out.append(m)
    return out


def _gemini_once(model, prompt, max_tokens, json_mode, system, temperature, timeout=None):
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={config.GEMINI_API_KEY}"
    )
    gen = {
        "temperature": temperature,
        "maxOutputTokens": int(max_tokens),
        "topP": 0.95,
    }
    if json_mode:
        gen["responseMimeType"] = "application/json"
    # 2.5 flash uchun "o'ylash"ni o'chiramiz - aks holda javob kesiladi
    if "2.5" in model and "pro" not in model.lower():
        gen["thinkingConfig"] = {"thinkingBudget": 0}

    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
               "generationConfig": gen}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}

    try:
        data = _http_json(url, payload, {"Content-Type": "application/json"}, timeout=timeout)
    except AIError as exc:
        # Ba'zi modellar thinkingConfig yoki json rejimini qabul qilmaydi
        if exc.status == 400 and "thinkingConfig" in gen:
            gen.pop("thinkingConfig", None)
            payload["generationConfig"] = gen
            data = _http_json(url, payload, {"Content-Type": "application/json"}, timeout=timeout)
        else:
            raise

    cand = (data.get("candidates") or [{}])[0]
    finish = cand.get("finishReason")
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))

    if not text.strip():
        block = (data.get("promptFeedback") or {}).get("blockReason")
        if block:
            raise AIError(f"AI so'rovni rad etdi ({block})", status=400)
        raise AIError("AI bo'sh javob qaytardi", status=503)
    if finish == "MAX_TOKENS":
        raise AIError("Javob to'liq sig'madi (MAX_TOKENS)", status=-1)
    if finish == "SAFETY":
        raise AIError("AI xavfsizlik filtri ishga tushdi", status=400)
    return text


def _openai_once(model, prompt, max_tokens, json_mode, system, temperature, timeout=None,
                base_url=None, api_key=None):
    base = (base_url or config.OPENAI_BASE_URL).rstrip("/")
    url = base + "/chat/completions"
    payload = {
        "model": model,
        "temperature": temperature,
        "max_tokens": int(max_tokens),
        "messages": [
            {"role": "system", "content": system or SYSTEM},
            {"role": "user", "content": prompt},
        ],
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key or config.OPENAI_API_KEY}",
    }
    try:
        data = _http_json(url, payload, headers, timeout=timeout)
    except AIError as exc:
        if exc.status == 400 and "response_format" in payload:
            payload.pop("response_format", None)
            data = _http_json(url, payload, headers, timeout=timeout)
        else:
            raise
    try:
        choice = data["choices"][0]
        text = choice["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise AIError("AI bo'sh javob qaytardi")
    if choice.get("finish_reason") == "length":
        raise AIError("Javob to'liq sig'madi (length)", status=-1)
    return text


# Balans/kalit xatosi bergan provayderlar (sessiyada qayta sinalmaydi)
_DEAD = {}
_DEAD_LOCK = threading.Lock()


def _is_dead(name):
    with _DEAD_LOCK:
        return bool(_DEAD.get(name))


def _mark_dead(name, reason=""):
    with _DEAD_LOCK:
        _DEAD[name] = reason or "xato"


# Eski versiyalarda bo'lmagan yordamchilar (bo'lsa - tegilmaydi)
if "_guard" not in globals():
    def _guard():
        return None
if "_req_timeout" not in globals():
    def _req_timeout(t):
        return t
if "_remaining" not in globals():
    def _remaining():
        return None


def _anthropic_once(model, prompt, max_tokens, json_mode, system, temperature, timeout=None):
    """Claude (Anthropic Messages API)."""
    url = config.ANTHROPIC_BASE_URL.rstrip("/") + "/v1/messages"
    sys_text = system or SYSTEM
    if json_mode:
        sys_text += (
            " Javobni FAQAT bitta yaroqli JSON ob'ekti sifatida qaytar: "
            "markdown, ``` belgilari va qo'shimcha izohsiz."
        )
    payload = {
        "model": model,
        "max_tokens": int(max_tokens),
        "system": sys_text,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        # «o'ylash» rejimi token chegarasini yeb, matn o'rniga bo'sh javob qoldirmasin
        "thinking": {"type": "disabled"},
    }
    headers = {
        "content-type": "application/json",
        "x-api-key": config.ANTHROPIC_API_KEY,
        "anthropic-version": config.ANTHROPIC_VERSION,
    }
    data = None
    for _ in range(3):
        try:
            data = _http_json(url, payload, headers, timeout=timeout)
            break
        except AIError as exc:
            low = str(exc).lower()
            # ba'zi modellar temperature yoki thinking parametrini qabul qilmasligi mumkin - usiz qayta urinamiz
            if exc.status == 400 and "temperature" in low and "temperature" in payload:
                payload.pop("temperature", None)
                continue
            if exc.status == 400 and "thinking" in low and "thinking" in payload:
                payload.pop("thinking", None)
                continue
            raise
    if data is None:
        raise AIError("Tizim javob bermadi")
    blocks = data.get("content") or []
    text = "".join(
        b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
    )
    if data.get("stop_reason") == "max_tokens":
        # matn kesilgan yoki umuman chiqmagan: token chegarasini oshirib qayta so'raladi
        raise AIError("Javob to'liq sig'madi (length)", status=-1)
    if not text.strip():
        raise AIError("AI bo'sh javob qaytardi (%s)" % (data.get("stop_reason") or "?"))
    return text


# Bir vaqtda ketadigan so'rovlar soni cheklovi (barcha foydalanuvchilar uchun umumiy)
_SEM = threading.BoundedSemaphore(max(1, int(config.AI_CONCURRENCY)))


class _Slot:
    """Navbat: bo'sh joy chiqquncha kutadi (bekor qilish/vaqt tugashini ham tekshiradi)."""

    def __enter__(self):
        while not _SEM.acquire(timeout=0.5):
            _guard()
        return self

    def __exit__(self, *exc):
        _SEM.release()
        return False


def _models_of(first, extra):
    out = []
    for m in [first] + list(extra or []):
        m = (m or "").strip()
        if m and m not in out:
            out.append(m)
    return out


def _retry_wait(exc, attempt):
    ra = getattr(exc, "retry_after", None)
    wait = ra if ra else min(16, 2 * (2 ** attempt))
    wait = min(float(wait), 30.0) + random.uniform(0, 1.5)
    rem = _remaining()
    if rem is not None:
        wait = min(wait, max(0.0, rem - 5))
    return wait


def _is_billing(exc):
    low = str(exc).lower()
    return any(k in low for k in ("credit balance", "insufficient", "billing", "balance is too low"))


def _ai_log(label, model, exc):
    """AI xatosini logga yozadi (Railway/jurnalda ko'rinadi) - provayder almashsa ham sezilsin."""
    try:
        import logging
        logging.getLogger("ai").warning("AI xato [%s%s]: %s", label, model, str(exc)[:300])
    except Exception:  # noqa: BLE001
        pass


def _try_provider(label, models, once, prompt, max_tokens, json_mode, system,
                  temperature, timeout, attempts, dead_name):
    """Bitta provayderning modellarini sinaydi. (matn yoki None, xatolar)"""
    errors = []
    for model in models:
        tokens = max_tokens
        for attempt in range(max(1, attempts)):
            _guard()
            try:
                with _Slot():
                    _guard()
                    text = once(model, prompt, tokens, json_mode, system, temperature,
                                _req_timeout(timeout))
                _remember(model=label + model)
                _breaker_success()
                return text, errors
            except AIError as exc:
                errors.append(f"{label}{model}: {exc}")
                _ai_log(label, model, exc)
                if exc.status == -1 and attempt < attempts - 1:
                    tokens = int(tokens * 1.6)
                    continue
                if exc.status in (429, 500, 502, 503, 504, 529) and attempt < attempts - 1:
                    wait = _retry_wait(exc, attempt)
                    if wait > 0:
                        time.sleep(wait)
                        continue
                if exc.status is None and not _budget_over():
                    _breaker_fail()
                if exc.status in (401, 402, 403) or _is_billing(exc):
                    _mark_dead(dead_name, str(exc)[:120])
                break
    return None, errors


def _call(prompt, max_tokens=8000, json_mode=True, system=None, temperature=None,
          timeout=None, models=None, attempts=None):
    """Bitta AI so'rovi.

    Provayderlar tartibi: Claude (kalit bo'lsa) -> Gemini -> OpenAI-mos (asosiy, zaxira).
    timeout   - bitta so'rov uchun kutish vaqti (soniya)
    models    - sinaladigan modellar ro'yxati (faqat Gemini uchun)
    attempts  - har bir model uchun urinishlar (429/5xx da kutib qayta urinadi)

    Ketma-ket uzilishlarda qisqa muddat "avtomatik o'chirgich" ishlaydi
    (bot osilib qolmasligi uchun).
    """
    temperature = config.AI_TEMPERATURE if temperature is None else temperature
    explicit = attempts is not None
    if not explicit:
        attempts = max(2, config.AI_ATTEMPTS)
    explicit_timeout = timeout is not None
    timeout = timeout or config.AI_TIMEOUT

    _guard()
    if _breaker_open():
        raise AIError("AI vaqtincha ishlamaydi (internet yoki limit) - oflayn rejim")

    _bump_calls()
    errors = []

    # 1) Claude (Anthropic)
    if config.ANTHROPIC_API_KEY and not _is_dead("claude"):
        text, errs = _try_provider(
            "claude: ", _models_of(config.ANTHROPIC_MODEL, config.ANTHROPIC_MODEL_FALLBACKS),
            _anthropic_once, prompt, max_tokens, json_mode, system, temperature,
            # uzun matn (bob) Claude'da 50 soniyadan oshishi mumkin - odatiy kutishni uzaytiramiz
            timeout if explicit_timeout else max(timeout, int(getattr(config, "ANTHROPIC_TIMEOUT", 90))),
            attempts if explicit else max(attempts, 3), "claude",
        )
        if text is not None:
            return text
        errors += errs

    # 2) Gemini
    if config.GEMINI_API_KEY and not _is_dead("gemini"):
        text, errs = _try_provider(
            "", [m for m in (models or _gemini_models()[:2]) if m],
            _gemini_once, prompt, max_tokens, json_mode, system, temperature, timeout,
            attempts, "gemini",
        )
        if text is not None:
            return text
        errors += errs

    # 3) OpenAI-mos (asosiy va zaxira)
    if config.OPENAI_API_KEY:
        provs = [("", config.OPENAI_BASE_URL, config.OPENAI_API_KEY,
                  _models_of(config.AI_MODEL, getattr(config, "AI_MODEL_FALLBACKS", [])))]
        bk_key = getattr(config, "OPENAI_API_KEY_BACKUP", "")
        if bk_key and bk_key != config.OPENAI_API_KEY:
            provs.append(("zaxira: ", config.OPENAI_BASE_URL_BACKUP, bk_key,
                          _models_of(config.AI_MODEL_BACKUP,
                                     getattr(config, "AI_MODEL_BACKUP_FALLBACKS", []))))
        for pname, base_url, api_key, prov_models in provs:
            dead_name = pname or "asosiy"
            if not prov_models or _is_dead(dead_name):
                continue

            def once(m, p, t, j, sy, temp, to, _b=base_url, _k=api_key):
                return _openai_once(m, p, t, j, sy, temp, to, base_url=_b, api_key=_k)

            text, errs = _try_provider(
                pname, prov_models, once, prompt, max_tokens, json_mode, system,
                temperature, timeout, attempts, dead_name,
            )
            if text is not None:
                return text
            errors += errs

    if errors:
        _remember(error=errors[-1][:400])
        raise AIError(errors[-1])
    raise AIError("AI kaliti sozlanmagan")


# ---------------------------------------------------------------------------
# 3. JSON yordamchilari
# ---------------------------------------------------------------------------
def _parse_json(text):
    if not text:
        raise AIError("Bo'sh javob")
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                pass
        raise AIError("AI javobi JSON formatida emas")


def _json_call(prompt, max_tokens=6000, system=SYSTEM, temperature=None, **kwargs):
    """JSON so'raydi; buzuq chiqsa bir marta qayta so'raydi."""
    text = _call(prompt, max_tokens, True, system, temperature, **kwargs)
    try:
        return _parse_json(text)
    except AIError:
        retry = (
            prompt
            + "\n\nMUHIM: javobni faqat yaroqli, to'liq JSON ko'rinishida qaytar. "
              "Matnni qisqartir, lekin JSON ni buzma."
        )
        return _parse_json(_call(retry, max_tokens, True, system, temperature, **kwargs))


def _s(value, limit=None):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if limit and len(text) > limit:
        cut = text[:limit]
        dot = cut.rfind(". ")
        text = cut[:dot + 1] if dot > limit * 0.6 else cut.rstrip() + "…"
    return text


def _list(value, max_items=None):
    if isinstance(value, str):
        value = [value]
    out = [_s(v) for v in (value or []) if _s(v)]
    return out[:max_items] if max_items else out


def _stats(value, max_items=3):
    """Slayd ko'rsatkichlari: [{"value": "70 %", "label": "..."}] (faqat to'liq juftliklar)."""
    out = []
    for item in (value or []):
        if not isinstance(item, dict):
            continue
        val = _s(item.get("value"), 14)
        label = _s(item.get("label"), 46)
        if val and label and len(val) <= 14:
            out.append({"value": val, "label": label})
        if len(out) >= max_items:
            break
    return out


def _chart(value):
    """AI taklif qilgan diagramma: faqat to'g'ri tuzilgan bo'lsa qaytariladi."""
    if not isinstance(value, dict):
        return None
    ctype = str(value.get("type") or "").lower().strip()
    if ctype not in ("bar", "line", "pie"):
        return None
    labels = [_s(x, 28) for x in (value.get("labels") or []) if _s(x, 28)]
    nums = []
    for v in (value.get("values") or []):
        try:
            f = float(str(v).replace(" ", "").replace(",", "."))
        except (TypeError, ValueError):
            return None
        if f != f or abs(f) > 1e12:
            return None
        nums.append(f)
    if not (2 <= len(labels) <= 8) or len(labels) != len(nums):
        return None
    if ctype == "pie" and (any(n < 0 for n in nums) or sum(nums) <= 0):
        return None
    return {"type": ctype, "title": _s(value.get("title"), 70), "labels": labels,
            "values": nums, "unit": _s(value.get("unit"), 10)}


def _formulas(value, max_items=2):
    """Slayd formulalari (LaTeX, '@' belgili): faqat o'qiladigan, o'rtacha uzunlikdagilar."""
    if isinstance(value, str):
        value = [value]
    out = []
    for f in (value or []):
        t = re.sub(r"\s+", " ", str(f or "")).strip().strip("$").strip()
        if 2 <= len(t) <= 220 and t not in out:
            out.append(t)
    return out[:max_items]


_FORMULA_IN_TEXT = re.compile(r"\$\$(.+?)\$\$|\$([^$\n]{2,160}?)\$", re.S)


def _pull_loose(text):
    """Dollarsiz yozilib qolgan «@lim @sqrt...» kabi LaTeX bo'lagini topib, formulaga ajratadi."""
    if "@" not in text or "$" in text:
        return text, None
    toks = text.split(" ")

    def mathy(t):
        return "@" in t or bool(re.search(r"[_^{}\\|=<>]", t))

    idx = [i for i, t in enumerate(toks) if "@" in t]
    first, last = idx[0], idx[-1]
    while last + 1 < len(toks) and (mathy(toks[last + 1]) or re.fullmatch(r"[A-Za-z0-9]{1,2}", toks[last + 1])):
        last += 1
    while first - 1 >= 0 and mathy(toks[first - 1]):
        first -= 1
    formula = " ".join(toks[first:last + 1])
    tail = re.search(r"[,.;:]+$", formula)
    punct = tail.group(0) if tail else ""
    formula = formula.rstrip(",.;:").strip()
    if len(formula) < 3:
        return text, None
    rebuilt = toks[:first] + ["(formula)" + punct] + toks[last + 1:]
    return " ".join(rebuilt), formula


def _pull_formulas(bullets):
    """Punkt ichiga yozilib qolgan $...$ formulalarni ajratib oladi (slaydda alohida chiziladi)."""
    found, clean = [], []
    for b in bullets:
        b, loose = _pull_loose(str(b))
        if loose:
            found.append(loose)
        def grab(m):
            f = (m.group(1) or m.group(2) or "").strip()
            if f and "@" not in f and "\\" not in f and len(f) <= 24:
                return f            # oddiy ifoda (S_n, a_1+a_2): gap ichida qoladi, slaydda indeks bo'lib chiziladi
            if f:
                found.append(f)
            return "(formula)"
        text = _FORMULA_IN_TEXT.sub(grab, str(b))
        clean.append(re.sub(r"\s{2,}", " ", text).strip())
    return clean, found


def _plot(value):
    """Matematik grafik tavsifi: faqat hisoblanadigan va to'g'ri bo'lsagina qaytariladi (plot_img tekshiradi)."""
    if not isinstance(value, dict):
        return None
    try:
        import plot_img

        return plot_img.validate(value)
    except Exception:  # noqa: BLE001
        return None


def _diagram(value):
    """Sxema: {"kind": "stack"|"flow", "title": "...", "items": [{"label": "...", "note": "..."}]}, 3-5 band."""
    if not isinstance(value, dict):
        return None
    kind = str(value.get("kind") or "").lower().strip()
    items = []
    for it in (value.get("items") or [])[:5]:
        if isinstance(it, dict):
            label, note = _s(it.get("label"), 28), _s(it.get("note"), 48)
        else:
            label, note = _s(it, 28), ""
        if label:
            items.append({"label": label, "note": note})
    if kind not in ("stack", "flow") or len(items) < 3:
        return None
    return {"kind": kind, "title": _s(value.get("title"), 60), "items": items}


def _slide_extras(raw):
    """Slayd maydonlari: takeaway, notes, chart, formulas, plot, diagram."""
    return {
        "takeaway": _s(raw.get("takeaway"), 150),
        "notes": _s(raw.get("notes"), 600),
        "chart": _chart(raw.get("chart")),
        "formulas": _formulas(raw.get("formulas")),
        "plot": _plot(raw.get("plot")),
        "diagram": _diagram(raw.get("diagram")),
    }


def _clean_topic(topic):
    return re.sub(r"\s+", " ", (topic or "").strip()).strip("«»\"' ")


def _wc(text):
    return len(re.findall(r"[\w'’-]+", text or ""))


def _keywords(topic, limit=6):
    words = re.findall(r"[A-Za-zÀ-ÿА-яЎўҚқҒғҲҳ'’-]+", (topic or "").lower())
    good = []
    for w in words:
        w = w.strip("-'’")
        if len(w) >= 4 and w not in _STOP and w not in good:
            good.append(w)
    return good[:limit]


def _has_keyword(text, keywords):
    low = (text or "").lower()
    return any(k in low for k in keywords)


def _chapter_count(size):
    size = int(size)
    if size <= 8:
        return 3
    if size <= 12:
        return 4
    if size <= 20:
        return 5
    if size <= 25:
        return 6
    return 7


# ---------------------------------------------------------------------------
# 4. Reja
# ---------------------------------------------------------------------------
def _src(info, limit=3500):
    """Manba (kitob/maqola) matni bo'lsa, promptga qo'shiladigan blok."""
    text = str((info or {}).get("manba") or "").strip()
    if len(text) < 120:
        return ""
    return ("\nMANBA MATN (mazmun asosan shundan olinsin, so'zma-so'z ko'chirilmasin):\n"
            + text[:limit] + "\n")


def ai_plan(topic, kind="referat", size=10, lang="uz"):
    """Mavzu bo'yicha bo'limlar rejasini tuzadi (foydalanuvchi tasdiqlaydi)."""
    topic = _clean_topic(topic)
    n = _chapter_count(int(size))
    WHAT = {
        "prezentatsiya": "prezentatsiya slaydlari",
        "referat": "referat",
        "mustaqil": "mustaqil ish",
        "amaliy": "amaliy hisobot",
        "tezis": "ilmiy tezis",
        "maqola": "ilmiy maqola",
    }
    what = WHAT.get(kind, "referat")
    prompt = f"""Mavzu: «{topic}»
Vazifa: shu mavzuda {size} {('slayd' if kind == 'prezentatsiya' else 'bet')} hajmli {what} uchun mantiqiy reja tuz.

Talablar:
- Aynan {n} ta bo'lim, har biri 3-7 so'z, o'zbek tilida, mavzuga xos.
- 1-bo'lim nazariy asos, o'rtadagilar tahlil va amaliyot, oxirgisi aniq va amaliy xulosa bo'lsin.
- Bo'limlar bir-birini takrorlamasin va «Kirish», «Xulosa» deb nomlanmasin.
- Umumiy bo'limlar («Tarixi», «Tushunchasi») o'rniga mavzuning aniq jihatlarini yoz.

{i18n.ai_directive(lang)}

Faqat shu JSON: {{"plan": ["bo'lim nomi", "..."]}}"""
    # Reja uchun qisqa muddat: javob kelmasa bot osilib qolmasin
    data = _json_call(
        prompt,
        max_tokens=1200,
        temperature=0.5,
        timeout=config.PLAN_TIMEOUT,
        models=[config.GEMINI_MODEL] if config.GEMINI_API_KEY else None,
        attempts=1,
    )
    plan = _list((data or {}).get("plan"), 8)
    plan = [re.sub(r"^[\d\s.\-)]+", "", p).strip() for p in plan if len(p) > 3]
    if len(plan) < 3:
        raise AIError("Reja juda qisqa chiqdi")
    return plan[:n]


def _fix_titles(chapters):
    """Rejada «taklif» bobini odatiy akademik nomga almashtiradi."""
    for ch in chapters:
        low = str(ch.get("title") or "").lower()
        if "taklif" in low or "tavsiya" in low:
            ch["title"] = "Amaliy xulosa va natijalar"
    return chapters


def _outline(topic, info, plan, kind, size, lang="uz"):
    """Bo'limlar va kichik bo'limlar nomlari."""
    n_ch = _chapter_count(int(size))

    if plan:
        chapters = [{"title": _s(re.sub(r"^[\d\s.\-)]+", "", p), 90)} for p in plan[:7]]
        chapters = _fix_titles(chapters)
        chapters = [c for c in chapters if len(c["title"]) > 3]
    else:
        prompt = f"""MAVZU: «{topic}»
FAN: {info.get('fan') or '—'}
{_src(info, 1500)}

Aynan {n_ch} ta bob va har biriga 2-3 ta kichik bo'lim nomini tuz.
Har nom 3-7 so'z, o'zbek tilida, mavzuga xos, takrorlanmasin.

{i18n.ai_directive(lang)}

JSON: {{"chapters": [{{"title": "bob nomi", "subs": ["kichik bo'lim", "..."]}}]}}"""
        data = _json_call(prompt, max_tokens=1200, temperature=0.5)
        chapters = []
        for ch in (data or {}).get("chapters") or []:
            if not isinstance(ch, dict):
                continue
            title = _s(ch.get("title"), 90)
            subs = [_s(s, 90) for s in _list(ch.get("subs"), 3) if len(_s(s)) > 3]
            if title and len(subs) >= 2:
                chapters.append({"title": title, "subs": subs})

    if len(chapters) < 2:
        raise AIError("AI reja tuzilmasini bermadi")

    # Har bobda kamida 2 kichik bo'lim bo'lsin
    for ch in chapters:
        subs = ch.get("subs") or []
        while len(subs) < 2:
            base = ch["title"]
            subs.append(f"{base} bo'yicha tahlil" if not subs else f"{base}: amaliy jihatlar")
        ch["subs"] = subs[:3]
    return chapters[:7]


# ---------------------------------------------------------------------------
# 5. Bobni yozish
# ---------------------------------------------------------------------------
def _write_chapter(topic, info, ch_title, sub_titles, words_per_sub, keywords, _depth=0, kind="referat", lang="uz"):
    subs_txt = "\n".join(f"{i+1}. {t}" for i, t in enumerate(sub_titles))
    must = ", ".join(f"«{k}»" for k in keywords) if keywords else "mavzu atamalari"

    WORK = {
        "referat": "REFERAT",
        "mustaqil": "MUSTAQIL ISH",
        "amaliy": "AMALIY HISOBOT",
        "tezis": "TEZIS",
        "maqola": "ILMIY MAQOLA",
    }
    prompt = f"""Sen talaba uchun {WORK.get(kind, "REFERAT")} yozasan.

MAVZU: «{topic}»
FAN: {info.get('fan') or '—'}
{_src(info)}
BOB: «{ch_title}»
KICHIK BO'LIMLAR:
{subs_txt}

TALABLAR:
1. Har bir kichik bo'lim uchun 2-3 ta paragraf yoz. Har paragraf 60-85 so'z (3-5 gap).
2. Har bir paragrafda mavzuga oid aniq atama, texnologiya yoki usul nomi, imkon bo'lsa davlat/muassasa misoli bo'lsin.
3. Quyidagi atamalardan albatta foydalan: {must}.
4. TAQIQLANADI: umumiy bo'sh gaplar («katta ahamiyatga ega», «dolzarb hisoblanadi», «kundan-kunga ortib bormoqda»), bir xil boshlanadigan gaplar, takrorlar.
5. Ishonching komil bo'lmagan raqam yoki sanani yozma — o'rniga sifat bahosi ishlat.
6. Har bir kichik bo'lim uchun ingliz tilida rasm qidiruv so'zi (image_query, 2-5 so'z, aynan shu bo'lim mazmunini tasvirlaydigan aniq obyekt) va o'zbekcha qisqa izoh (image_caption) yoz.

JSON:
{{"subs": [{{"title": "...", "paras": ["...", "..."], "image_query": "...", "image_caption": "..."}}]}}

{i18n.ai_directive(lang)}

Faqat JSON qaytar. Kichik bo'limlar soni aynan {len(sub_titles)} ta bo'lsin."""

    data = _json_call(prompt, max_tokens=5200, temperature=0.65)
    raw_subs = (data or {}).get("subs") or []

    subs = []
    for i, sub in enumerate(raw_subs):
        if not isinstance(sub, dict):
            continue
        title = sub_titles[i] if i < len(sub_titles) else _s(sub.get("title"), 90)
        paras = [p for p in _list(sub.get("paras")) if _wc(p) >= 25]
        if not paras:
            continue
        subs.append({
            "title": title,
            "paras": paras[:4],
            "image_query": _s(sub.get("image_query"), 80),
            "image_caption": _s(sub.get("image_caption"), 120),
        })

    # Yetishmagan kichik bo'limlarni to'ldirishga urinamiz
    if len(subs) < len(sub_titles):
        have = {s["title"] for s in subs}
        missing = [t for t in sub_titles if t not in have]
        if missing and _can_retry():
            subs.extend(_retry_missing(topic, info, ch_title, missing, words_per_sub, keywords, lang))

    if not subs:
        raise AIError("Bob matni yozilmadi")

    total = sum(_wc(p) for s in subs for p in s["paras"])
    text_all = " ".join(p for s in subs for p in s["paras"])

    # Sifat: hajm yoki mavzu atamalari yetishmasa - qayta yozamiz
    need_words = int(words_per_sub * len(sub_titles) * 0.45)
    need_retry = total < need_words or (keywords and not _has_keyword(text_all, keywords))
    if need_retry and _depth == 0 and _can_retry():
        try:
            again = _write_chapter(
                topic, info, ch_title, sub_titles, int(words_per_sub * 1.15), keywords, _depth=1, lang=lang
            )
            again_total = sum(_wc(p) for s in again for p in s["paras"])
            if again_total > total or not _has_keyword(text_all, keywords):
                subs = again
        except AIError:
            pass

    return subs


def _retry_missing(topic, info, ch_title, missing, words_per_sub, keywords, lang="uz"):
    """Yetishmayotgan kichik bo'limlarni alohida so'rov bilan yozadi."""
    subs_txt = "\n".join(f"{i+1}. {t}" for i, t in enumerate(missing))
    must = ", ".join(f"«{k}»" for k in keywords) if keywords else "mavzu atamalari"
    prompt = f"""MAVZU: «{topic}»  |  BOB: «{ch_title}»
Quyidagi kichik bo'limlar uchun matn yoz:
{subs_txt}

Har biriga 2-3 paragraf, har paragraf {int(words_per_sub*0.4)}-{int(words_per_sub*0.6)} so'z.
Mavzuga oid aniq atama va misollar bo'lsin: {must}.
Har biriga inglizcha image_query va o'zbekcha image_caption yoz.

{i18n.ai_directive(lang)}

JSON: {{"subs": [{{"title": "...", "paras": ["..."], "image_query": "...", "image_caption": "..."}}]}}"""
    try:
        data = _json_call(prompt, max_tokens=4000, temperature=0.65)
    except AIError:
        return []
    out = []
    for i, sub in enumerate((data or {}).get("subs") or []):
        if not isinstance(sub, dict):
            continue
        paras = [p for p in _list(sub.get("paras")) if _wc(p) >= 25]
        if not paras:
            continue
        out.append({
            "title": missing[i] if i < len(missing) else _s(sub.get("title"), 90),
            "paras": paras[:4],
            "image_query": _s(sub.get("image_query"), 80),
            "image_caption": _s(sub.get("image_caption"), 120),
        })
    return out


# ---------------------------------------------------------------------------
# 6. Hujjat (referat / mustaqil ish)
# ---------------------------------------------------------------------------
_PARA_ROLES = [
    "asosiy tushuncha, ta'rif va mohiyati (aniq atamalar bilan)",
    "ishlash/qo'llanish tamoyili va aniq misol (qurilma, usul yoki holat nomi bilan)",
    "amaliy tavsiya, hisob-kitob yoki o'lchov usuli",
    "afzalliklari va kamchiliklari, qiyoslash",
    "zamonaviy yondashuv va amaliy ahamiyati",
]


def _paragraph_plan(size, n_ch, n_subs, img_n, no_title):
    """Har bir kichik bo'lim uchun nechta abzats yozish kerakligi (sahifa hisobi bilan, +30% zaxira)."""
    fixed = 4 + (0 if no_title else 1)  # reja/mundarija + kirish + xulosa + adabiyotlar (+ titul)
    pages_ch = max(n_ch, size - fixed)
    lines = pages_ch * 30 - 5 * n_ch - 2.8 * n_ch - 2.1 * n_subs - 11 * max(0, img_n)
    lines = max(lines, n_subs * 7)
    words = lines * 8.6 * 1.3
    total = max(n_subs, int(round(words / 95.0)))
    base, extra = divmod(total, max(1, n_subs))
    plan = [base] * n_subs
    step = n_subs / extra if extra else 0
    for k in range(extra):
        plan[min(n_subs - 1, int(k * step))] += 1
    return plan


def _write_sub(topic, info, ch_title, sub_title, sibling_titles, paras_n, kind, lang, keywords,
               existing=None, start=0):
    """Bitta kichik bo'lim matni: paras_n ta abzats + rasm so'rovi (kichik, tez so'rov)."""
    WORK = {"referat": "REFERAT", "mustaqil": "MUSTAQIL ISH", "amaliy": "AMALIY HISOBOT",
            "tezis": "TEZIS", "maqola": "ILMIY MAQOLA"}
    must = ", ".join(f"«{k}»" for k in keywords) if keywords else "mavzu atamalari"
    roles = "\n".join(f"  {i + 1}-abzats: {_PARA_ROLES[(start + i) % len(_PARA_ROLES)]}" for i in range(paras_n))
    cont = ""
    if start:
        cont = (f"\nBu kichik bo'limning DAVOMI: undan oldingi {start} ta abzatsda tushuncha va ta'riflar "
                "allaqachon berilgan, shuning uchun ta'rifni takrorlama - quyidagi rollar bo'yicha yangi ma'lumot ber.")
    others = "; ".join(t for t in sibling_titles if t != sub_title)[:300]
    avoid = ""
    if existing:
        avoid = "\nBu kichik bo'limda allaqachon yozilgan gaplarni takrorlama:\n" + " ".join(existing)[:700]
    prompt = f"""Sen talaba uchun {WORK.get(kind, "REFERAT")} yozasan.

MAVZU: «{topic}»
FAN: {info.get('fan') or '—'}
{_src(info, 1800)}
BOB: «{ch_title}»
SHU KICHIK BO'LIM: «{sub_title}»
Boshqa kichik bo'limlar (ularni takrorlama): {others or '—'}{cont}{avoid}

TALABLAR:
1. Aynan {paras_n} ta abzats yoz. Har abzats 85-105 so'z (4-6 gap):
{roles}
2. Har abzatsda aniq atama, qurilma/usul/standart nomi, o'lchov birligi yoki haqiqiy misol bo'lsin. To'la, mazmunli, ma'lumotga boy matn.
3. Atamalardan foydalan: {must}.
4. TAQIQ: «katta ahamiyatga ega», «dolzarb hisoblanadi», «kundan-kunga ortib bormoqda» kabi bo'sh gaplar; bir xil boshlanadigan gaplar; takrorlar.
5. Ishonching komil bo'lmagan raqam yoki sanani yozma: o'rniga sifat bahosi ishlat.
6. image_query: ingliz tilida 2-5 so'z, shu kichik bo'limga xos aniq obyekt. image_caption: o'zbekcha qisqa izoh.

{i18n.ai_directive(lang)}

JSON: {{"paras": ["..."], "image_query": "...", "image_caption": "..."}}"""
    data = _json_call(prompt, max_tokens=max(1800, 520 * paras_n + 500), temperature=0.62)
    paras = [p for p in _list((data or {}).get("paras")) if _wc(p) >= 25]
    if not paras:
        raise AIError("Kichik bo'lim matni yozilmadi")
    return {
        "paras": paras[:paras_n + 1],
        "image_query": _s((data or {}).get("image_query"), 80),
        "image_caption": _s((data or {}).get("image_caption"), 120),
    }


def _write_sub_retry(*args, **kwargs):
    """Kichik bo'lim matni: xato bo'lsa (limit, uzilish) kutib, 3 martagacha qayta urinadi."""
    for attempt in range(3):
        try:
            return _write_sub(*args, **kwargs)
        except AIError as exc:
            if _cancelled() or _budget_over():
                return None
            _remember(error=str(exc)[:400])
            if getattr(exc, "status", None) in (400, 401, 402, 403, 404):
                return None  # kalit, hisob yoki model xatosi: qayta urinish foydasiz
            # «avtomatik o'chirgich» ochilgan bo'lsa - yopilishini kutamiz
            waited = 0
            while _breaker_open() and waited < 50 and not _budget_over():
                time.sleep(2)
                waited += 2
            time.sleep(1.5 + attempt * 2.5 + random.random() * 1.5)
    return None


def ai_document(topic, info, size=10, plan=None, kind="referat", lang="uz"):
    """Kirish + boblar (har kichik bo'lim ALOHIDA, parallel) + xulosa + adabiyotlar."""
    topic = _clean_topic(topic)
    info = info or {}
    size = max(6, min(30, int(size)))
    keywords = _keywords(topic)
    hint = _doc_hint()
    no_title = bool(hint.get("no_title"))
    img_n = int(hint.get("img_n") or 0)

    progress_reset("reja va bo'limlar tuzilmoqda")
    _start_budget(max(int(config.AI_BUDGET), 170))
    chapters = _outline(topic, info, plan, kind, size, lang)
    n_ch = len(chapters)
    n_subs = sum(len(c["subs"]) for c in chapters)
    per_sub = _paragraph_plan(size, n_ch, n_subs, img_n, no_title)
    chapter_titles = [c["title"] for c in chapters]

    # Har kichik bo'lim 2 abzatsli bo'laklarga bo'linadi: so'rovlar kichik va ko'p bo'lib parallel ketadi (tez)
    jobs = []
    idx = 0
    for ci, ch in enumerate(chapters):
        titles = list(ch["subs"])
        for si, st in enumerate(ch["subs"]):
            total_p = per_sub[idx]
            idx += 1
            start = 0
            while total_p > 0:
                n = 2 if total_p >= 2 else 1
                if total_p == 3:
                    n = 3  # 2+1 o'rniga bitta uch abzatsli bo'lak
                jobs.append(("sub", (ci, si, ch["title"], st, titles, n, start)))
                start += n
                total_p -= n
    tasks = [("intro", None)] + jobs
    progress_reset(f"matn yozilmoqda: {len(jobs)} bo'lak", total=len(tasks))

    def work(task):
        which, arg = task
        try:
            if which == "intro":
                try:
                    return _intro_outro(topic, info, chapter_titles, keywords)
                except AIError:
                    return None
            ci, si, ch_title, st, titles, pn, start = arg
            if _budget_over():
                return None
            return _write_sub_retry(topic, info, ch_title, st, titles, pn, kind, lang, keywords,
                                    start=start)
        finally:
            progress_step(plus=1)

    workers = min(max(2, int(getattr(config, "DOC_CONCURRENCY", 10))), len(tasks))
    results = _pmap(work, tasks, workers)
    intro_res, written = results[0], results[1:]

    # Yozilmay qolgan bo'laklarni sekinroq (3 ta parallel) qayta urinib ko'ramiz
    failed = [i for i, res in enumerate(written) if not res]
    if failed and not _cancelled():
        _breaker_success()
        retry_jobs = [jobs[i] for i in failed]
        retried = _pmap(work, retry_jobs, min(3, len(retry_jobs)))
        for i, res in zip(failed, retried):
            written[i] = res

    # Bo'laklarni kichik bo'limlarga yig'amiz (tartib bo'yicha)
    merged = {}
    for (which, arg), res in zip(jobs, written):
        if not res:
            continue
        ci, si, ch_title, st, titles, pn, start = arg
        key = (ci, si)
        slot = merged.setdefault(key, {"title": st, "parts": [], "image_query": "", "image_caption": ""})
        slot["parts"].append((start, res["paras"]))
        if not slot["image_query"] and res.get("image_query"):
            slot["image_query"] = res["image_query"]
            slot["image_caption"] = res.get("image_caption", "")

    by_chapter = [[] for _ in chapters]
    for (ci, si), slot in sorted(merged.items()):
        paras = [p for _, group in sorted(slot["parts"], key=lambda x: x[0]) for p in group]
        by_chapter[ci].append({"title": slot["title"], "paras": paras,
                               "image_query": slot["image_query"], "image_caption": slot["image_caption"]})

    norm_chapters = []
    for ch, subs in zip(chapters, by_chapter):
        if subs:
            norm_chapters.append({"title": ch["title"], "subs": subs})

    last_err = (_STATE.get("error") or "")[:240]
    if not norm_chapters:
        raise AIError("Boblar matni yozilmadi. Oxirgi xato: " + last_err)
    if len(norm_chapters) < max(1, (len(chapters) + 1) // 2):
        raise AIError("Boblarning yarmidan ko'pi yozilmadi. Oxirgi xato: " + last_err)

    if intro_res is None:
        progress_reset("kirish va xulosa yozilmoqda")
        _breaker_success()
        _start_budget(45)
        intro_res = _intro_outro(topic, info, [c["title"] for c in norm_chapters], keywords)
    intro, conclusion, refs = intro_res

    # Nomlarni akademik ko'rinishga keltiramiz
    romans = ["I", "II", "III", "IV", "V", "VI", "VII"]
    final = []
    for ci, ch in enumerate(norm_chapters[:7]):
        title = ch["title"].upper()
        title = re.sub(r"^(I{1,3}|IV|V|VI|VII)[\.\s]+BOB[\.\s]*", "", title).strip()
        subs = []
        for si, sub in enumerate(ch["subs"][:4]):
            st = re.sub(r"^\d+(\.\d+)*[\.\s]*", "", sub["title"]).strip()
            st = st[:1].upper() + st[1:]
            subs.append({
                "title": f"{ci + 1}.{si + 1}. {st}",
                "paras": sub["paras"],
                "image_query": sub["image_query"],
                "image_caption": sub["image_caption"],
            })
        final.append({"title": f"{romans[ci]} BOB. {title}", "subs": subs})

    data = {
        "kind": "referat",
        "topic": topic,
        "info": info,
        "lang": lang,
        "source": "ai",
        "keywords": keywords,
        "intro": intro,
        "chapters": final,
        "conclusion": conclusion,
        "references": refs,
        "words": sum(_wc(p) for ch in final for s in ch["subs"] for p in s["paras"]),
    }
    _stop_budget()
    return data


def extend_document(data, kind="referat", lang="uz", subs_needed=4, paras_each=2):
    """Zaxira yetmasa: kam abzatsli kichik bo'limlarga qo'shimcha abzatslar yozib, 'reserve' ga qo'shadi."""
    keywords = data.get("keywords") or _keywords(data.get("topic", ""))
    info = data.get("info") or {}
    cands = []
    for ch in data.get("chapters", []):
        titles = [s["title"] for s in ch.get("subs", [])]
        for sub in ch.get("subs", []):
            cands.append((len(sub.get("paras") or []) + len(sub.get("reserve") or []), ch, sub, titles))
    cands.sort(key=lambda x: x[0])
    chosen = cands[:max(1, subs_needed)]
    _start_budget(90)

    def work(item):
        _, ch, sub, titles = item
        try:
            res = _write_sub(data.get("topic", ""), info, ch["title"], sub["title"], titles, paras_each,
                             kind, lang, keywords, existing=sub.get("paras"))
        except AIError:
            return None
        return sub, res

    out = _pmap(work, chosen, min(8, len(chosen)))
    added = 0
    for item in out:
        if not item:
            continue
        sub, res = item
        sub.setdefault("reserve", []).extend(res["paras"])
        added += len(res["paras"])
    _stop_budget()
    return added


def _intro_outro(topic, info, chapter_titles, keywords):
    """Kirish, xulosa va adabiyotlar ro'yxati (bitta so'rov)."""
    chs = "\n".join(f"{i+1}. {t}" for i, t in enumerate(chapter_titles))
    must = ", ".join(f"«{k}»" for k in keywords) if keywords else "mavzu atamalari"
    prompt = f"""MAVZU: «{topic}»
FAN: {info.get('fan') or '—'}
BOBILAR:
{chs}

Yoz:
1) intro — 3 paragraf: (a) mavzuning dolzarbligi va 2-3 aniq muammo, (b) maqsad va vazifalar, (c) tadqiqot usullari. Har paragraf 65-80 so'z.
2) conclusion — 3 paragraf: aniq natijalar, amaliy tavsiyalar, istiqbol. Har paragraf 60-75 so'z.
3) references — 5-8 ta manba: FAQAT mavjudligiga 100% ishonchli bo'lganlar (mashhur darsliklar, qonunlar, rasmiy saytlar: lex.uz, stat.uz, uz.wikipedia.org va h.k.). Muallif, nom, shahar, nashriyot, yil. Ishonching komil bo'lmasa - o'sha manbani YOZMA, kamroq yoz. Uydirma manba, sahifa raqami yoki havola yozma.

Matnda {must} atamalaridan foydalan, umumiy bo'sh gaplardan qoch.

JSON: {{"intro": ["..."], "conclusion": ["..."], "references": ["..."]}}"""
    data = _json_call(prompt, max_tokens=4000, temperature=0.6)
    intro = _list((data or {}).get("intro"))[:4]
    conclusion = _list((data or {}).get("conclusion"))[:4]
    refs = _list((data or {}).get("references"), 10)

    if len(intro) < 2:
        raise AIError("Kirish qismi yozilmadi")
    if not conclusion:
        conclusion = [
            "O'rganilgan materiallar asosida mavzu bo'yicha asosiy xulosalar shakllantirildi."
        ]
    if not refs:
        refs = ["Mavzu bo'yicha ma'ruza matnlari."]
    return intro, conclusion, refs


# ---------------------------------------------------------------------------
# 7. Prezentatsiya
# ---------------------------------------------------------------------------
def ai_presentation(topic, info, size=10, plan=None, lang="uz"):
    topic = _clean_topic(topic)
    info = info or {}
    size = max(8, min(30, int(size)))
    body = max(3, size - 5)  # titul, reja, xulosa, adabiyotlar va yakuniy slayd - jami aynan `size` ta
    keywords = _keywords(topic)

    progress_reset("slayd sarlavhalari tuzilmoqda")
    _start_budget()
    titles = _slide_titles(topic, info, plan, body, lang)
    progress_reset(f"slayd matni yozilmoqda: {len(titles)} ta", total=len(titles))
    slides = _slide_batches(topic, info, titles, keywords, lang)
    if len(slides) < 3:
        raise AIError("Slaydlar yozilmadi")

    progress_reset("xulosa va adabiyotlar")
    conclusion, refs = _slide_conclusion(topic, info, [s["title"] for s in slides], keywords, lang)

    plan_slide = {
        "title": "Reja",
        "bullets": (_list(plan, 7) if plan else [s["title"] for s in slides[:6]]),
    }

    data = {
        "kind": "prezentatsiya",
        "topic": topic,
        "info": info,
        "lang": lang,
        "source": "ai",
        "keywords": keywords,
        "plan": plan_slide["bullets"],
        "plan_slide": plan_slide,
        "slides": slides[:body],
        "conclusion": conclusion,
        "references": refs,
    }
    _stop_budget()
    return data


def _slide_titles(topic, info, plan, body, lang="uz"):
    plan_txt = ""
    if plan:
        plan_txt = "\nTASDIQLANGAN REJA (albatta qamrab olinsin):\n" + "\n".join(
            f"{i+1}. {p}" for i, p in enumerate(_list(plan, 7))
        )

    prompt = f"""MAVZU: «{topic}»
FAN: {info.get('fan') or '—'}{plan_txt}

Aynan {body} ta slayd sarlavhasini tuz (2-6 so'z, o'zbek tilida, takrorlanmasin).
Slaydlar mantiqiy ketma-ketlikda bo'lsin: muammo -> tahlil -> yechim -> amaliyot.
Reja berilgan bo'lsa, uning har bir punkti alohida slayd bo'lsin, qolganlari bilan to'ldir.

{i18n.ai_directive(lang)}

JSON: {{"titles": ["...", "..."]}}"""
    data = _json_call(prompt, max_tokens=900, temperature=0.5)
    titles = [_s(t, 70) for t in _list((data or {}).get("titles"), body) if len(_s(t)) > 3]

    # Reja berilgan bo'lsa, uning punktlari albatta qatnashsin
    if plan:
        for p in _list(plan, 7):
            p = re.sub(r"^[\d\s.\-)]+", "", p).strip()
            if p and len(p) > 3 and not any(p.lower()[:12] in t.lower() for t in titles):
                titles.insert(0, p)

    if len(titles) < 3:
        raise AIError("Slayd sarlavhalari tuzilmadi")
    return titles[:body]


_SLIDE_RULES = """Har bir slayd uchun:
- bullets: 3-4 punkt. HAR PUNKT shaklida: qisqa kalit ibora (1-3 so'z), nuqta, so'ng 1-2 gapli aniq izoh (jami 14-26 so'z). Masalan: «Mahalliylashtirish. Ehtiyot qismlarning katta qismi mamlakat ichida ishlab chiqariladi.» Punktlar aniq bo'lsin: atama, nom, haqiqiy fakt, mexanizm yoki xulosa; bir fikrni takrorlama.
- punktlar ichida formula, LaTeX yoki «$» belgisini YOZMA: formulani so'z bilan ayt (masalan «geometrik qator yig'indisi formulasi»), uning to'liq ko'rinishini esa formulas maydoniga yoz.
- formulas: 0-2 ta. FAQAT matematika, fizika, kimyo va texnika fanlarida shu slaydning asosiy, TO'G'RI va to'liq formulasi LaTeX ko'rinishida, lekin teskari chiziq o'rniga «@» belgisini ishlat, dollar belgisi qo'yma. Masalan: «@sum_{n=1}^{@infty} a_n», «S=@frac{a}{1-q}», «@lim_{n@to@infty}@left|@frac{a_{n+1}}{a_n}@right|<1». Formula kerak bo'lmagan fanlarda BO'SH ro'yxat. Formulani FAQAT shu maydonga yoz, punkt matniga «@» belgili LaTeX yozma. Indeks va ildizni to'liq yoz: «@lim_{n@to@infty} @sqrt[n]{|a_n|} = q».
- punkt matnida indeks va darajani shunday yoz: a_n, S_n, x^2, a_(n+1), q^(n-1), (-1)^(n-1); tengsizlikni <=, >= bilan yoz. Qavs ichidagi indeks yoki daraja uchun qavs ishlat.
- plot: odatda null. FAQAT matematika yoki fizika slaydida tushunchani grafik aniq ko'rsatsa (qator yaqinlashishi, funksiya, integral ostidagi yuza). Grafikni sen EMAS, dastur hisoblab chizadi, sen faqat formulani ber: {"kind": "sequence", "title": "...", "term": "1/n", "n": [1, 20], "limit": null} (qator hadlari va qismiy yig'indilari; limit faqat aniq bilsang, masalan geometrik qator uchun 1) yoki {"kind": "function", "title": "...", "x": [1, 6], "curves": [{"expr": "1/x", "label": "y=1/x"}], "shade": [1, 6]} (shade - birinchi egri chiziq ostidagi yuza, ixtiyoriy). Ifodada faqat x yoki n, + - * / ** ( ) va sin cos tan exp log sqrt abs factorial pi e. Grafik slayd mazmuniga ANIQ mos bo'lsin. Matematika yoki fizika mavzusida slaydlarning kamida yarmiga grafik ber (tushunchani ko'rsata oladigan har bir slaydga), ko'pi bilan 7 ta; tushunchani grafik bilan ko'rsatib bo'lmaydigan slaydda null.
- diagram: odatda null. Slayd qismlar/qatlamlar tuzilishini yoki ketma-ket bosqichlarni tushuntirsa (masalan vagon: kuzov, rama, aylanuvchi taglik, g'ildirak juftligi), sxema ber: {"kind": "stack", "title": "...", "items": [{"label": "Kuzov", "note": "yuk joylashadi"}, ...]} (stack - yuqoridan pastga tuzilma qatlamlari) yoki {"kind": "flow", ...} (ketma-ket bosqichlar). 3-5 band, label 28 belgigacha, note 48 belgigacha. Sxema rasm topilmasa avtomatik ishlatiladi, shuning uchun tuzilma yoki jarayon haqidagi slaydlarning ko'pchiligiga ber (butun taqdimotda ko'pi bilan 6 ta).
- Faqat o'zbek lotin yozuvida yoz: kirill (rus) harflarini ARALASHTIRMA («tележка» emas, «telejka» yoki «aylanuvchi taglik»).
- Agar slayd sarlavhasida «misol» yoki «masala» bo'lsa, kamida bitta ANIQ sonli misol ber (aniq qator/funksiya va uning natijasi).
- Slaydlar bir-birini takrorlamasin: har slayd boshqa slaydlarda aytilmagan yangi ma'lumot bersin.
- takeaway: slaydning bitta asosiy xabari, 6-14 so'zli to'liq gap (kesilmagan, 110 belgigacha).
- notes: ma'ruzachi uchun 2-4 gapli nutq matni (45-80 so'z): slaydni qanday tushuntirish, qo'shimcha misol yoki fakt.
- stats: 0-3 ta ko'rsatkich {value, label}. FAQAT haqiqatan ishonchli, keng ma'lum yoki manba matnida bor raqamlar. Ishonching komil bo'lmasa BO'SH ro'yxat: raqam o'ylab topma. value 1-12 belgi («70 %», «66 t»), label 2-6 so'z.
- chart: odatda null. FAQAT shu slaydda ishonchli, taqqoslanadigan real raqamlar bo'lsa va butun taqdimotda ko'pi bilan 1-2 ta slaydda: {"type": "bar|line|pie", "title": "...", "labels": ["..."], "values": [son], "unit": "%"} (2-7 ta nuqta). Ishonching komil bo'lmasa null.
- image_query: inglizcha 2-5 so'z, shu slaydga xos aniq obyekt/hodisa (umumiy «business», «people», «technology» yozma). Agar mavzu mavhum bo'lsa (matematika, formula, qator, nazariya, algoritm, qonun, tushuncha) va uni fotosurat bilan to'g'ri ko'rsatib bo'lmasa — image_query va image_caption ni BO'SH qoldir: noto'g'ri rasm qo'ygandan ko'ra rasmsiz yaxshi; image_caption: o'zbekcha qisqa izoh.
TAQIQ: «katta ahamiyatga ega», «dolzarb hisoblanadi» kabi bo'sh gaplar; o'ylab topilgan statistika."""

_SLIDE_JSON = ('JSON: {"slides": [{"title": "{title}", "bullets": ["..."], "takeaway": "...", "notes": "...", '
               '"stats": [{"value": "...", "label": "..."}], "chart": null, "formulas": [], "plot": null, "diagram": null, '
               '"image_query": "...", "image_caption": "..."}]}')


def _parse_slide(s_, title_default):
    bullets = _list(s_.get("bullets"), 5)
    title = _s(s_.get("title"), 70) or title_default
    if not title or len(bullets) < 2:
        return None
    item = {
        "title": title,
        "bullets": bullets,
        "stats": _stats(s_.get("stats")),
        "image_query": _s(s_.get("image_query"), 80),
        "image_caption": _s(s_.get("image_caption"), 120),
    }
    item.update(_slide_extras(s_))
    clean, extra_f = _pull_formulas(item["bullets"])
    item["bullets"] = clean
    item["formulas"] = _formulas(list(item.get("formulas") or []) + extra_f)
    return item


def _slide_batches(topic, info, titles, keywords, lang="uz"):
    """Slaydlarni 3 tadan guruhlab, ko'p parallel yozadi (sifat va tezlik)."""
    must = ", ".join(f"«{k}»" for k in keywords) if keywords else "mavzu atamalari"
    chunks = [titles[i:i + 3] for i in range(0, len(titles), 3)]

    def work(chunk):
        lst = "\n".join(f"{i+1}. {t}" for i, t in enumerate(chunk))
        prompt = f"""MAVZU: «{topic}»
FAN: {info.get('fan') or '—'}
{_src(info, 2500)}
SLAYDLAR:
{lst}

{_SLIDE_RULES}
{must} atamalaridan foydalan.

{i18n.ai_directive(lang)}

{_SLIDE_JSON.replace('{title}', '...')}"""
        try:
            data = _json_call(prompt, max_tokens=3200, temperature=0.6)
        except AIError:
            return []
        out = []
        for i, s_ in enumerate((data or {}).get("slides") or []):
            if not isinstance(s_, dict):
                continue
            item = _parse_slide(s_, chunk[i] if i < len(chunk) else "")
            if item:
                out.append(item)
        return out

    parts = _pmap(work, chunks, max(1, min(8, len(chunks))))

    slides = []
    for part in parts:
        slides.extend(part)

    # Yetishmagan slaydlarni yakka tartibda parallel to'ldiramiz
    if len(slides) < len(titles):
        have = {s_["title"].strip().lower() for s_ in slides}
        missing = [t for t in titles if t.strip().lower() not in have]
        extra = _pmap(lambda t: _slide_one(topic, t, must, lang), missing[:8], min(4, len(missing[:8]) or 1))
        slides.extend(x for x in extra if x)

    # Diagramma: butun taqdimotda ko'pi bilan 2 ta, hisoblangan grafik: ko'pi bilan 4 ta
    seen = 0
    seen_plot = 0
    seen_dia = 0
    for s_ in slides:
        if s_.get("chart"):
            seen += 1
            if seen > 2:
                s_["chart"] = None
        if s_.get("plot"):
            seen_plot += 1
            if seen_plot > 7 or s_.get("chart"):
                s_["plot"] = None
        if s_.get("diagram"):
            if seen_dia >= 6 or s_.get("chart") or s_.get("plot"):
                s_["diagram"] = None
            else:
                seen_dia += 1
    return slides


def _slide_one(topic, title, must, lang="uz"):
    """Bitta slaydni alohida yozadi (zaxira yo'l)."""
    prompt = f"""MAVZU: «{topic}»
SLAYD: «{title}»

{_SLIDE_RULES}
{must} atamalaridan foydalan.

{i18n.ai_directive(lang)}

{_SLIDE_JSON.replace('{title}', title)}"""
    try:
        data = _json_call(prompt, max_tokens=1800, temperature=0.6)
    except AIError:
        return None
    for s_ in (data or {}).get("slides") or []:
        if isinstance(s_, dict):
            item = _parse_slide(s_, title)
            if item:
                item["chart"] = None
                return item
    return None


def _slide_conclusion(topic, info, slide_titles, keywords, lang="uz"):
    must = ", ".join(f"«{k}»" for k in keywords) if keywords else "mavzu atamalari"
    lst = "\n".join(f"- {t}" for t in slide_titles[:8])
    prompt = f"""MAVZU: «{topic}»
SLAYLAR:
{lst}

1) conclusion — 4-5 punkt: aniq natija va amaliy tavsiyalar (6-14 so'z).
2) references — 5-6 ta REAL manba (muallif, nom, shahar, nashriyot, yil).
{must} atamalaridan foydalan.

{i18n.ai_directive(lang)}

JSON: {{"conclusion": ["..."], "references": ["..."]}}"""
    data = _json_call(prompt, max_tokens=1600, temperature=0.6)
    conclusion = _list((data or {}).get("conclusion"), 6)
    refs = _list((data or {}).get("references"), 8)
    return conclusion or [("Mavzu bo'yicha xulosalar shakllantirildi." if lang == "uz" else ("Выводы по теме сформулированы." if lang == "ru" else "Conclusions on the topic have been drawn."))], refs


# ---------------------------------------------------------------------------
# 8. Ulanishni tekshirish
# ---------------------------------------------------------------------------
def test_connection():
    """AI kaliti ishlayotganini tekshiradi. (ok, xabar) qaytaradi."""
    if not ai_available():
        return False, "AI kaliti topilmadi (keys.txt faylida GEMINI_API_KEY yo'q)"
    try:
        data = _json_call(
            'Faqat shu JSON ni qaytar: {"ok": true, "echo": "salom"}',
            max_tokens=200,
            temperature=0.1,
        )
        if isinstance(data, dict):
            _remember(last_ok=time.strftime("%Y-%m-%d %H:%M:%S"), error="")
            return True, f"Ulanish muvaffaqiyatli ({provider_name()})"
        return True, f"Ulanish muvaffaqiyatli ({provider_name()})"
    except AIError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001
        return False, f"Kutilmagan xato: {exc}"


def ai_solve(subject, problem, sample="", lang="uz"):
    """
    Misol/masalani qadam-baqadam yechadi.
    Qaytaradi: dict {"answer", "steps": [...], "final"}
    """
    subject = _s(subject, 60) or "Matematika"
    problem = str(problem or "").strip()
    if len(problem) < 3:
        raise AIError("Masala matni juda qisqa")

    sample_block = ""
    if sample and len(str(sample).strip()) > 20:
        sample_block = (
            "\nNAMUNA (shu uslubda, shu tartibda yech):\n" + str(sample)[:2500] + "\n"
        )

    prompt = f"""Sen {subject} fanidan tajribali o'qituvchisan. Talaba yuborgan misol/masalani yechib ber.

FAN: {subject}
MASALA:
{problem[:2500]}
{sample_block}
TALABLAR:
1. Yechimni qadam-baqadam yoz: har qadamda nima qilinayotgani va formula.
2. Formulalarni oddiy matnda yoz (masalan: S = v * t, x = (-b ± sqrt(b^2-4ac)) / 2a).
3. Har qadam qisqa bo'lsin (1-3 gap yoki formula).
4. Oxirida aniq javob: "Javob: ..." (o'lchov birligi bilan).
5. Agar masala shartida ma'lumot yetishmasa - shuni ayt va taxmin qilib yechma.
6. Matn {i18n.ai_directive(lang)} bo'lsin.

JSON: {{"given": "...", "formula": "...", "steps": ["...", "..."], "final": "..."}}"""

    data = _json_call(prompt, max_tokens=1800, temperature=0.3)
    if not isinstance(data, dict):
        raise AIError("AI yechim qaytarmadi")
    steps = [_s(x, 400) for x in _list(data.get("steps"), 12) if _s(x)]
    final = _s(data.get("final"), 400)
    if not steps and not final:
        raise AIError("Yechim bo'sh chiqdi")
    return {
        "given": _s(data.get("given"), 400),
        "formula": _s(data.get("formula"), 400),
        "steps": steps,
        "final": final,
    }


# ---------------------------------------------------------------------------
# Rasmni Claude (ko'rish qobiliyati) bilan tekshirish
# ---------------------------------------------------------------------------
VISION_SYSTEM = (
    "Sen ehtiyotkor rasm muharririsan. Hujjatga qo'yiladigan rasm mavzuga aniq mos "
    "bo'lishini tekshirasan. Faqat bitta JSON ob'ekti qaytarasan."
)


def _anthropic_raw(model, content, max_tokens, system, timeout):
    """Claude'ga tayyor mazmun bloklari (matn + rasm) bilan so'rov."""
    url = config.ANTHROPIC_BASE_URL.rstrip("/") + "/v1/messages"
    payload = {
        "model": model,
        "max_tokens": int(max_tokens),
        "system": system,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.1,
    }
    headers = {
        "content-type": "application/json",
        "x-api-key": config.ANTHROPIC_API_KEY,
        "anthropic-version": config.ANTHROPIC_VERSION,
    }
    try:
        data = _http_json(url, payload, headers, timeout=timeout)
    except AIError as exc:
        if exc.status == 400 and "temperature" in str(exc).lower():
            payload.pop("temperature", None)
            data = _http_json(url, payload, headers, timeout=timeout)
        else:
            raise
    blocks = data.get("content") or []
    text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    if not text.strip():
        raise AIError("AI bo'sh javob qaytardi")
    return text


def vision_enabled():
    return bool(
        getattr(config, "ANTHROPIC_API_KEY", "")
        and getattr(config, "IMAGE_CHECK", True)
        and not _is_dead("claude")
    )


def ai_pick_image(caption, candidates, query=""):
    """Nomzod rasmlardan izohga ANIQ mos keladiganini Claude ko'rib tanlaydi.

    candidates: [(sarlavha, jpeg_baytlar), ...]
    Qaytaradi: tanlangan indeks, -1 (hech biri mos emas) yoki None (tekshirib bo'lmadi).
    """
    if not candidates or not vision_enabled():
        return None
    prompt = (
        f"Hujjatga qo'yiladigan rasm izohi: «{caption}»\n"
        f"Qidiruv so'zi: «{query}»\n\n"
        "Quyida nomzod rasmlar. Qaysi biri shu izohga ANIQ va to'g'ri mos? Qoidalar:\n"
        "- Rasm aynan izohda aytilgan narsani ko'rsatsin (mavzuga tegishli, tushunarli, sifatli).\n"
        "- Tasodifiy odamlar, logotip, matnli afisha, mavzudan uzoq yoki sifatsiz rasm MOS EMAS.\n"
        "- Hech biri to'liq mos bo'lmasa -1 deb javob ber: noto'g'ri rasm qo'ygandan ko'ra "
        "rasmsiz qolgani yaxshi.\n\n"
        'Faqat JSON: {"best": <rasm raqami yoki -1>, "reason": "qisqa sabab"}'
    )
    content = [{"type": "text", "text": prompt}]
    for i, (title, raw) in enumerate(candidates):
        content.append({"type": "text", "text": f"Rasm {i} (fayl nomi: {str(title)[:80]}):"})
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg",
                       "data": base64.b64encode(raw).decode("ascii")},
        })
    models = _models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""), [config.ANTHROPIC_MODEL])
    for model in models:
        for attempt in range(2):
            try:
                _guard()
                with _Slot():
                    text = _anthropic_raw(model, content, 200, VISION_SYSTEM, 40)
                data = _parse_json(text)
                best = int(data.get("best", -1))
                if best < -1 or best >= len(candidates):
                    return None
                return best
            except AIError as exc:
                if exc.status in (429, 500, 502, 503, 504, 529) and attempt == 0:
                    time.sleep(min(8.0, _retry_wait(exc, 0)))
                    continue
                if exc.status in (401, 402, 403) or _is_billing(exc):
                    _mark_dead("claude", str(exc)[:120])
                break
            except (ValueError, TypeError, AttributeError):
                break
    return None
