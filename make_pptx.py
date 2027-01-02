# -*- coding: utf-8 -*-
"""
PowerPoint (.pptx) prezentatsiyasini yaratish moduli.

16:9 format. 8 ta tayyor dizayn (shablon) mavjud: THEMES. Foydalanuvchi botda dizaynni
oldindan ko'rib tanlaydi; tanlov data["theme"] orqali keladi.
"""

import logging
import os
import re
import shutil
import tempfile
import threading

from lxml import etree
import i18n
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

try:  # formulalar slaydda oddiy matn ko'rinishida chiqadi
    import omml as _omml
except Exception:  # noqa: BLE001
    _omml = None

try:  # formulalarni aniq matematik shaklda (rasm) chizish uchun
    import formula_img as _fx
except Exception:  # noqa: BLE001
    _fx = None
if _fx is None or not _fx.available():
    print("OGOHLANTIRISH: matplotlib o'rnatilmagan - slaydlarda formulalar chizilmaydi. "
          "requirements.txt ga matplotlib qo'shing.")

_TL = threading.local()  # har bir so'rov uchun formulalar vaqtinchalik papkasi

log = logging.getLogger("make_pptx")


def _c(hex6):
    return RGBColor.from_string(hex6.upper())


# ---------------------------------------------------------------------------
# Dizaynlar (shablonlar)
#   header: band (tepada keng yo'l) | underline (chiziqli) | side (chap tomonda yo'l)
#   title:  center | split | left
#   cards:  punktlar rangli kartochkalarda (True) yoki oddiy ro'yxat (False)
# ---------------------------------------------------------------------------
THEMES = {
    "premium": dict(
        name="Premium", emoji="💎", engine="premium", header="band", title="center", cards=True,
        bg="E6EEF9", head_bg="0B2447", head_text="0B2447", accent="F7931E",
        text="1B2A41", muted="5B6B82", line="D3DEEE", card_bg="FFFFFF",
        title_bg="0B2447", title_text="FFFFFF", title_sub="BFD0EA", font="Calibri"),
    "classic": dict(
        name="Klassik", emoji="🏛", header="band", title="center", cards=False,
        bg="FFFFFF", head_bg="10375C", head_text="FFFFFF", accent="F2A93B",
        text="0A2440", muted="5A6778", line="D8DEE6", card_bg="F4F6F8",
        title_bg="10375C", title_text="FFFFFF", title_sub="C7D3E0", font="Arial"),
    "emerald": dict(
        name="Zumrad", emoji="🌿", header="band", title="split", cards=False,
        bg="F3FAF4", head_bg="166534", head_text="FFFFFF", accent="F5B700",
        text="12351F", muted="5B7266", line="CFE3D4", card_bg="E3F1E6",
        title_bg="14532D", title_text="FFFFFF", title_sub="CDE8D4", font="Arial"),
    "modern": dict(
        name="Zamonaviy", emoji="✨", header="side", title="left", cards=True,
        bg="FFFFFF", head_bg="0F766E", head_text="0F766E", accent="FF6B6B",
        text="1F2937", muted="6B7280", line="E5E7EB", card_bg="F0FDFA",
        title_bg="FFFFFF", title_text="0F172A", title_sub="475569", font="Arial"),
    "night": dict(
        name="Tun", emoji="🌙", header="underline", title="center", cards=True,
        bg="111827", head_bg="111827", head_text="FFFFFF", accent="22D3EE",
        text="E5E7EB", muted="9CA3AF", line="374151", card_bg="1F2937",
        title_bg="0B1220", title_text="FFFFFF", title_sub="9CA3AF", font="Arial"),
    "royal": dict(
        name="Binafsha", emoji="👑", header="underline", title="split", cards=False,
        bg="FBF8FF", head_bg="4C1D95", head_text="4C1D95", accent="F472B6",
        text="2E1065", muted="6B5B8C", line="E4D9F5", card_bg="F1E8FF",
        title_bg="4C1D95", title_text="FFFFFF", title_sub="E9D5FF", font="Arial"),
    "minimal": dict(
        name="Minimal", emoji="⬜", header="underline", title="left", cards=False,
        bg="FFFFFF", head_bg="111827", head_text="111827", accent="E11D48",
        text="1F2937", muted="6B7280", line="E5E7EB", card_bg="F3F4F6",
        title_bg="FFFFFF", title_text="111827", title_sub="4B5563", font="Arial"),
    "ocean": dict(
        name="Okean", emoji="🌊", header="band", title="center", cards=True,
        bg="F0F9FF", head_bg="0369A1", head_text="FFFFFF", accent="38BDF8",
        text="0C4A6E", muted="5B7C99", line="BAE0F5", card_bg="E0F2FE",
        title_bg="075985", title_text="FFFFFF", title_sub="BAE6FD", font="Arial"),
    "sunset": dict(
        name="Quyosh", emoji="🌅", header="side", title="split", cards=False,
        bg="FFF8F1", head_bg="9A3412", head_text="9A3412", accent="FB923C",
        text="431407", muted="8A5A44", line="F5DCCB", card_bg="FFEDD5",
        title_bg="9A3412", title_text="FFFFFF", title_sub="FED7AA", font="Arial"),
}
DEFAULT_THEME = "premium"

SLIDE_W = 13.333
SLIDE_H = 7.5


def get_theme(key):
    return THEMES.get(key) or THEMES[DEFAULT_THEME]


def _safe_filename(text, limit=45):
    text = re.sub(r"[\\/:*?\"<>|]", "", text)
    text = re.sub(r"\s+", "_", text.strip())
    if len(text) > limit:
        cut = text[:limit]
        if "_" in cut:
            cut = cut[:cut.rfind("_")]
        text = cut
    return text.strip("_") or "prezentatsiya"


def _plain(text):
    """Slaydda formulalar oddiy matn ko'rinishida."""
    if _omml is not None:
        try:
            return _omml.strip_math(text)
        except Exception:  # noqa: BLE001
            pass
    return str(text).replace("$$", "")


# ---------------------------------------------------------------------------
# Past darajali chizish yordamchilari
# ---------------------------------------------------------------------------
def _solid(shape, color_hex):
    shape.fill.solid()
    shape.fill.fore_color.rgb = _c(color_hex)
    shape.line.fill.background()


def _alpha(shape, color_hex, alpha_pct):
    shape.fill.solid()
    shape.fill.fore_color.rgb = _c(color_hex)
    shape.line.fill.background()
    solid = shape.fill._xPr.find(qn("a:solidFill"))
    if solid is not None:
        srgb = solid.find(qn("a:srgbClr"))
        if srgb is not None:
            alpha = etree.SubElement(srgb, qn("a:alpha"))
            alpha.set("val", str(int(alpha_pct * 1000)))


MARK = "__mark__"   # raqam belgisi: shakli dizayndan olinadi


def _rect(slide, left, top, width, height, color_hex, alpha_pct=None,
          shape=MSO_SHAPE.RECTANGLE, radius=None):
    if shape == MARK:
        shape, radius = P_MARK, P_MARK_R
    s = slide.shapes.add_shape(shape, Inches(left), Inches(top), Inches(width), Inches(height))
    if alpha_pct is None:
        _solid(s, color_hex)
    else:
        _alpha(s, color_hex, alpha_pct)
    if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    s.shadow.inherit = False
    return s


def _textbox(slide, left, top, width, height, text, size=18, bold=False,
             color="FFFFFF", align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP,
             spacing=1.0, italic=False, font="Arial"):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    for idx, line in enumerate(str(text).split("\n")):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = spacing
        run = p.add_run()
        run.text = line
        f = run.font
        f.name = font
        f.size = Pt(size)
        f.bold = bold
        f.italic = italic
        f.color.rgb = _c(color)
    return box


def _background(slide, color_hex):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = _c(color_hex)


def _picture(slide, th, path, caption="", left=7.1, top=1.7, max_w=5.4, max_h=4.55):
    """O'ng tomonga rasm va ostiga izoh joylaydi."""
    if not path or not os.path.exists(path):
        return False

    from PIL import Image

    try:
        with Image.open(path) as im:
            w, h = im.size
    except Exception:  # noqa: BLE001
        return False
    if not w or not h:
        return False

    ratio = h / w
    width = max_w
    height = width * ratio
    if height > max_h:
        height = max_h
        width = height / ratio

    x = left + (max_w - width) / 2
    y = top + (max_h - height) / 2

    try:
        pic = slide.shapes.add_picture(path, Inches(x), Inches(y), Inches(width), Inches(height))
    except Exception:  # noqa: BLE001
        return False

    pic.line.color.rgb = _c(th["line"])
    pic.line.width = Pt(1.0)

    if caption:
        text = caption if len(caption) <= 90 else caption[:88].rstrip() + "…"
        _textbox(slide, left, top + max_h + 0.06, max_w, 0.42, text, size=10,
                 color=th["muted"], align=PP_ALIGN.CENTER, font=th["font"])
    return True


# ---------------------------------------------------------------------------
# Slayd sarlavhasi oldidagi belgi (original, vektorga o'xshash piktogrammalar)
# ---------------------------------------------------------------------------
_ICON_KEYS = {
    "scale": ("huquq", "qonun", "sud ", "sudlov", "adliya", "prokur", "konstitu", "fuqaro", "закон", "право", "суд", "law", "legal", "court", "justice"),
    "warning": ("jinoyat", "xavf", "tahdid", "zarar", "buzil", "korrupsiya", "jazo", "urush", "преступ", "угроз", "опасн", "crime", "criminal", "threat", "danger", "violation"),
    "shield": ("xavfsiz", "himoya", "mudofaa", "kiber", "qo'riq", "защит", "безопас", "security", "protect", "defen"),
    "money": ("iqtisod", "moliya", "pul ", "narx", "bank", "soliq", "byudjet", "savdo", "biznes", "bozor", "daromad", "invest", "финанс", "деньг", "экономик", "рынок", "econom", "financ", "market", "business", "budget"),
    "chart": ("statistik", "tahlil", "o'sish", "ko'rsatkich", "natija", "raqam", "grafik", "dinamika", "рост", "анализ", "статист", "показател", "chart", "growth", "analys", "statistic", "result"),
    "people": ("ijtimoiy", "jamiyat", "aholi", "inson", "oila", "yoshlar", "jamoa", "xalq ", "xalqi", "shaxs", "общест", "молодёж", "молодеж", "человек", "семь", "people", "society", "social", "family", "youth", "community"),
    "monitor": ("texnolog", "raqamli", "kompyuter", "internet", "dastur", "axborot texnolog", "elektron", "цифров", "технолог", "компьютер", "программ", "информац", "digital", "software", "computer", "online", "technolog"),
    "gear": ("mexanizm", "ishlab chiqar", "sanoat", "texnik", "muhandis", "jarayon", "usul", "механизм", "производств", "промышлен", "инженер", "процесс", "industry", "engine", "process", "mechanism", "method"),
    "globe": ("dunyo", "xalqaro", "global", "jahon", "tashqi", "mamlakat", "мир", "междунар", "глобал", "стран", "world", "international", "global", "country"),
    "cross": ("salomat", "tibbiyot", "kasal", "shifokor", "davolash", "sog'liq", "здоров", "медиц", "болезн", "лечени", "health", "medic", "disease", "treatment"),
    "bulb": ("g'oya", "innovatsiya", "ijod", "fikr", "yangilik", "идея", "инновац", "творч", "idea", "innovation", "creative"),
    "target": ("maqsad", "vazifa", "strategiya", "yo'nalish", "rivojlan", "цель", "задач", "стратег", "target", "goal", "objective", "strategy", "aim"),
    "clock": ("tarix", "davr", "vaqt", "asr", "bosqich", "rivojlanish tarixi", "истори", "период", "эпох", "время", "history", "era", "period", "time", "evolution"),
    "doc": ("hujjat", "shartnoma", "ariza", "qaror", "normativ", "tushuncha", "ta'rif", "документ", "договор", "понятие", "определени", "document", "contract", "definition", "concept"),
    "flask": ("fan ", "tadqiqot", "ilmiy", "tajriba", "kimyo", "biolog", "laborator", "наук", "исслед", "хими", "биолог", "science", "research", "experiment", "chemistr"),
    "leaf": ("ekolog", "tabiat", "atrof-muhit", "o'simlik", "qishloq", "agro", "ekin", "iqlim", "эколог", "природ", "растен", "климат", "nature", "environment", "climate", "plant"),
    "building": ("davlat", "hukumat", "boshqaruv", "vazirlik", "siyosat", "tuzilma", "idora", "tashkilot", "государств", "управлен", "власть", "политик", "организац", "government", "state", "management", "politic", "organization"),
    "check": ("xulosa", "yakun", "umumlashtir", "вывод", "заключен", "итог", "conclusion", "summary", "outcome"),
    "question": ("muammo", "savol", "sabab", "kamchilik", "проблем", "вопрос", "причин", "problem", "question", "issue", "cause"),
    "cap": ("ta'lim", "maktab", "universitet", "talaba", "o'qituvchi", "bilim", "o'quv", "dars", "образован", "школ", "университет", "студент", "учител", "education", "school", "university", "student", "teacher", "learning"),
    "book": ("kitob", "adabiyot", "manba", "muallif", "литератур", "источник", "книг", "reference", "literature", "source", "book"),
    "megaphone": ("reklama", "marketing", "aloqa", "media", "tashviqot", "ommaviy", "реклам", "маркетинг", "коммуникац", "advert", "promotion", "communication"),
    "pin": ("hudud", "viloyat", "joylashuv", "xarita", "geograf", "tuman", "регион", "район", "географ", "region", "location", "map", "geograph"),
    "clipboard": ("reja", "mundarija", "ro'yxat", "план", "содержан", "список", "plan", "contents", "outline", "agenda"),
}
_ICON_ORDER = list(_ICON_KEYS.keys())
_ICON_CACHE = {}


def _pick_icon(title, hint=""):
    """Sarlavha va matnga mos belgi nomini tanlaydi."""
    t = (" " + str(title or "").lower() + " ")
    h = (" " + str(hint or "").lower()[:400] + " ")
    best, score = "bulb", 0
    for key in _ICON_ORDER:
        sc = 0
        for w in _ICON_KEYS[key]:
            if w in t:
                sc += 3
            if w in h:
                sc += 1
        if sc > score:
            best, score = key, sc
    return best


