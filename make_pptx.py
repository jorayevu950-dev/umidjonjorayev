# -*- coding: utf-8 -*-
"""
PowerPoint (.pptx) prezentatsiyasini yaratish moduli.

16:9 format. 8 ta tayyor dizayn (shablon) mavjud: THEMES. Foydalanuvchi botda dizaynni
oldindan ko'rib tanlaydi; tanlov data["theme"] orqali keladi.
"""

import os
import re

from lxml import etree
import i18n
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

try:  # formulalar slaydda oddiy matn ko'rinishida chiqadi
    import omml as _omml
except Exception:  # noqa: BLE001
    _omml = None


def _c(hex6):
    return RGBColor.from_string(hex6.upper())


# ---------------------------------------------------------------------------
# Dizaynlar (shablonlar)
#   header: band (tepada keng yo'l) | underline (chiziqli) | side (chap tomonda yo'l)
#   title:  center | split | left
#   cards:  punktlar rangli kartochkalarda (True) yoki oddiy ro'yxat (False)
# ---------------------------------------------------------------------------
THEMES = {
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
DEFAULT_THEME = "classic"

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
        run = p.add_run()
        run.text = _plain(item)
        f = run.font
        f.name = th["font"]
        f.size = Pt(size)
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
def create_presentation(data, out_dir, stamp="", theme=None):
    """Tayyor tuzilma asosida .pptx yaratadi va fayl yo'lini qaytaradi."""
    th = get_theme(theme or data.get("theme"))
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
        has_img = bool(item.get("image")) and os.path.exists(item.get("image", ""))
        placed = has_img and _picture(slide, th, item["image"], item.get("image_caption", ""))
        if placed:
            if th["cards"]:
                _cards(slide, th, bullets[:5], left=0.95, top=1.7, width=5.85, height=4.9, numbers=False)
            else:
                _bullets(slide, th, bullets, left=0.95, top=1.75, width=5.85,
                         size=18 if len(bullets) <= 4 else 16, gap=10)
        elif th["cards"]:
            _cards(slide, th, bullets[:5], numbers=False)
        else:
            _decor(slide, th)
            _bullets(slide, th, bullets, size=22 if len(bullets) <= 4 else (20 if len(bullets) <= 5 else 18),
                     width=9.6)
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
