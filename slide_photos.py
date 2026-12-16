# -*- coding: utf-8 -*-
"""
Prezentatsiyaning HAR BIR slaydiga rasm qo'yadi.

Tartib (har slayd uchun):
  1) Bepul stok: Pexels -> Pixabay -> Wikimedia/Openverse (mavjud slide_images orqali). Nomzodlarni AI ko'rib,
     slayd mazmuniga mos kelganini tanlaydi (mos kelmasa rasm olinmaydi).
  2) Stokda mos rasm topilmasa: AI rasm chizadi (Gemini yoki OpenAI), har slayd uchun alohida, "matnsiz" uslubda.

Sozlamalar (Railway Variables, hammasi ixtiyoriy):
  PEXELS_API_KEY, PIXABAY_API_KEY   - stok qidiruv kalitlari (bepul)
  XAI_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY   - AI rasm uchun (bot allaqachon ishlatayotgan kalitlar)
  IMAGE_MODE      mix (standart) | stock (faqat stok) | ai (faqat AI)
  IMAGE_AI_MAX    bir ishda eng ko'pi bilan nechta AI rasm (standart 10)  -> xarajatni cheklaydi
  GEMINI_IMAGE_MODEL (standart gemini-2.5-flash-image), OPENAI_IMAGE_MODEL (standart gpt-image-1)
  IMAGE_TOTAL_BUDGET  umumiy vaqt, soniya (standart 170)
"""
import base64
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import ai_engine
import slide_images as SI

try:
    import config
except Exception:  # noqa: BLE001
    config = None

log = logging.getLogger("slide_photos")

STYLE_PHOTO = ("Photorealistic, high quality professional editorial photograph, natural lighting, sharp focus, "
               "balanced 4:3 composition. No text, no letters, no numbers, no watermark, no logo.")
STYLE_ILLU = ("Clean modern flat vector illustration, harmonious colors, soft gradient background, simple shapes, "
              "balanced 4:3 composition. No text, no letters, no numbers, no watermark, no logo.")


def _env(name, default=""):
    v = os.environ.get(name)
    if v:
        return v
    return str(getattr(config, name, "") or default) if config is not None else default


def _int_env(name, default):
    try:
        return int(_env(name, str(default)))
    except (TypeError, ValueError):
        return default


def mode():
    m = _env("IMAGE_MODE", "mix").strip().lower()
    return m if m in ("mix", "stock", "ai") else "mix"


def ai_provider():
    forced = _env("IMAGE_AI_PROVIDER").strip().lower()
    if forced in ("xai", "gemini", "openai", "none"):
        return "" if forced == "none" else forced
    if _env("XAI_API_KEY"):
        return "xai"
    if _env("GEMINI_API_KEY"):
        return "gemini"
    if _env("OPENAI_API_KEY"):
        return "openai"
    return ""


# ------------------------------------------------------------------ HTTP
def _http_json(url, headers=None, body=None, timeout=60):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"User-Agent": SI.USER_AGENT, "Accept": "application/json"}
    if data is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read(25 * 1024 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(400).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError("HTTP %s %s" % (exc.code, re.sub(r"\s+", " ", detail)[:200]))


# ------------------------------------------------------------------ stok qidiruv
def _search_pexels(query, limit=8):
    key = _env("PEXELS_API_KEY")
    if not key:
        return []
    url = "https://api.pexels.com/v1/search?" + urllib.parse.urlencode(
        {"query": query, "orientation": "landscape", "size": "large", "per_page": str(limit)})
    out = []
    for p in (_http_json(url, {"Authorization": key}, timeout=15).get("photos") or []):
        src = p.get("src") or {}
        out.append({"key": "px:%s" % p.get("id"), "url": src.get("large2x") or src.get("large"),
                    "alt_url": src.get("large"), "title": p.get("alt") or query,
                    "w": p.get("width", 0), "h": p.get("height", 0)})
    return out


def _search_unsplash(query, limit=10):
    key = _env("UNSPLASH_ACCESS_KEY")
    if not key:
        return []
    url = "https://api.unsplash.com/search/photos?" + urllib.parse.urlencode(
        {"query": query[:100], "orientation": "landscape", "per_page": str(limit), "content_filter": "high"})
    out = []
    for p in (_http_json(url, {"Authorization": "Client-ID " + key, "Accept-Version": "v1"}, timeout=15).get("results") or []):
        u = p.get("urls") or {}
        tags = " ".join(t.get("title", "") for t in (p.get("tags") or [])[:8] if isinstance(t, dict))
        out.append({"key": "us:%s" % p.get("id"), "url": u.get("regular") or u.get("full"), "alt_url": u.get("small"),
                    "title": ("%s %s %s" % (p.get("alt_description") or "", p.get("description") or "", tags)).strip() or query,
                    "w": p.get("width", 0), "h": p.get("height", 0)})
    return out


def _search_wikipedia(query, limit=6):
    """Wikipedia maqolalarining bosh rasmlari (kalit kerak emas): mavzuga eng aniq mos keladi."""
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "format": "json", "generator": "search", "gsrsearch": query[:100], "gsrnamespace": "0",
         "gsrlimit": str(limit), "prop": "pageimages", "piprop": "original|name", "pilicense": "any"})
    data = _http_json(url, {"User-Agent": "MaximusXBot/1.0 (student helper)"}, timeout=15)
    pages = ((data.get("query") or {}).get("pages") or {}).values()
    out = []
    for p in sorted(pages, key=lambda x: x.get("index", 99)):
        o = p.get("original") or {}
        src = o.get("source") or ""
        if not src or not re.search(r"\.(jpe?g|png)$", src, re.I):
            continue
        out.append({"key": "wp:%s" % p.get("pageid"), "url": src, "alt_url": None,
                    "title": "%s %s" % (p.get("title", ""), p.get("pageimage", "")),
                    "w": o.get("width", 0), "h": o.get("height", 0)})
    return out


