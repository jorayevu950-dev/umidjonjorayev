# -*- coding: utf-8 -*-
"""
Slaydlar uchun rasm topuvchi. Manbalar (tartib bilan):
  1) Pixabay  - bepul kalit kerak: PIXABAY_API_KEY (https://pixabay.com/api/docs/)
  2) Pexels   - bepul kalit kerak: Railway Variables ga PEXELS_API_KEY (hozir yangi kalit berilmaydi)
  3) Openverse va Wikimedia Commons - kalitsiz
Kalit berilmagan manba o'tkazib yuboriladi.
MUHIM TUZATISHLAR:
  - So'rov inglizchaga o'giriladi (Pixabay/Pexels/Openverse o'zbek/rus so'rovni tushunmaydi).
  - image_query bo'sh bo'lsa ham slayd sarlavhasidan qidiriladi.
  - Claude tekshiruvi xato bersa, slayd rasmsiz qolmaydi (tekshirilgan nomzoddan birinchisi olinadi).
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
# So'rovni inglizchalash (Pixabay/Pexels/Openverse inglizcha so'rovni yaxshi tushunadi)
# ---------------------------------------------------------------------------
_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "ғ": "gh", "қ": "q", "ў": "o", "ҳ": "h",
}
# Maktab mavzularida tez-tez uchraydigan so'zlar (o'zbek/rus -> ingliz)
_TOPIC_EN = {
    "fotosintez": "photosynthesis", "fotosintez": "photosynthesis", "fotosintez": "photosynthesis",
    "tabiat": "nature", "tarix": "history", "geografiya": "geography", "geography": "geography",
    "matematika": "mathematics", "fizika": "physics", "kimyo": "chemistry",
    "biologiya": "biology", "adabiyot": "literature", "ona tili": "language",
    "hayvon": "animal", "hayvonlar": "animals", "o'simlik": "plant", "o'simliklar": "plants",
    "daraxt": "tree", "gul": "flower", "quyosh": "sun", "oy": "moon", "yulduz": "star",
    "suv": "water", "dengiz": "sea", "okean": "ocean", "tog'": "mountain", "tog": "mountain",
    "o'rmon": "forest", "cho'l": "desert", "shahar": "city", "qishloq": "village",
    "maktab": "school", "kitob": "book", "kompyuter": "computer", "internet": "internet",
    "sport": "sport", "futbol": "football", "musiqa": "music", "san'at": "art",
    "inson": "human", "odam": "people", "bola": "child", "bolalar": "children",
    "tana": "body", "salomatlik": "health", "kasallik": "disease", "dori": "medicine",
    "avtomobil": "car", "mashina": "car", "samolyot": "airplane", "poyezd": "train",
    "uy": "house", "bino": "building", "ko'prik": "bridge", "yo'l": "road",
    "oziq-ovqat": "food", "meva": "fruit", "sabzavot": "vegetable", "non": "bread",
    "hayot": "life", "oila": "family", "do'st": "friend", "bayram": "holiday",
    "urush": "war", "tinchlik": "peace", "davlat": "country", "xalq": "people",
    "qon": "blood", "yurak": "heart", "miya": "brain", "ko'z": "eye",
    "yer": "earth", "osmon": "sky", "bulut": "cloud", "yomg'ir": "rain", "qor": "snow",
    "elektr": "electricity", "magnit": "magnet", "atom": "atom", "molekula": "molecule",
    "o'zbekiston": "uzbekistan", "toshkent": "tashkent", "samarqand": "samarkand",
    "buyuk": "great", "ipak": "silk", "yo'li": "road",
    # Dastur / Word mavzulari (so'zma-so'z tarjima xato rasm beradi!)
    "dastur": "software", "dasturi": "software", "kompyuter dasturi": "computer software",
    "hujjat": "document", "matn": "text document", "shrift": "font typography",
    "abzats": "paragraph text", "ro'yxat": "document list", "formatlash": "text formatting",
    "uslub": "document styles", "uslublar": "document styles", "interfeys": "software interface",
    "lenta": "software toolbar", "sahifa": "document page", "jadval": "spreadsheet table",
    "jadvallar": "spreadsheet table", "grafik": "chart graph", "grafiklar": "chart graph",
    "rasm": "photo picture", "rasmlar": "photos", "diagramma": "diagram chart",
    "kirish": "introduction computer", "tuzilma": "structure", "tuzilmasi": "structure",
    "oynasi": "window screen", "panel": "panel", "tugma": "button",
    "saqlash": "save document", "ochish": "open document", "yaratish": "create document",
    "bosma": "print", "chop": "print", "fayl": "file document",
}
# Ibora lug'ati: ikki so'zli birikmalar birinchi tekshiriladi
_PHRASE_EN = {
    "word dasturi": "microsoft word document editing",
    "word dasturiga": "microsoft word document editing",
    "word interfeysi": "microsoft word interface",
    "word imkoniyatlari": "microsoft word document",
    "jadval yaratish": "spreadsheet table create",
    "jadval bilan": "spreadsheet table",
    "jadvallar bilan": "spreadsheet table",
    "rasm va": "photo picture",
    "rasm qo'shish": "insert photo picture",
    "grafik yaratish": "chart graph create",
    "matnni formatlash": "text formatting document",
    "sahifa tuzilmasi": "document page layout",
    "sahifa tuzilmas": "document page layout",
    "uslublar va": "document styles",
    "dasturiga kirish": "getting started software",
    "dasturga kirish": "getting started software",
    "interfeys elementlari": "software interface",
    "hujjat boshqaruvi": "document management",
    "matnni o'rash": "text wrapping document",
    "hisob-kitob": "spreadsheet calculation",
}


def _to_english_query(query):
    """O'zbek/rus so'rovni inglizcha qidiruv so'ziga aylantiradi."""
    if not query:
        return ""
    low = query.lower()
    # Kirillchani lotinchaga o'giramiz
    trans = "".join(_CYR.get(ch, ch) for ch in low)
    trans = trans.replace("'", "").replace("`", "").replace("ʼ", "")
    # Avval iboralar: "word dasturi" -> "microsoft word document editing"
    # (so'zma-so'z "word" desak, harfli doska rasmlari chiqadi - xuddi EMOTIONS kabi)
    for ph, en in _PHRASE_EN.items():
        ph_t = ph.replace("'", "").replace("`", "")
        if ph_t in trans:
            rest = trans.replace(ph_t, "")
            return (en + " " + _to_english_query(rest)).strip()
    words = re.findall(r"[a-z][a-z\-]+", trans)
    out = []
    for w in words:
        if w in _TOPIC_EN:
            out.append(_TOPIC_EN[w])
        else:
            # O'zbekcha qo'shimchalarni sodda tozalash (lar, ni, ga, da, dan...)
            stem = re.sub(r"(lar|lor|ni|ga|ka|qa|da|de|ta|te|dan|den|ning|ning|ni|si|i|u)$", "", w)
            out.append(stem or w)
        if len(out) >= 4:
            break
    return " ".join(out) or " ".join(words[:3])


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
              "safesearch": "true", "orientation": "horizontal", "lang": "en"}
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



