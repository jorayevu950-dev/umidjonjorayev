# -*- coding: utf-8 -*-
"""
Slaydlar uchun rasm topuvchi. Manbalar (tartib bilan):
  1) Pexels   - bepul kalit kerak: Railway Variables ga PEXELS_API_KEY (https://www.pexels.com/api/)
  2) Pixabay  - bepul kalit kerak: PIXABAY_API_KEY (https://pixabay.com/api/docs/)
  3) Wikimedia Commons va Openverse - kalitsiz
Kalit berilmagan manba o'tkazib yuboriladi.

fill_images(data, img_dir, stamp, target) - data["slides"] ichidagi har bir slaydning
image_query'i bo'yicha rasm qidiradi, yuklaydi, kichraytiradi va slaydga "image" sifatida qo'shadi.
Rasmlar bir-birini takrorlamaydi. Internet yoki manba ishlamasa - jim o'tib ketadi
(prezentatsiya rasmsiz ham tayyor bo'ladi).
"""

import hashlib
import io
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, wait

log = logging.getLogger("slide_images")

USER_AGENT = "TalabaYordamchisiBot/1.0 (education; Telegram bot) python-urllib"
HTTP_TIMEOUT = 12
MAX_DOWNLOAD = 8 * 1024 * 1024
TOTAL_BUDGET = 62  # soniya: qattiq muddat (bot 80 soniyada kutadi, shundan oldin tugashi shart)

_BAD_WORDS = re.compile(
    r"\b(logo|flag|coat[ _]of[ _]arms|signature|icon|symbol|seal|emblem|stamp|banner|"
    r"map|locator|diagram|chart|graph|screenshot|poster|cover|portrait of|scan)\b",
    re.I,
)


def _http_get(url, timeout=HTTP_TIMEOUT, limit=MAX_DOWNLOAD, headers=None):
    hdr = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    hdr.update(headers or {})
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ValueError("fayl juda katta")
    return data


def _json_get(url, headers=None):
    return json.loads(_http_get(url, limit=2 * 1024 * 1024, headers=headers).decode("utf-8", "replace"))


def _api_key(name):
    """Kalit Railway o'zgaruvchisidan yoki keys.txt dan olinadi."""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        import config

        return str(config._get(name) or "").strip()
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------------------
# Qidiruv manbalari
# ---------------------------------------------------------------------------
def _search_pexels(query, limit=12):
    key = _api_key("PEXELS_API_KEY")
    if not key:
        return []
    params = {"query": query, "per_page": str(limit), "orientation": "landscape"}
    data = _json_get("https://api.pexels.com/v1/search?" + urllib.parse.urlencode(params),
                     headers={"Authorization": key})
    out = []
    for p in data.get("photos") or []:
        src = p.get("src") or {}
        url = src.get("large") or src.get("medium") or src.get("original")
        if not url:
            continue
        out.append({
            "key": "px:" + str(p.get("id")), "title": p.get("alt") or query,
            "w": int(p.get("width") or 0), "h": int(p.get("height") or 0),
            "url": url, "alt_url": src.get("medium"),
        })
    return out


def _search_pixabay(query, limit=12):
    key = _api_key("PIXABAY_API_KEY")
    if not key:
        return []
    params = {"key": key, "q": query[:100], "image_type": "photo", "per_page": str(max(3, limit)),
              "safesearch": "true", "orientation": "horizontal"}
    data = _json_get("https://pixabay.com/api/?" + urllib.parse.urlencode(params))
    out = []
    for h in data.get("hits") or []:
        url = h.get("largeImageURL") or h.get("webformatURL")
        if not url:
            continue
        out.append({
            "key": "pb:" + str(h.get("id")), "title": h.get("tags") or query,
            "w": int(h.get("imageWidth") or 0), "h": int(h.get("imageHeight") or 0),
            "url": url, "alt_url": h.get("webformatURL"),
        })
    return out


def _search_wikimedia(query, limit=10):
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": "6", "gsrlimit": str(limit),
        "prop": "imageinfo", "iiprop": "url|size|mime", "iiurlwidth": "1400",
    }
    url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params)
    data = _json_get(url)
    pages = list((data.get("query") or {}).get("pages", {}).values())
    pages.sort(key=lambda p: p.get("index", 0))
    out = []
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        title = page.get("title", "")
        mime = info.get("mime", "")
        if mime not in ("image/jpeg", "image/png"):
            continue
        w, h = int(info.get("width") or 0), int(info.get("height") or 0)
        out.append({
            "key": "wm:" + title, "title": title, "w": w, "h": h,
            "url": info.get("thumburl") or info.get("url"),
        })
    return out