def _search_pixabay(query, limit=10):
    key = _env("PIXABAY_API_KEY")
    if not key:
        return []
    url = "https://pixabay.com/api/?" + urllib.parse.urlencode(
        {"key": key, "q": query[:100], "image_type": "photo", "orientation": "horizontal", "safesearch": "true",
         "min_width": "1000", "per_page": str(limit), "order": "popular"})
    out = []
    for p in (_http_json(url, timeout=15).get("hits") or []):
        out.append({"key": "pb:%s" % p.get("id"), "url": p.get("largeImageURL") or p.get("webformatURL"),
                    "alt_url": p.get("webformatURL"), "title": p.get("tags") or query,
                    "w": p.get("imageWidth", 0), "h": p.get("imageHeight", 0)})
    return out


def stock_candidates(query):
    found = []
    for fn in (_search_pexels, _search_pixabay):
        try:
            found.extend(c for c in fn(query) if SI._acceptable(c))
        except Exception as exc:  # noqa: BLE001
            log.info("Stok qidiruvi xato (%s): %s", fn.__name__, exc)
    try:
        found.extend(SI._candidates(query))      # Wikimedia + Openverse
    except Exception as exc:  # noqa: BLE001
        log.info("Wikimedia/Openverse xato: %s", exc)
    try:
        found = [c for c in _search_wikipedia(query) if SI._acceptable(c)] + found   # maqola rasmlari — eng mos, birinchi
    except Exception as exc:  # noqa: BLE001
        log.info("Wikipedia xato: %s", exc)
    try:
        found.extend(c for c in _search_unsplash(query) if SI._acceptable(c))   # uchinchi manba
    except Exception as exc:  # noqa: BLE001
        log.info("Unsplash xato: %s", exc)
    return found


# ------------------------------------------------------------------ AI rasm
def _save_bytes(raw, path):
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as im:
        im = im.convert("RGB")
        w, h = im.size
        if w < 400 or h < 300:
            raise ValueError("Rasm juda kichik")
        if max(w, h) > 1400:
            s = 1400 / max(w, h)
            im = im.resize((int(w * s), int(h * s)))
        im.save(path, "JPEG", quality=88)
    return path


