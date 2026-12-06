# -*- coding: utf-8 -*-
"""
PowerPoint (.pptx) prezentatsiyasini yaratish moduli.

16:9 format. 8 ta tayyor dizayn (shablon) mavjud: THEMES. Foydalanuvchi botda dizaynni
oldindan ko'rib tanlaydi; tanlov data["theme"] orqali keladi.
"""

import copy
import os
import re
import shutil
import tempfile
import threading

from lxml import etree
import i18n
from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE, XL_TICK_LABEL_POSITION
from pptx.enum.dml import MSO_LINE
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE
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

try:  # hisoblab chiziladigan matematik grafiklar
    import plot_img as _plot_mod
except Exception:  # noqa: BLE001
    _plot_mod = None

_TL = threading.local()  # har bir so'rov uchun formulalar vaqtinchalik papkasi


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


_CYR = {"\u0430": "a", "\u0431": "b", "\u0432": "v", "\u0433": "g", "\u0434": "d", "\u0435": "e", "\u0451": "yo",
        "\u0436": "j", "\u0437": "z", "\u0438": "i", "\u0439": "y", "\u043a": "k", "\u043b": "l", "\u043c": "m",
        "\u043d": "n", "\u043e": "o", "\u043f": "p", "\u0440": "r", "\u0441": "s", "\u0442": "t", "\u0443": "u",
        "\u0444": "f", "\u0445": "x", "\u0446": "ts", "\u0447": "ch", "\u0448": "sh", "\u0449": "sh", "\u044a": "'",
        "\u044b": "i", "\u044c": "", "\u044d": "e", "\u044e": "yu", "\u044f": "ya", "\u045e": "o'", "\u049b": "q",
        "\u0493": "g'", "\u04b3": "h"}
_WORD = re.compile("[A-Za-z\u0400-\u04FF][A-Za-z\u0400-\u04FF'\u2019\u02bb]*")


def _fix_mixed_script(text):
    """Bir so'z ichida lotin va kirill harflari aralashib qolsa («tележка», «Ramа»), kirillni lotinga o'giradi."""
    def fix(m):
        w = m.group(0)
        if not (re.search("[A-Za-z]", w) and re.search("[\u0400-\u04FF]", w)):
            return w
        out = []
        for ch in w:
            low = ch.lower()
            if low in _CYR:
                t = _CYR[low]
                out.append(t.capitalize() if ch != low and t else t)
            else:
                out.append(ch)
        return "".join(out)
    return _WORD.sub(fix, text)


def _plain(text):
    """Slaydda formulalar oddiy matn ko'rinishida."""
    out = None
    if _omml is not None:
        try:
            out = _omml.strip_math(text)
        except Exception:  # noqa: BLE001
            out = None
    if out is None:
        out = str(text).replace("$$", "")
    return _fix_mixed_script(str(out).replace("\u0131", "i").replace("\u0130", "I"))   # o'zbek lotin yozuvida «ı» yo'q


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


def _rect(slide, left, top, width, height, color_hex, alpha_pct=None,
          shape=MSO_SHAPE.RECTANGLE, radius=None):
    s = slide.shapes.add_shape(shape, Inches(left), Inches(top), Inches(width), Inches(height))
    if alpha_pct is None:
        _solid(s, color_hex)
    else:
        _alpha(s, color_hex, alpha_pct)
    if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    s.shadow.inherit = False
    return s


_LEAD = re.compile(r"^([^.:!?]{2,38}[.:])\s+(\S.*)$")   # «Kalit ibora. Izoh...»