def _title_score(c, en_query):
    """Nomzod sarlavhasi qidiruv so'ziga qanchalik mos: mos so'zlar soni.
    0 = umuman aloqasi yo'q (shahar maydoni, stetoskop, EMOTIONS doskasi kabi)."""
    if not en_query:
        return 0
    qwords = set(re.findall(r"[a-z][a-z\-]+", en_query.lower()))
    stop = {"and", "the", "with", "for", "photo", "picture", "image", "background", "isolated"}
    qwords -= stop
    if not qwords:
        return 1
    title = (c.get("title") or "").lower()
    twords = set(re.findall(r"[a-z][a-z\-]+", title))
    hit = len(qwords & twords)
    # Qisman moslik ham hisoblanadi (masalan, "tables" ~ "table")
    for q in qwords:
        if any(t.startswith(q[:5]) or q.startswith(t[:5]) for t in twords if len(t) >= 5 and len(q) >= 5):
            hit += 0.5
    return hit


def _candidates(query):
    """Nomzodlarni yig'adi: inglizcha manbalar inglizcha so'rov bilan, Wikimedia asl so'rov bilan.
    Manbalar parallel so'raladi (vaqt tejash uchun)."""
    en = _to_english_query(query)
    jobs = [
        (_search_pixabay, en or query),
        (_search_pexels, en or query),
        (_search_openverse, en or query),
        (_search_wikimedia, query),
    ]
    found = []
    seen = set()

    def run(job):
        fn, q = job
        if not q:
            return []
        try:
            return [c for c in fn(q) if _acceptable(c)]
        except Exception as exc:  # noqa: BLE001
            log.warning("Rasm qidiruvi xato (%s): %s", fn.__name__, exc)
            return []

    with ThreadPoolExecutor(max_workers=4) as ex:
        for part in ex.map(run, jobs):
            for c in part:
                if c["key"] not in seen:
                    seen.add(c["key"])
                    found.append(c)
            if len(found) >= 9:
                break
    return found