def _search_openverse(query, limit=10):
    params = {"q": query, "page_size": str(limit), "mature": "false", "category": "photograph"}
    url = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(params)
    data = _json_get(url)
    out = []
    for r in data.get("results") or []:
        if str(r.get("filetype", "")).lower() not in ("jpg", "jpeg", "png"):
            continue
        out.append({
            "key": "ov:" + str(r.get("id") or r.get("url")), "title": r.get("title") or "",
            "w": int(r.get("width") or 0), "h": int(r.get("height") or 0),
            "url": r.get("thumbnail") or r.get("url"),
            "alt_url": r.get("url"),
        })
    return out


def _acceptable(c):
    if not c.get("url"):
        return False
    if _BAD_WORDS.search(c.get("title", "")):
        return False
    w, h = c.get("w", 0), c.get("h", 0)
    if w and h:
        if w < 600 or h < 380:
            return False
        ratio = w / h
        if ratio < 0.7 or ratio > 2.3:
            return False
    return True


def _candidates(query):
    """Barcha manbalarni bir vaqtda so'raydi; natija ustuvorlik tartibida: Pexels, Pixabay, Wikimedia, Openverse."""
    fns = (_search_pexels, _search_pixabay, _search_wikimedia, _search_openverse)
    got = {}

    def run(fn):
        try:
            got[fn.__name__] = [c for c in fn(query) if _acceptable(c)]
        except Exception as exc:  # noqa: BLE001
            log.warning("Rasm qidiruvi xato (%s): %s", fn.__name__, exc)
            got[fn.__name__] = []

    threads = [threading.Thread(target=run, args=(fn,), daemon=True) for fn in fns]
    for th in threads:
        th.start()
    for th in threads:
        th.join(HTTP_TIMEOUT + 3)
    found = []
    for fn in fns:
        found.extend(got.get(fn.__name__, []))
    return found


def _simplify(query):
    words = re.findall(r"[A-Za-z][A-Za-z\-]+", query or "")
    return " ".join(words[:3])


# ---------------------------------------------------------------------------
# Yuklash
# ---------------------------------------------------------------------------
def _download(url, path):
    from PIL import Image

    raw = _http_get(url)
    with Image.open(io.BytesIO(raw)) as im:
        im = im.convert("RGB")
        w, h = im.size
        if w < 500 or h < 320:
            raise ValueError("rasm juda kichik")
        if max(w, h) > 1400:
            scale = 1400 / max(w, h)
            im = im.resize((int(w * scale), int(h * scale)))
        im.save(path, "JPEG", quality=86)
    return path


def _pick_for(query, used, rng_seed):
    """Takrorlanmagan, mos keladigan rasmni topadi: [(candidate), ...] tartibda."""
    tried = []
    for q in (query, _simplify(query)):
        if not q or q in tried:
            continue
        tried.append(q)
        cands = [c for c in _candidates(q) if c["key"] not in used]
        if cands:
            # Tepa natijalar orasidan mavzuga qarab turlicha tanlaymiz (barcha ishlarda bir xil chiqmasin)
            top = cands[:4]
            shift = rng_seed % len(top)
            return top[shift:] + top[:shift] + cands[4:]
    return []


def _vision():
    """Claude bilan rasmni tekshirish yoqilgan bo'lsa ai_engine modulini qaytaradi."""
    try:
        import ai_engine

        return ai_engine if ai_engine.vision_enabled() else None
    except Exception:  # noqa: BLE001
        return None