def _textbox(slide, left, top, width, height, text, size=18, bold=False,
             color="FFFFFF", align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP,
             spacing=1.0, italic=False, font="Arial", lead=False):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    for idx, line in enumerate(str(text).split("\n")):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = spacing
        m = _LEAD.match(line) if lead else None
        pieces = [(m.group(1) + " ", True), (m.group(2), bold)] if m and len(m.group(1).split()) <= 5 else [(line, bold)]
        for txt, is_bold in pieces:
            run = p.add_run()
            run.text = txt
            f = run.font
            f.name = font
            f.size = Pt(size)
            f.bold = is_bold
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
# Sarlavha, pastki qism
# ---------------------------------------------------------------------------
def _header(slide, th, title, size=26):
    style = th["header"]
    font = th["font"]
    if len(title) >= 55:
        size = min(size, 22)
    if style == "band":
        _rect(slide, 0, 0, SLIDE_W, 1.15, th["head_bg"])
        _rect(slide, 0.62, 0.32, 0.09, 0.52, th["accent"])
        _textbox(slide, 0.9, 0.24, 11.6, 0.75, title, size=size, bold=True,
                 color=th["head_text"], anchor=MSO_ANCHOR.MIDDLE, font=font)
    elif style == "underline":
        _textbox(slide, 0.95, 0.3, 11.4, 0.8, title, size=size + 2, bold=True,
                 color=th["head_text"], anchor=MSO_ANCHOR.MIDDLE, font=font)
        _rect(slide, 0.95, 1.2, 1.5, 0.07, th["accent"])
        _rect(slide, 2.45, 1.2 + 0.03, 9.9, 0.012, th["line"])
    else:  # side
        _rect(slide, 0, 0, 0.32, SLIDE_H, th["head_bg"])
        _rect(slide, 0.32, 0, 0.1, 1.5, th["accent"])
        _textbox(slide, 0.95, 0.3, 11.4, 0.8, title, size=size + 2, bold=True,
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
        line = _plain(item)
        m = _LEAD.match(line)
        pieces = [(m.group(1) + " ", True), (m.group(2), False)] if m and len(m.group(1).split()) <= 5 else [(line, False)]
        for txt, is_bold in pieces:
            run = p.add_run()
            run.text = txt
            f = run.font
            f.name = th["font"]
            f.size = Pt(size)
            f.bold = is_bold
            f.color.rgb = _c(th["text"])
    return box


def _cards(slide, th, items, left=0.95, top=1.65, width=11.4, height=5.0, numbers=True):
    """Har bir punkt - rangli kartochka, chapda raqamli doira."""
    n = max(1, len(items))
    gap = 0.16
    card_h = min(1.0, (height - gap * (n - 1)) / n)
    size = 18 if card_h >= 0.8 else 16
    if width < 8:
        size -= 2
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
                 size=size, color=th["text"], anchor=MSO_ANCHOR.MIDDLE, spacing=1.05, font=th["font"], lead=True)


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
def create_presentation(data, out_dir, stamp="", theme=None):
    """Tayyor tuzilma asosida .pptx yaratadi va fayl yo'lini qaytaradi."""
    _TL.fx_dir = tempfile.mkdtemp(prefix="fx_")
    try:
        return _create_presentation(data, out_dir, stamp, theme)
    finally:
        shutil.rmtree(_TL.fx_dir, ignore_errors=True)
        _TL.fx_dir = None


def _create_presentation(data, out_dir, stamp="", theme=None):
    th = get_theme(theme or data.get("theme"))
    if th.get("engine") == "premium":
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

    def new_slide(title):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        _background(s, th["bg"])
        _header(s, th, title)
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
        slide = new_slide(item["title"])
        take = _plain(item.get("takeaway") or "").strip()
        if not (8 <= len(take) <= 170):
            take = ""
        ph = 3.7 if take else 4.55            # o'ng panel (rasm / diagramma / formulalar) balandligi
        chart = _valid_chart(item.get("chart"))
        side = None if chart else _prepare_side(item, 5.4, ph, th["text"], th["muted"], th["line"], _theme_palette(th))
        placed = False
        if chart:
            _chart_box(slide, chart, 7.1, 1.7, 5.4, ph, 0, _theme_palette(th), th["text"], th["muted"],
                       th["line"], th["card_bg"], font=th["font"], shadow=False, radius=0.06)
            placed = True
        elif side:
            _draw_side(slide, side, 7.1, 1.7, th["card_bg"], False, 0.06, th["text"], th["font"])
            placed = True
        if not placed and item.get("image") and os.path.exists(item.get("image", "")):
            placed = _picture(slide, th, item["image"], item.get("image_caption", ""), max_h=ph)
        if not placed:
            dia = _valid_diagram(item.get("diagram"))
            if dia:
                _draw_diagram(slide, dia, 7.1, 1.7, 5.4, ph, th["card_bg"], False, 0.06, _theme_palette(th),
                              th["text"], th["font"])
                placed = True
        if placed:
            if th["cards"]:
                _cards(slide, th, bullets[:5], left=0.95, top=1.7, width=5.85,
                       height=4.0 if take else 4.9, numbers=False)
            else:
                base = 18 if len(bullets) <= 4 else 16
                _bullets(slide, th, bullets, left=0.95, top=1.75, width=5.85,
                         size=base - (2 if take else 0), gap=10)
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
    _mathify_all(prs)
    prs.save(path)
    return path