def gen_gemini(prompt):
    key = _env("GEMINI_API_KEY")
    model = _env("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
    url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % urllib.parse.quote(model)
    cfg = {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {"aspectRatio": "4:3"}}
    body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": cfg}
    try:
        res = _http_json(url, {"x-goog-api-key": key}, body, timeout=90)
    except RuntimeError as exc:
        if "HTTP 400" not in str(exc):
            raise
        body["generationConfig"] = {"responseModalities": ["TEXT", "IMAGE"]}      # imageConfig qo'llanmasa
        res = _http_json(url, {"x-goog-api-key": key}, body, timeout=90)
    for cand in (res.get("candidates") or []):
        for part in ((cand.get("content") or {}).get("parts") or []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"])
    raise RuntimeError("Gemini rasm qaytarmadi")


def gen_openai(prompt):
    key = _env("OPENAI_API_KEY")
    base = _env("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = _env("OPENAI_IMAGE_MODEL", "gpt-image-1")
    body = {"model": model, "prompt": prompt, "n": 1, "size": "1536x1024"}
    if model.startswith("dall-e"):
        body["size"] = "1792x1024"
        body["response_format"] = "b64_json"
    res = _http_json(base + "/images/generations", {"Authorization": "Bearer " + key}, body, timeout=120)
    item = ((res.get("data") or [None])[0]) or {}
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    if item.get("url"):
        return SI._http_get(item["url"])
    raise RuntimeError("OpenAI rasm qaytarmadi")


def gen_xai(prompt):
    key = _env("XAI_API_KEY")
    model = _env("XAI_IMAGE_MODEL", "grok-imagine-image-2.0")
    body = {"model": model, "prompt": prompt, "n": 1, "response_format": "b64_json"}
    res = _http_json("https://api.x.ai/v1/images/generations", {"Authorization": "Bearer " + key}, body, timeout=120)
    item = ((res.get("data") or [None])[0]) or {}
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    if item.get("url"):
        return SI._http_get(item["url"])
    raise RuntimeError("xAI rasm qaytarmadi")


LAST_AI_ERROR = [""]
_AI_BLOCK = {}          # provayder -> shu vaqtgacha o'tkazib yuboriladi (kvota tugagan: 429)
LAST_STATS = {}


def _lex_ok(c, query):
    """Nomzod nomi/teglarida so'rov so'zlaridan kamida biri bor (Claude tekshiruvi rad etganda zaxira mezon)."""
    words = [w for w in re.findall(r"[a-z]{4,}", str(query or "").lower())]
    text = ("%s %s" % (c.get("title", ""), c.get("tags", ""))).lower()
    return any(w in text or w.rstrip("s") in text for w in words)


def generate_ai(prompt, style_kind="photo"):
    """AI rasm baytlari yoki None."""
    prov = ai_provider()
    if not prov:
        return None
    full = "%s %s" % (str(prompt).strip()[:600], STYLE_ILLU if style_kind == "illustration" else STYLE_PHOTO)
    order = [prov] + [p for p in ("xai", "gemini", "openai") if p != prov and _env(p.upper() + "_API_KEY")]
    for p in order:
        if _AI_BLOCK.get(p, 0) > time.time():
            continue
        try:
            return {"xai": gen_xai, "gemini": gen_gemini}.get(p, gen_openai)(full)
        except Exception as exc:  # noqa: BLE001
            LAST_AI_ERROR[0] = "%s: %s" % (p, str(exc)[:300])
            if "429" in str(exc) or "quota" in str(exc).lower():
                _AI_BLOCK[p] = time.time() + 900
            log.warning("AI rasm xato (%s): %s", p, str(exc)[:300])
    return None


# ------------------------------------------------------------------ so'rovlar
def _ascii_words(text, n=4):
    return " ".join(re.findall(r"[A-Za-z][A-Za-z\-]+", text or "")[:n])


def ensure_prompts(data, targets):
    """Rasmi yo'q slaydlar uchun inglizcha qidiruv so'zi va AI tavsifini bitta chaqiruvda to'ldiradi."""
    slides = data.get("slides") or []
    need = [i for i in targets if not ((slides[i].get("image_query") or "").strip()
                                       and (slides[i].get("image_prompt") or "").strip())]
    if not need:
        return
    topic = str(data.get("topic") or "")
    listing = "\n".join("%d. %s — %s" % (i, slides[i].get("title", ""), "; ".join(
        str(b)[:70] for b in (slides[i].get("bullets") or [])[:2])) for i in need)
    prompt = f"""Prezentatsiya mavzusi: «{topic}». Quyidagi har bir slayd uchun mos rasm tanla.

SLAYDLAR:
{listing}

Har slayd uchun:
- "query": ingliz tilida 2-5 so'z, rasm bankida qidirish uchun aniq obyekt/manzara (mavhum so'zlardan qoch);
- "prompt": ingliz tilida 1-2 gap, AI rasm chizishi uchun aniq sahna tavsifi (odamlarning yuzi yaqin planda bo'lmasin, matn bo'lmasin);
- "style": "photo" (real narsalar, joylar, tabiat, texnologiya) yoki "illustration" (mavhum tushuncha, matematika, nazariya).
Har slaydning rasmi boshqa-boshqa bo'lsin.

JSON: {{"slides": [{{"i": 0, "query": "...", "prompt": "...", "style": "photo"}}]}}"""
    try:
        res = ai_engine._json_call(prompt, max_tokens=4000, temperature=0.4)
        rows = res.get("slides") if isinstance(res, dict) else None
        for r in (rows or []):
            try:
                i = int(r.get("i"))
            except (TypeError, ValueError):
                continue
            if i in need and i < len(slides):
                s = slides[i]
                if not (s.get("image_query") or "").strip():
                    s["image_query"] = ai_engine._s(r.get("query"), 80)
                s["image_prompt"] = ai_engine._s(r.get("prompt"), 300)
                s["image_style"] = "illustration" if str(r.get("style")) == "illustration" else "photo"
    except Exception as exc:  # noqa: BLE001
        log.info("Rasm so'rovlarini AI bilan to'ldirib bo'lmadi: %s", exc)
    for i in need:      # zaxira: sarlavha/mavzu so'zlari
        s = slides[i]
        if not (s.get("image_query") or "").strip():
            s["image_query"] = _ascii_words(s.get("title")) or _ascii_words(topic) or "education concept"
        if not (s.get("image_prompt") or "").strip():
            s["image_prompt"] = "%s, concept related to %s" % (s["image_query"], _ascii_words(topic, 6) or "education")


# ------------------------------------------------------------------ asosiy funksiya
def _eligible(item):
    """Diagramma yoki formulali slaydda rasm o'rniga o'sha ko'rsatiladi: ularga rasm kerak emas."""
    try:
        import make_pptx
        if make_pptx._valid_chart(item.get("chart")) or make_pptx._formula_list(item):
            return False
    except Exception:  # noqa: BLE001
        pass
    return True


def fill_all(data, img_dir, stamp):
    """Barcha mos slaydlarga rasm qo'shadi. -> {"stock": n, "ai": m, "total": k, "eligible": e}"""
    slides = data.get("slides") or []
    stats = {"stock": 0, "ai": 0, "total": 0, "eligible": 0}
    LAST_STATS.clear()
    LAST_STATS.update(stats)
    if not slides:
        return stats
    os.makedirs(img_dir, exist_ok=True)
    targets = [i for i, s in enumerate(slides)
               if not (s.get("image") and os.path.exists(s.get("image", ""))) and _eligible(s)]
    stats["eligible"] = len(targets)
    if not targets:
        return stats
    ensure_prompts(data, targets)

    m = mode()
    ai_ok = m != "stock" and bool(ai_provider())
    ai_left = [_int_env("IMAGE_AI_MAX", 10)]
    lock = threading.Lock()
    used = set()
    deadline = time.time() + _int_env("IMAGE_TOTAL_BUDGET", 170)
    topic = str(data.get("topic") or "")
    seed = int(hashlib.md5(topic.encode("utf-8")).hexdigest()[:6], 16)
    ai_judge = SI._vision() if m != "ai" else None
    results = {}
    ai_gate = threading.Semaphore(3)

    def take_ai_slot():
        with lock:
            if ai_left[0] <= 0:
                return False
            ai_left[0] -= 1
            return True

    def try_stock(idx, item, final):
        query = (item.get("image_query") or "").strip()
        caption = item.get("image_caption") or item.get("title") or query
        context = "%s («%s» mavzusidagi «%s» slaydi uchun)" % (caption, topic, item.get("title", ""))
        cands = []
        for q in (query, SI._simplify(query)):
            if q:
                cands = [c for c in stock_candidates(q) if c["key"] not in used]
                if cands:
                    break
        if not cands:
            return False
        top = cands[:4]
        sh = (seed + idx) % len(top)
        cands = top[sh:] + top[:sh] + cands[4:]
        for round_no, start in enumerate((0, 3)):
            group_c = cands[start:start + 3]
            if not group_c or time.time() > deadline:
                return False
            group = []
            for k, c in enumerate(group_c):
                with lock:
                    if c["key"] in used:
                        continue
                    used.add(c["key"])
                tmp = os.path.join(img_dir, "%s_s%d_r%dc%d.jpg" % (stamp, idx, round_no, k))
                ok = False
                for url in (c["url"], c.get("alt_url")):
                    if not url:
                        continue
                    try:
                        SI._download(url, tmp)
                        ok = True
                        break
                    except Exception as exc:  # noqa: BLE001
                        log.info("Stok rasm yuklanmadi: %s", exc)
                if ok:
                    group.append((c, tmp))
                else:
                    with lock:
                        used.discard(c["key"])
            if not group:
                continue
            pick = 0
            if ai_judge is not None:
                try:
                    pick = ai_judge.ai_pick_image(context, [(c["title"], SI._thumb_bytes(p)) for c, p in group], query)
                except Exception as exc:  # noqa: BLE001
                    log.info("Rasm tekshiruvi xato: %s", exc)
                    pick = None
            if pick == -1 and group and os.environ.get("IMAGE_STRICT", "0") != "1":
                lx = [k for k, (c_, p_) in enumerate(group) if _lex_ok(c_, query)]
                stats["rejected"] = stats.get("rejected", 0) + 1
                if lx:
                    pick = lx[0]      # Claude rad etdi, lekin nomi/tegi so'rovga mos: shuni qo'yamiz
            if pick is not None and 0 <= pick < len(group):
                chosen_c, chosen_p = group[pick]
                item["image_source"] = {"pb": "Pixabay", "us": "Unsplash", "px": "Pexels", "wm": "Wikimedia Commons",
                                        "ov": "Openverse", "wp": "Wikipedia"}.get(str(chosen_c.get("key", "")).split(":")[0], "")
                SI._rm(final)
                os.replace(chosen_p, final)
                for c, p in group:
                    if p != chosen_p:
                        SI._rm(p)
                        with lock:
                            used.discard(c["key"])
                return True
            for c, p in group:
                SI._rm(p)
                with lock:
                    used.discard(c["key"])
            if pick is None:
                return False
        return False

    def try_ai(idx, item, final):
        if not ai_ok or time.time() > deadline or not take_ai_slot():
            return False
        with ai_gate:
            raw = generate_ai(item.get("image_prompt") or item.get("image_query") or item.get("title", ""),
                              item.get("image_style", "photo"))
        if not raw:
            return False
        try:
            _save_bytes(raw, final)
            return True
        except Exception as exc:  # noqa: BLE001
            log.info("AI rasm saqlanmadi: %s", exc)
            return False

    def work(idx):
        if time.time() > deadline:
            return
        item = slides[idx]
        final = os.path.join(img_dir, "%s_s%d.jpg" % (stamp, idx))
        src = None
        if m != "ai" and try_stock(idx, item, final):
            src = "stock"
        elif try_ai(idx, item, final):
            src = "ai"
        if src:
            results[idx] = (final, src)

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(work, targets))

    for idx, (path, src) in results.items():
        slides[idx]["image"] = path
        if not slides[idx].get("image_caption"):
            slides[idx]["image_caption"] = slides[idx].get("title", "")
        stats[src] += 1
        stats["total"] += 1
    stats["last_ai_error"] = LAST_AI_ERROR[0][:120]
    LAST_STATS.update(stats)
    log.info("Rasm statistikasi: %s", stats)
    return stats


# ------------------------------------------------------------------ tashxis (/rasmtest)
def diagnose(img_dir):
    """Har bir manbani sinab ko'radi. -> (matn, namunaviy rasm yo'li yoki None). Kalitlar ko'rsatilmaydi."""
    lines, sample = [], None
    os.makedirs(img_dir, exist_ok=True)

    def check(name, enabled, fn):
        nonlocal sample
        if not enabled:
            lines.append("⚪ %s: kalit yo'q (o'chiq)" % name)
            return
        t0 = time.time()
        try:
            res = fn()
            lines.append("✅ %s: ishlayapti (%.1f s)%s" % (name, time.time() - t0, res or ""))
        except Exception as exc:  # noqa: BLE001
            lines.append("❌ %s: %s" % (name, str(exc)[:420]))

    check("Pexels", bool(_env("PEXELS_API_KEY")), lambda: " — %d ta natija" % len(_search_pexels("mountain lake", 3)))
    check("Wikipedia", True, lambda: " — %d ta natija" % len(_search_wikipedia("railway carriage", 3)))
    check("Unsplash", bool(_env("UNSPLASH_ACCESS_KEY")), lambda: " — %d ta natija" % len(_search_unsplash("mountain lake", 3)))
    check("Pixabay", bool(_env("PIXABAY_API_KEY")), lambda: " — %d ta natija" % len(_search_pixabay("mountain lake", 3)))
    check("Wikimedia/Openverse", True, lambda: " — %d ta natija" % len(SI._candidates("mountain lake")))

    def ai_test():
        nonlocal sample
        raw = generate_ai("A calm mountain lake at sunrise", "photo")
        if not raw:
            raise RuntimeError("rasm olinmadi. Sabab -> " + (LAST_AI_ERROR[0] or "noma'lum"))
        path = os.path.join(img_dir, "rasmtest.jpg")
        _save_bytes(raw, path)
        sample = path
        return " — %d KB" % (os.path.getsize(path) // 1024)
    prov = ai_provider()
    check("Yaratilgan rasm (%s)" % (prov or "—"), bool(prov), ai_test)
    lines.append("")
    lines.append("Rejim: <b>%s</b> · Yaratilgan rasm chegarasi: <b>%d</b> ta/ish" % (mode(), _int_env("IMAGE_AI_MAX", 10)))
    return "\n".join(lines), sample