def _thumb_bytes(path, side=800):
    """Tekshirish uchun rasmning kichraytirilgan JPEG nusxasi (tez va arzon)."""
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((side, side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        return buf.getvalue()


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass


def fill_images(data, img_dir, stamp, target):
    """
    Slaydlarga rasm qo'shadi. target - nechta rasm kerak (0 yoki kam - hech narsa).

    Muhim: rasm faqat slaydning image_query'i bo'lsa qidiriladi (sarlavhaga qarab taxmin qilinmaydi),
    va topilgan nomzodlarni Claude ko'rib tekshiradi: slayd mazmuniga aniq mos kelmasa rasm
    QO'YILMAYDI (noto'g'ri rasmdan ko'ra rasmsiz yaxshi).
    Qo'shilgan rasmlar soni qaytariladi.
    """
    slides = data.get("slides") or []
    if target <= 0 or not slides:
        return 0
    os.makedirs(img_dir, exist_ok=True)

    existing = sum(1 for s in slides if s.get("image") and os.path.exists(s.get("image", "")))
    need = max(0, min(target, len(slides)) - existing)
    if need <= 0:
        return 0

    # Faqat rasm so'rovi bor slaydlar (mavhum mavzuda AI so'rovni bo'sh qoldiradi); teng oraliqda tanlanadi
    pool = [i for i, s in enumerate(slides)
            if not (s.get("image") and os.path.exists(s.get("image", ""))) and (s.get("image_query") or "").strip()]
    if not pool:
        return 0
    if need < len(pool):
        step = len(pool) / need
        pool = [pool[int(k * step)] for k in range(need)]

    topic = data.get("topic") or ""
    seed = int(hashlib.md5(topic.encode("utf-8")).hexdigest()[:6], 16)
    used = set()
    lock = threading.Lock()
    deadline = time.time() + TOTAL_BUDGET
    results = {}
    closed = threading.Event()
    ai = _vision()
    stat = {"slayd": len(pool), "nomzod": 0, "yuklandi": 0, "rad": 0, "tekshiruv_xato": 0, "yuklanmadi": 0}

    def fetch_group(idx, group_cands, round_no):
        """Nomzodlarni yuklaydi: [(nomzod, vaqtinchalik_yo'l)]."""
        got = []
        for k, c in enumerate(group_cands):
            if time.time() > deadline:
                break
            with lock:
                if c["key"] in used:
                    continue
                used.add(c["key"])
            tmp = os.path.join(img_dir, f"{stamp}_s{idx}_r{round_no}c{k}.jpg")
            ok = False
            for url in (c["url"], c.get("alt_url")):
                if not url:
                    continue
                try:
                    _download(url, tmp)
                    ok = True
                    break
                except Exception as exc:  # noqa: BLE001
                    log.info("Rasm yuklanmadi: %s", exc)
            stat["nomzod"] += 1
            if ok:
                stat["yuklandi"] += 1
                got.append((c, tmp))
            else:
                stat["yuklanmadi"] += 1
                with lock:
                    used.discard(c["key"])
        return got

    def work(idx):
        if time.time() > deadline:
            return
        item = slides[idx]
        query = (item.get("image_query") or "").strip()
        caption = item.get("image_caption") or item.get("title") or query
        context = f"{caption} («{topic}» mavzusidagi «{item.get('title', '')}» slaydi uchun)"
        cands = _pick_for(query, used, seed + idx)
        final = os.path.join(img_dir, f"{stamp}_s{idx}.jpg")

        for round_no, start in enumerate((0, 3, 6)):
            group_cands = cands[start:start + 3]
            if not group_cands or time.time() > deadline:
                return
            group = fetch_group(idx, group_cands, round_no)
            if not group:
                continue
            if ai is None:
                pick = 0  # tekshiruv o'chiq (kalit yo'q yoki IMAGE_CHECK=0): eski usul
            else:
                try:
                    pick = ai.ai_pick_image(context, [(c["title"], _thumb_bytes(p)) for c, p in group], query)
                except Exception as exc:  # noqa: BLE001
                    log.info("Rasm tekshiruvi xato: %s", exc)
                    pick = None
            if pick is not None and 0 <= pick < len(group):
                chosen_c, chosen_p = group[pick]
                _rm(final)
                os.replace(chosen_p, final)
                for c, p in group:
                    if p != chosen_p:
                        _rm(p)
                        with lock:
                            used.discard(c["key"])
                with lock:
                    if closed.is_set():          # muddat tugagan: fayl allaqachon saqlanayotgan bo'lishi mumkin
                        _rm(final)
                        return
                    results[idx] = final
                    slides[idx]["image"] = final
                    if not slides[idx].get("image_caption"):
                        slides[idx]["image_caption"] = slides[idx].get("title", "")
                return
            # mos rasm yo'q (-1) yoki tekshirib bo'lmadi (None): nomzodlarni bo'shatamiz
            stat["rad" if pick is not None else "tekshiruv_xato"] += 1
            for c, p in group:
                _rm(p)
                with lock:
                    used.discard(c["key"])
            if pick is None:
                return  # tekshiruv ishlamayapti - noto'g'ri rasm qo'ymaymiz

    ex = ThreadPoolExecutor(max_workers=6)
    futs = [ex.submit(work, i) for i in pool]
    _, pending = wait(futs, timeout=max(1.0, deadline - time.time() + 3))
    with lock:
        closed.set()                      # kechikkanlari endi hech narsa qo'shmaydi
        added = len(results)
    ex.shutdown(wait=False, cancel_futures=True)
    log.warning("Slayd rasmlari: %s, qo'shildi=%d, muddatda tugamagan=%d, Claude tekshiruvi=%s",
                stat, added, len(pending), "yoqilgan" if ai else "o'chiq")
    return added


def fill_doc_images(data, img_dir, stamp, target):
    """Hujjat (referat, mustaqil ish...) kichik bo'limlariga rasm qo'shadi."""
    flat = [sub for ch in data.get("chapters", []) for sub in ch.get("subs", [])]
    pseudo = {"topic": data.get("topic"), "slides": flat}
    added = fill_images(pseudo, img_dir, stamp, target)
    for sub in flat:
        if sub.get("image") and not sub.get("image_credit"):
            sub["image_credit"] = "Wikimedia Commons / Openverse"
    return added


def diagnose(query="freight railway wagon"):
    """Rasm manbalarini tekshiradi va o'qiladigan hisobot qaytaradi (satrlar ro'yxati)."""
    lines = []
    names = sorted(n for n in os.environ if any(w in n.upper() for w in ("PIXABAY", "PEXELS")))
    lines.append("Railway o'zgaruvchilari (Pixabay/Pexels): " + (", ".join(names) if names else "HECH QAYSI TOPILMADI"))
    lines.append("Qidiruv so'rovi: " + query)
    good = []
    for label, var, fn in (("Pexels", "PEXELS_API_KEY", _search_pexels), ("Pixabay", "PIXABAY_API_KEY", _search_pixabay),
                           ("Wikimedia", None, _search_wikimedia), ("Openverse", None, _search_openverse)):
        if var and not _api_key(var):
            lines.append("%s: kalit YO'Q (o'zgaruvchi nomi aynan %s bo'lishi kerak)" % (label, var))
            continue
        t0 = time.time()
        try:
            raw = fn(query)
            ok = [c for c in raw if _acceptable(c)]
            lines.append("%s: OK, %d ta topildi, %d tasi yaroqli (%.1f s)%s" % (
                label, len(raw), len(ok), time.time() - t0, ("; masalan: " + ok[0]["title"][:50]) if ok else ""))
            good.extend(ok)
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read(120).decode("utf-8", "replace").replace("\n", " ")
            except Exception:  # noqa: BLE001
                pass
            hint = ""
            if exc.code in (401, 403):
                hint = " -> kalit noto'g'ri yoki ruxsat yo'q"
            elif exc.code == 429:
                hint = " -> so'rovlar limiti tugagan, birozdan keyin urinib ko'ring"
            lines.append("%s: XATO HTTP %s %s%s %s" % (label, exc.code, exc.reason, hint, body))
        except Exception as exc:  # noqa: BLE001
            lines.append("%s: XATO %s: %s" % (label, type(exc).__name__, str(exc)[:120]))
    if not good:
        lines.append("Yaroqli nomzod yo'q - tekshirishni davom ettirib bo'lmaydi.")
        return lines
    tmp_dir = os.path.join(os.environ.get("TMPDIR", "/tmp"), "rasmtest")
    os.makedirs(tmp_dir, exist_ok=True)
    paths = []
    for k, c in enumerate(good[:3]):
        path = os.path.join(tmp_dir, "t%d.jpg" % k)
        try:
            _download(c["url"], path)
            paths.append((c, path))
        except Exception as exc:  # noqa: BLE001
            lines.append("Yuklab olish XATO (%s): %s" % (c["key"], str(exc)[:100]))
    lines.append("Yuklab olish: %d/%d ta rasm yuklandi" % (len(paths), min(3, len(good))))
    ai = _vision()
    if ai is None:
        lines.append("Claude rasm tekshiruvi: O'CHIQ (ANTHROPIC_API_KEY yo'q yoki IMAGE_CHECK=0) - rasm tekshirilmay qo'yiladi")
    elif paths:
        try:
            pick = ai.ai_pick_image(query, [(c["title"], _thumb_bytes(p)) for c, p in paths], query)
            if pick is None:
                lines.append("Claude rasm tekshiruvi: XATO (javob kelmadi) - slaydlarga rasm qo'yilmaydi")
            elif pick < 0:
                lines.append("Claude rasm tekshiruvi: ishlaydi, lekin bu 3 rasmni mos emas deb topdi")
            else:
                lines.append("Claude rasm tekshiruvi: ishlaydi, %d-rasm mos deb tanlandi" % (pick + 1))
        except Exception as exc:  # noqa: BLE001
            lines.append("Claude rasm tekshiruvi XATO: %s" % str(exc)[:120])
    for _, path in paths:
        _rm(path)
    return lines
