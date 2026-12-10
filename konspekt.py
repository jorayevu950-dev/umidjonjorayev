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


PRICE = _env("KONSPEKT_PRICE", 2000)
W, H = 1240, 1754                  # A4, 150 dpi
LINE = 54
LEFT, RIGHT = 70, 170
Y0 = 165
PER_PAGE = (H - 100 - Y0) // LINE + 1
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
def make_items(topic, fan, pages, lang, ai=None):
    """[(tur, matn)]: tur: t sarlavha, h bo'lim, p matn, b punkt, n raqamli band."""
    import ai_engine
    words = int(pages * 175)
    p = ("Talaba daftariga QO'LDA yozgan konspekt kabi matn tuz.\nFan: %s\nMavzu: %s\n"
         "Hajm: taxminan %d so'z (daftarning %d beti). %s\n"
         "Uslub: qisqa tezislar, ta'riflar, raqamlangan reja, kalit so'zlar, muhim sana/formula/misollar oddiy matnda "
         "(masalan: F = m·a), «→» va qisqartmalar — xuddi tirishqoq talaba yozgandek. Uzun abzats, markdown, jadval YO'Q. "
         "Har qator 1-2 gapdan oshmasin. Ma'lumotlar aniq va fanga mos bo'lsin.\n"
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
            items.append((t if t in "hpbn" else "p", str(it["x"]).strip()))
    if lang in ("uzc", "uzn"):
        try:
            import uzscript
            items = [(t, uzscript.convert(_norm(x), lang)) for t, x in items]
        except Exception:  # noqa: BLE001
            log.warning("Konspekt skript o'tkazish xatosi", exc_info=True)
    return [(t, _norm(x)) for t, x in items]


# ------------------------------------------------------------------ chizish
def _paper(kind, rng):
    import numpy as np
    img = Image.new("RGB", (W, H), (252, 251, 247))
    d = ImageDraw.Draw(img)
    blue = (176, 200, 228)
    if kind == "katak":
        cell = LINE // 2
        for x in range(10, W, cell):
            d.line([(x, 0), (x, H)], fill=blue, width=1)
        for y in range(Y0 % cell, H, cell):
            d.line([(0, y), (W, y)], fill=blue, width=1)
    else:
        y = Y0 + 8
        while y < H - 40:
            d.line([(0, y), (W, y)], fill=blue, width=2)
            y += LINE
        # birinchi chiziqdan yuqorisi
        y = Y0 + 8 - LINE
        while y > 20:
            d.line([(0, y), (W, y)], fill=blue, width=2)
            y -= LINE
    d.line([(W - RIGHT + 30, 0), (W - RIGHT + 30, H)], fill=(222, 120, 120), width=3)
    d.line([(W - RIGHT + 38, 0), (W - RIGHT + 38, H)], fill=(222, 120, 120), width=1)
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


def _draw_char(page, x, base, ch, size, rng, ink, slant):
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
    m = m.rotate(rng.uniform(-2.2, 2.2), resample=Image.BICUBIC, center=(pad + w / 2, size))
    alpha = rng.uniform(0.82, 1.0)
    m = m.point(lambda v: int(v * alpha))
    page.paste(ink, (int(x - pad), int(base - size + rng.uniform(-1.3, 1.3))), m)
    return w * 0.97 + rng.uniform(-0.7, 0.6)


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


def render(items, pages_cap, paper="katak", seed=None, cyr=False):
    _TL.cyr = bool(cyr)
    rng = random.Random(seed)
    ink = rng.choice([(26, 44, 140), (20, 36, 124), (34, 52, 152)])
    own = bool(_p("hand.ttf", "hand.otf"))
    if cyr:
        base_size, slant = rng.choice([37, 38, 39]), rng.choice([0.08, 0.12, 0.16])
    elif own:
        base_size, slant = rng.choice([42, 44]), rng.choice([0.0, 0.04])
    else:
        base_size, slant = rng.choice([46, 48, 50]), rng.choice([0.02, 0.06, 0.1])
    maxw = W - LEFT - RIGHT
    rows = []                                   # (tur, matn, x, o'lcham)
    n = 0
    for t, x in items:
        if t != "n":
            n = 0
        if t == "t":
            rows.append(("t", x, 0, int(base_size * 1.35), False))
            rows.append(("", "", 0, 0, False))
        elif t == "h":
            rows.append(("", "", 0, 0, False))
            for ln in _wrap(x, int(base_size * 1.15), maxw):
                rows.append(("h", ln, 0, int(base_size * 1.15), False))
        elif t == "b":
            ind = _width("– ", base_size)
            wl = _wrap(x, base_size, maxw - 30 - ind)
            for i, ln in enumerate(wl):
                rows.append(("bp" if i == 0 else "bc", ln, 30, base_size, i < len(wl) - 1))
        elif t == "n":
            n += 1
            lead = "%d) " % n
            ind = _width(lead, base_size)
            wl = _wrap(x, base_size, maxw - 20 - ind)
            for i, ln in enumerate(wl):
                rows.append(("np" if i == 0 else "nc", ("%s%s" % (lead, ln)) if i == 0 else ln,
                             20 + (0 if i == 0 else ind), base_size, i < len(wl) - 1))
        else:
            wl = _wrap(x, base_size, maxw)
            for i, ln in enumerate(wl):
                rows.append(("p", ln, 0, base_size, i < len(wl) - 1))
    pages, page, line = [], None, 0

    def new_page():
        return _paper(paper, rng)

    for kind, text, indent, size, just in rows:
        if page is None or line >= PER_PAGE:
            if len(pages) >= pages_cap:
                break
            page = new_page()
            pages.append(page)
            line = 0
        if not kind:
            if line > 0:
                line += 1
            continue
        base = Y0 + line * LINE + rng.gauss(0, 1.4)
        x0 = LEFT + indent + rng.uniform(-3, 4)
        if kind == "t":
            tw = _width(text, size)
            xs = LEFT + (maxw - tw) / 2
            _draw_line(page, text, xs, base, size, rng, ink, slant)
            _squiggle(page, xs - 6, xs + tw + 6, base + 10, rng, ink, 3)
            _squiggle(page, xs + 20, xs + tw - 20, base + 16, rng, ink, 2)
            line += 1
        elif kind == "h":
            xe = _draw_line(page, text, x0, base, size, rng, ink, slant)
            _squiggle(page, x0, xe, base + 9, rng, ink, 3)
            line += 1
        elif kind == "bp":
            _draw_line(page, "–", x0, base, size, rng, ink, slant)
            xi = x0 + _width("– ", size)
            _draw_line(page, text, xi, base, size, rng, ink, slant, _gap(text, size, W - RIGHT - xi) if just else 0)
            line += 1
        elif kind == "bc":
            xi = x0 + _width("– ", size)
            _draw_line(page, text, xi, base, size, rng, ink, slant, _gap(text, size, W - RIGHT - xi) if just else 0)
            line += 1
        else:
            _draw_line(page, text, x0, base, size, rng, ink, slant, _gap(text, size, W - RIGHT - x0) if just else 0)
            line += 1
    return pages


def to_pdf(pages):
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:], resolution=150.0, quality=88)
    return buf.getvalue()