def _simplify(query):
    en = _to_english_query(query)
    words = re.findall(r"[A-Za-z][A-Za-z\-]+", en or query or "")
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

    # Rasm so'rovi bor slaydlar; so'rovi bo'sh slayd ham sarlavhasi bo'yicha qidiriladi
    # (AI ko'pincha image_query'ni bo'sh qoldiradi - shu sababli slaydlar rasmsiz qolardi)
    pool = [i for i, s in enumerate(slides)
            if not (s.get("image") and os.path.exists(s.get("image", "")))
            and ((s.get("image_query") or "").strip() or (s.get("title") or "").strip())]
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
        check_failed = False
        last_group = []
        if time.time() > deadline:
            return
        item = slides[idx]
        query = (item.get("image_query") or "").strip() or (item.get("title") or "").strip()
        caption = item.get("image_caption") or item.get("title") or query
        context = f"{caption} («{topic}» mavzusidagi «{item.get('title', '')}» slaydi uchun)"
        cands = _pick_for(query, used, seed + idx)
        final = os.path.join(img_dir, f"{stamp}_s{idx}.jpg")

        for round_no, start in enumerate((0, 3, 6)):
            group_cands = cands[start:start + 3]
            if not group_cands or time.time() > deadline:
                break  # fallback pastdagi tekshiruv-xato holatini qamrab olsin
            group = fetch_group(idx, group_cands, round_no)
            if not group:
                continue
            last_group = group
            if ai is None:
                # Tekshiruv o'chiq bo'lsa ham birinchi chiqqan rasmni ko'r-ko'rona olma:
                # sarlavhasi so'rovga eng mos nomzodni tanlaymiz, mos kelmasa slayd rasmsiz qoladi.
                scores = [_title_score(c, _to_english_query(query)) for c, p in group]
                best = max(range(len(group)), key=lambda i: scores[i])
                pick = best if scores[best] > 0 else -1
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
            # (None bo'lsa nomzodlarni darhol o'chirmaymiz - pastdagi fallback ularni ishlatishi mumkin)
            stat["rad" if pick is not None else "tekshiruv_xato"] += 1
            if pick is None:
                check_failed = True
                continue
            for c, p in group:
                _rm(p)
                with lock:
                    used.discard(c["key"])
            if pick is None:
                # Tekshiruv ishlamayapti (Claude xato berdi) - keyingi raundni sinaymiz,
                # oxirida hech narsa tekshirilmagan bo'lsa yuklangan nomzoddan birinchisini olamiz.
                check_failed = True
                continue

        # Barcha raundlar tugadi, lekin tekshiruv hech birida ishlamadi:
        # yuklangan nomzodlardan birinchisini olamiz (rasmsizdan ko'ra yaxshi).
        if check_failed and last_group and os.path.exists(last_group[0][1]):
            # Fallback ham ko'r-ko'rona emas: eng mos nomzodni olamiz.
            fb_scores = [_title_score(c, _to_english_query(query)) for c, p in last_group]
            fb_best = max(range(len(last_group)), key=lambda i: fb_scores[i])
            if fb_scores[fb_best] <= 0:
                # Hech biri mos emas - rasmsiz qolgan yaxshi, fayllarni tozalaymiz.
                for c, p in last_group:
                    _rm(p)
                    with lock:
                        used.discard(c["key"])
            else:
                chosen_c, chosen_p = last_group[fb_best]
                _rm(final)
                os.replace(chosen_p, final)
                for c, p in last_group:
                    if p != chosen_p:
                        _rm(p)
                        with lock:
                            used.discard(c["key"])
                results[idx] = final

    with ThreadPoolExecutor(max_workers=4) as pool_exec:
        list(pool_exec.map(work, pool))

    log.warning("Slayd rasmlari: %s, qo'shildi=%d, Claude tekshiruvi=%s", stat, len(results), "yoqilgan" if ai else "o'chiq")
    added = 0
    for idx, path in results.items():
        slides[idx]["image"] = path
        if not slides[idx].get("image_caption"):
            slides[idx]["image_caption"] = slides[idx].get("title", "")
        added += 1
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