# ===========================================================================
# PREMIUM dizayn: gradient fon, oq kartochkalar, ko'rsatkich "bulutlari", yumaloq rasmlar
# ===========================================================================
P_COLORS = ["F7931E", "1B9AAA", "3A6EA5", "4CAF50", "E5484D"]
P_LIGHT = ("EEF4FC", "C9DBF2")
P_DARK = ("0A1F44", "1C4E9A")
P_HEAD_FONT = "Georgia"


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


def _card(slide, left, top, width, height, color="FFFFFF", radius=0.07, alpha=None, shadow=True):
    s = _rect(slide, left, top, width, height, color, alpha_pct=alpha,
              shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=radius)
    if shadow and alpha is None:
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
    shp = slide.shapes.add_shape(MSO_SHAPE.CLOUD, Inches(left), Inches(top), Inches(width), Inches(height))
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


def _p_title(slide, text, dark=False):
    size = 30 if len(text) <= 38 else (26 if len(text) <= 60 else 22)
    _textbox(slide, 0.75, 0.38, 11.8, 0.95, text, size=size, bold=True,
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
    _rect(slide, 8.8, -1.8, 6.4, 6.4, "FFFFFF", alpha_pct=5, shape=MSO_SHAPE.OVAL)
    _rect(slide, -2.0, 4.8, 5.2, 5.2, "FFFFFF", alpha_pct=4, shape=MSO_SHAPE.OVAL)
    tsize = 38 if len(topic) <= 50 else (32 if len(topic) <= 85 else 27)
    stats = _highlights(data)
    width = 7.6 if stats else 10.5
    _textbox(slide, 0.85, 0.95, width, 0.4, work_title, size=14, bold=True, color="F7931E", font="Calibri")
    _textbox(slide, 0.85, 1.5, width, 3.1, topic, size=tsize, bold=True, color="FFFFFF",
             anchor=MSO_ANCHOR.TOP, spacing=1.08, font=P_HEAD_FONT)
    badge_bits = [b for b in (info.get("fish"), info.get("guruh")) if b]
    badge = "  ·  ".join(badge_bits) or f"{info.get('yil') or '2026'}"
    bw = min(7.2, 0.9 + 0.12 * len(badge))
    b = _rect(slide, 0.85, 4.9, bw, 0.5, "F7931E", shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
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
    # pastki rangli chiziq
    seg = SLIDE_W / len(P_COLORS)
    for k, col in enumerate(P_COLORS):
        _rect(slide, k * seg, 7.3, seg, 0.2, col)
    return slide


def _p_plan(prs, data, topic, lang, number):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _gradient(slide, *P_LIGHT)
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
        c = _rect(slide, 0.75 + 0.25, y + (row_h - d) / 2, d, d, P_COLORS[i % 5], shape=MSO_SHAPE.OVAL)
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
    badge = _rect(slide, 0.75 + 0.22, top + (h - d) / 2, d, d, "F7931E", shape=MSO_SHAPE.OVAL)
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
    if _fx is None or not forms or not fx_dir:
        return []
    out = []
    for f in forms:
        r = _fx.render(f, color=color, out_dir=fx_dir)
        if r:
            out.append(r)
    return out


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
    _chart_box(slide, ch, left, top, width, height, index, P_COLORS, "1B2A41", "5B6B82", "D3DEEE", "FFFFFF")


def _theme_palette(th):
    """Klassik dizaynlar uchun diagramma ranglari: dizayn aksenti birinchi."""
    second = th["head_bg"] if th["head_bg"].upper() != th["bg"].upper() else "3A6EA5"
    pal = [th["accent"], second, "4CAF50", "F7931E", "E5484D", "1B9AAA"]
    out = []
    for c in pal:
        if c.upper() not in [x.upper() for x in out]:
            out.append(c)
    return out


def _prepare_side(item, w, h, text_hex, muted, grid, palette):
    """O'ng panel mazmunini tayyorlaydi: formulalar (aniq shaklda) va/yoki HISOBLANGAN grafik.
    Hech narsa bo'lmasa None. Formula rasmga aylanmasa, o'qiladigan matn ko'rinishida chiqadi."""
    fx_dir = getattr(_TL, "fx_dir", None)
    forms = []
    for f in _formula_list(item):
        r = _render_formulas([f], text_hex)
        if r:
            forms.append(("img",) + tuple(r[0]))
        elif _fx is not None:
            t = _fx.to_text(f)
            if t:
                forms.append(("txt", t))
    plot = None
    spec = item.get("plot")
    if spec and _plot_mod is not None:
        plot = _plot_mod.validate(spec)
        if plot:
            forms = forms[:1]
    if not forms and not plot:
        return None
    return {"forms": forms, "plot": plot, "w": w, "h": h, "palette": palette, "muted": muted, "grid": grid}


def _native_plot(slide, spec, left, top, w, h, colors, text, muted, grid, font):
    """Hisoblangan grafik: PowerPoint'ning o'z (tahrirlanadigan) XY diagrammasi. Tashqi kutubxona kerak emas."""
    d = _plot_mod.data(spec)
    title = spec.get("title") or ""
    head = 0.0
    if title:
        head = 0.55
        _textbox(slide, left + 0.1, top, w - 0.2, head, title, size=14, bold=True, color=text,
                 anchor=MSO_ANCHOR.MIDDLE, font=font)
    cd = XyChartData()
    roles = []
    for name, role, pts in d["series"]:
        s = cd.add_series(name)
        for x, y in pts:
            s.add_data_point(x, y)
        roles.append(role)
    gf = slide.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER_LINES, Inches(left), Inches(top + head),
                                Inches(w), Inches(max(1.2, h - head)), cd)
    chart = gf.chart
    chart.font.size = Pt(11)
    chart.font.name = font
    chart.font.color.rgb = _c(text)
    chart.has_title = False
    cols = [_c(x) for x in colors]
    ncurve = 0
    for ser, role in zip(chart.plots[0].series, roles):
        ser.smooth = False
        if role == "terms":
            ser.format.line.fill.background()
            col = cols[1 % len(cols)]
            ser.marker.style = XL_MARKER_STYLE.CIRCLE
            ser.marker.size = 7
            ser.marker.format.fill.solid()
            ser.marker.format.fill.fore_color.rgb = col
            ser.marker.format.line.color.rgb = col
        elif role == "sums":
            col = cols[0]
            ser.format.line.color.rgb = col
            ser.format.line.width = Pt(2.5)
            ser.marker.style = XL_MARKER_STYLE.CIRCLE
            ser.marker.size = 6
            ser.marker.format.fill.solid()
            ser.marker.format.fill.fore_color.rgb = col
            ser.marker.format.line.color.rgb = col
        elif role == "limit":
            col = cols[2 % len(cols)]
            ser.format.line.color.rgb = col
            ser.format.line.width = Pt(2)
            ser.format.line.dash_style = MSO_LINE.DASH
            ser.marker.style = XL_MARKER_STYLE.NONE
        elif role == "curve":
            col = cols[ncurve % min(3, len(cols))]
            ncurve += 1
            ser.format.line.color.rgb = col
            ser.format.line.width = Pt(3)
            ser.marker.style = XL_MARKER_STYLE.NONE
        else:  # point
            col = cols[2 % len(cols)]
            ser.format.line.fill.background()
            ser.marker.style = XL_MARKER_STYLE.CIRCLE
            ser.marker.size = 9
            ser.marker.format.fill.solid()
            ser.marker.format.fill.fore_color.rgb = col
            ser.marker.format.line.color.rgb = col
    xa, ya = chart.category_axis, chart.value_axis
    xa.minimum_scale, xa.maximum_scale = d["xrange"]
    xa.major_unit = d["xstep"]
    ya.minimum_scale, ya.maximum_scale = d["yrange"]
    ya.major_unit = d["ystep"]
    xa.has_major_gridlines = False
    ya.has_major_gridlines = True
    ya.major_gridlines.format.line.color.rgb = _c(grid)
    for ax in (xa, ya):
        ax.tick_labels.font.size = Pt(11)
        ax.tick_labels.font.color.rgb = _c(muted)
        ax.format.line.color.rgb = _c(muted)
        ax.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        ax.tick_labels.number_format = "General"
        ax.tick_labels.number_format_is_linked = False
    if len(roles) > 1:
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(11)
        chart.legend.font.color.rgb = _c(text)
    else:
        chart.has_legend = False


def _on(color_hex):
    """Rang ustida o'qiladigan matn rangi (oq yoki to'q)."""
    c = color_hex.lstrip("#")
    r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return "FFFFFF" if (0.299 * r + 0.587 * g + 0.114 * b) < 150 else "0B1B2B"


def _valid_diagram(d):
    if not isinstance(d, dict):
        return None
    kind = str(d.get("kind") or "").lower().strip()
    items = []
    for it in d.get("items") or []:
        if isinstance(it, dict):
            label = _plain(it.get("label") or "").strip()[:28]
            note = _plain(it.get("note") or "").strip()[:48]
        else:
            label, note = _plain(it).strip()[:28], ""
        if label:
            items.append((label, note))
    if kind not in ("stack", "flow") or len(items) < 3:
        return None
    return {"kind": kind, "title": _plain(d.get("title") or "").strip()[:60], "items": items[:5]}


def _bar_text(shape, label, note, color, font):
    tf = shape.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(0.15)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p1 = tf.paragraphs[0]
    p1.alignment = PP_ALIGN.CENTER
    r1 = p1.add_run()
    r1.text = label
    r1.font.bold = True
    r1.font.size = Pt(16)
    r1.font.name = font
    r1.font.color.rgb = _c(color)
    if note:
        p2 = tf.add_paragraph()
        p2.alignment = PP_ALIGN.CENTER
        r2 = p2.add_run()
        r2.text = note
        r2.font.size = Pt(12)
        r2.font.name = font
        r2.font.color.rgb = _c(color)


def _draw_diagram(slide, dia, left, top, w, h, card_fill, shadow, radius, palette, text_hex, font="Calibri"):
    """Sxema: «stack» - tuzilma qatlamlari (yuqoridan pastga), «flow» - ketma-ket bosqichlar (o'qlar bilan)."""
    if shadow:
        _card(slide, left, top, w, h, card_fill)
    else:
        _rect(slide, left, top, w, h, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=radius)
    pad = 0.25
    y = top + pad
    if dia["title"]:
        _textbox(slide, left + pad, y, w - 2 * pad, 0.5, dia["title"], size=14, bold=True, color=text_hex,
                 anchor=MSO_ANCHOR.MIDDLE, font=font)
        y += 0.55
    items = dia["items"]
    n = len(items)
    avail = top + h - pad - y
    arrow = 0.3 if dia["kind"] == "flow" else 0.0
    gap = 0.1 if dia["kind"] == "stack" else arrow
    bh = min(1.15, (avail - gap * (n - 1)) / n)
    total = bh * n + gap * (n - 1)
    y += max(0.0, (avail - total) / 2)
    for i, (label, note) in enumerate(items):
        col = palette[i % len(palette)]
        bar = _rect(slide, left + pad, y, w - 2 * pad, bh, col, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.14)
        _bar_text(bar, label, note, _on(col), font)
        if dia["kind"] == "flow" and i < n - 1:
            _rect(slide, left + w / 2 - 0.16, y + bh + 0.03, 0.32, arrow - 0.06, palette[(i + 1) % len(palette)],
                  shape=MSO_SHAPE.DOWN_ARROW)
        y += bh + gap


def _draw_formula_entry(slide, entry, x, y, w, h, text_hex, font):
    if entry[0] == "img":
        _, path, w_in, h_in = entry
        scale = min(1.25, w / w_in, h / h_in)
        pw, ph = w_in * scale, h_in * scale
        try:
            slide.shapes.add_picture(path, Inches(x + (w - pw) / 2), Inches(y + (h - ph) / 2), Inches(pw), Inches(ph))
        except Exception:  # noqa: BLE001
            return False
        return True
    t = entry[1]
    size = 26 if len(t) <= 26 else (22 if len(t) <= 40 else 18)
    _textbox(slide, x, y, w, h, t, size=size, color=text_hex, align=PP_ALIGN.CENTER,
             anchor=MSO_ANCHOR.MIDDLE, font="Cambria")
    return True


def _draw_side(slide, side, left, top, card_fill, shadow, radius, text_hex, font="Calibri"):
    """O'ng panelni chizadi: kartochka + (formula yuqorida, grafik pastda) yoki faqat formulalar."""
    w, h = side["w"], side["h"]
    if shadow:
        _card(slide, left, top, w, h, card_fill)
    else:
        _rect(slide, left, top, w, h, card_fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=radius)
    forms, plot = side["forms"], side["plot"]
    if plot:
        y0 = top + 0.15
        if forms:
            _draw_formula_entry(slide, forms[0], left + 0.3, y0, w - 0.6, 1.2, text_hex, font)
            y0 += 1.3
        _native_plot(slide, plot, left + 0.15, y0, w - 0.3, top + h - 0.15 - y0, side["palette"], text_hex,
                     side["muted"], side["grid"], font)
        return
    n = len(forms)
    pad_x, pad_y, gap = 0.35, 0.3, 0.3
    slot_h = (h - 2 * pad_y - gap * (n - 1)) / n
    for i, entry in enumerate(forms):
        _draw_formula_entry(slide, entry, left + pad_x, top + pad_y + i * (slot_h + gap), w - 2 * pad_x, slot_h,
                            text_hex, font)


# ---- matndagi a_n, x^2, a_(n+1), q^(n-1), <=, >= ni haqiqiy indeks/daraja qilish ---------------------
_SUB_SUP = re.compile(r"(?<=[A-Za-z0-9)\]\u2211\u220f\u222b])([_^])(\{[^{}]{1,24}\}|\([^()]{1,24}\)|-?[A-Za-z0-9]{1,3})")
_OPS = (("<=", "\u2264"), (">=", "\u2265"), ("!=", "\u2260"), ("->", "\u2192"), ("...", "\u2026"))


def _split_math(text):
    out, pos = [], 0
    for m in _SUB_SUP.finditer(text):
        if m.start() > pos:
            out.append((text[pos:m.start()], ""))
        arg = m.group(2)
        if arg[0] in "{(":
            arg = arg[1:-1]
        out.append((arg, "sub" if m.group(1) == "_" else "sup"))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], ""))
    return out or [(text, "")]