def _draw_glyph(d, key, fg, bg, S):
    """100x100 koordinatada oq belgi chizadi (S - piksel o'lchami)."""
    from PIL import ImageFont
    u = S / 100.0

    def P(*pts):
        return [(x * u, y * u) for x, y in pts]

    def line(a, b, w=7, col=None):
        d.line(P(a, b), fill=col or fg, width=int(w * u))
        r = w * u / 2.0
        for x, y in (a, b):
            d.ellipse((x * u - r, y * u - r, x * u + r, y * u + r), fill=col or fg)

    def circ(cx, cy, r, fill=None, outline=None, w=0):
        if fill is None and outline is None:
            fill = fg
        d.ellipse(((cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u), fill=fill,
                  outline=outline, width=int(w * u))

    def rect(x0, y0, x1, y1, col=None, rad=2):
        d.rounded_rectangle((x0 * u, y0 * u, x1 * u, y1 * u), radius=rad * u, fill=col or fg)

    def pie(x0, y0, x1, y1, a0, a1, col=None):
        d.pieslice((x0 * u, y0 * u, x1 * u, y1 * u), a0, a1, fill=col or fg)

    def poly(pts, col=None):
        d.polygon(P(*pts), fill=col or fg)

    def font(size):
        for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                  "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf"):
            try:
                return ImageFont.truetype(f, int(size * u))
            except Exception:  # noqa: BLE001
                continue
        return None

    def glyph_text(txt, cx, cy, size, col):
        fnt = font(size)
        if fnt is None:
            return False
        bb = d.textbbox((0, 0), txt, font=fnt)
        d.text((cx * u - (bb[0] + bb[2]) / 2.0, cy * u - (bb[1] + bb[3]) / 2.0), txt, font=fnt, fill=col)
        return True

    import math
    if key == "book":
        poly([(14, 30), (48, 37), (48, 80), (14, 73)])
        poly([(86, 30), (52, 37), (52, 80), (86, 73)])
    elif key == "scale":
        line((50, 22), (50, 78), 6); rect(32, 78, 68, 85)
        line((20, 32), (80, 32), 6); circ(50, 24, 5)
        line((20, 32), (11, 58), 3.5); line((20, 32), (29, 58), 3.5)
        line((80, 32), (71, 58), 3.5); line((80, 32), (89, 58), 3.5)
        pie(6, 50, 34, 72, 0, 180); pie(66, 50, 94, 72, 0, 180)
    elif key == "shield":
        poly([(50, 14), (82, 25), (82, 50), (50, 86), (18, 50), (18, 25)])
        line((35, 48), (46, 59), 8, bg); line((46, 59), (66, 37), 8, bg)
    elif key == "chart":
        rect(20, 54, 34, 78); rect(43, 38, 57, 78); rect(66, 22, 80, 78); rect(14, 82, 86, 87, rad=1)
    elif key == "people":
        circ(50, 32, 11); pie(29, 48, 71, 92, 180, 360)
        circ(24, 40, 8); pie(10, 53, 38, 85, 180, 360)
        circ(76, 40, 8); pie(62, 53, 90, 85, 180, 360)
    elif key == "gear":
        for i in range(8):
            a = math.radians(i * 45)
            cx, cy = 50 + 30 * math.cos(a), 50 + 30 * math.sin(a)
            pts = []
            for dx, dy in ((-7, -6), (7, -6), (7, 6), (-7, 6)):
                ca, sa = math.cos(a), math.sin(a)
                pts.append((cx + dx * ca - dy * sa, cy + dx * sa + dy * ca))
            poly(pts)
        circ(50, 50, 26); circ(50, 50, 11, fill=bg)
    elif key == "globe":
        circ(50, 50, 32, outline=fg, w=6)
        d.ellipse((34 * u, 18 * u, 66 * u, 82 * u), outline=fg, width=int(5 * u))
        line((18, 50), (82, 50), 5); line((50, 18), (50, 82), 5)
    elif key == "cross":
        rect(40, 18, 60, 82, rad=5); rect(18, 40, 82, 60, rad=5)
    elif key == "bulb":
        circ(50, 40, 24); poly([(38, 56), (62, 56), (58, 70), (42, 70)])
        rect(41, 72, 59, 78, rad=3); rect(44, 80, 56, 85, rad=2)
    elif key == "target":
        circ(50, 50, 33, outline=fg, w=6); circ(50, 50, 19, outline=fg, w=6); circ(50, 50, 7)
    elif key == "clock":
        circ(50, 50, 33, outline=fg, w=6); line((50, 50), (50, 30), 6); line((50, 50), (66, 58), 6)
    elif key == "doc":
        poly([(28, 14), (58, 14), (74, 30), (74, 86), (28, 86)])
        poly([(58, 14), (74, 30), (58, 30)], col=bg)
        line((38, 50), (64, 50), 5, bg); line((38, 62), (64, 62), 5, bg); line((38, 74), (56, 74), 5, bg)
    elif key == "warning":
        poly([(50, 16), (86, 80), (14, 80)])
        rect(46.5, 38, 53.5, 62, col=bg, rad=3); circ(50, 70, 4, fill=bg)
    elif key == "flask":
        poly([(41, 16), (59, 16), (59, 42), (82, 82), (18, 82), (41, 42)])
        line((31, 68), (69, 68), 5, bg)
    elif key == "leaf":
        poly([(22, 78), (26, 42), (46, 24), (78, 20), (76, 52), (58, 74)])
        line((28, 72), (62, 38), 4.5, bg)
    elif key == "building":
        poly([(50, 14), (88, 36), (12, 36)])
        for x in (22, 44, 66):
            rect(x, 42, x + 12, 70, rad=1)
        rect(14, 72, 86, 79, rad=1); rect(8, 81, 92, 87, rad=1)
    elif key == "check":
        line((24, 52), (43, 71), 11); line((43, 71), (78, 30), 11)
    elif key == "question":
        if not glyph_text("?", 50, 52, 86, fg):
            circ(50, 50, 30, outline=fg, w=7)
    elif key == "cap":
        poly([(50, 22), (90, 42), (50, 62), (10, 42)])
        poly([(27, 54), (27, 70), (50, 80), (73, 70), (73, 54), (50, 65)])
        line((86, 44), (86, 68), 4)
    elif key == "monitor":
        rect(14, 22, 86, 66, rad=4); rect(21, 29, 79, 59, col=bg, rad=2)
        rect(44, 68, 56, 77, rad=1); rect(32, 77, 68, 84, rad=3)
    elif key == "money":
        circ(50, 50, 34, outline=fg, w=6)
        if not glyph_text("$", 50, 51, 52, fg):
            circ(50, 50, 18, outline=fg, w=5)
    elif key == "megaphone":
        poly([(18, 42), (48, 42), (80, 22), (80, 78), (48, 58), (18, 58)]); rect(28, 58, 40, 80, rad=2)
        line((86, 40), (92, 36), 4); line((86, 60), (92, 64), 4)
    elif key == "pin":
        circ(50, 38, 24); poly([(31, 50), (69, 50), (50, 88)]); circ(50, 38, 9, fill=bg)
    elif key == "clipboard":
        rect(22, 20, 78, 86, rad=5); rect(38, 12, 62, 26, rad=4); rect(43, 15, 57, 22, col=bg, rad=2)
        for i, y in enumerate((42, 55, 68)):
            circ(34, y, 3, fill=bg); line((43, y), (68, y), 4.5, bg)
    else:  # star
        pts = []
        for i in range(10):
            r = 36 if i % 2 == 0 else 15
            a = math.radians(-90 + i * 36)
            pts.append((50 + r * math.cos(a), 52 + r * math.sin(a)))
        poly(pts)


def _icon_png(key, color_hex):
    """Belgi PNG (yumaloq rangli fon + oq belgi). Keshlanadi."""
    ck = (key, color_hex)
    if ck in _ICON_CACHE and os.path.exists(_ICON_CACHE[ck]):
        return _ICON_CACHE[ck]
    import tempfile
    from PIL import Image, ImageDraw
    S, OUT = 1024, 256
    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    bg = tuple(int(color_hex[i:i + 2], 16) for i in (0, 2, 4)) + (255,)
    d.ellipse((0, 0, S - 1, S - 1), fill=bg)
    glyph = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glyph)
    _draw_glyph(gd, key, (255, 255, 255, 255), bg, int(S * 0.64))
    # belgi aylananing markaziga qo'yiladi
    off = int(S * 0.18)
    base.alpha_composite(glyph.crop((0, 0, int(S * 0.64), int(S * 0.64))), (off, off))
    img = base.resize((OUT, OUT), Image.LANCZOS)
    path = os.path.join(tempfile.gettempdir(), "slide_icon_%s_%s.png" % (key, color_hex))
    img.save(path)
    _ICON_CACHE[ck] = path
    return path


def _add_icon(slide, title, hint, left, top, size, color_hex):
    """Slaydga sarlavhaga mos belgini qo'yadi. Xato bo'lsa slayd baribir yaratiladi."""
    try:
        key = _pick_icon(title, hint)
        slide.shapes.add_picture(_icon_png(key, str(color_hex).upper().lstrip("#")), Inches(left), Inches(top),
                                 Inches(size), Inches(size))
        return True
    except Exception:  # noqa: BLE001
        log.warning("Slayd belgisi chizilmadi", exc_info=True)
        return False


# ---------------------------------------------------------------------------
# Sarlavha, pastki qism
# ---------------------------------------------------------------------------
def _header(slide, th, title, size=26, hint=""):
    style = th["header"]
    font = th["font"]
    if len(title) >= 55:
        size = min(size, 22)
    if style == "band":
        _rect(slide, 0, 0, SLIDE_W, 1.15, th["head_bg"])
        _rect(slide, 0.62, 0.32, 0.09, 0.52, th["accent"])
        ok = _add_icon(slide, title, hint, 0.92, 0.25, 0.66, th["accent"])
        _textbox(slide, 1.75 if ok else 0.9, 0.24, 10.8 if ok else 11.6, 0.75, title, size=size, bold=True,
                 color=th["head_text"], anchor=MSO_ANCHOR.MIDDLE, font=font)
    elif style == "underline":
        ok = _add_icon(slide, title, hint, 0.95, 0.37, 0.66, th["accent"])
        _textbox(slide, 1.8 if ok else 0.95, 0.3, 10.55 if ok else 11.4, 0.8, title, size=size + 2, bold=True,
                 color=th["head_text"], anchor=MSO_ANCHOR.MIDDLE, font=font)
        _rect(slide, 0.95, 1.2, 1.5, 0.07, th["accent"])
        _rect(slide, 2.45, 1.2 + 0.03, 9.9, 0.012, th["line"])
    else:  # side
        _rect(slide, 0, 0, 0.32, SLIDE_H, th["head_bg"])
        _rect(slide, 0.32, 0, 0.1, 1.5, th["accent"])
        ok = _add_icon(slide, title, hint, 0.95, 0.37, 0.66, th["accent"])
        _textbox(slide, 1.8 if ok else 0.95, 0.3, 10.55 if ok else 11.4, 0.8, title, size=size + 2, bold=True,
                 color=th["head_text"], anchor=MSO_ANCHOR.MIDDLE, font=font)
        _rect(slide, 0.95, 1.2, 1.2, 0.06, th["accent"])


def _footer(slide, th, topic, number):
    _rect(slide, 0.62, 6.92, 12.1, 0.015, th["line"])
    short = topic if len(topic) <= 95 else topic[:92] + "..."
    _textbox(slide, 0.62, 7.02, 9.8, 0.3, f"«{short}»", size=10, color=th["muted"], font=th["font"])
    _textbox(slide, 11.6, 7.02, 1.1, 0.3, str(number), size=11, bold=True,
             color=th["accent"] if th["bg"] in ("111827",) else th["head_bg"],
             align=PP_ALIGN.RIGHT, font=th["font"])


def _decor(slide, th):
    """Rasmsiz slaydlarning bo'sh o'ng tomonini bezaydi."""
    _rect(slide, 10.3, 3.9, 4.8, 4.8, th["accent"], alpha_pct=9, shape=MSO_SHAPE.OVAL)
    _rect(slide, 11.7, 2.0, 2.6, 2.6, th["head_bg"] if th["header"] != "underline" else th["accent"],
          alpha_pct=6, shape=MSO_SHAPE.OVAL)


# ---------------------------------------------------------------------------
# Punktlar
# ---------------------------------------------------------------------------
def _bullets(slide, th, items, left=0.95, top=1.75, width=11.4, height=4.9, size=20, gap=12):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0

    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.line_spacing = 1.15
        p.space_after = Pt(gap)
        ppr = p._p.get_or_add_pPr()
        ppr.set("marL", str(Emu(Inches(0.45))))
        ppr.set("indent", str(-Emu(Inches(0.45))))
        bu_clr = etree.SubElement(ppr, qn("a:buClr"))
        etree.SubElement(bu_clr, qn("a:srgbClr")).set("val", th["accent"].upper())
        etree.SubElement(ppr, qn("a:buFont")).set("typeface", "Arial")
        etree.SubElement(ppr, qn("a:buChar")).set("char", "●")
        run = p.add_run()
        run.text = _plain(item)
        f = run.font
        f.name = th["font"]
        f.size = Pt(size)
        f.color.rgb = _c(th["text"])
    return box


