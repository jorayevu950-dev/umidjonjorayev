# -*- coding: utf-8 -*-
"""
Rasm qidiruvchi modul (3-versiya).

Asosiy qoida: MAVZUGA ANIQ MOS BO'LMAGAN RASM OLINMAYDI.
Rasm topilmasa - bo'sh joy qoladi, lekin «qurilish maydoni» kabi
mantiqsiz rasm joylanmaydi.

Manbalar:
  1) Wikipedia — maqolaning asosiy rasmi (eng ishonchlisi)
  2) Wikimedia Commons — fayl nomi va izohi bo'yicha qat'iy tekshiruv
  3) Openverse — zaxira (CC litsenziyali)

Har bir nomzod uchun ball hisoblanadi: so'rov so'zlari fayl nomi va
izohida qanchalik uchraydi. Ball yetarli bo'lmasa - nomzod tashlanadi.
Yakuniy tanlovni AI qiladi (workflow orqali) — u rasm nomini ko'rib
«mos / mos emas» deb javob beradi.
"""

import io
import json
import os
import re
import urllib.parse
import urllib.request

from PIL import Image

UA = "TalabaYordamchisi/3.0 (talaba loyihasi; student@example.com)"
TIMEOUT = 20

# Sifatli rasm bo'lmaydigan fayllar
BAD_WORDS = (
    "logo", "icon", "coat of arms", "flag", "seal", "emblem",
    "signature", "map of", "screenshot", "poster", "cover art",
    "banner", "userbox", "stub", "wikimedia", "commons-logo",
    "crest", "shield", "wordmark", "logotype",
)

# Ball hisoblashda e'tiborsiz qoldiriladigan umumiy so'zlar
STOP = {
    "the", "and", "for", "with", "from", "about", "into", "their",
    "this", "that", "these", "those", "study", "studies", "research",
    "history", "historical", "development", "role", "place", "main",
    "modern", "world", "new", "old", "general", "analysis", "example",
    "image", "photo", "picture", "view", "group", "people", "person",
}


def _tokens(text):
    words = re.split(r"[^A-Za-z0-9']+", (text or "").lower())
    return [w for w in words if len(w) > 2 and w not in STOP]


def _score(query, title, desc=""):
    """(qoplanish, mos so'zlar soni) qaytaradi."""
    q = set(_tokens(query))
    if not q:
        return 0.0, 0
    hay = set(_tokens(title + " " + desc))
    hit = q & hay
    return len(hit) / float(len(q)), len(hit)


def _good(score):
    cover, hits = score
    if hits >= 2 and cover >= 0.45:
        return True
    # Qisqa so'rov (2 so'z) — ikkalasi ham mos kelsin
    return hits >= 2 and cover >= 0.99


def _get_json(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def _clean(text, limit=300):
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


# ---------------------------------------------------------------------------
# 1. Wikipedia — maqolaning asosiy rasmi
# ---------------------------------------------------------------------------
def _wikipedia(query, limit):
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": str(max(3, limit * 2)),
        "prop": "pageimages|extracts|info",
        "piprop": "thumbnail|original|name",
        "pithumbsize": "1400",
        "exintro": "1",
        "explaintext": "1",
        "exsentences": "3",
        "redirects": "1",
    }
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params)
    data = _get_json(url)
    pages = (data.get("query") or {}).get("pages") or {}
    items = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        title = page.get("title") or ""
        desc = _clean(page.get("extract"), 300)
        # Avval thumb (barqaror va tez), keyin original
        src = (page.get("thumbnail") or {}).get("source") or (page.get("original") or {}).get("source")
        if not src or not title:
            continue
        fname = (page.get("pageimage") or "").lower()
        if fname and any(b in fname for b in BAD_WORDS):
            continue            # gerb, logotip, xarita va h.k.
        score = _score(query, title, desc)
        if not _good(score):
            continue
        items.append({
            "url": src,
            "title": title,
            "desc": desc,
            "credit": "Manba: Wikipedia (Wikimedia Commons)",
            "page": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_")),
            "score": score,
        })
    return items


# ---------------------------------------------------------------------------
# 2. Wikimedia Commons
# ---------------------------------------------------------------------------
def _commons(query, limit):
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": "filetype:bitmap " + query,
        "gsrlimit": str(max(10, limit * 6)),
        "gsrnamespace": "6",
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": "1400",
    }
    url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params)
    data = _get_json(url)
    pages = (data.get("query") or {}).get("pages") or {}
    items = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        info = (page.get("imageinfo") or [{}])[0]
        title = (page.get("title") or "").replace("File:", "")
        low = title.lower()
        if any(b in low for b in BAD_WORDS):
            continue
        if info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        w, h = info.get("width") or 0, info.get("height") or 0
        if w < 700 or h < 450:
            continue
        ratio = (w / float(h)) if h else 0
        if not (0.6 <= ratio <= 2.8):
            continue
        meta = info.get("extmetadata") or {}
        desc = _clean((meta.get("ImageDescription") or {}).get("value"), 300)
        if not desc:
            desc = title
        score = _score(query, title, desc)
        if not _good(score):
            continue
        lic = _clean((meta.get("LicenseShortName") or {}).get("value"), 40) or "Wikimedia Commons"
        items.append({
            "url": info.get("thumburl") or info.get("url"),
            "title": title,
            "desc": desc,
            "credit": "Manba: Wikimedia Commons, " + lic,
            "page": info.get("descriptionurl") or "",
            "score": score,
        })
        if len(items) >= limit * 2:
            break
    return items


