"""✍️ Qo'l konspekti: mavzu va fan bo'yicha qo'lda yozilgandek daftar sahifalari (PDF).

Matnni tizim tuzadi, so'ng har bir harf alohida (biroz qiyshiq, turli balandlikda) daftar qog'ozi
(chiziqli yoki katakli) ustiga chizib chiqiladi. Narx: KONSPEKT_PRICE (standart 2 000 so'm, hajmdan qat'i nazar).
Yozuv shrifti: fonts/hand.ttf bo'lsa shu (chiroyli qo'l yozuvi shriftini qo'ying), bo'lmasa fonts/ComicRelief-Regular.ttf.
"""
import asyncio
import html
import io
import logging
import os
import random
import re

from PIL import Image, ImageDraw, ImageFont
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.constants import ParseMode
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters

log = logging.getLogger(__name__)
LABEL = "✍️ Qo'l konspekti"
HERE = os.path.dirname(os.path.abspath(__file__))


def _env(name, default):
    raw = re.sub(r"\D", "", str(os.environ.get(name) or ""))
    return int(raw) if raw else default


PRICE = _env("KONSPEKT_PRICE", 2000)           # 6 betgacha
PAGE_PRICE = _env("KONSPEKT_PAGE_PRICE", 300)  # 6 betdan keyingi har bir bet uchun
MAX_PAGES = 1000
SITE_MAX_PAGES = 150                            # saytda bitta fayl (Supabase cheklovi) uchun
PART_BYTES = 38 * 1024 * 1024                   # Telegram 50 MB dan oshmasligi uchun PDF bo'laklanadi
BOOK_MAX_CHARS = 3_000_000


def price_for(pages):
    pages = max(1, int(pages or 1))
    return int(PRICE if pages <= 6 else PRICE + (pages - 6) * PAGE_PRICE)