def _mathify_paragraph(p):
    for r in list(p.runs):
        t = r.text
        for a, b in _OPS:
            t = t.replace(a, b)
        parts = _split_math(t)
        if len(parts) == 1 and not parts[0][1]:
            if t != r.text:
                r.text = t
            continue
        base = r._r
        prev = base
        for i, (txt, mode) in enumerate(parts):
            node = base if i == 0 else copy.deepcopy(base)
            if i:
                prev.addnext(node)
            node.find(qn("a:t")).text = txt
            rpr = node.find(qn("a:rPr"))
            if rpr is None:
                rpr = etree.Element(qn("a:rPr"))
                node.insert(0, rpr)
            if mode:
                rpr.set("baseline", "-25000" if mode == "sub" else "30000")
            elif "baseline" in rpr.attrib:
                del rpr.attrib["baseline"]
            prev = node


def _mathify_shapes(shapes):
    for sh in shapes:
        try:
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                _mathify_shapes(sh.shapes)
                continue
            if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                for p in sh.text_frame.paragraphs:
                    _mathify_paragraph(p)
        except Exception:  # noqa: BLE001
            continue


def _mathify_all(prs):
    """Barcha slaydlarda a_n, x^2, (-1)^(n-1) kabilar haqiqiy pastki/yuqori indeksga aylanadi."""
    for s in prs.slides:
        _mathify_shapes(s.shapes)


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
    _gradient(slide, *P_LIGHT)
    _p_title(slide, item["title"])
    bullets = [b for b in item["bullets"] if str(b).strip()][:5]
    stats = _stat_list(item)
    chart = _valid_chart(item.get("chart"))
    take = _plain(item.get("takeaway") or "").strip()
    if not (8 <= len(take) <= 170):
        take = ""
    has_img = bool(item.get("image")) and os.path.exists(item.get("image", ""))
    top = 1.6
    H = 4.2 if take else 5.0          # asosiy qism balandligi (pastda lenta uchun joy qoladi)
    side = None if chart else _prepare_side(item, 5.45, H, "1B2A41", "5B6B82", "D3DEEE", P_COLORS)
    dia = None if (chart or side or has_img) else _valid_diagram(item.get("diagram"))

    if chart or side or dia:
        # Diagramma yoki formulalar bor: bir tomonda matn, ikkinchi tomonda diagramma/formulalar (rasm o'rniga)
        text_w, ch_w, gap = 6.15, 5.45, 0.23
        left_side = (index % 2 == 1)
        tx = 0.75 + (ch_w + gap if left_side else 0)
        cx = 0.75 if left_side else 0.75 + text_w + gap
        _card(slide, tx, top, text_w, H)
        size = _fit_size(bullets, text_w - 0.9, H - 0.55, 21)
        _rich_text(slide, tx + 0.45, top + 0.25, text_w - 0.9, H - 0.5, bullets, size=size, gap=10,
                   anchor=MSO_ANCHOR.MIDDLE)
        if chart:
            _chart_card(slide, chart, cx, top, ch_w, H, index)
        elif side:
            _draw_side(slide, side, cx, top, "FFFFFF", True, 0.07, "1B2A41")
        else:
            _draw_diagram(slide, dia, cx, top, ch_w, H, "FFFFFF", True, 0.07, P_COLORS, "1B2A41")
    elif has_img:
        left_side = (index % 2 == 1)
        text_w, img_w = 6.9, 4.7
        tx = 0.75 if not left_side else 12.58 - text_w
        ix = 0.75 if left_side else 12.58 - img_w
        _card(slide, tx, top, text_w, H)
        size = _fit_size(bullets, text_w - 0.9, H - 0.55, 22)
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
            c = _rect(slide, cxp + 0.25, cyp + (ch - d) / 2, d, d, P_COLORS[(index + i) % 5], shape=MSO_SHAPE.OVAL)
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
        c = _rect(slide, cx + 0.3, cy + (ch - d) / 2, d, d, P_COLORS[i % 5], shape=MSO_SHAPE.OVAL)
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
    _rect(slide, 9.6, 3.2, 5.6, 5.6, "FFFFFF", alpha_pct=5, shape=MSO_SHAPE.OVAL)
    _textbox(slide, 0.9, 2.8, 11.5, 1.2, i18n.t(lang, "thanks"), size=44, bold=True, color="FFFFFF",
             align=PP_ALIGN.CENTER, font=P_HEAD_FONT)
    _rect(slide, 6.17, 4.15, 1.0, 0.07, "F7931E")
    _textbox(slide, 0.9, 4.45, 11.5, 0.6, i18n.t(lang, "thanks_sub"), size=16, color="BFD0EA",
             align=PP_ALIGN.CENTER, font="Calibri")
    seg = SLIDE_W / len(P_COLORS)
    for k, col in enumerate(P_COLORS):
        _rect(slide, k * seg, 7.3, seg, 0.2, col)


def _create_premium(data, out_dir, stamp, th):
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
    _mathify_all(prs)
    prs.save(path)
    return path