# ---------------------------------------------------------------------------
# 3. Openverse (zaxira)
# ---------------------------------------------------------------------------
def _openverse(query, limit):
    params = {
        "q": query,
        "page_size": str(max(10, limit * 5)),
        "license": "cc0,pdm,by,by-sa",
        "mature": "false",
    }
    url = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(params)
    data = _get_json(url)
    items = []
    for r in data.get("results") or []:
        title = _clean(r.get("title"), 120)
        desc = _clean(r.get("description") or "", 200)
        if not title and not desc:
            continue
        if any(b in (title + " " + desc).lower() for b in BAD_WORDS):
            continue
        w, h = r.get("width") or 0, r.get("height") or 0
        if w < 700 or h < 450:
            continue
        if h and not (0.6 <= (w / float(h)) <= 2.8):
            continue
        score = _score(query, title, desc)
        if not _good(score):
            continue
        lic = (r.get("license") or "CC").upper()
        items.append({
            "url": r.get("url"),
            "title": title or desc[:80],
            "desc": desc,
            "credit": "Manba: Openverse, " + lic,
            "page": r.get("foreign_landing_url") or "",
            "score": score,
        })
        if len(items) >= limit * 2:
            break
    return items


# ---------------------------------------------------------------------------
def candidates(query, limit=3):
    """Mavzuga mos nomzodlar (yuklanmagan holda). Bo'sh ro'yxat - mos rasm yo'q."""
    query = re.sub(r"\s+", " ", query or "").strip()
    if not query:
        return []
    out, seen = [], set()
    for func in (_wikipedia, _commons, _openverse):
        try:
            found = func(query, limit)
        except Exception:  # noqa: BLE001
            continue
        for item in found:
            url = item.get("url")
            if not url or url in seen:
                continue
            seen.add(url)
            out.append(item)
        if len(out) >= limit:
            break
    out.sort(key=lambda it: (it["score"][1], it["score"][0]), reverse=True)
    return out[:limit]


# ---------------------------------------------------------------------------
def download(url, out_path, max_width=1400):
    """Rasmni yuklab, JPEG qilib saqlaydi. Muvaffaqiyatli bo'lsa path."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read(9 * 1024 * 1024)
        img = Image.open(io.BytesIO(raw))
        # Shaffof fon oq bo'lishi kerak (aks holda rasm qora chiqadi)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        # Bo'sh/qora/oq (bir xil rangli) rasmni qabul qilmaymiz
        probe = img.convert("L").resize((32, 32))
        pixels = list(probe.getdata())
        avg = sum(pixels) / float(len(pixels))
        var = sum((v - avg) ** 2 for v in pixels) / float(len(pixels))
        if var < 90 or img.width < 500 or img.height < 300:
            return None
        if img.width > max_width:
            height = int(img.height * max_width / img.width)
            img = img.resize((max_width, height), Image.LANCZOS)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        img.save(out_path, "JPEG", quality=88, optimize=True)
        return out_path
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# 4. Eski API (moslik uchun)
# ---------------------------------------------------------------------------
def fetch_for_queries(queries, out_dir, limit=None, prefix="img"):
    """Har bir so'rov uchun eng yaxshi nomzodni yuklaydi."""
    from concurrent.futures import ThreadPoolExecutor

    used = set()

    def one(args):
        i, query, caption = args
        for item in candidates(query, 3):
            key = item["url"]
            if key in used:
                continue
            path = os.path.join(out_dir, "%s_%d.jpg" % (prefix, i))
            saved = download(item["url"], path)
            if saved:
                used.add(key)
                return {
                    "index": i,
                    "path": saved,
                    "caption": caption or item.get("title"),
                    "credit": item.get("credit", ""),
                }
        return None

    tasks = []
    for i, (query, caption) in enumerate(queries):
        if limit and i >= limit:
            break
        tasks.append((i, query, caption))
    if not tasks:
        return []
    with ThreadPoolExecutor(max_workers=min(5, len(tasks))) as pool:
        got = [r for r in pool.map(one, tasks) if r]
    return sorted(got, key=lambda r: r["index"])