W, H = 1240, 1754                  # A4, 150 dpi
CELL = W / 42.0                    # 5 mm katak (A4 eni 210 mm = 42 katak): daftarga 1:1
LINE = 2 * CELL                    # katakli daftar: bir qator = 2 katak (10 mm)
Y0 = 5 * CELL                      # birinchi qator asosi (katak chizig'ida)
PER_PAGE = int((H - 1.6 * CELL - Y0) // LINE) + 1
MARG = 4 * CELL                    # hoshiya kengligi (20 mm)
LEFT, RIGHT = 70, 170              # eski nomlar (boshqa joyda ishlatilmaydi)
LINED = 8.1 * 5.906                # chiziqli daftar: qator oralig'i 8,1 mm
LANGS = {"uz": "🇺🇿 O'zbekcha", "uzc": "🇺🇿 Ўзбекча (кирилл)", "uzn": "🇺🇿 Yangi alifbo", "ru": "🇷🇺 Русский"}
LANG_TXT = {"uz": "O'zbek tilida (lotin yozuvi) yoz.", "uzc": "O'zbek tilida (lotin yozuvi) yoz.",
            "uzn": "O'zbek tilida (lotin yozuvi) yoz.", "ru": "Пиши на русском языке."}

# ------------------------------------------------------------------ shriftlar
import threading

_TL = threading.local()
_FONT_CACHE = {}
_CMAPS = {}


def _p(*names):
    for n in names:
        for base in (os.path.join(HERE, "fonts"), "/usr/share/fonts/truetype/dejavu",
                     "/usr/share/fonts/truetype/google-fonts/ofl/comicrelief"):
            fp = os.path.join(base, n)
            if os.path.isfile(fp):
                return fp
    return ""


def _path(kind):
    """p — asosiy qo'l yozuvi (fonts/hand.ttf bo'lsa shu), c — kirill uchun, f — zaxira (DejaVu)."""
    if kind == "p":
        hand = _p("hand.ttf", "hand.otf")
        if hand:
            return hand
        if getattr(_TL, "cyr", False):
            return _p("ComicRelief-Regular.ttf")
        return _p("NothingYouCouldDo-Regular.ttf", "ComicRelief-Regular.ttf")
    if kind == "c":
        return _p("ComicRelief-Regular.ttf")
    return _p("DejaVuSans.ttf")


def _font(kind, size):
    path = _path(kind)
    key = (path, int(size))
    if key not in _FONT_CACHE:
        try:
            _FONT_CACHE[key] = ImageFont.truetype(path, int(size)) if path else ImageFont.load_default()
        except Exception:  # noqa: BLE001
            _FONT_CACHE[key] = ImageFont.load_default()
    return _FONT_CACHE[key]


def _cmap(kind):
    path = _path(kind)
    if path not in _CMAPS:
        try:
            from fontTools.ttLib import TTFont
            _CMAPS[path] = set(TTFont(path).getBestCmap().keys())
        except Exception:  # noqa: BLE001
            _CMAPS[path] = None
    return _CMAPS[path]


def _kind_of(ch):
    """Harf qaysi shriftda bor: p -> c -> f."""
    for k in ("p", "c"):
        cm = _cmap(k)
        if cm is None:
            if ch not in "ўқғҳҚҒҲЎҲщъЩ→№ʻʼ" or k == "c":
                return k
            continue
        if ord(ch) in cm:
            return k
    return "f"


def _norm(text):
    text = (text or "").replace("ʻ", "'").replace("ʼ", "'").replace("‘", "'").replace("’", "'").replace("`", "'")
    return text.replace(" ", " ").replace("\t", " ")


# ------------------------------------------------------------------ matn
def _items_small(topic, fan, pages, lang, ai=None):
    """[(tur, matn)]: tur: t sarlavha, h bo'lim, p matn, b punkt, n raqamli band."""
    import ai_engine
    words = int(pages * 175)
    p = ("Talaba daftariga QO'LDA yozgan konspekt kabi matn tuz.\nFan: %s\nMavzu: %s\n"
         "Hajm: taxminan %d so'z (daftarning %d beti). %s\n"
         "Uslub: qisqa tezislar, ta'riflar, raqamlangan reja, kalit so'zlar, muhim sana/formula/misollar oddiy matnda "
         "(masalan: F = m·a), «→» va qisqartmalar — xuddi tirishqoq talaba yozgandek. Uzun abzats, markdown, jadval YO'Q. "
         "Har qator 1-2 gapdan oshmasin. Ma'lumotlar aniq, haqiqiy va fanga mos bo'lsin; yosh, sana, raqam, ta'rif va nomlarni "
         "ishonchli manbalardagidek yoz, o'zingdan to'qima. Bir xil ma'lumot butun matnda bir xil bo'lsin (masalan, yosh oraliqlari "
         "bir-biriga zid kelmasin). Imlo xatosiz bo'lsin. Punktlar boshiga '-', '–', '•' yoki raqam QO'YMA (tizim o'zi qo'yadi). "
         "Sarlavha 70 belgidan oshmasin.\n"
         "JSON: {\"title\":\"sarlavha\",\"items\":[{\"t\":\"h|p|b|n\",\"x\":\"matn\"}]}\n"
         "t: h = bo'lim sarlavhasi (4-7 ta), p = oddiy gap, b = punkt (– bilan), n = raqamli band (raqamni o'zim qo'yaman)."
         % (fan, topic, words, pages, LANG_TXT.get(lang, LANG_TXT["uz"])))
    d = ai_engine._json_call(p, max_tokens=min(7000, 1500 + pages * 900), temperature=0.5)
    if not isinstance(d, dict) or not d.get("items"):
        raise ValueError("Matn tuzilmadi")
    items = [("t", str(d.get("title") or topic))]
    for it in d["items"][:400]:
        if isinstance(it, dict) and str(it.get("x") or "").strip():
            t = str(it.get("t") or "p")[:1]
            x = str(it["x"]).strip()
            t = t if t in "hpbn" else "p"
            if t in "bn":                      # tizim o'zi punkt/raqam qo'yadi: takroriy belgilarni olib tashlaymiz
                x = re.sub(r"^\s*(?:[-–—•*·]+|\d{1,2}[.)])\s*", "", x)
                x = re.sub(r"^\s*(?:[-–—•*·]+|\d{1,2}[.)])\s*", "", x)
            if x:
                items.append((t, x))
    if lang in ("uzc", "uzn"):
        try:
            import uzscript
            items = [(t, uzscript.convert(_norm(x), lang)) for t, x in items]
        except Exception:  # noqa: BLE001
            log.warning("Konspekt skript o'tkazish xatosi", exc_info=True)
    return [(t, _norm(x)) for t, x in items]


def _clean_items(raw_items):
    out = []
    for it in raw_items or []:
        if isinstance(it, dict) and str(it.get("x") or "").strip():
            t = str(it.get("t") or "p")[:1]
            t = t if t in "hpbn" else "p"
            x = str(it["x"]).strip()
            if t in "bn":
                x = re.sub(r"^\s*(?:[-–—•*·]+|\d{1,2}[.)])\s*", "", x)
                x = re.sub(r"^\s*(?:[-–—•*·]+|\d{1,2}[.)])\s*", "", x)
            if x:
                out.append((t, x))
    return out


def book_text(raw, name):
    """PDF / Word / txt fayldan matn. Skan (rasm) PDF bo'lsa matn chiqmaydi."""
    nm = (name or "").lower()
    text = ""
    if nm.endswith(".pdf") or raw[:5] == b"%PDF-":
        try:
            import fitz
            with fitz.open(stream=raw, filetype="pdf") as doc:
                text = "\n".join(pg.get_text() for pg in doc)
        except ImportError:
            try:
                from pypdf import PdfReader
                text = "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(raw)).pages)
            except Exception:  # noqa: BLE001
                text = ""
        except Exception:  # noqa: BLE001
            text = ""
        if len(text.strip()) < 200:
            try:
                import subprocess
                import tempfile
                with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
                    f.write(raw)
                    f.flush()
                    text = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, timeout=180).stdout.decode("utf-8", "ignore")
            except Exception:  # noqa: BLE001
                pass
    elif nm.endswith((".docx", ".txt")):
        import xizmat
        text = xizmat._extract_text(raw, nm)
    else:
        raise ValueError("Faqat PDF, Word (.docx) yoki .txt fayl qabul qilinadi.")
    text = re.sub(r"[ \t]+", " ", text.replace("\r", "")).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) < 200:
        raise ValueError("Fayldan matn o'qib bo'lmadi (skan qilingan rasm bo'lishi mumkin).")
    return text[:BOOK_MAX_CHARS]