def _fit_size(texts, width_in, height_in, start, minimum=10.0, spacing=1.05):
    """Matn berilgan qutiga sig'adigan eng katta shrift o'lchamini (pt) topadi."""
    try:
        from PIL import ImageFont
        import glob
        cands = (glob.glob("/usr/share/fonts/truetype/liberation*/LiberationSans-Regular.ttf")
                 + glob.glob("/usr/share/fonts/**/LiberationSans-Regular.ttf", recursive=True)
                 + glob.glob("/usr/share/fonts/**/DejaVuSans.ttf", recursive=True))
        fpath = cands[0] if cands else None
        font_cache = {}

        def width_of(t, size):
            if fpath is None:
                return len(t) * size * 0.55
            key = int(size * 10)
            if key not in font_cache:
                font_cache[key] = ImageFont.truetype(fpath, key)
            return font_cache[key].getlength(t) / 10.0
    except Exception:  # noqa: BLE001
        def width_of(t, size):
            return len(t) * size * 0.55
    max_w = width_in * 72 * 0.94          # 6% xavfsizlik zaxirasi (boshqa shriftlar kengroq)
    max_h = height_in * 72

    def lines_of(t, size):
        n, cur = 1, ""
        for w in str(t).split():
            cand = (cur + " " + w).strip()
            if width_of(cand, size) > max_w and cur:
                n += 1
                cur = w
            else:
                cur = cand
        return n

    size = float(start)
    while size > minimum:
        if all(lines_of(t, size) * size * spacing * 1.22 <= max_h for t in texts):
            return size
        size -= 0.5
    return float(minimum)


def _cards(slide, th, items, left=0.95, top=1.65, width=11.4, height=5.0, numbers=True):
    """Har bir punkt - rangli kartochka, chapda raqamli doira."""
    n = max(1, len(items))
    gap = 0.16
    card_h = min(1.0, (height - gap * (n - 1)) / n)
    size = 18 if card_h >= 0.8 else 16
    if width < 8:
        size -= 2
    _d0 = min(0.56, card_h - 0.2)
    size = _fit_size([_plain(x) for x in items], width - (_d0 + 0.8), card_h - 0.08, size)
    for i, item in enumerate(items):
        y = top + i * (card_h + gap)
        _rect(slide, left, y, width, card_h, th["card_bg"], shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.18)
        _rect(slide, left, y + 0.12, 0.09, card_h - 0.24, th["accent"])
        d = min(0.56, card_h - 0.2)
        circle = _rect(slide, left + 0.28, y + (card_h - d) / 2, d, d, th["accent"], shape=MSO_SHAPE.OVAL)
        label = "%02d" % (i + (0 if numbers == "zero" else 1))
        tf = circle.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        pr = tf.paragraphs[0]
        pr.alignment = PP_ALIGN.CENTER
        run = pr.add_run()
        run.text = label
        run.font.size = Pt(12)
        run.font.bold = True
        run.font.name = th["font"]
        run.font.color.rgb = _c("FFFFFF" if th["bg"] != "111827" else "0B1220")
        _textbox(slide, left + 0.28 + d + 0.25, y, width - (d + 0.8), card_h, _plain(item),
                 size=size, color=th["text"], anchor=MSO_ANCHOR.MIDDLE, spacing=1.05, font=th["font"])


def _numbered(slide, th, items, left=0.95, top=1.75, width=11.4, size=21, gap=16):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(4.8))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    for i, item in enumerate(items, start=1):
        p = tf.paragraphs[0] if i == 1 else tf.add_paragraph()
        p.line_spacing = 1.1
        p.space_after = Pt(gap)
        r1 = p.add_run()
        r1.text = "%02d   " % i
        r1.font.name = th["font"]
        r1.font.size = Pt(size)
        r1.font.bold = True
        r1.font.color.rgb = _c(th["accent"])
        r2 = p.add_run()
        r2.text = _plain(item)
        r2.font.name = th["font"]
        r2.font.size = Pt(size)
        r2.font.color.rgb = _c(th["text"])
    return box


# ---------------------------------------------------------------------------
# Titul slayd
# ---------------------------------------------------------------------------
def _title_slide(prs, th, data, work_title, lang="uz"):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    info = data["info"]
    font = th["font"]
    uni = (info.get("muassasa") or i18n.t(lang, "ministry")).upper()
    if len(uni) > 78:
        uni = uni[:75] + "..."
    topic = data["topic"]
    lines = []
    if info.get("fish"):
        lines.append(info["fish"])
    if info.get("guruh"):
        lines.append(f"{i18n.t(lang, 'group')}: {info['guruh']}")
    if info.get("oqituvchi"):
        lines.append(f"{i18n.t(lang, 'supervisor')}: {info['oqituvchi']}")
    place = f"{info.get('shahar') or 'Toshkent'} — {info.get('yil') or '2026'}"

    layout = th["title"]
    if layout == "center":
        _background(slide, th["title_bg"])
        _rect(slide, 0, 0, SLIDE_W, 0.16, th["accent"])
        _rect(slide, 9.4, -1.6, 6.0, 6.0, th["accent"], alpha_pct=12, shape=MSO_SHAPE.OVAL)
        _rect(slide, -2.2, 4.6, 5.4, 5.4, th["accent"], alpha_pct=8, shape=MSO_SHAPE.OVAL)
        _textbox(slide, 0.9, 0.85, 11.5, 0.4, uni, size=13, color=th["title_sub"],
                 align=PP_ALIGN.CENTER, font=font)
        _textbox(slide, 0.9, 1.75, 11.5, 0.5, work_title, size=16, bold=True, color=th["accent"],
                 align=PP_ALIGN.CENTER, font=font)
        tsize = 40 if len(topic) <= 55 else (34 if len(topic) <= 80 else 28)
        _textbox(slide, 0.85, 2.4, 11.6, 2.2, topic, size=tsize, bold=True, color=th["title_text"],
                 align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, spacing=1.05, font=font)
        _rect(slide, 6.17, 4.78, 1.0, 0.06, th["accent"])
        _textbox(slide, 0.9, 5.2, 11.5, 1.0, "\n".join(lines), size=15, color=th["title_sub"],
                 align=PP_ALIGN.CENTER, spacing=1.3, font=font)
        _textbox(slide, 0.9, 6.75, 11.5, 0.4, place, size=13, color=th["title_sub"],
                 align=PP_ALIGN.CENTER, font=font)

    elif layout == "split":
        _background(slide, th["title_bg"])
        _rect(slide, 8.2, 0, SLIDE_W - 8.2, SLIDE_H, th["accent"])
        _rect(slide, 9.0, 0.9, 5.2, 5.2, "FFFFFF", alpha_pct=16, shape=MSO_SHAPE.OVAL)
        _rect(slide, 8.5, 4.4, 3.4, 3.4, "FFFFFF", alpha_pct=14, shape=MSO_SHAPE.OVAL)
        _textbox(slide, 0.9, 0.8, 6.9, 0.8, uni, size=12, color=th["title_sub"], font=font, spacing=1.1)
        _textbox(slide, 0.9, 1.9, 6.9, 0.4, work_title, size=15, bold=True, color=th["accent"], font=font)
        tsize = 36 if len(topic) <= 50 else (30 if len(topic) <= 80 else 25)
        _textbox(slide, 0.9, 2.45, 6.9, 2.7, topic, size=tsize, bold=True, color=th["title_text"],
                 anchor=MSO_ANCHOR.TOP, spacing=1.05, font=font)
        _rect(slide, 0.9, 5.3, 1.1, 0.07, th["accent"])
        _textbox(slide, 0.9, 5.55, 6.9, 1.2, "\n".join(lines), size=14, color=th["title_sub"],
                 spacing=1.3, font=font)
        _textbox(slide, 0.9, 6.85, 6.9, 0.4, place, size=12, color=th["title_sub"], font=font)

    else:  # left
        _background(slide, th["title_bg"])
        _rect(slide, 0, 0, 0.45, SLIDE_H, th["accent"])
        _rect(slide, 10.6, -1.4, 5.2, 5.2, th["accent"], alpha_pct=14, shape=MSO_SHAPE.OVAL)
        _rect(slide, 11.4, 4.9, 3.6, 3.6, th["head_bg"], alpha_pct=10, shape=MSO_SHAPE.OVAL)
        _textbox(slide, 1.1, 0.85, 10.5, 0.4, uni, size=13, color=th["title_sub"], font=font)
        _textbox(slide, 1.1, 1.9, 10.5, 0.5, work_title, size=16, bold=True, color=th["accent"], font=font)
        tsize = 42 if len(topic) <= 50 else (34 if len(topic) <= 80 else 28)
        _textbox(slide, 1.1, 2.5, 10.2, 2.4, topic, size=tsize, bold=True, color=th["title_text"],
                 anchor=MSO_ANCHOR.TOP, spacing=1.05, font=font)
        _rect(slide, 1.1, 5.1, 1.2, 0.07, th["accent"])
        _textbox(slide, 1.1, 5.4, 9.5, 1.2, "\n".join(lines), size=15, color=th["title_sub"],
                 spacing=1.3, font=font)
        _textbox(slide, 1.1, 6.8, 9.5, 0.4, place, size=13, color=th["title_sub"], font=font)
    return slide


# ---------------------------------------------------------------------------
# Asosiy funksiya
# ---------------------------------------------------------------------------
def _seed_of(data):
    """Mavzudan barqaror son: har bir prezentatsiyada maketlar tartibi boshqacha bo'ladi."""
    t = str(data.get("topic") or "")
    return sum(ord(c) * (i + 1) for i, c in enumerate(t)) % 97


def create_presentation(data, out_dir, stamp="", theme=None):
    """Tayyor tuzilma asosida .pptx yaratadi va fayl yo'lini qaytaradi."""
    _TL.seed = _seed_of(data)
    _TL.fx_dir = tempfile.mkdtemp(prefix="fx_")
    try:
        return _create_presentation(data, out_dir, stamp, theme)
    finally:
        shutil.rmtree(_TL.fx_dir, ignore_errors=True)
        _TL.fx_dir = None


# ---------------------------------------------------------------------------
# Maket xilma-xilligi: rasm / diagramma / formula paneli chapda, o'ngda, keng yoki ustida bo'lishi mumkin
# ---------------------------------------------------------------------------
_PANEL_SEQ = ("R", "WL", "L", "WR")
_GEO = {   # klassik: panel (x, kenglik), matn (x, kenglik)
    "R": (7.1, 5.4, 0.95, 5.85), "L": (0.95, 5.4, 6.65, 5.85),
    "WL": (0.95, 7.0, 8.2, 4.3), "WR": (5.5, 7.0, 0.95, 4.3),
}


def _panel_layout(index, premium=False, has_image=False):
    seed = getattr(_TL, "seed", 0)
    seq = _PANEL_SEQ + (("OV",) if (premium and has_image) else ())
    return seq[(index + seed) % len(seq)]


def _create_presentation(data, out_dir, stamp="", theme=None):
    key = theme or data.get("theme")
    th = dict(get_theme(key))
    th["style"] = key if key in STYLES else "premium"
    return _create_premium(data, out_dir, stamp, th)
    lang = data.get("lang", "uz")
    work_title = i18n.kind_title(lang, data.get("kind") or "prezentatsiya")
    topic = data["topic"]
    font = th["font"]

    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W)
    prs.slide_height = Inches(SLIDE_H)

    _title_slide(prs, th, data, work_title, lang)
    number = 2

    def new_slide(title, hint=""):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        _background(s, th["bg"])
        _header(s, th, title, hint=hint)
        return s

    # Reja
    slide = new_slide(i18n.t(lang, "plan"))
    plan_items = data["plan_slide"]["bullets"]
    if th["cards"]:
        _cards(slide, th, plan_items[:6])
    else:
        _numbered(slide, th, plan_items)
        _decor(slide, th)
    _footer(slide, th, topic, number)
    number += 1

    # Asosiy slaydlar (bo'sh punktli slayd chiqarilmaydi)
    for item in data["slides"]:
        bullets = [b for b in (item.get("bullets") or []) if str(b).strip()]
        if not bullets:
            continue
        slide = new_slide(item["title"], hint=" ".join(str(x) for x in bullets))
        take = _plain(item.get("takeaway") or "").strip()
        if not (8 <= len(take) <= 170):
            take = ""
        ph = 3.7 if take else 4.55            # panel (rasm / diagramma / formulalar) balandligi
        chart = _valid_chart(item.get("chart"))
        forms = [] if chart else _render_formulas(_formula_list(item), th["text"])
        placed = False
        lay = _panel_layout(number)
        px, pw, tx, tw = _GEO[lay]
        if chart:
            _chart_box(slide, chart, px, 1.7, pw, ph, 0, _theme_palette(th), th["text"], th["muted"],
                       th["line"], th["card_bg"], font=th["font"], shadow=False, radius=0.06)
            placed = True
        elif forms:
            placed = _formula_box(slide, forms, px, 1.7, pw, ph, th["card_bg"], shadow=False, radius=0.06)
        if not placed and item.get("image") and os.path.exists(item.get("image", "")):
            placed = _picture(slide, th, item["image"], item.get("image_caption", ""), left=px, top=1.7,
                              max_w=pw, max_h=ph)
        if placed:
            if th["cards"]:
                _cards(slide, th, bullets[:5], left=tx, top=1.7, width=tw,
                       height=4.0 if take else 4.9, numbers=False)
            else:
                base = 18 if len(bullets) <= 4 else 16
                _bullets(slide, th, bullets, left=tx, top=1.75, width=tw,
                         size=base - (2 if take else 0) - (2 if tw < 5 else 0), gap=10)
        elif _plain_variant(number, len(bullets[:5])) != 0:
            pal = _theme_palette(th)
            hh = 4.0 if take else 4.95
            v = _plain_variant(number, len(bullets[:5]))
            fn = {1: _v_columns, 2: _v_timeline, 4: _v_zigzag, 5: _v_grid, 6: _v_chevron, 7: _v_bignum}.get(v)
            if fn:
                fn(slide, bullets[:5], 0.95, 1.65, 11.4, hh, pal, th["card_bg"], th["text"], th["font"],
                   False, number)
            else:
                _v_panel(slide, bullets[:5], 0.95, 1.65, 11.4, hh, pal, th["card_bg"], th["text"], th["font"],
                         False, number, panel_title=item["title"], panel_text=take or item["title"],
                         number="%02d" % (number - 1))
                take = ""
        elif th["cards"]:
            _cards(slide, th, bullets[:5], height=4.1 if take else 5.0, numbers=False)
        else:
            _decor(slide, th)
            base = 22 if len(bullets) <= 4 else (20 if len(bullets) <= 5 else 18)
            _bullets(slide, th, bullets, size=base - (2 if take else 0), width=9.6)
        if take:
            _takeaway_strip(slide, th, take)
        _set_notes(slide, item)
        _footer(slide, th, topic, number)
        number += 1

    # Xulosa
    slide = new_slide(i18n.t(lang, "conclusion"))
    concl = [b for b in data["conclusion"] if str(b).strip()]
    if th["cards"]:
        _cards(slide, th, concl[:5], numbers=False)
    else:
        _decor(slide, th)
        _bullets(slide, th, concl, size=20, width=9.8)
    _footer(slide, th, topic, number)
    number += 1

    # Adabiyotlar
    slide = new_slide(i18n.t(lang, "references"))
    refs = data.get("references", [])
    box = slide.shapes.add_textbox(Inches(0.95), Inches(1.7), Inches(11.4), Inches(4.9))
    tf = box.text_frame
    tf.word_wrap = True
    for i, ref in enumerate(refs, start=1):
        p = tf.paragraphs[0] if i == 1 else tf.add_paragraph()
        p.line_spacing = 1.15
        p.space_after = Pt(10)
        run = p.add_run()
        run.text = f"{i}. {ref}"
        run.font.name = font
        run.font.size = Pt(14)
        run.font.color.rgb = _c(th["text"])
    _footer(slide, th, topic, number)
    number += 1

    # Yakuniy slayd
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _background(slide, th["title_bg"])
    _rect(slide, 0, 7.34, SLIDE_W, 0.16, th["accent"])
    _rect(slide, 10.2, 3.6, 4.6, 4.6, th["accent"], alpha_pct=12, shape=MSO_SHAPE.OVAL)
    _rect(slide, -1.6, -1.8, 4.6, 4.6, th["accent"], alpha_pct=8, shape=MSO_SHAPE.OVAL)
    _textbox(slide, 0.9, 2.9, 11.5, 1.0, i18n.t(lang, "thanks"), size=42, bold=True,
             color=th["title_text"], align=PP_ALIGN.CENTER, font=font)
    _rect(slide, 6.17, 4.0, 1.0, 0.06, th["accent"])
    _textbox(slide, 0.9, 4.3, 11.5, 0.6, i18n.t(lang, "thanks_sub"),
             size=16, color=th["title_sub"], align=PP_ALIGN.CENTER, font=font)

    os.makedirs(out_dir, exist_ok=True)
    fname = f"{work_title.replace(' ', '_')}_{_safe_filename(topic)}_{stamp}.pptx".replace("__", "_")
    path = os.path.join(out_dir, fname)
    prs.save(path)
    return path