def build(topic, fan, pages, lang, paper):
    items = make_items(topic, fan, pages, lang)
    imgs = render(items, pages + 1, paper, seed=random.randint(1, 10 ** 9), cyr=lang in ("ru", "uzc"))
    if not imgs:
        raise ValueError("Sahifa chizilmadi")
    return to_pdf(imgs), len(imgs)


# ------------------------------------------------------------------ Telegram oqimi
def _kb(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in row] for row in rows])


def _money(n):
    return "{:,}".format(int(n)).replace(",", " ")


class Flow:
    def __init__(self, H_):
        self.H = H_

    async def start(self, update, context):
        context.user_data["kn"] = {"stage": "fan"}
        await update.effective_message.reply_text(
            "✍️ <b>Qo'l konspekti</b>\n\nMavzu bo'yicha qo'lda yozilgandek daftar konspekti (PDF) tayyorlayman: "
            "chiziqli yoki katakli daftar, har harf alohida qo'lda yozilgandek.\n"
            "💰 Narxi: <b>%s so'm</b> (hajmdan qat'i nazar).\n\n"
            "📚 Avval <b>fan nomini</b> yozing.\nBekor qilish: /cancel" % _money(PRICE), parse_mode=ParseMode.HTML)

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
        if st["stage"] == "fan":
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
                st["topic"], st["stage"] = text[:300], "pages"
                await msg.reply_text("📄 Necha bet bo'lsin? (narx bir xil)",
                                     reply_markup=_kb([[(str(i) + " bet", "kn:pg:%d" % i) for i in (2, 3, 4, 6)]]))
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
        if act == "pg":
            st["pages"], st["stage"] = int(parts[2]), "lang"
            await q.message.edit_text("🌐 Konspekt tilini tanlang:", reply_markup=_kb(
                [[(LANGS["uz"], "kn:lg:uz"), (LANGS["ru"], "kn:lg:ru")],
                 [(LANGS["uzc"], "kn:lg:uzc"), (LANGS["uzn"], "kn:lg:uzn")]]))
        elif act == "lg":
            st["lang"], st["stage"] = parts[2], "paper"
            await q.message.edit_text("📓 Daftar turi:", reply_markup=_kb(
                [[("▦ Katakli", "kn:pp:katak"), ("📏 Chiziqli", "kn:pp:chiziq")]]))
        elif act == "pp":
            st["paper"], st["stage"] = parts[2], "confirm"
            await q.message.edit_text(
                "✍️ <b>Qo'l konspekti</b>\n\nFan: %s\nMavzu: %s\nHajm: %d bet\nTil: %s\nDaftar: %s\n\n💰 Narxi: <b>%s so'm</b>"
                % (html.escape(st["fan"]), html.escape(st["topic"]), st["pages"], LANGS[st["lang"]],
                   "chiziqli" if st["paper"] == "chiziq" else "katakli", _money(PRICE)),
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
        charged = False
        if not self.H["is_free"](uid) and PRICE > 0:
            if pay.get_balance(uid) < PRICE or not pay.take_balance(uid, PRICE, reason="konspekt"):
                await q.message.reply_text(
                    "💳 Balans yetarli emas. Kerak: <b>%s</b> so'm.\n«💳 Balans va to'lov» orqali hisobni to'ldiring, "
                    "so'ng qayta urinib ko'ring." % _money(PRICE), parse_mode=ParseMode.HTML)
                return
            charged = True
        st["busy"] = True
        await q.message.edit_text("⏳ Konspekt yozilmoqda... 1–3 daqiqa. Natija shu yerga keladi.")
        try:
            data, n = await asyncio.wait_for(asyncio.to_thread(
                build, st["topic"], st["fan"], st["pages"], st["lang"], st["paper"]), timeout=600)
        except Exception as exc:  # noqa: BLE001
            log.exception("Konspekt xatosi")
            if charged:
                try:
                    pay.add_balance(uid, PRICE, "konspekt:refund")
                except Exception:  # noqa: BLE001
                    log.warning("Qaytarib bo'lmadi", exc_info=True)
            context.user_data.pop("kn", None)
            await q.message.reply_text("❌ Tayyorlab bo'lmadi, pul balansga qaytarildi. Qayta urinib ko'ring.\n" + str(exc)[:100])
            return
        name = re.sub(r"[^\w\-]+", "_", st["topic"], flags=re.U)[:40].strip("_") or "konspekt"
        await context.bot.send_document(
            update.effective_chat.id, InputFile(io.BytesIO(data), filename="konspekt_%s.pdf" % name),
            caption="✅ Qo'l konspekti tayyor (%d bet). Chop etib yoki ekrandan ko'chirib foydalaning." % n,
            reply_markup=self.H["bottom_menu"]())
        try:
            import workflow  # noqa: F401  (ish tarixiga yozish uchun bo'lsa)
        except Exception:  # noqa: BLE001
            pass
        log_fn = self.H.get("log_work")
        if log_fn:
            try:
                log_fn(uid, "konspekt", st["topic"], "%s_%dbet.pdf" % (name, n))
            except Exception:  # noqa: BLE001
                pass
        context.user_data.pop("kn", None)


def install(app, helpers):
    f = Flow(helpers)
    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, f.on_msg), group=-2)
    app.add_handler(CallbackQueryHandler(f.on_cb, pattern="^kn:"), group=-2)
    return f