def auto_pages(text):
    return max(2, min(MAX_PAGES, int(round(len(text) / 11000.0))))


def _split_text(text, n):
    """Matnni taxminan teng n bo'lakka, abzats chegarasida bo'lamiz."""
    n = max(1, n)
    target = max(1, len(text) // n)
    parts, cur = [], ""
    for para in text.split("\n"):
        if len(cur) + len(para) > target and cur and len(parts) < n - 1:
            parts.append(cur)
            cur = ""
        cur += para + "\n"
    if cur.strip():
        parts.append(cur)
    return parts


def _par(fn, jobs, workers=6):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(fn, jobs))


def _call_retry(prompt, tokens, temp=0.5):
    import ai_engine
    for _ in range(2):
        try:
            d = ai_engine._json_call(prompt, max_tokens=tokens, temperature=temp)
            if isinstance(d, dict):
                return d
        except Exception:  # noqa: BLE001
            log.warning("Konspekt bo'lagi xatosi", exc_info=True)
    return None


_STYLE = ("Uslub: qisqa tezislar, ta'riflar, kalit so'zlar, muhim sana/formula/misollar oddiy matnda, «→» va qisqartmalar — "
          "xuddi tirishqoq talaba yozgandek. Uzun abzats, markdown, jadval YO'Q. Har qator 1-2 gapdan oshmasin. "
          "Ma'lumotlar aniq va haqiqiy bo'lsin, to'qima. Imlo xatosiz. Punktlar boshiga '-', '•' yoki raqam QO'YMA. "
          "JSON: {\"items\":[{\"t\":\"h|p|b|n\",\"x\":\"matn\"}]}; t: h = sarlavha, p = oddiy gap, b = punkt, n = raqamli band. ")


def _dedupe(items):
    """Bo'laklar chegarasida takrorlangan (bir xil yoki juda o'xshash) qatorlarni olib tashlaydi."""
    out, recent = [], []
    for t, x in items:
        toks = set(re.findall(r"\w+", x.lower()))
        dup = False
        if t != "h" and len(toks) >= 4:
            for r in recent[-80:]:
                inter = len(toks & r)
                if inter / float(len(toks | r)) >= 0.75:
                    dup = True
                    break
        if dup:
            continue
        out.append((t, x))
        if t != "h":
            recent.append(toks)
    return out


