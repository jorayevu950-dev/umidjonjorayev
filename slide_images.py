# -*- coding: utf-8 -*-
"""
Slaydlar uchun rasm topuvchi (kalitsiz, bepul manbalar: Wikimedia Commons va Openverse).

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
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("slide_images")

USER_AGENT = "TalabaYordamchisiBot/1.0 (education; Telegram bot) python-urllib"
HTTP_TIMEOUT = 12
MAX_DOWNLOAD = 8 * 1024 * 1024
TOTAL_BUDGET = 70  # soniya (bot 80 soniyada kutadi)

_BAD_WORDS = re.compile(
    r"\b(logo|flag|coat[ _]of[ _]arms|signature|icon|symbol|seal|emblem|stamp|banner|"
    r"map|locator|diagram|chart|graph|screenshot|poster|cover|portrait of|scan)\b",
    re.I,
)


def _http_get(url, timeout=HTTP_TIMEOUT, limit=MAX_DOWNLOAD):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ValueError("fayl juda katta")
    return data


def _json_get(url):
    return json.loads(_http_get(url, limit=2 * 1024 * 1024).decode("utf-8", "replace"))


# ---------------------------------------------------------------------------
# Qidiruv manbalari
# ---------------------------------------------------------------------------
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


def _candidates(query, errs=None):
    found = []
    for fn in (_search_wikimedia, _search_openverse):
        try:
            found.extend(c for c in fn(query) if _acceptable(c))
        except Exception as exc:  # noqa: BLE001
            log.warning("Rasm qidiruvi xato (%s): %s", fn.__name__, exc)
            if errs is not None:
                errs.append("%s: %s" % (fn.__name__.replace("_search_", ""), str(exc)[:110]))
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


def _pick_for(query, used, rng_seed, errs=None):
    """Takrorlanmagan, mos keladigan rasmni topadi: [(candidate), ...] tartibda."""
    tried = []
    for q in (query, _simplify(query)):
        if not q or q in tried:
            continue
        tried.append(q)
        cands = [c for c in _candidates(q, errs) if c["key"] not in used]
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
    stats = {"want": target, "slides": len(slides), "with_query": 0, "panel_busy": 0, "pool": 0, "cands": 0,
             "downloaded": 0, "dl_fail": 0, "rejected": 0, "check_fail": 0, "added": 0, "errors": []}
    data["image_report"] = stats
    if target <= 0 or not slides:
        return 0
    os.makedirs(img_dir, exist_ok=True)

    existing = sum(1 for s in slides if s.get("image") and os.path.exists(s.get("image", "")))
    need = max(0, min(target, len(slides)) - existing)
    if need <= 0:
        return 0

    # Faqat rasm so'rovi bor slaydlar (mavhum mavzuda AI so'rovni bo'sh qoldiradi).
    # Formula yoki diagramma bor slaydda o'ng panelni ular egallaydi - rasm ko'rinmaydi, shuning uchun o'tkazib yuboriladi.
    pool = []
    for i, s in enumerate(slides):
        if s.get("image") and os.path.exists(s.get("image", "")):
            continue
        if not (s.get("image_query") or "").strip():
            continue
        stats["with_query"] += 1
        if s.get("formulas") or s.get("chart"):
            stats["panel_busy"] += 1
            continue
        pool.append(i)
    stats["pool"] = len(pool)
    data["images_planned"] = min(need, len(pool))
    if not pool:
        return 0
    if need < len(pool):  # teng oraliqda tanlanadi
        step = len(pool) / need
        pool = [pool[int(k * step)] for k in range(need)]

    topic = data.get("topic") or ""
    seed = int(hashlib.md5(topic.encode("utf-8")).hexdigest()[:6], 16)
    used = set()
    lock = threading.Lock()
    deadline = time.time() + TOTAL_BUDGET
    results = {}
    ai = _vision()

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
            if ok:
                got.append((c, tmp))
            else:
                with lock:
                    used.discard(c["key"])
                    stats["dl_fail"] += 1
        return got

    def work(idx):
        if time.time() > deadline:
            return
        item = slides[idx]
        query = (item.get("image_query") or "").strip()
        caption = item.get("image_caption") or item.get("title") or query
        context = f"{caption} («{topic}» mavzusidagi «{item.get('title', '')}» slaydi uchun)"
        errs = []
        cands = _pick_for(query, used, seed + idx, errs)
        with lock:
            stats["cands"] += len(cands)
            for e in errs:
                if e not in stats["errors"] and len(stats["errors"]) < 4:
                    stats["errors"].append(e)
        final = os.path.join(img_dir, f"{stamp}_s{idx}.jpg")

        for round_no, start in enumerate((0, 3)):
            group_cands = cands[start:start + 3]
            if not group_cands or time.time() > deadline:
                return
            group = fetch_group(idx, group_cands, round_no)
            with lock:
                stats["downloaded"] += len(group)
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
                results[idx] = final
                return
            # mos rasm yo'q (-1) yoki tekshirib bo'lmadi (None): nomzodlarni bo'shatamiz
            for c, p in group:
                _rm(p)
                with lock:
                    used.discard(c["key"])
            with lock:
                if pick is None:
                    stats["check_fail"] += 1
                    err = getattr(ai, "VISION_LAST_ERROR", "") if ai is not None else ""
                    if err and ("tekshiruv: " + err) not in stats["errors"] and len(stats["errors"]) < 4:
                        stats["errors"].append("tekshiruv: " + err)
                else:
                    stats["rejected"] += 1
            if pick is None:
                return  # tekshiruv ishlamayapti - noto'g'ri rasm qo'ymaymiz

    with ThreadPoolExecutor(max_workers=4) as pool_exec:
        list(pool_exec.map(work, pool))

    added = 0
    for idx, path in results.items():
        slides[idx]["image"] = path
        if not slides[idx].get("image_caption"):
            slides[idx]["image_caption"] = slides[idx].get("title", "")
        added += 1
    stats["added"] = added
    return added


def report_text(stats):
    """Admin uchun: nega rasm qo'yilmaganini ko'rsatuvchi qisqa hisobot."""
    st = stats or {}
    lines = [
        "slaydlar: %s, rasm so'ralgan: %s" % (st.get("slides", 0), st.get("want", 0)),
        "rasm so'rovi (image_query) bor slaydlar: %s" % st.get("with_query", 0),
        "shundan formula/diagramma bilan band: %s, rasmga yaroqli: %s" % (st.get("panel_busy", 0), st.get("pool", 0)),
        "topilgan nomzodlar: %s, yuklangan: %s, yuklanmagan: %s" % (st.get("cands", 0), st.get("downloaded", 0), st.get("dl_fail", 0)),
        "Claude rad etdi: %s, tekshirib bo'lmadi: %s" % (st.get("rejected", 0), st.get("check_fail", 0)),
        "qo'yilgan rasmlar: %s" % st.get("added", 0),
    ]
    for e in st.get("errors") or []:
        lines.append("xato: " + e)
    return "\n".join(lines)


def diagnose(query="railway freight wagon"):
    """Rasm quvurini bosqichma-bosqich sinaydi (admin /rasmtest): qidiruv, yuklash, Claude tekshiruvi."""
    out = []
    try:
        import config
        out.append("IMAGES_ENABLED=%s, IMAGE_CHECK=%s, model=%s" % (
            getattr(config, "IMAGES_ENABLED", "?"), getattr(config, "IMAGE_CHECK", "?"),
            getattr(config, "ANTHROPIC_VISION_MODEL", "?")))
    except Exception as exc:  # noqa: BLE001
        out.append("config xato: %s" % exc)
    good = []
    for name, fn in (("Wikimedia", _search_wikimedia), ("Openverse", _search_openverse)):
        try:
            raw = fn(query)
            ok = [c for c in raw if _acceptable(c)]
            out.append("%s: %d natija, %d tasi yaroqli" % (name, len(raw), len(ok)))
            good.extend(ok)
        except Exception as exc:  # noqa: BLE001
            out.append("%s: XATO - %s" % (name, str(exc)[:140]))
    if not good:
        out.append("Natija: nomzod topilmadi (internet yoki manba ishlamayapti).")
        return out
    path = os.path.join(os.environ.get("TMPDIR") or "/tmp", "_rasmtest.jpg")
    chosen = None
    for c in good[:3]:
        for url in (c["url"], c.get("alt_url")):
            if not url:
                continue
            try:
                _download(url, path)
                chosen = c
                out.append("Yuklash: OK (%s)" % str(c.get("title", ""))[:50])
                break
            except Exception as exc:  # noqa: BLE001
                out.append("Yuklash: XATO - %s" % str(exc)[:110])
        if chosen:
            break
    if not chosen:
        out.append("Natija: rasm yuklab bo'lmadi.")
        return out
    ai = _vision()
    if ai is None:
        out.append("Claude tekshiruvi: O'CHIQ (kalit yo'q, IMAGE_CHECK=0 yoki kalit ishdan chiqqan deb belgilangan)")
        return out
    try:
        pick = ai.ai_pick_image(query, [(chosen["title"], _thumb_bytes(path))], query)
    except Exception as exc:  # noqa: BLE001
        pick = None
        out.append("Claude tekshiruvi: XATO - %s" % str(exc)[:110])
    if pick is None:
        out.append("Claude tekshiruvi: ishlamadi - %s" % (getattr(ai, "VISION_LAST_ERROR", "") or "sabab noma'lum"))
    else:
        out.append("Claude tekshiruvi: OK (javob: %s)" % ("mos" if pick >= 0 else "mos emas"))
    _rm(path)
    return out


def fill_doc_images(data, img_dir, stamp, target):
    """Hujjat (referat, mustaqil ish...) kichik bo'limlariga rasm qo'shadi."""
    flat = [sub for ch in data.get("chapters", []) for sub in ch.get("subs", [])]
    pseudo = {"topic": data.get("topic"), "slides": flat}
    added = fill_images(pseudo, img_dir, stamp, target)
    for sub in flat:
        if sub.get("image") and not sub.get("image_credit"):
            sub["image_credit"] = "Wikimedia Commons / Openverse"
    return added