# ===========================================================================
# PREMIUM dizayn: gradient fon, oq kartochkalar, ko'rsatkich "bulutlari", yumaloq rasmlar
# ===========================================================================
P_COLORS = ["F7931E", "1B9AAA", "3A6EA5", "4CAF50", "E5484D"]
P_LIGHT = ("EEF4FC", "C9DBF2")
P_DARK = ("0A1F44", "1C4E9A")
P_BGS = [("EEF4FC", "C9DBF2"), ("FFF7EC", "FBDFBC"), ("EBF8F5", "BDE5DC"), ("F3F0FD", "D5CBF3")]
P_HEAD_FONT = "Georgia"
P_BODY_FONT = "Calibri"
P_MARK = MSO_SHAPE.OVAL          # raqam belgisi shakli
P_MARK_R = None                  # yumaloq to'rtburchak uchun burchak radiusi
P_RADIUS = 0.07                  # kartochka burchaklari
P_SHADOW = True
P_EDGE = None                    # kartochka chizig'i rangi
P_DECOR = "circles"              # och slaydlar bezagi
P_RULE = "bar"                   # sarlavha ostidagi chiziq turi
P_TSTYLE = "circles"             # to'q slaydlar (titul, xulosa, yakun) bezagi
P_BUBBLE = MSO_SHAPE.CLOUD       # ko'rsatkich belgisi
P_PILL = True                    # nishon (badge) yumaloqmi

_S = MSO_SHAPE
STYLES = {
    "premium": dict(
        colors=["F7931E", "1B9AAA", "3A6EA5", "4CAF50", "E5484D"], dark=("0A1F44", "1C4E9A"), light=("EEF4FC", "C9DBF2"),
        bgs=[("EEF4FC", "C9DBF2"), ("FFF7EC", "FBDFBC"), ("EBF8F5", "BDE5DC"), ("F3F0FD", "D5CBF3")],
        title="0B2447", text="1B2A41", lead="2F6BC2", sub="BFD0EA", muted="5B6B82", head="Georgia", body="Calibri",
        mark=_S.OVAL, mark_r=None, radius=0.07, shadow=True, edge=None, decor="circles", rule="bar", tstyle="circles",
        bubble=_S.CLOUD, pill=True),
    "classic": dict(
        colors=["C8962E", "1F4E79", "8C2F39", "2E7D5B", "5C6B7A"], dark=("0C2A4A", "1F4E79"), light=("FBFAF6", "ECE7DA"),
        bgs=[("FBFAF6", "ECE7DA"), ("F6F8FB", "DCE4EF"), ("FAF6F0", "EBDDC8"), ("F4F7F4", "D9E4DA")],
        title="10375C", text="1F2A37", lead="8C2F39", sub="D8DEE8", muted="667085", head="Cambria", body="Arial",
        mark=_S.ROUNDED_RECTANGLE, mark_r=0.08, radius=0.02, shadow=True, edge="D9CFB8", decor="corner", rule="double",
        tstyle="frame", bubble=_S.ROUNDED_RECTANGLE, pill=False),
    "emerald": dict(
        colors=["16A34A", "CA8A04", "0F766E", "84CC16", "DD6B20"], dark=("0F3D24", "1C7A45"), light=("F3FAF4", "CFE8D6"),
        bgs=[("F3FAF4", "CFE8D6"), ("FFFBEA", "F7E7A6"), ("ECFDF5", "B7EBD0"), ("F7FEE7", "DDEFB0")],
        title="14532D", text="12351F", lead="15803D", sub="CDE8D4", muted="587A66", head="Trebuchet MS", body="Tahoma",
        mark=_S.HEXAGON, mark_r=None, radius=0.2, shadow=True, edge=None, decor="dots", rule="pill", tstyle="hex",
        bubble=_S.OVAL, pill=True),
    "modern": dict(
        colors=["FF5A5F", "0EA5A4", "6366F1", "D97706", "10B981"], dark=("0B3B40", "0F766E"), light=("FFFFFF", "E6F6F5"),
        bgs=[("FFFFFF", "E6F6F5"), ("FFF5F5", "FFD9D9"), ("F5F7FF", "DCE0FF"), ("FFFBEB", "FDE9B0")],
        title="0F172A", text="1F2937", lead="0F766E", sub="B6E3E0", muted="64748B", head="Segoe UI", body="Segoe UI",
        mark=_S.ROUNDED_RECTANGLE, mark_r=0.3, radius=0.16, shadow=False, edge="E2E8F0", decor="stripes", rule="bar",
        tstyle="panel", bubble=_S.ROUNDED_RECTANGLE, pill=True),
    "night": dict(
        colors=["06B6D4", "8B5CF6", "F43F5E", "22C55E", "CA8A04"], dark=("070B1A", "1E2A5A"), light=("F1F5F9", "D5DFEC"),
        bgs=[("F1F5F9", "D5DFEC"), ("EEF2FF", "D2DAFF"), ("ECFEFF", "BDEFF6"), ("F8FAFC", "DEE5EE")],
        title="0F172A", text="1E293B", lead="0E7490", sub="A5B4D4", muted="64748B", head="Tahoma", body="Calibri",
        mark=_S.OCTAGON, mark_r=None, radius=0.03, shadow=True, edge=None, decor="stripes", rule="thin", tstyle="diag",
        bubble=_S.HEXAGON, pill=False),
    "royal": dict(
        colors=["C026D3", "7C3AED", "DB2777", "4F46E5", "D97706"], dark=("2E1065", "6D28D9"), light=("FBF8FF", "E9DDFB"),
        bgs=[("FBF8FF", "E9DDFB"), ("FFF1F8", "FBD0E6"), ("F3F0FF", "D9D0FF"), ("FFF8EB", "FBE3B5")],
        title="3B0F7A", text="2E1065", lead="7C3AED", sub="E0D0FA", muted="6B5B8C", head="Palatino Linotype", body="Calibri",
        mark=_S.OVAL, mark_r=None, radius=0.2, shadow=True, edge=None, decor="circles", rule="diamond", tstyle="diamonds",
        bubble=_S.OVAL, pill=True),
    "minimal": dict(
        colors=["E11D48", "111827", "6B7280", "0EA5E9", "D97706"], dark=("111827", "374151"), light=("FFFFFF", "EEF0F3"),
        bgs=[("FFFFFF", "EEF0F3"), ("FFFFFF", "F5F5F4"), ("FAFAFA", "E7E9EE"), ("FFFFFF", "FDECEF")],
        title="111827", text="1F2937", lead="E11D48", sub="D1D5DB", muted="6B7280", head="Garamond", body="Arial",
        mark=_S.ROUNDED_RECTANGLE, mark_r=0.02, radius=0.01, shadow=False, edge="D6DAE0", decor="none", rule="thin",
        tstyle="left", bubble=_S.ROUNDED_RECTANGLE, pill=False),
    "ocean": dict(
        colors=["0EA5E9", "0369A1", "14B8A6", "6366F1", "D97706"], dark=("04263F", "0C6AA6"), light=("F0F9FF", "CDEBFB"),
        bgs=[("F0F9FF", "CDEBFB"), ("ECFEFF", "BFF0F5"), ("EFF6FF", "C8DBFA"), ("F0FDFA", "C3EFE5")],
        title="075985", text="0C3B5A", lead="0369A1", sub="BAE6FD", muted="4F7A99", head="Trebuchet MS", body="Calibri",
        mark=_S.REGULAR_PENTAGON, mark_r=None, radius=0.12, shadow=True, edge=None, decor="waves", rule="pill", tstyle="waves",
        bubble=_S.CLOUD, pill=True),
    "sunset": dict(
        colors=["F97316", "DC2626", "D97706", "B45309", "0D9488"], dark=("5A1A0A", "C2410C"), light=("FFF8F1", "FBE3CF"),
        bgs=[("FFF8F1", "FBE3CF"), ("FFFBEB", "FCE7A6"), ("FFF1F2", "FECDD3"), ("FEF7ED", "F9D9B5")],
        title="7C2D12", text="3B1708", lead="C2410C", sub="FED7AA", muted="8A5A44", head="Constantia", body="Calibri",
        mark=_S.SNIP_1_RECTANGLE, mark_r=None, radius=0.1, shadow=True, edge=None, decor="rings", rule="double", tstyle="sun",
        bubble=_S.OVAL, pill=True),
}
_BASE_LIT = {"1B2A41": "text", "0B2447": "title", "2F6BC2": "lead", "BFD0EA": "sub", "5B6B82": "muted"}
_PREM_LOCK = threading.RLock()


def _apply_style(key):
    st = STYLES.get(key) or STYLES["premium"]
    g = globals()
    g["P_COLORS"] = list(st["colors"])
    g["P_DARK"], g["P_LIGHT"], g["P_BGS"] = st["dark"], st["light"], list(st["bgs"])
    g["P_HEAD_FONT"], g["P_BODY_FONT"] = st["head"], st["body"]
    g["P_MARK"], g["P_MARK_R"], g["P_RADIUS"] = st["mark"], st["mark_r"], st["radius"]
    g["P_SHADOW"], g["P_EDGE"], g["P_DECOR"], g["P_RULE"] = st["shadow"], st["edge"], st["decor"], st["rule"]
    g["P_TSTYLE"], g["P_BUBBLE"], g["P_PILL"] = st["tstyle"], st["bubble"], st["pill"]
    return st


def _gradient(slide, c1, c2, angle=315):
    fill = slide.background.fill
    fill.gradient()
    fill.gradient_angle = angle
    stops = fill.gradient_stops
    stops[0].color.rgb = _c(c1)
    stops[0].position = 0
    stops[1].color.rgb = _c(c2)
    stops[1].position = 1


def _shadow(shape, alpha=16):
    sppr = shape._element.spPr
    for old in sppr.findall(qn("a:effectLst")):
        sppr.remove(old)
    eff = etree.SubElement(sppr, qn("a:effectLst"))
    sh = etree.SubElement(eff, qn("a:outerShdw"))
    sh.set("blurRad", "140000")
    sh.set("dist", "45000")
    sh.set("dir", "5400000")
    sh.set("algn", "t")
    sh.set("rotWithShape", "0")
    clr = etree.SubElement(sh, qn("a:srgbClr"))
    clr.set("val", "0A1F44")
    etree.SubElement(clr, qn("a:alpha")).set("val", str(alpha * 1000))


def _card(slide, left, top, width, height, color="FFFFFF", radius=None, alpha=None, shadow=True):
    if radius is None or radius == 0.07:
        radius = P_RADIUS
    s = _rect(slide, left, top, width, height, color, alpha_pct=alpha,
              shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=radius)
    if alpha is None and color.upper() == "FFFFFF" and P_EDGE:
        s.line.color.rgb = _c(P_EDGE)
        s.line.width = Pt(1)
    if shadow and alpha is None and P_SHADOW:
        _shadow(s)
    return s


def _rich_text(slide, left, top, width, height, items, size=15, color="1B2A41",
               lead_color="2F6BC2", gap=9, font="Calibri", anchor=MSO_ANCHOR.TOP):
    """Punktlar: «Kalit ibora. Izoh» - kalit ibora qalin va rangli."""
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    for i, raw in enumerate(items):
        text = _plain(raw)
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.line_spacing = 1.1
        p.space_after = Pt(gap)
        m = re.match(r"^(.{3,48}?[.:])\s+(\S.*)$", text)
        if m and len(m.group(2)) > 8:
            r1 = p.add_run()
            r1.text = m.group(1) + " "
            r1.font.bold = True
            r1.font.size = Pt(size)
            r1.font.name = font
            r1.font.color.rgb = _c(lead_color)
            r2 = p.add_run()
            r2.text = m.group(2)
            r2.font.size = Pt(size)
            r2.font.name = font
            r2.font.color.rgb = _c(color)
        else:
            r = p.add_run()
            r.text = text
            r.font.size = Pt(size)
            r.font.name = font
            r.font.color.rgb = _c(color)
    return box