def make_items(topic, fan, pages, lang, ai=None, book=None):
    """Mavzu bo'yicha yoki kitobdan. Katta hajm bo'laklab tuziladi."""
    if not book and pages <= 6:
        return _items_small(topic, fan, pages, lang, ai)
    lt = LANG_TXT.get(lang, LANG_TXT["uz"])
    words_total = int(pages * 175)
    if book:
        n = max(1, min(400, -(-len(book) // 9000), pages * 2))
        chunks = _split_text(book, n)
        per = max(40, words_total // len(chunks))

        def job(ch):
            p = ("Quyida kitobdan bo'lak berilgan. Undan talabaning daftar konspektini tuz: faqat shu matndagi asosiy fikrlar, "
                 "ta'riflar, sana va nomlar. Fan: %s. Kitob: %s. Taxminan %d so'z. Birinchi element — shu bo'lakning bo'lim "
                 "sarlavhasi (h). %s%s\n\nMATN:\n%s" % (fan, topic, per, lt, _STYLE, ch[:12000]))
            d = _call_retry(p, min(7000, 800 + per * 4), 0.3)
            return _clean_items((d or {}).get("items"))
        title = topic
    else:
        n = max(2, min(400, -(-pages // 3)))
        d = _call_retry(
            "Talaba konspekti uchun reja tuz. Fan: %s. Mavzu: %s. Aynan %d ta ketma-ket mikro-mavzu yoz (har biri 3-9 so'z, "
            "takrorlanmasin, mantiqiy tartibda: kirish → asosiy qismlar → xulosa). %s\n"
            "JSON: {\"title\":\"sarlavha\",\"topics\":[\"mikro-mavzu\"]}" % (fan, topic, n, lt), 7000, 0.4)
        tps = [str(x).strip() for x in ((d or {}).get("topics") or []) if str(x).strip()]
        if len(tps) < max(2, n // 2):
            raise ValueError("Reja tuzilmadi")
        title = str((d or {}).get("title") or topic)
        per = max(80, words_total // len(tps))
        chunks = tps

        def job(tp):
            i = chunks.index(tp)
            p = ("Talaba daftariga qo'lda yozgan konspekt. Fan: %s. Umumiy mavzu: %s. Hozirgi bo'lim: «%s» (reja bo'yicha %d/%d). "
                 "Faqat shu bo'limni yoz, boshqa bo'limlarni takrorlama. Taxminan %d so'z. Birinchi element — shu bo'lim "
                 "sarlavhasi (h). %s%s" % (fan, topic, tp, i + 1, len(chunks), per, lt, _STYLE))
            d2 = _call_retry(p, min(7000, 800 + per * 4), 0.5)
            return _clean_items((d2 or {}).get("items"))
    res = _par(job, chunks, 6)
    bad = sum(1 for r in res if not r)
    if bad > max(2, len(res) // 5):
        raise ValueError("Matn bo'laklarining bir qismi tuzilmadi (%d/%d). Qayta urinib ko'ring." % (bad, len(res)))
    items = [("t", title)] + _dedupe([it for r in res for it in r])
    if lang in ("uzc", "uzn"):
        try:
            import uzscript
            items = [(t, uzscript.convert(_norm(x), lang)) for t, x in items]
        except Exception:  # noqa: BLE001
            log.warning("Konspekt skript o'tkazish xatosi", exc_info=True)
    return [(t, _norm(x)) for t, x in items]


# ------------------------------------------------------------------ chizish
def _paper(kind, rng, side="l", noise=True):
    """A4 (1240x1754, 150 dpi) daftar varag'i. Katak 5x5 mm; hoshiya chizig'i katak chizig'ida. side: hoshiya l (chap) / r (o'ng)."""
    import numpy as np
    img = Image.new("RGB", (W, H), (252, 251, 247))
    d = ImageDraw.Draw(img)
    blue = (178, 201, 229)
    if kind == "katak":
        for k in range(0, 43):
            x = int(round(k * CELL))
            if side == "r":                        # orqa tomon: ko'zgudagi akslanish (ikki tomonlama chop etishda kataklar ustma-ust tushadi)
                x = W - 1 - x
            d.line([(x, 0), (x, H)], fill=blue, width=1)
        for k in range(0, int(H / CELL) + 2):
            y = int(round(k * CELL))
            d.line([(0, y), (W, y)], fill=blue, width=1)
    else:
        y = (round(Y0 / LINED) * LINED - 5 + 5) % LINED
        while y < H:
            d.line([(0, int(round(y))), (W, int(round(y)))], fill=blue, width=2)
            y += LINED
    red = (226, 104, 104)
    if side == "l":
        d.line([(int(round(MARG)), 0), (int(round(MARG)), H)], fill=red, width=2)
    else:                                          # chap tomondagi chiziqning aniq akslanishi
        mx = W - 1 - int(round(MARG))
        d.line([(mx - 1, 0), (mx - 1, H)], fill=red, width=2)
    if not noise:
        return img
    arr = np.asarray(img).astype("int16")
    arr += np.random.default_rng(rng.randint(0, 10 ** 6)).integers(-3, 4, size=arr.shape[:2] + (1,))
    return Image.fromarray(arr.clip(0, 255).astype("uint8"))


def _width(text, size):
    tot = 0.0
    for ch in text:
        tot += _font(_kind_of(ch), size).getlength(ch)
    return tot


def _wrap(text, size, max_w):
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if cur and _width(trial, size) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def _draw_k(page, x, base, size, rng, ink, slant):
    """Kichik «k» harfi: NothingYouCouldDo shriftida u katta «K» ga o'xshab qoladi — o'zimiz qo'lda yozilgandek chizamiz."""
    S = 4
    xh = _xh_ratio("p") * size
    asc = xh * 1.75
    w = xh * 0.82
    pad = int(size * 0.5)
    mw, mh = int(w + pad * 2), int(size * 2)
    big = Image.new("L", (mw * S, mh * S), 0)
    d = ImageDraw.Draw(big)
    lw = max(2, int(size * 0.052 * S))

    def P(px, py):
        return ((pad + px) * S, (size + py) * S)
    j = lambda: rng.uniform(-0.04, 0.04) * xh
    stem = [P(0.04 * w + j(), -asc), P(0.0 + j(), -asc * 0.5), P(0.05 * w + j(), 0)]
    d.line(stem, fill=255, width=lw, joint="curve")
    up = [P(0.06 * w, -xh * 0.36), P(0.40 * w + j(), -xh * 0.62), P(0.70 * w + j(), -xh * 0.98)]
    d.line(up, fill=255, width=lw, joint="curve")
    lo = [P(0.20 * w, -xh * 0.58), P(0.50 * w + j(), -xh * 0.28), P(0.86 * w + j(), 0)]
    d.line(lo, fill=255, width=lw, joint="curve")
    m = big.resize((mw, mh), Image.LANCZOS)
    k = slant + rng.uniform(-0.02, 0.02)
    m = m.transform(m.size, Image.AFFINE, (1, k, -k * size, 0, 1, 0), resample=Image.BICUBIC)
    m = m.rotate(rng.uniform(-1.2, 1.2), resample=Image.BICUBIC, center=(pad + w / 2, size))
    m = m.point(lambda v: int(v * rng.uniform(0.88, 1.0)))
    page.paste(ink, (int(x - pad), int(base - size + rng.uniform(-0.8, 0.8))), m)
    return w * 1.12


_OWN_K = {}


def _use_own_k():
    pth = _path("p")
    if pth not in _OWN_K:
        _OWN_K[pth] = "NothingYouCould" in os.path.basename(pth or "")
    return _OWN_K[pth] and not getattr(_TL, "cyr", False)


def _draw_char(page, x, base, ch, size, rng, ink, slant):
    if ch == "k" and _use_own_k() and _kind_of("k") == "p":
        return _draw_k(page, x, base, size, rng, ink, slant)
    f = _font(_kind_of(ch), size)
    w = f.getlength(ch)
    if not ch.strip():
        return w
    pad = size // 2
    mw, mh = int(w) + pad * 2, int(size * 2)
    m = Image.new("L", (mw, mh), 0)
    ImageDraw.Draw(m).text((pad, size), ch, font=f, fill=255, anchor="ls")
    k = slant + rng.uniform(-0.03, 0.03)
    m = m.transform(m.size, Image.AFFINE, (1, k, -k * size, 0, 1, 0), resample=Image.BICUBIC)
    m = m.rotate(rng.uniform(-1.4, 1.4), resample=Image.BICUBIC, center=(pad + w / 2, size))
    alpha = rng.uniform(0.82, 1.0)
    m = m.point(lambda v: int(v * alpha))
    page.paste(ink, (int(x - pad), int(base - size + rng.uniform(-0.9, 0.9))), m)
    return w * 0.98 + rng.uniform(-0.5, 0.5)


def _draw_line(page, text, x, base, size, rng, ink, slant, extra=0.0):
    for ch in text:
        if ch == " " and extra:
            x += _font("p", size).getlength(" ") + extra
            continue
        x += _draw_char(page, x, base, ch, size, rng, ink, slant)
    return x


def _gap(text, size, target):
    """Qatorni to'liq kenglikka yoyish uchun so'zlar orasiga qo'shiladigan bo'shliq."""
    sp = text.count(" ")
    if sp == 0:
        return 0.0
    extra = (target - _width(text, size)) / sp
    return extra if 0 < extra <= size * 0.9 else 0.0


def _squiggle(page, x1, x2, y, rng, ink, width=3):
    d = ImageDraw.Draw(page)
    pts, x = [], x1
    while x < x2:
        pts.append((x, y + rng.uniform(-1.6, 1.6)))
        x += 14
    pts.append((x2, y + rng.uniform(-1.6, 1.6)))
    d.line(pts, fill=ink, width=width, joint="curve")


def _xh_ratio(kind="p"):
    f = _font(kind, 100)
    try:
        hs = [f.getbbox(c)[3] - f.getbbox(c)[1] for c in "aeounsc"]
        return max(0.2, (sum(hs) / len(hs)) / 100.0)
    except Exception:  # noqa: BLE001
        return 0.5


def iter_pages(items, pages_cap, paper="katak", seed=None, cyr=False):
    _TL.cyr = bool(cyr)
    rng = random.Random(seed)
    ink = rng.choice([(26, 44, 140), (20, 36, 124), (34, 52, 152)])
    slant = rng.choice([0.0, 0.04, 0.08]) if not cyr else rng.choice([0.08, 0.12])
    katak = paper == "katak"
    line_h = LINE if katak else LINED
    y0 = Y0 if katak else round(Y0 / LINED) * LINED - 5
    per_page = int((H - 1.6 * CELL - y0) // line_h) + 1
    # yozuv kattaligi: kichik harf balandligi ~ 0.8 katak (katakli) yoki ~ 0.62 qator (chiziqli)
    target = (0.72 * CELL) if katak else (0.5 * line_h)
    base_size = int(round(target / _xh_ratio("p") * rng.choice([0.97, 1.0, 1.03])))
    base_size = max(26, min(base_size, int(line_h * 1.05)))
    text_w = W - 6 * CELL + 0.0          # hoshiyadan tashqari yozuv kengligi (1 katak chetdan)
    maxw = text_w - 0.4 * CELL
    rows = []                                   # (tur, matn, x, o'lcham, davomi bor, saqlash)
    n = 0
    for t, x in items:
        if t != "n":
            n = 0
        if t == "t":
            tl = _wrap(x, int(base_size * 1.3), maxw)
            for ln in tl:
                rows.append(("t", ln, 0, int(base_size * 1.3), False, 0))
            rows.append(("", "", 0, 0, False, 0))
        elif t == "h":
            rows.append(("", "", 0, 0, False, 0))
            hl = _wrap(x, int(base_size * 1.1), maxw)
            for i, ln in enumerate(hl):
                rows.append(("h", ln, 0, int(base_size * 1.1), False, (len(hl) + 2) if i == 0 else 0))
        elif t == "b":
            ind = _width("– ", base_size)
            wl = _wrap(x, base_size, maxw - 0.8 * CELL - ind)
            for i, ln in enumerate(wl):
                rows.append(("bp" if i == 0 else "bc", ln, 0.8 * CELL, base_size, False, 0))
        elif t == "n":
            n += 1
            lead = "%d) " % n
            ind = _width(lead, base_size)
            wl = _wrap(x, base_size, maxw - 0.6 * CELL - ind)
            for i, ln in enumerate(wl):
                rows.append(("np" if i == 0 else "nc", ("%s%s" % (lead, ln)) if i == 0 else ln,
                             0.6 * CELL + (0 if i == 0 else ind), base_size, False, 0))
        else:
            wl = _wrap(x, base_size, maxw)
            for ln in wl:
                rows.append(("p", ln, 0, base_size, False, 0))
    made, page, line = 0, None, 0
    side = "l"

    def new_page():
        return _paper(paper, rng, side, noise=pages_cap <= 40)

    for kind, text, indent, size, _j, keep in rows:
        if page is None or line >= per_page or (keep and line + keep > per_page and line > 0):
            if made >= pages_cap:
                break
            if page is not None:
                yield page
            side = "l" if made % 2 == 0 else "r"      # toq betda hoshiya chapda, juft betda o'ngda
            page = new_page()
            made += 1
            line = 0
        if not kind:
            if line > 0:
                line += 1
            continue
        base = y0 + line * line_h + rng.uniform(-0.7, 0.7)
        xmin = (MARG + 0.4 * CELL) if side == "l" else (W - MARG - 0.4 * CELL - maxw)   # orqa betda chap sahifaning aksi
        x0 = xmin + indent + rng.uniform(-1.2, 1.2)
        if kind == "t":
            tw = _width(text, size)
            xs = xmin + (maxw - tw) / 2
            _draw_line(page, text, xs, base, size, rng, ink, slant)
            last = not rows or True
            _squiggle(page, xs - 6, xs + tw + 6, base + 9, rng, ink, 3)
            line += 1
        elif kind == "h":
            xe = _draw_line(page, text, x0, base, size, rng, ink, slant)
            _squiggle(page, x0, xe, base + 8, rng, ink, 3)
            line += 1
        elif kind == "bp":
            _draw_line(page, "–", x0, base, size, rng, ink, slant)
            _draw_line(page, text, x0 + _width("– ", size), base, size, rng, ink, slant)
            line += 1
        elif kind == "bc":
            _draw_line(page, text, x0 + _width("– ", size), base, size, rng, ink, slant)
            line += 1
        else:
            _draw_line(page, text, x0, base, size, rng, ink, slant)
            line += 1
    if page is not None:
        yield page


def render(items, pages_cap, paper="katak", seed=None, cyr=False):
    return list(iter_pages(items, pages_cap, paper, seed, cyr))


def _encode(img, big):
    buf = io.BytesIO()
    if big:                                            # katta hajm: kichik PNG (palitrali)
        img.quantize(32, dither=0).save(buf, "PNG")
    else:
        img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def _pdf_of(blobs):
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=(W * 72.0 / 150, H * 72.0 / 150))
    for b in blobs:
        c.drawImage(ImageReader(io.BytesIO(b)), 0, 0, width=W * 72.0 / 150, height=H * 72.0 / 150)
        c.showPage()
    c.save()
    return out.getvalue()


def to_pdf(pages):
    return _pdf_of([_encode(p, False) for p in pages])


def build_parts(topic, fan, pages, lang, paper, book=None):
    """[(pdf baytlari, shu bo'lakdagi betlar soni)] — fayl 38 MB dan oshsa bo'laklanadi."""
    pages = max(1, min(MAX_PAGES, int(pages)))
    items = make_items(topic, fan, pages, lang, book=book)
    big = pages > 40
    parts, blobs, size = [], [], 0
    for img in iter_pages(items, pages + max(1, pages // 10), paper, seed=random.randint(1, 10 ** 9), cyr=lang in ("ru", "uzc")):
        b = _encode(img, big)
        if blobs and size + len(b) > PART_BYTES:
            parts.append((_pdf_of(blobs), len(blobs)))
            blobs, size = [], 0
        blobs.append(b)
        size += len(b)
    if blobs:
        parts.append((_pdf_of(blobs), len(blobs)))
    if not parts:
        raise ValueError("Sahifa chizilmadi")
    return parts


def build(topic, fan, pages, lang, paper):
    parts = build_parts(topic, fan, pages, lang, paper)
    if len(parts) > 1:
        raise ValueError("Hajm juda katta: bitta faylga sig'madi")
    return parts[0]


# ------------------------------------------------------------------ Telegram oqimi
def _kb(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in row] for row in rows])


def _money(n):
    return "{:,}".format(int(n)).replace(",", " ")


def _pages_kb(book=False):
    rows = [[(str(i) + " bet", "kn:pg:%d" % i) for i in (2, 3, 4, 6)],
            [(str(i) + " bet", "kn:pg:%d" % i) for i in (10, 20, 50, 100)],
            [(str(i) + " bet", "kn:pg:%d" % i) for i in (200, 500, 1000)],
            [("✏️ Boshqa son", "kn:pg:x")]]
    if book:
        rows.append([("📏 Avto (kitob hajmiga qarab)", "kn:pg:a")])
    return _kb(rows)


def _pages_text():
    return ("📄 Necha bet bo'lsin? (1–%d)\n💰 %s so'm — %d betgacha, undan keyin har bet +%s so'm."
            % (MAX_PAGES, _money(PRICE), 6, _money(PAGE_PRICE)))


class Flow:
    def __init__(self, H_):
        self.H = H_

    async def start(self, update, context):
        context.user_data["kn"] = {"stage": "src"}
        await update.effective_message.reply_text(
            "✍️ <b>Qo'l konspekti</b>\n\nQo'lda yozilgandek daftar konspekti (PDF): chiziqli yoki katakli daftar, "
            "A4 o'lchamida, katak 5 mm (daftarga 1:1).\n"
            "💰 Narxi: <b>%s so'm</b> (6 betgacha), undan keyin har bet +%s so'm. Eng ko'pi %d bet.\n\n"
            "Konspekt nimadan tuzilsin?" % (_money(PRICE), _money(PAGE_PRICE), MAX_PAGES),
            reply_markup=_kb([[("✍️ Mavzu bo'yicha", "kn:src:t")], [("📚 Kitobdan (fayl yuboraman)", "kn:src:b")],
                              [("❌ Bekor qilish", "kn:cancel")]]),
            parse_mode=ParseMode.HTML)

    async def _ask_pages(self, msg, st):
        st["stage"] = "pages"
        await msg.reply_text(_pages_text(), reply_markup=_pages_kb(bool(st.get("book"))))

    async def _read_book(self, msg, st):
        d = msg.document
        name = d.file_name or "kitob"
        if not name.lower().endswith((".pdf", ".docx", ".txt")):
            await msg.reply_text("❌ Faqat PDF, Word (.docx) yoki .txt fayl yuboring.")
            return
        if d.file_size and d.file_size > 19 * 1024 * 1024:
            await msg.reply_text("❌ Fayl juda katta (19 MB gacha). Kitobni qismlarga bo'lib yuboring.")
            return
        wait = await msg.reply_text("⏳ Kitob o'qilmoqda...")
        try:
            f = await d.get_file()
            raw = bytes(await f.download_as_bytearray())
            text = await asyncio.to_thread(book_text, raw, name)
        except ValueError as exc:
            await wait.edit_text("❌ %s" % exc)
            return
        except Exception:  # noqa: BLE001
            log.exception("Kitobni o'qib bo'lmadi")
            await wait.edit_text("❌ Faylni o'qib bo'lmadi. Boshqa fayl yuboring.")
            return
        stem = re.sub(r"\.(pdf|docx|txt)$", "", name, flags=re.I).replace("_", " ").strip()[:120] or "Kitob"
        st["book"], st["topic"], st["fan"] = text, stem, stem
        await wait.edit_text("✅ Kitob o'qildi: <b>%s</b> (%s belgi).\nKonspekt faqat shu kitobdan tuziladi." % (
            html.escape(stem), _money(len(text))), parse_mode=ParseMode.HTML)
        await self._ask_pages(msg, st)

    async def on_msg(self, update, context):
        msg = update.effective_message
        text = (msg.text or "").strip() if msg else ""
        if text == LABEL or text.split("@")[0] == "/konspekt":
            await self.start(update, context)
            raise ApplicationHandlerStop
        st = context.user_data.get("kn")
        if not st:
            return
        if text.startswith("/"):
            context.user_data.pop("kn", None)
            if text.split()[0].split("@")[0] == "/cancel":
                await msg.reply_text("❌ Bekor qilindi.", reply_markup=self.H["bottom_menu"]())
                raise ApplicationHandlerStop
            return
        if text in self.H["labels"]:
            context.user_data.pop("kn", None)
            return
        if st["stage"] == "book":
            if msg.document:
                await self._read_book(msg, st)
            else:
                await msg.reply_text("📚 Kitob faylini (PDF, Word yoki .txt) yuboring. Bekor qilish: /cancel")
        elif st["stage"] == "pages_in":
            try:
                n = int(re.sub(r"\D", "", text))
            except ValueError:
                n = 0
            if not 1 <= n <= MAX_PAGES:
                await msg.reply_text("Betlar sonini 1 dan %d gacha raqam bilan yozing." % MAX_PAGES)
            else:
                st["pages"], st["stage"] = n, "lang"
                await msg.reply_text("🌐 Konspekt tilini tanlang:", reply_markup=_kb(
                    [[(LANGS["uz"], "kn:lg:uz"), (LANGS["ru"], "kn:lg:ru")],
                     [(LANGS["uzc"], "kn:lg:uzc"), (LANGS["uzn"], "kn:lg:uzn")]]))
        elif st["stage"] == "fan":
            if len(text) < 2:
                await msg.reply_text("Fan nomini yozing.")
            else:
                st["fan"], st["stage"] = text[:100], "topic"
                await msg.reply_text("📌 Fan: <b>%s</b>\n\nEndi <b>mavzuni</b> yozing." % html.escape(st["fan"]),
                                     parse_mode=ParseMode.HTML)
        elif st["stage"] == "topic":
            if len(text) < 3:
                await msg.reply_text("Mavzuni to'liqroq yozing.")
            else:
                st["topic"] = text[:300]
                await self._ask_pages(msg, st)
        else:
            await msg.reply_text("Yuqoridagi tugmalardan tanlang yoki /cancel bosing.")
        raise ApplicationHandlerStop

    async def on_cb(self, update, context):
        q = update.callback_query
        st = context.user_data.get("kn")
        await self.H["safe_answer"](q)
        if not st:
            await q.message.edit_text("Seans tugagan. «✍️ Qo'l konspekti» tugmasini qayta bosing.")
            raise ApplicationHandlerStop
        parts = q.data.split(":")
        act = parts[1]
        if act == "src":
            if parts[2] == "b":
                st["stage"] = "book"
                await q.message.edit_text("📚 Kitob faylini yuboring (PDF, Word yoki .txt, 19 MB gacha).\n"
                                          "Skan qilingan (rasm) PDF ni o'qib bo'lmaydi.\nBekor qilish: /cancel")
            else:
                st["stage"] = "fan"
                await q.message.edit_text("📚 Avval <b>fan nomini</b> yozing.\nBekor qilish: /cancel", parse_mode=ParseMode.HTML)
        elif act == "pg":
            v = parts[2]
            if v == "x":
                st["stage"] = "pages_in"
                await q.message.edit_text("✏️ Necha bet kerak? 1 dan %d gacha raqam yozing." % MAX_PAGES)
                raise ApplicationHandlerStop
            st["pages"] = auto_pages(st["book"]) if v == "a" and st.get("book") else int(v)
            st["stage"] = "lang"
            await q.message.edit_text("🌐 Konspekt tilini tanlang:", reply_markup=_kb(
                [[(LANGS["uz"], "kn:lg:uz"), (LANGS["ru"], "kn:lg:ru")],
                 [(LANGS["uzc"], "kn:lg:uzc"), (LANGS["uzn"], "kn:lg:uzn")]]))
        elif act == "lg":
            st["lang"], st["stage"] = parts[2], "paper"
            await q.message.edit_text("📓 Daftar turi:", reply_markup=_kb(
                [[("▦ Katakli", "kn:pp:katak"), ("📏 Chiziqli", "kn:pp:chiziq")]]))
        elif act == "pp":
            st["paper"], st["stage"] = parts[2], "confirm"
            big = st["pages"] > 40
            await q.message.edit_text(
                "✍️ <b>Qo'l konspekti</b>\n\n%s: %s\nHajm: %d bet\nTil: %s\nDaftar: %s\n\n💰 Narxi: <b>%s so'm</b>%s"
                % ("Kitob" if st.get("book") else "Mavzu", html.escape(st["topic"]), st["pages"], LANGS[st["lang"]],
                   "chiziqli" if st["paper"] == "chiziq" else "katakli", _money(price_for(st["pages"])),
                   ("\n\n⏱ Hajm katta: tayyorlash %s. Natija bir nechta PDF fayl bo'lib keladi." % _eta(st["pages"])) if big else ""),
                reply_markup=_kb([[("✅ To'lash va boshlash", "kn:go")], [("❌ Bekor qilish", "kn:cancel")]]),
                parse_mode=ParseMode.HTML)
        elif act == "go":
            await self._go(update, context, st)
        elif act == "cancel":
            context.user_data.pop("kn", None)
            await q.message.edit_text("❌ Bekor qilindi.")
        raise ApplicationHandlerStop

    async def _go(self, update, context, st):
        q = update.callback_query
        uid = update.effective_user.id
        pay = self.H["payments"]
        if st.get("busy"):
            return
        price = price_for(st["pages"])
        charged = False
        if not self.H["is_free"](uid) and price > 0:
            if pay.get_balance(uid) < price or not pay.take_balance(uid, price, reason="konspekt"):
                await q.message.reply_text(
                    "💳 Balans yetarli emas. Kerak: <b>%s</b> so'm.\n«💳 Balans va to'lov» orqali hisobni to'ldiring, "
                    "so'ng qayta urinib ko'ring." % _money(price), parse_mode=ParseMode.HTML)
                return
            charged = True
        st["busy"] = True
        await q.message.edit_text("⏳ Konspekt yozilmoqda... %s. Natija shu yerga keladi." % _eta(st["pages"]))
        try:
            parts = await asyncio.wait_for(asyncio.to_thread(
                build_parts, st["topic"], st["fan"], st["pages"], st["lang"], st["paper"], st.get("book")),
                timeout=900 + st["pages"] * 6)
        except Exception as exc:  # noqa: BLE001
            log.exception("Konspekt xatosi")
            if charged:
                try:
                    pay.add_balance(uid, price, "konspekt:refund")
                except Exception:  # noqa: BLE001
                    log.warning("Qaytarib bo'lmadi", exc_info=True)
            context.user_data.pop("kn", None)
            await q.message.reply_text("❌ Tayyorlab bo'lmadi, pul balansga qaytarildi. Qayta urinib ko'ring.\n" + str(exc)[:100])
            return
        name = re.sub(r"[^\w\-]+", "_", st["topic"], flags=re.U)[:40].strip("_") or "konspekt"
        total = sum(n for _b, n in parts)
        done = 0
        for i, (data, n) in enumerate(parts, 1):
            cap = ("✅ Qo'l konspekti tayyor (%d bet). Chop etib yoki ekrandan ko'chirib foydalaning." % n) if len(parts) == 1 else (
                "✅ %d/%d qism: %d–%d-betlar (jami %d bet)." % (i, len(parts), done + 1, done + n, total))
            done += n
            await context.bot.send_document(
                update.effective_chat.id, InputFile(io.BytesIO(data), filename="konspekt_%s%s.pdf" % (name, "" if len(parts) == 1 else "_%d" % i)),
                caption=cap, reply_markup=self.H["bottom_menu"]() if i == len(parts) else None,
                read_timeout=180, write_timeout=300)
        log_fn = self.H.get("log_work")
        if log_fn:
            try:
                log_fn(uid, "konspekt", st["topic"], "%s_%dbet.pdf" % (name, total))
            except Exception:  # noqa: BLE001
                pass
        context.user_data.pop("kn", None)


def _eta(pages):
    if pages <= 6:
        return "1–3 daqiqa"
    mins = max(3, int(pages * 0.6))
    return "taxminan %d–%d daqiqa" % (mins, mins * 2)


def install(app, helpers):
    f = Flow(helpers)
    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, f.on_msg), group=-2)
    app.add_handler(CallbackQueryHandler(f.on_cb, pattern="^kn:"), group=-2)
    return f