def _bubble(slide, left, top, width, height, value, label, color):
    """Ko'rsatkich «buluti»: katta raqam + qisqa izoh."""
    shp = slide.shapes.add_shape(P_BUBBLE, Inches(left), Inches(top), Inches(width), Inches(height))
    _solid(shp, color)
    shp.shadow.inherit = False
    tf = shp.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(0.18)
    tf.margin_top = tf.margin_bottom = Inches(0.05)
    p1 = tf.paragraphs[0]
    p1.alignment = PP_ALIGN.CENTER
    r = p1.add_run()
    r.text = str(value)
    r.font.bold = True
    r.font.name = "Calibri"
    r.font.size = Pt(22 if len(str(value)) <= 8 else 17)
    r.font.color.rgb = _c("FFFFFF")
    p2 = tf.add_paragraph()
    p2.alignment = PP_ALIGN.CENTER
    r2 = p2.add_run()
    r2.text = str(label)
    r2.font.name = "Calibri"
    r2.font.size = Pt(10)
    r2.font.color.rgb = _c("FFFFFF")
    return shp


def _round_picture(slide, path, left, top, width, height, radius=7000):
    """Rasmni kvadrat-yumaloq ramkaga «to'ldirib» joylaydi (kesib)."""
    from PIL import Image

    try:
        with Image.open(path) as im:
            iw, ih = im.size
    except Exception:  # noqa: BLE001
        return None
    try:
        pic = slide.shapes.add_picture(path, Inches(left), Inches(top), Inches(width), Inches(height))
    except Exception:  # noqa: BLE001
        return None
    frame, img = width / height, iw / ih
    if img > frame:  # rasm kengroq - yon tomondan kesamiz
        cut = (1 - frame / img) / 2
        pic.crop_left = pic.crop_right = cut
    else:
        cut = (1 - img / frame) / 2
        pic.crop_top = pic.crop_bottom = cut
    try:
        pic.auto_shape_type = MSO_SHAPE.ROUNDED_RECTANGLE
        geom = pic._element.spPr.find(qn("a:prstGeom"))
        av = geom.find(qn("a:avLst"))
        if av is None:
            av = etree.SubElement(geom, qn("a:avLst"))
        for g in list(av):
            av.remove(g)
        gd = etree.SubElement(av, qn("a:gd"))
        gd.set("name", "adj")
        gd.set("fmla", "val %d" % radius)
    except Exception:  # noqa: BLE001
        pass
    pic.line.color.rgb = _c("FFFFFF")
    pic.line.width = Pt(3)
    return pic



# ---------------------------------------------------------------------------
# Dizaynga xos bezaklar
# ---------------------------------------------------------------------------
def _outline(slide, l, t, w, h, color, width=1.25, shape=MSO_SHAPE.RECTANGLE, alpha=None):
    sh = slide.shapes.add_shape(shape, Inches(l), Inches(t), Inches(w), Inches(h))
    sh.fill.background()
    sh.line.color.rgb = _c(color)
    sh.line.width = Pt(width)
    sh.shadow.inherit = False
    return sh


def _decor_light(slide, index):
    """Och slaydlar bezagi (dizaynga qarab)."""
    col = P_COLORS[index % len(P_COLORS)]
    col2 = P_COLORS[(index + 1) % len(P_COLORS)]
    k = P_DECOR
    if k == "circles":
        _rect(slide, 10.4, -1.3, 4.0, 4.0, col, alpha_pct=8, shape=MSO_SHAPE.OVAL)
        _rect(slide, 11.6, 0.9, 1.6, 1.6, col2, alpha_pct=8, shape=MSO_SHAPE.OVAL)
    elif k == "corner":
        _outline(slide, 0.3, 0.25, SLIDE_W - 0.6, SLIDE_H - 0.5, col, 1.0)
        _rect(slide, 0.3, 0.25, 0.5, 0.08, col)
        _rect(slide, 0.3, 0.25, 0.08, 0.5, col)
        _rect(slide, SLIDE_W - 0.8, SLIDE_H - 0.33, 0.5, 0.08, col)
        _rect(slide, SLIDE_W - 0.38, SLIDE_H - 0.75, 0.08, 0.5, col)
    elif k == "dots":
        for r_ in range(3):
            for c_ in range(5):
                _rect(slide, 11.0 + c_ * 0.34, 0.25 + r_ * 0.34, 0.14, 0.14, col, alpha_pct=30 if (r_ + c_) % 2 else 55,
                      shape=MSO_SHAPE.OVAL)
    elif k == "stripes":
        _rect(slide, 0, 0, 0.22, SLIDE_H, col)
        _rect(slide, 0.22, 0, 0.07, SLIDE_H, col2, alpha_pct=60)
        for j in range(4):
            sh = _rect(slide, 11.6 + j * 0.32, -0.3, 0.14, 2.0, col, alpha_pct=14)
            sh.rotation = 25
    elif k == "waves":
        for j, (l_, a_) in enumerate(((-2.5, 10), (1.5, 8), (5.5, 10), (9.5, 8))):
            _rect(slide, l_, 7.05, 6.6, 1.5, col if j % 2 == 0 else col2, alpha_pct=a_, shape=MSO_SHAPE.OVAL)
    elif k == "rings":
        d = _rect(slide, 10.6, -1.2, 3.6, 3.6, col, alpha_pct=14, shape=MSO_SHAPE.DONUT)
        _rect(slide, -0.9, 5.7, 2.6, 2.6, col2, alpha_pct=12, shape=MSO_SHAPE.DONUT)
    elif k == "none":
        _rect(slide, 0, 0, SLIDE_W, 0.09, col)
        _rect(slide, 0.75, 6.92, 11.83, 0.015, "D1D5DB")


def _rule(slide, x, y, col):
    """Sarlavha ostidagi chiziq: dizaynga qarab."""
    k = P_RULE
    if k == "bar":
        _rect(slide, x, y, 1.1, 0.07, col)
    elif k == "double":
        _rect(slide, x, y, 1.6, 0.03, col)
        _rect(slide, x, y + 0.08, 1.6, 0.015, col)
    elif k == "pill":
        _rect(slide, x, y - 0.02, 1.5, 0.11, col, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
        _rect(slide, x + 1.6, y - 0.02, 0.11, 0.11, col, shape=MSO_SHAPE.OVAL)
    elif k == "diamond":
        _rect(slide, x, y + 0.03, 1.4, 0.025, col)
        _rect(slide, x + 1.45, y - 0.04, 0.16, 0.16, col, shape=MSO_SHAPE.DIAMOND)
    elif k == "thin":
        _rect(slide, x, y + 0.03, SLIDE_W - 2 * x, 0.02, col, alpha_pct=55)
        _rect(slide, x, y + 0.01, 0.8, 0.05, col)


def _dark_decor(slide, closing=False):
    """To'q slaydlar (titul, xulosa, yakun) bezagi."""
    k = P_TSTYLE
    c0, c1, c2 = P_COLORS[0], P_COLORS[1], P_COLORS[2]
    W, H = SLIDE_W, SLIDE_H
    seg_strip = False
    if k == "circles":
        _rect(slide, 8.8, -1.8, 6.4, 6.4, "FFFFFF", alpha_pct=5, shape=MSO_SHAPE.OVAL)
        _rect(slide, -2.0, 4.8, 5.2, 5.2, "FFFFFF", alpha_pct=4, shape=MSO_SHAPE.OVAL)
        seg_strip = True
    elif k == "frame":
        _outline(slide, 0.35, 0.3, W - 0.7, H - 0.6, c0, 1.5)
        _outline(slide, 0.5, 0.45, W - 1.0, H - 0.9, c0, 0.5)
        for (x_, y_) in ((0.2, 0.15), (W - 0.5, 0.15), (0.2, H - 0.45), (W - 0.5, H - 0.45)):
            _rect(slide, x_, y_, 0.3, 0.3, c0, shape=MSO_SHAPE.DIAMOND)
    elif k == "hex":
        for (x_, y_, d_, a_, c_) in ((9.3, -0.7, 2.6, 10, c0), (11.0, 0.9, 1.8, 14, c1), (10.0, 5.6, 2.4, 9, c1),
                                    (-0.9, 5.3, 2.2, 8, c0), (0.4, 6.4, 1.2, 14, c2)):
            _rect(slide, x_, y_, d_, d_ * 0.9, c_, alpha_pct=a_, shape=MSO_SHAPE.HEXAGON)
        seg_strip = True
    elif k == "panel":
        _rect(slide, 0, 0, 0.38, H, c0)
        _rect(slide, 0.38, 0, 0.1, H, c1, alpha_pct=70)
        if not closing:
            _rect(slide, 8.55, 0.5, 4.3, 6.3, "FFFFFF", alpha_pct=7, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
            _rect(slide, 8.55, 0.5, 4.3, 0.12, c0, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
        else:
            _rect(slide, W - 0.38, 0, 0.38, H, c0)
    elif k == "diag":
        for j, (x_, w_, a_, c_) in enumerate(((7.2, 1.4, 9, c0), (8.9, 0.7, 14, c1), (10.0, 2.0, 7, "FFFFFF"),
                                              (12.2, 0.5, 16, c0))):
            sh = _rect(slide, x_, -1.5, w_, 10.5, c_, alpha_pct=a_)
            sh.rotation = 24
        seg_strip = True
    elif k == "left":
        _rect(slide, 0.85, 0.55, 0.9, 0.08, c0)
        _rect(slide, 11.4, 5.4, 1.9, 1.9, "FFFFFF", alpha_pct=6)
        _rect(slide, 12.0, 6.0, 1.3, 1.3, c0, alpha_pct=30)
    elif k == "waves":
        for j, (x_, y_, a_) in enumerate(((-3.0, 5.6, 9), (0.5, 6.0, 8), (4.5, 5.7, 10), (8.5, 6.1, 8), (11.5, 5.5, 9))):
            _rect(slide, x_, y_, 6.5, 2.6, c0 if j % 2 == 0 else c1, alpha_pct=a_, shape=MSO_SHAPE.OVAL)
    elif k == "sun":
        _rect(slide, 8.4, 1.0, 7.0, 7.0, c0, alpha_pct=16, shape=MSO_SHAPE.OVAL)
        _rect(slide, 9.3, 1.9, 5.2, 5.2, c1, alpha_pct=16, shape=MSO_SHAPE.OVAL)
        _rect(slide, 10.2, 2.8, 3.4, 3.4, c2, alpha_pct=22, shape=MSO_SHAPE.OVAL)
        _rect(slide, -1.0, -1.0, 2.6, 2.6, c0, alpha_pct=18, shape=MSO_SHAPE.DONUT)
    elif k == "diamonds":
        for (x_, y_, d_, a_, c_) in ((9.2, -0.5, 2.4, 12, c0), (11.2, 1.3, 1.6, 16, c1), (9.8, 5.2, 2.2, 10, c1),
                                    (-0.8, 5.6, 2.0, 12, c0)):
            _rect(slide, x_, y_, d_, d_, c_, alpha_pct=a_, shape=MSO_SHAPE.DIAMOND)
        seg_strip = True
    if seg_strip:
        seg = W / len(P_COLORS)
        for j, col in enumerate(P_COLORS):
            _rect(slide, j * seg, 7.3, seg, 0.2, col)
    elif k in ("waves", "sun", "left"):
        _rect(slide, 0, 7.36, W, 0.14, c0)


def _p_title(slide, text, dark=False, hint=""):
    size = 30 if len(text) <= 38 else (26 if len(text) <= 60 else 22)
    col = P_COLORS[sum(ord(ch) for ch in text) % len(P_COLORS)] if not dark else "F7931E"
    ok = _add_icon(slide, text, hint, 0.75, 0.52, 0.72, col)
    if ok:
        size = max(20, size - 2)
    _textbox(slide, 1.65 if ok else 0.75, 0.38, 10.9 if ok else 11.8, 0.95, text, size=size, bold=True,
             color="FFFFFF" if dark else "0B2447", anchor=MSO_ANCHOR.MIDDLE, font=P_HEAD_FONT)


def _p_footer(slide, topic, number, dark=False):
    short = topic if len(topic) <= 70 else topic[:67] + "..."
    col = "BFD0EA" if dark else "5B6B82"
    _textbox(slide, 0.75, 7.0, 10.0, 0.3, short, size=10, color=col, font="Calibri")
    _textbox(slide, 11.9, 7.0, 0.7, 0.3, str(number), size=11, color=col, align=PP_ALIGN.RIGHT, font="Calibri")


def _stat_list(item):
    return [x for x in (item.get("stats") or []) if x.get("value") and x.get("label")][:3]


def _highlights(data):
    out = []
    for s in data.get("slides", []):
        for st in _stat_list(s):
            if len(out) < 3:
                out.append(st)
    return out


def _p_title_slide(prs, data, work_title, lang):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _gradient(slide, *P_DARK, angle=330)
    info = data["info"]
    topic = data["topic"]
    _dark_decor(slide)
    tsize = 38 if len(topic) <= 50 else (32 if len(topic) <= 85 else 27)
    stats = _highlights(data)
    width = 7.6 if stats else 10.5
    _textbox(slide, 0.85, 0.95, width, 0.4, work_title, size=14, bold=True, color="F7931E", font="Calibri")
    _textbox(slide, 0.85, 1.5, width, 3.1, topic, size=tsize, bold=True, color="FFFFFF",
             anchor=MSO_ANCHOR.TOP, spacing=1.08, font=P_HEAD_FONT)
    badge_bits = [b for b in (info.get("fish"), info.get("guruh")) if b]
    badge = "  ·  ".join(badge_bits) or f"{info.get('yil') or '2026'}"
    bw = min(7.2, 0.9 + 0.12 * len(badge))
    b = _rect(slide, 0.85, 4.9, bw, 0.5, "F7931E", shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5 if P_PILL else 0.08)
    _textbox(slide, 0.85, 4.9, bw, 0.5, badge, size=14, bold=True, color="FFFFFF",
             align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, font="Calibri")
    sub = []
    if info.get("oqituvchi"):
        sub.append(f"{i18n.t(lang, 'supervisor')}: {info['oqituvchi']}")
    if info.get("muassasa"):
        sub.append(info["muassasa"])
    sub.append(f"{info.get('shahar') or 'Toshkent'} — {info.get('yil') or '2026'}")
    _textbox(slide, 0.85, 5.65, width, 1.2, "\n".join(sub), size=13, color="BFD0EA",
             spacing=1.25, font="Calibri")
    if stats:
        spots = [(8.9, 0.9, 3.7, 1.9), (9.6, 3.0, 3.5, 1.8), (8.6, 4.9, 3.6, 1.9)]
        for k, st in enumerate(stats):
            x, y, w_, h_ = spots[k]
            _bubble(slide, x, y, w_, h_, st["value"], st["label"], P_COLORS[k % len(P_COLORS)])
    return slide


def _p_plan(prs, data, topic, lang, number):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _gradient(slide, *P_LIGHT)
    _decor_light(slide, 0)
    _p_title(slide, i18n.t(lang, "plan"))
    items = [x for x in data["plan_slide"]["bullets"] if str(x).strip()][:6]
    imgs = [s["image"] for s in data.get("slides", [])
            if s.get("image") and os.path.exists(s.get("image", ""))][:3]
    width = 8.0 if imgs else 11.8
    n = max(1, len(items))
    gap = 0.18
    row_h = min(0.95, (5.2 - gap * (n - 1)) / n)
    for i, text in enumerate(items):
        y = 1.65 + i * (row_h + gap)
        _card(slide, 0.75, y, width, row_h)
        d = min(0.56, row_h - 0.18)
        c = _rect(slide, 0.75 + 0.25, y + (row_h - d) / 2, d, d, P_COLORS[i % 5], shape=MARK)
        tf = c.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        pr = tf.paragraphs[0]
        pr.alignment = PP_ALIGN.CENTER
        rn = pr.add_run()
        rn.text = str(i + 1)
        rn.font.bold = True
        rn.font.size = Pt(15)
        rn.font.name = "Calibri"
        rn.font.color.rgb = _c("FFFFFF")
        _textbox(slide, 0.75 + 0.25 + d + 0.25, y, width - d - 0.9, row_h, _plain(text), size=17,
                 bold=True, color="1B2A41", anchor=MSO_ANCHOR.MIDDLE, font="Calibri")
    if imgs:
        ph = (5.2 - 0.2 * (len(imgs) - 1)) / len(imgs)
        for k, path in enumerate(imgs):
            _round_picture(slide, path, 9.2, 1.65 + k * (ph + 0.2), 3.4, ph)
    _p_footer(slide, topic, number)


def _set_notes(slide, item):
    """Ma'ruzachi izohi (nutq matni) slaydning «Izohlar» qismiga yoziladi."""
    text = _plain(item.get("notes") or "").strip()
    if not text:
        return
    try:
        slide.notes_slide.notes_text_frame.text = text
    except Exception:  # noqa: BLE001
        pass


def _fit_size(items, width, height, max_size=22, min_size=13, gap_pt=10.0, line_spacing=1.1):
    """Matn berilgan kenglik/balandlikka sig'adigan eng katta shrift o'lchamini tanlaydi."""
    texts = [_plain(x) for x in items if str(x).strip()] or [""]
    size = max_size
    while size >= min_size:
        per_line = max(8, int(width / (0.45 * size / 72.0)))
        lines = sum(max(1, -(-len(t) // per_line)) for t in texts)
        need = lines * size * 1.2 * line_spacing / 72.0 + gap_pt * (len(texts) - 1) / 72.0
        if need <= height:
            return size
        size -= 1
    return min_size


def _takeaway_bar(slide, text, top):
    """Slaydning bitta asosiy xabari: pastdagi to'q ko'k lenta."""
    h = 0.68
    _card(slide, 0.75, top, 11.83, h, "0B2447", radius=0.25)
    d = 0.42
    badge = _rect(slide, 0.75 + 0.22, top + (h - d) / 2, d, d, "F7931E", shape=MARK)
    tf = badge.text_frame
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    pr = tf.paragraphs[0]
    pr.alignment = PP_ALIGN.CENTER
    rn = pr.add_run()
    rn.text = "\u2192"
    rn.font.bold = True
    rn.font.size = Pt(16)
    rn.font.name = "Calibri"
    rn.font.color.rgb = _c("FFFFFF")
    size = 17 if len(text) <= 80 else (15 if len(text) <= 110 else 13)
    _textbox(slide, 0.75 + 0.22 + d + 0.25, top, 11.83 - d - 0.9, h, text, size=size, bold=True,
             color="FFFFFF", anchor=MSO_ANCHOR.MIDDLE, font="Calibri")


def _valid_chart(ch):
    if not isinstance(ch, dict):
        return None
    ctype = str(ch.get("type") or "").lower()
    labels = [str(x) for x in (ch.get("labels") or [])]
    try:
        values = [float(v) for v in (ch.get("values") or [])]
    except (TypeError, ValueError):
        return None
    if ctype not in ("bar", "line", "pie") or len(labels) != len(values) or len(labels) < 2:
        return None
    return {"type": ctype, "title": str(ch.get("title") or "").strip(), "labels": labels,
            "values": values, "unit": str(ch.get("unit") or "").strip()}


def _formula_list(item):
    return [str(f).strip() for f in (item.get("formulas") or []) if str(f).strip()][:2]


def _render_formulas(forms, color):
    """Formulalarni aniq matematik shaklda PNG qiladi: [(yo'l, kenglik_dyuym, balandlik_dyuym)]."""
    fx_dir = getattr(_TL, "fx_dir", None)
    out = []
    for f in forms or []:
        r = None
        if _fx is not None and fx_dir:
            try:
                r = _fx.render(f, color=color, out_dir=fx_dir)
            except Exception:  # noqa: BLE001
                r = None
        out.append(r if r else (None, _latex_text(f), 0))   # rasm chizilmasa - o'qiladigan matn
    return [x for x in out if x[1] or x[0]]


_GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "theta": "θ", "lambda": "λ",
          "mu": "μ", "pi": "π", "sigma": "σ", "phi": "φ", "omega": "ω", "Delta": "Δ", "Sigma": "Σ", "Omega": "Ω",
          "infty": "∞", "sum": "Σ", "prod": "Π", "int": "∫", "to": "→", "cdot": "·", "times": "×", "leq": "≤",
          "geq": "≥", "le": "≤", "ge": "≥", "neq": "≠", "ne": "≠", "pm": "±", "approx": "≈", "ln": "ln",
          "lim": "lim", "sin": "sin", "cos": "cos", "tan": "tan", "log": "log", "exp": "exp", "in": "∈",
          "partial": "∂", "left": "", "right": "", "ldots": "…", "cdots": "…", "forall": "∀", "exists": "∃"}
_SUP = str.maketrans("0123456789+-n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ")
_SUB = str.maketrans("0123456789+-", "₀₁₂₃₄₅₆₇₈₉₊₋")


def _latex_text(tex):
    """LaTeX ('@' belgili) formulani oddiy o'qiladigan Unicode matnga aylantiradi (zaxira yo'l)."""
    import re as _re
    t = str(tex or "").strip().strip("$")
    t = _re.sub(r"@([A-Za-z]+)", r"\\\1", t).replace("@", "\\")

    def group(i):                       # {...} ni (ichki qavslar bilan) ajratadi
        if i < len(t) and t[i] == "{":
            d, j = 0, i
            while j < len(t):
                d += (t[j] == "{") - (t[j] == "}")
                j += 1
                if d == 0:
                    break
            return t[i + 1:j - 1], j
        return (t[i], i + 1) if i < len(t) else ("", i)

    def conv(src):
        nonlocal t
        old, t = t, src
        out, i = [], 0
        while i < len(t):
            c = t[i]
            if c == "\\":
                m = _re.match(r"\\([A-Za-z]+)", t[i:])
                if not m:
                    i += 2
                    continue
                name, i = m.group(1), i + m.end()
                if name in ("frac", "dfrac", "tfrac"):
                    n_, i = group(i)
                    d_, i = group(i)
                    n2, d2 = conv(n_), conv(d_)
                    out.append(f"({n2})/({d2})" if len(n2) > 1 or len(d2) > 1 else f"{n2}/{d2}")
                elif name == "sqrt":
                    r_, i = group(i)
                    out.append("√(" + conv(r_) + ")")
                else:
                    out.append(_GREEK.get(name, name))
            elif c in "^_":
                g, i = group(i + 1)
                g = conv(g)
                tbl = _SUP if c == "^" else _SUB
                ok = _re.fullmatch(r"[0-9+\-n]+" if c == "^" else r"[0-9+\-]+", g)
                out.append(g.translate(tbl) if ok else (c + (g if len(g) == 1 else "(" + g + ")")))
            elif c in "{}":
                i += 1
            else:
                out.append(c)
                i += 1
        t = old
        return "".join(out)

    return _re.sub(r"\s+", " ", conv(t)).strip()


def _formula_box(slide, rendered, left, top, width, height, card_fill, shadow=False, radius=0.07):
    """Formulalar kartochkasi: har bir formula alohida, markazda, kartochkaga sig'adigan o'lchamda."""
    if not rendered:
        return False
    if shadow:
        _card(slide, left, top, width, height, card_fill)
    else:
        _rect(slide, left, top, width, height, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=radius)
    n = len(rendered)
    pad_x, pad_y, gap = 0.35, 0.3, 0.3
    slot_w = width - 2 * pad_x
    slot_h = (height - 2 * pad_y - gap * (n - 1)) / n
    for i, (path, w_in, h_in) in enumerate(rendered):
        if path is None:      # matn ko'rinishidagi zaxira formula
            txt = str(w_in)
            size = 26 if len(txt) <= 22 else (22 if len(txt) <= 36 else 18)
            y0 = top + pad_y + i * (slot_h + gap)
            _textbox(slide, left + pad_x, y0, slot_w, slot_h, txt, size=size, bold=True, color="1B2A41",
                     align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, font="Cambria Math")
            continue
        scale = min(1.25, slot_w / w_in, slot_h / h_in)
        w, h = w_in * scale, h_in * scale
        x = left + (width - w) / 2
        y = top + pad_y + i * (slot_h + gap) + (slot_h - h) / 2
        try:
            slide.shapes.add_picture(path, Inches(x), Inches(y), Inches(w), Inches(h))
        except Exception:  # noqa: BLE001
            return False
    return True


def _chart_box(slide, ch, left, top, width, height, index, colors, text, muted, grid, card_fill,
               font="Calibri", shadow=True, radius=0.07):
    """Haqiqiy (tahrirlanadigan) PowerPoint diagrammasi: ustunli, chiziqli yoki doira. Har qanday dizayn uchun."""
    if shadow:
        _card(slide, left, top, width, height, card_fill)
    else:
        _rect(slide, left, top, width, height, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=radius)
    n_col = len(colors)
    title = ch["title"]
    if ch["unit"] and ch["unit"] not in title:
        title = (title + ", " if title else "") + ch["unit"]
    head_h = 0.0
    if title:
        head_h = 0.75
        _textbox(slide, left + 0.3, top + 0.12, width - 0.6, 0.6, title, size=15, bold=True,
                 color=text, anchor=MSO_ANCHOR.MIDDLE, font=font)
    labels = ch["labels"]
    if ch["type"] != "pie" and len(labels) > 4:
        labels = [(x if len(x) <= 14 else x[:13] + "\u2026") for x in labels]
    cd = CategoryChartData()
    cd.categories = labels
    cd.add_series(title or "1", ch["values"])
    kind = {"bar": XL_CHART_TYPE.COLUMN_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS,
            "pie": XL_CHART_TYPE.PIE}[ch["type"]]
    gf = slide.shapes.add_chart(kind, Inches(left + 0.2), Inches(top + 0.1 + head_h),
                                Inches(width - 0.4), Inches(height - 0.25 - head_h), cd)
    chart = gf.chart
    chart.font.size = Pt(12)
    chart.font.name = font
    chart.font.color.rgb = _c(text)
    chart.has_title = False
    whole = all(abs(v - round(v)) < 1e-9 for v in ch["values"])
    fmt = "#,##0" if whole else "#,##0.0"
    plot = chart.plots[0]
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.font.size = Pt(12)
    dl.font.bold = True
    series = plot.series[0]
    if ch["type"] == "pie":
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(12)
        chart.legend.font.color.rgb = _c(text)
        dl.show_percentage = True
        dl.show_value = False
        dl.number_format = "0%"
        dl.number_format_is_linked = False
        dl.position = XL_LABEL_POSITION.BEST_FIT
        dl.font.color.rgb = _c("FFFFFF")
        dl.font.size = Pt(13)
        for i in range(len(labels)):
            pt = series.points[i]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = _c(colors[(index + i) % n_col])
    else:
        chart.has_legend = False
        dl.number_format = fmt
        dl.number_format_is_linked = False
        va = chart.value_axis
        va.has_major_gridlines = True
        va.major_gridlines.format.line.color.rgb = _c(grid)
        va.format.line.fill.background()
        va.tick_labels.font.size = Pt(11)
        va.tick_labels.font.color.rgb = _c(muted)
        ca = chart.category_axis
        ca.tick_labels.font.size = Pt(12)
        ca.tick_labels.font.color.rgb = _c(text)
        ca.format.line.color.rgb = _c(muted)
        ca.has_major_gridlines = False
        if ch["type"] == "bar":
            plot.gap_width = 55
            dl.position = XL_LABEL_POSITION.OUTSIDE_END
            for i in range(len(labels)):
                pt = series.points[i]
                pt.format.fill.solid()
                pt.format.fill.fore_color.rgb = _c(colors[(index + i) % n_col])
        else:
            col = _c(colors[(index + 1) % n_col])
            dl.position = XL_LABEL_POSITION.ABOVE
            series.smooth = False
            series.format.line.color.rgb = col
            series.format.line.width = Pt(3.5)
            series.marker.style = XL_MARKER_STYLE.CIRCLE
            series.marker.size = 9
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = col
            series.marker.format.line.color.rgb = _c(card_fill)


def _chart_card(slide, ch, left, top, width, height, index):
    """Premium dizayn uchun diagramma kartochkasi."""
    _chart_box(slide, ch, left, top, width, height, index, P_COLORS, STYLES_CUR["text"], STYLES_CUR["muted"], "D3DEEE", "FFFFFF")


def _theme_palette(th):
    """Klassik dizaynlar uchun diagramma ranglari: dizayn aksenti birinchi."""
    second = th["head_bg"] if th["head_bg"].upper() != th["bg"].upper() else "3A6EA5"
    pal = [th["accent"], second, "4CAF50", "F7931E", "E5484D", "1B9AAA"]
    out = []
    for c in pal:
        if c.upper() not in [x.upper() for x in out]:
            out.append(c)
    return out


def _takeaway_strip(slide, th, text, y=5.95):
    """Klassik dizaynlar uchun: slaydning asosiy xabari pastdagi lentada."""
    x, w, h = 0.95, 11.4, 0.7
    _rect(slide, x, y, w, h, th["card_bg"], shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.2)
    _rect(slide, x, y + 0.1, 0.09, h - 0.2, th["accent"])
    size = 16 if len(text) <= 90 else 14
    _textbox(slide, x + 0.35, y, w - 0.55, h, text, size=size, bold=True, color=th["text"],
             anchor=MSO_ANCHOR.MIDDLE, font=th["font"])


def _p_body(prs, item, topic, number, index):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _gradient(slide, *P_BGS[index % len(P_BGS)])
    _decor_light(slide, index)
    _p_title(slide, item["title"], hint=" ".join(str(x) for x in item.get("bullets", [])))
    _rule(slide, 0.75, 1.3, P_COLORS[index % len(P_COLORS)])
    bullets = [b for b in item["bullets"] if str(b).strip()][:5]
    stats = _stat_list(item)
    chart = _valid_chart(item.get("chart"))
    forms = [] if chart else _render_formulas(_formula_list(item), "1B2A41")
    take = _plain(item.get("takeaway") or "").strip()
    if not (8 <= len(take) <= 170):
        take = ""
    has_img = bool(item.get("image")) and os.path.exists(item.get("image", ""))
    top = 1.6
    H = 4.2 if take else 5.0          # asosiy qism balandligi (pastda lenta uchun joy qoladi)

    lay = _panel_layout(index, premium=True, has_image=(has_img and not (chart or forms)))
    if chart or forms:
        # Diagramma yoki formulalar bor: matn bir tomonda, diagramma/formulalar ikkinchi tomonda (maket almashib turadi)
        gap = 0.23
        lay = "R" if lay == "OV" else lay
        cw_ = {"R": 5.45, "L": 5.45, "WL": 7.2, "WR": 7.2}[lay]
        text_w = 11.83 - cw_ - gap
        panel_left = lay in ("L", "WL")
        tx = 0.75 + (cw_ + gap if panel_left else 0)
        cx = 0.75 if panel_left else 0.75 + text_w + gap
        _card(slide, tx, top, text_w, H)
        size = _fit_size(bullets, text_w - 0.9, H - 0.55, 21)
        _rich_text(slide, tx + 0.45, top + 0.25, text_w - 0.9, H - 0.5, bullets, size=size, gap=10,
                   anchor=MSO_ANCHOR.MIDDLE)
        if chart:
            _chart_card(slide, chart, cx, top, cw_, H, index)
        else:
            _formula_box(slide, forms, cx, top, cw_, H, "FFFFFF", shadow=True)
    elif has_img:
        if lay == "OV":
            # katta rasm, ustida matn kartochkasi (qisman ustma-ust)
            img_w = 7.9
            ix = 12.58 - img_w
            pic = _round_picture(slide, item["image"], ix, top, img_w, H)
            text_w = 5.7
            _card(slide, 0.75, top + 0.35, text_w, H - 0.7)
            size = _fit_size(bullets, text_w - 0.9, H - 1.25, 20)
            _rich_text(slide, 1.2, top + 0.55, text_w - 0.9, H - 1.1, bullets, size=size, gap=11,
                       anchor=MSO_ANCHOR.MIDDLE)
            cap = item.get("image_caption", "")
            if cap and pic is not None:
                _textbox(slide, ix + 0.1, top + H + 0.02, img_w - 0.2, 0.3, cap if len(cap) <= 110 else cap[:108] + "\u2026",
                         size=10, color="5B6B82", align=PP_ALIGN.CENTER, font="Calibri")
        else:
            img_w = {"R": 4.7, "L": 4.7, "WL": 6.9, "WR": 6.9}[lay]
            text_w = 11.83 - img_w - 0.2
            img_left = lay in ("L", "WL")
            tx = 12.58 - text_w if img_left else 0.75
            ix = 0.75 if img_left else 12.58 - img_w
            _card(slide, tx, top, text_w, H)
            size = _fit_size(bullets, text_w - 0.9, H - 0.55, 22 if text_w > 5.5 else 19)
            _rich_text(slide, tx + 0.45, top + 0.25, text_w - 0.9, H - 0.5, bullets, size=size, gap=12,
                       anchor=MSO_ANCHOR.MIDDLE)
            pic = _round_picture(slide, item["image"], ix, top, img_w, H - 0.9)
            cap = item.get("image_caption", "")
            if cap and pic is not None and not stats:
                _textbox(slide, ix, top + H - 0.8, img_w, 0.7, cap if len(cap) <= 110 else cap[:108] + "\u2026",
                         size=11, color="5B6B82", align=PP_ALIGN.CENTER, font="Calibri")
            if stats:
                n = len(stats)
                bw = min(2.3, (img_w + 0.2) / n)
                for k, st in enumerate(stats):
                    _bubble(slide, ix + k * (bw - 0.05), top + H - 1.45, bw + 0.15, 1.45, st["value"], st["label"],
                            P_COLORS[(index + k) % 5])
    elif stats:
        _card(slide, 0.75, top, 7.7, H)
        size = _fit_size(bullets, 6.9, H - 0.55, 22)
        _rich_text(slide, 1.2, top + 0.25, 6.9, H - 0.5, bullets, size=size, gap=12, anchor=MSO_ANCHOR.MIDDLE)
        n = len(stats)
        bh = min(1.55, (H - 0.1) / n - 0.1)
        step = (H - bh - 0.1) / max(1, n - 1) if n > 1 else 0
        xs = [9.0, 9.7, 8.9]
        for k, st in enumerate(stats):
            _bubble(slide, xs[k], top + 0.1 + k * step if n > 1 else top + (H - bh) / 2, 3.5, bh,
                    st["value"], st["label"], P_COLORS[(index + k) % 5])
    elif _plain_variant(index, len(bullets)) != 0:
        v = _plain_variant(index, len(bullets))
        fn = {1: _v_columns, 2: _v_timeline, 4: _v_zigzag, 5: _v_grid, 6: _v_chevron, 7: _v_bignum}.get(v)
        if fn:
            fn(slide, bullets, 0.75, top, 11.83, H, P_COLORS, "FFFFFF", "1B2A41", "Calibri", True, index)
        else:
            _v_panel(slide, bullets, 0.75, top, 11.83, H, P_COLORS, "FFFFFF", "1B2A41", "Calibri", True, index,
                     panel_title=item["title"], panel_text=take or item["title"], number="%02d" % (index + 1))
            take = ""
    else:
        # kartochkalar to'ri (2 ustun); toq sonda oxirgisi butun kenglikka cho'ziladi
        cols = 2 if len(bullets) > 1 else 1
        rows = (len(bullets) + cols - 1) // cols
        gap = 0.25
        cw = (11.83 - gap * (cols - 1)) / cols
        ch = min(2.4, (H - gap * (rows - 1)) / rows)
        for i, text in enumerate(bullets):
            cxp = 0.75 + (i % cols) * (cw + gap)
            cyp = top + (i // cols) * (ch + gap)
            w_i = cw
            if cols == 2 and i == len(bullets) - 1 and len(bullets) % 2 == 1:
                w_i = 11.83
            _card(slide, cxp, cyp, w_i, ch)
            d = 0.5
            c = _rect(slide, cxp + 0.25, cyp + (ch - d) / 2, d, d, P_COLORS[(index + i) % 5], shape=MARK)
            tf = c.text_frame
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            pr = tf.paragraphs[0]
            pr.alignment = PP_ALIGN.CENTER
            rn = pr.add_run()
            rn.text = str(i + 1)
            rn.font.bold = True
            rn.font.size = Pt(14)
            rn.font.name = "Calibri"
            rn.font.color.rgb = _c("FFFFFF")
            tsize = _fit_size([text], w_i - 1.2, ch - 0.4, 20, 12, gap_pt=0)
            _rich_text(slide, cxp + 0.95, cyp + 0.2, w_i - 1.2, ch - 0.4, [text], size=tsize, gap=0,
                       anchor=MSO_ANCHOR.MIDDLE)
    if take:
        _takeaway_bar(slide, take, top + H + 0.2)
    _set_notes(slide, item)
    _p_footer(slide, topic, number)


def _p_conclusion(prs, data, topic, lang, number):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _gradient(slide, *P_DARK, angle=330)
    _dark_decor(slide)
    _p_title(slide, i18n.t(lang, "conclusion"), dark=True)
    items = [x for x in data["conclusion"] if str(x).strip()][:6]
    cols = 2 if len(items) > 1 else 1
    rows = (len(items) + cols - 1) // cols
    gap = 0.25
    cw = (11.83 - gap * (cols - 1)) / cols
    ch = min(2.3, (5.0 - gap * (rows - 1)) / rows)
    for i, text in enumerate(items):
        cx = 0.75 + (i % cols) * (cw + gap)
        cy = 1.6 + (i // cols) * (ch + gap)
        _card(slide, cx, cy, cw, ch, "FFFFFF", alpha=10, shadow=False)
        d = 0.62
        c = _rect(slide, cx + 0.3, cy + (ch - d) / 2, d, d, P_COLORS[i % 5], shape=MARK)
        tf = c.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        pr = tf.paragraphs[0]
        pr.alignment = PP_ALIGN.CENTER
        rn = pr.add_run()
        rn.text = str(i + 1)
        rn.font.bold = True
        rn.font.size = Pt(17)
        rn.font.name = "Calibri"
        rn.font.color.rgb = _c("FFFFFF")
        _textbox(slide, cx + 1.2, cy + 0.1, cw - 1.5, ch - 0.2, _plain(text),
                 size=15 if len(str(text)) < 170 else 13, color="FFFFFF", anchor=MSO_ANCHOR.MIDDLE,
                 spacing=1.1, font="Calibri")
    _p_footer(slide, topic, number, dark=True)


def _p_references(prs, data, topic, lang, number):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _gradient(slide, *P_LIGHT)
    _decor_light(slide, 2)
    _p_title(slide, i18n.t(lang, "references"))
    refs = data.get("references", [])
    _card(slide, 0.75, 1.6, 11.83, min(5.0, 1.0 + 0.62 * max(1, len(refs))))
    box = slide.shapes.add_textbox(Inches(1.15), Inches(1.95), Inches(11.0), Inches(4.4))
    tf = box.text_frame
    tf.word_wrap = True
    for i, ref in enumerate(refs, start=1):
        p = tf.paragraphs[0] if i == 1 else tf.add_paragraph()
        p.line_spacing = 1.1
        p.space_after = Pt(9)
        r1 = p.add_run()
        r1.text = f"{i}.  "
        r1.font.bold = True
        r1.font.size = Pt(14)
        r1.font.name = "Calibri"
        r1.font.color.rgb = _c("2F6BC2")
        r2 = p.add_run()
        r2.text = str(ref)
        r2.font.size = Pt(14)
        r2.font.name = "Calibri"
        r2.font.color.rgb = _c("1B2A41")
    _p_footer(slide, topic, number)


def _p_closing(prs, lang):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _gradient(slide, *P_DARK, angle=330)
    _dark_decor(slide, closing=True)
    _textbox(slide, 0.9, 2.8, 11.5, 1.2, i18n.t(lang, "thanks"), size=44, bold=True, color="FFFFFF",
             align=PP_ALIGN.CENTER, font=P_HEAD_FONT)
    _rect(slide, 6.17, 4.15, 1.0, 0.07, "F7931E") if P_RULE in ("bar", "thin") else _rule(slide, 5.8, 4.15, "F7931E")
    _textbox(slide, 0.9, 4.45, 11.5, 0.6, i18n.t(lang, "thanks_sub"), size=16, color="BFD0EA",
             align=PP_ALIGN.CENTER, font="Calibri")


def _create_premium_raw(data, out_dir, stamp, th):
    lang = data.get("lang", "uz")
    work_title = i18n.kind_title(lang, data.get("kind") or "prezentatsiya")
    topic = data["topic"]
    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W)
    prs.slide_height = Inches(SLIDE_H)

    _p_title_slide(prs, data, work_title, lang)
    number = 2
    _p_plan(prs, data, topic, lang, number)
    number += 1
    k = 0
    for item in data["slides"]:
        if not [b for b in (item.get("bullets") or []) if str(b).strip()]:
            continue
        _p_body(prs, item, topic, number, k)
        number += 1
        k += 1
    _p_conclusion(prs, data, topic, lang, number)
    number += 1
    _p_references(prs, data, topic, lang, number)
    _p_closing(prs, lang)

    os.makedirs(out_dir, exist_ok=True)
    fname = f"{work_title.replace(' ', '_')}_{_safe_filename(topic)}_{stamp}.pptx".replace("__", "_")
    path = os.path.join(out_dir, fname)
    _restyle(prs, STYLES_CUR)
    _restyle(prs, STYLES_CUR)
    prs.save(path)
    return path


STYLES_CUR = dict(STYLES["premium"])


def _restyle(prs, st):
    """Asosiy (premium) ranglar va shrift o'rniga dizayn ranglari/shriftini qo'yadi."""
    mp = {"1B2A41": st["text"], "0B2447": st["title"], "2F6BC2": st["lead"], "BFD0EA": st["sub"],
          "5B6B82": st["muted"], "F7931E": st["colors"][0]}
    for slide in prs.slides:
        for el in slide._element.iter():
            tag = el.tag
            if tag == qn("a:srgbClr"):
                v = (el.get("val") or "").upper()
                if v in mp:
                    el.set("val", mp[v])
            elif tag in (qn("a:latin"), qn("a:cs"), qn("a:ea")):
                if el.get("typeface") == "Calibri":
                    el.set("typeface", st["body"])


def _create_premium(data, out_dir, stamp, th):
    key = th.get("style") or "premium"
    with _PREM_LOCK:
        st = _apply_style(key)
        STYLES_CUR.clear()
        STYLES_CUR.update(st)
        try:
            return _create_premium_raw(data, out_dir, stamp, th)
        finally:
            _apply_style("premium")


# ---------------------------------------------------------------------------
# Rasmsiz slaydlar uchun xilma-xil maketlar (ustunlar, vaqt chizig'i, rangli panel + qatorlar)
# ---------------------------------------------------------------------------
def _split_lead(raw):
    """«Kalit ibora. Izoh» -> (kalit, izoh)."""
    text = _plain(raw)
    m = re.match(r"^(.{3,48}?)[.:]\s+(\S.*)$", text)
    if m and len(m.group(2)) > 8:
        return m.group(1).strip(), m.group(2).strip()
    return "", text


def _num_circle(slide, x, y, d, color, label, font="Calibri", size=14, fg="FFFFFF"):
    c = _rect(slide, x, y, d, d, color, shape=MARK)
    tf = c.text_frame
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    pr = tf.paragraphs[0]
    pr.alignment = PP_ALIGN.CENTER
    r = pr.add_run()
    r.text = label
    r.font.bold = True
    r.font.size = Pt(size)
    r.font.name = font
    r.font.color.rgb = _c(fg)
    return c


def _fit_pt(text, width_in, height_in, mx, mn=11):
    """Matn berilgan katakka sig'adigan eng katta shrift (taxminiy)."""
    for s in range(mx, mn - 1, -1):
        cpl = max(8, int(width_in * 72 / (s * 0.52)))
        lines = sum(max(1, -(-len(p) // cpl)) for p in str(text).split("\n"))
        if lines * s * 1.25 / 72 <= height_in:
            return s
    return mn


def _lead_rest(slide, x, y, w, h, lead, rest, color, text, font, lead_max=19, rest_max=16, split=0.34):
    """Kalit ibora (qalin, rangli) va izoh - bitta katak ichida."""
    if lead:
        lh = h * split
        ls = _fit_pt(lead, w, lh, lead_max, 12)
        _textbox(slide, x, y, w, lh, lead, size=ls, bold=True, color=color, anchor=MSO_ANCHOR.BOTTOM, font=font)
        ry, rh = y + lh + 0.08, h - lh - 0.08
    else:
        ry, rh = y, h
    rs = _fit_pt(rest, w, rh, rest_max, 11)
    _textbox(slide, x, ry, w, rh, rest, size=rs, color=text, anchor=MSO_ANCHOR.TOP if lead else MSO_ANCHOR.MIDDLE,
             spacing=1.05, font=font)


def _v_columns(slide, bullets, x, y, w, h, pal, card_fill, text, font, shadow=True, offset=0):
    """Yonma-yon ustunlar: yuqorida rangli chiziq, raqam, kalit ibora, izoh."""
    n = len(bullets)
    gap = 0.22
    cw = (w - gap * (n - 1)) / n
    for i, b in enumerate(bullets):
        col = pal[(offset + i) % len(pal)]
        cx = x + i * (cw + gap)
        (_card(slide, cx, y, cw, h, card_fill) if shadow else
         _rect(slide, cx, y, cw, h, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05))
        _rect(slide, cx + 0.2, y, cw - 0.4, 0.09, col)
        _num_circle(slide, cx + 0.25, y + 0.3, 0.5, col, "%02d" % (i + 1), font)
        lead, rest = _split_lead(b)
        _lead_rest(slide, cx + 0.25, y + 0.95, cw - 0.5, h - 1.15, lead, rest, col, text, font,
                   lead_max=19, rest_max=16, split=0.28)


def _v_timeline(slide, bullets, x, y, w, h, pal, card_fill, text, font, shadow=True, offset=0):
    """Vaqt chizig'i: gorizontal chiziq, ustida raqamli doiralar, ostida kartochkalar."""
    n = len(bullets)
    gap = 0.2
    cw = (w - gap * (n - 1)) / n
    line_y = y + 0.4
    _rect(slide, x + cw / 2, line_y - 0.03, w - cw, 0.06, pal[offset % len(pal)], alpha_pct=45)
    for i, b in enumerate(bullets):
        col = pal[(offset + i) % len(pal)]
        cx = x + i * (cw + gap)
        _num_circle(slide, cx + cw / 2 - 0.4, line_y - 0.4, 0.8, col, str(i + 1), font, size=20)
        cy = y + 1.05
        ch = h - 1.05
        (_card(slide, cx, cy, cw, ch, card_fill) if shadow else
         _rect(slide, cx, cy, cw, ch, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05))
        lead, rest = _split_lead(b)
        _lead_rest(slide, cx + 0.22, cy + 0.15, cw - 0.44, ch - 0.3, lead, rest, col, text, font,
                   lead_max=18, rest_max=15, split=0.3)


def _v_panel(slide, bullets, x, y, w, h, pal, card_fill, text, font, shadow=True, offset=0,
             panel_title="", panel_text="", number=""):
    """Chapda rangli katta panel (raqam + asosiy xabar), o'ngda rangli chiziqli qatorlar."""
    pw = 3.7
    col = pal[offset % len(pal)]
    lum = sum(int(col[i:i + 2], 16) * k for i, k in ((0, .299), (2, .587), (4, .114)))
    fg = "FFFFFF" if lum < 175 else "10213A"      # och rangli panelda to'q matn
    p = _rect(slide, x, y, pw, h, col, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    _rect(slide, x + pw - 1.2, y + h - 1.2, 1.9, 1.9, "FFFFFF", alpha_pct=12, shape=MSO_SHAPE.OVAL)
    _textbox(slide, x + 0.35, y + 0.25, pw - 0.7, 1.1, number, size=54, bold=True, color=fg, font=font,
             anchor=MSO_ANCHOR.MIDDLE)
    msg = panel_text or panel_title
    ms = _fit_pt(msg, pw - 0.7, h - 2.0, 24, 14)
    _textbox(slide, x + 0.35, y + 1.5, pw - 0.7, h - 1.8, msg, size=ms, bold=True, color=fg, font=font,
             spacing=1.05)
    n = len(bullets)
    gap = 0.18
    rx = x + pw + 0.3
    rw = w - pw - 0.3
    rh = (h - gap * (n - 1)) / n
    for i, b in enumerate(bullets):
        ry = y + i * (rh + gap)
        c2 = pal[(offset + i + 1) % len(pal)]
        (_card(slide, rx, ry, rw, rh, card_fill) if shadow else
         _rect(slide, rx, ry, rw, rh, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08))
        _rect(slide, rx, ry + 0.1, 0.11, rh - 0.2, c2)
        lead, rest = _split_lead(b)
        full = f"{lead}. {rest}" if lead else rest
        sz = _fit_pt(full, rw - 0.6, rh - 0.2, 18, 12)
        if lead:
            box = _rich_text(slide, rx + 0.4, ry + 0.1, rw - 0.6, rh - 0.2, [full], size=sz, color=text,
                             lead_color=c2, gap=0, font=font, anchor=MSO_ANCHOR.MIDDLE)
        else:
            _textbox(slide, rx + 0.4, ry + 0.1, rw - 0.6, rh - 0.2, full, size=sz, color=text,
                     anchor=MSO_ANCHOR.MIDDLE, font=font)


def _plain_variant(index, n):
    """Rasmsiz slayd maketi: 0 standart, 1 ustunlar, 2 vaqt chizig'i, 3 rangli panel, 4 zigzag, 5 to'r (2x2)."""
    if n < 2:
        return 0
    seed = getattr(_TL, "seed", 0)
    opts = {2: (3, 4, 7), 3: (1, 2, 3, 4, 6, 7), 4: (1, 2, 3, 4, 5, 6, 7), 5: (3, 4, 7)}.get(n, (3,))
    return opts[(index + seed) % len(opts)]


def _v_zigzag(slide, bullets, x, y, w, h, pal, card_fill, text, font, shadow=True, offset=0):
    """Zigzag: kartochkalar navbat bilan chapga va o'ngga tekislanadi, raqam tashqi chetda."""
    n = len(bullets)
    gap = 0.16
    rh = (h - gap * (n - 1)) / n
    cw = w * 0.82
    for i, b in enumerate(bullets):
        col = pal[(offset + i) % len(pal)]
        left = (i % 2 == 0)
        cx = x if left else x + w - cw
        cy = y + i * (rh + gap)
        (_card(slide, cx, cy, cw, rh, card_fill) if shadow else
         _rect(slide, cx, cy, cw, rh, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08))
        d = min(0.64, rh - 0.2)
        nx = cx + 0.22 if left else cx + cw - 0.22 - d
        _num_circle(slide, nx, cy + (rh - d) / 2, d, col, "%02d" % (i + 1), font, size=14)
        tx = cx + 0.22 + d + 0.25 if left else cx + 0.3
        tw = cw - d - 0.8
        lead, rest = _split_lead(b)
        full = f"{lead}. {rest}" if lead else rest
        sz = _fit_pt(full, tw, rh - 0.16, 18, 12)
        if lead:
            _rich_text(slide, tx, cy + 0.08, tw, rh - 0.16, [full], size=sz, color=text, lead_color=col,
                       gap=0, font=font, anchor=MSO_ANCHOR.MIDDLE)
        else:
            _textbox(slide, tx, cy + 0.08, tw, rh - 0.16, full, size=sz, color=text,
                     anchor=MSO_ANCHOR.MIDDLE, font=font)
        # qarama-qarshi tomonda yengil rangli aksent
        ax = cx + cw + 0.18 if left else x
        _rect(slide, ax, cy + rh * 0.3, (x + w - ax - 0.05) if left else (cx - x - 0.18), 0.06, col, alpha_pct=40)


def _v_grid(slide, bullets, x, y, w, h, pal, card_fill, text, font, shadow=True, offset=0):
    """2 ustunli to'r: katta yengil raqam + kalit ibora + izoh."""
    n = len(bullets)
    cols = 2 if n > 1 else 1
    rows = (n + cols - 1) // cols
    gap = 0.22
    cw = (w - gap * (cols - 1)) / cols
    ch = (h - gap * (rows - 1)) / rows
    for i, b in enumerate(bullets):
        col = pal[(offset + i) % len(pal)]
        r_, c_ = divmod(i, cols)
        wi = w if (n % 2 == 1 and i == n - 1) else cw
        cx = x + c_ * (cw + gap)
        cy = y + r_ * (ch + gap)
        (_card(slide, cx, cy, wi, ch, card_fill) if shadow else
         _rect(slide, cx, cy, wi, ch, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06))
        _rect(slide, cx, cy + 0.15, 0.1, ch - 0.3, col)
        _textbox(slide, cx + 0.3, cy + 0.08, 1.3, 0.8, "%02d" % (i + 1), size=34, bold=True, color=col, font=font,
                 anchor=MSO_ANCHOR.MIDDLE)
        lead, rest = _split_lead(b)
        _lead_rest(slide, cx + 1.55, cy + 0.15, wi - 1.85, ch - 0.3, lead, rest, col, text, font,
                   lead_max=18, rest_max=15, split=0.32)


def _v_chevron(slide, bullets, x, y, w, h, pal, card_fill, text, font, shadow=True, offset=0):
    """Jarayon: tepada chevron (o'q) shaklidagi bosqichlar, pastda izohlar."""
    n = len(bullets)
    gap = 0.12
    cw = (w - gap * (n - 1)) / n
    for i, b in enumerate(bullets):
        col = pal[(offset + i) % len(pal)]
        cx = x + i * (cw + gap)
        ch_ = _rect(slide, cx, y, cw + 0.18, 0.8, col, shape=MSO_SHAPE.CHEVRON if i else MSO_SHAPE.PENTAGON)
        _textbox(slide, cx + 0.3, y, cw - 0.4, 0.8, "%02d" % (i + 1), size=24, bold=True, color="FFFFFF",
                 align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, font=font)
        cy = y + 1.0
        chh = h - 1.0
        (_card(slide, cx, cy, cw, chh, card_fill) if shadow else
         _rect(slide, cx, cy, cw, chh, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05))
        lead, rest = _split_lead(b)
        _lead_rest(slide, cx + 0.2, cy + 0.15, cw - 0.4, chh - 0.3, lead, rest, col, text, font,
                   lead_max=18, rest_max=15, split=0.3)


def _v_bignum(slide, bullets, x, y, w, h, pal, card_fill, text, font, shadow=True, offset=0):
    """Katta raqamli ro'yxat: chapda yirik raqam, o'ngda matn, qatorlar orasida chiziq."""
    n = len(bullets)
    rh = h / n
    for i, b in enumerate(bullets):
        col = pal[(offset + i) % len(pal)]
        cy = y + i * rh
        _textbox(slide, x, cy, 1.7, rh, "%d" % (i + 1), size=min(54, int(rh * 52)), bold=True, color=col, font=font,
                 anchor=MSO_ANCHOR.MIDDLE, align=PP_ALIGN.CENTER)
        _rect(slide, x + 1.75, cy + rh * 0.15, 0.05, rh * 0.7, col)
        lead, rest = _split_lead(b)
        _lead_rest(slide, x + 2.05, cy + 0.04, w - 2.1, rh - 0.08, lead, rest, col, text, font,
                   lead_max=19, rest_max=16, split=0.34)
        if i < n - 1:
            _rect(slide, x + 2.05, cy + rh - 0.01, w - 2.1, 0.012, col, alpha_pct=35)
