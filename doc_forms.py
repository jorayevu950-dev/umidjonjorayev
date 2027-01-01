# -*- coding: utf-8 -*-
"""Saytdagi jadval-formalar uchun hujjatlar: rezyume (CV), ariza, tarjimai hol.

Ma'lumot JSON ko'rinishida keladi (sayt formasidan). Hujjat Word (.docx) bo'ladi;
PDF'ni xizmat qatlami LibreOffice orqali alohida yasaydi.
Hech qanday tashqi tizimga murojaat qilmaydi (tizim "yozmaydi", faqat kiritilgan ma'lumotni tartiblaydi).
"""
import datetime as dt
import io
import json
import re

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

KEYS = ("rezyume", "ariza", "tarjimai")
MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"]
FONT = "Times New Roman"


# ---------------------------------------------------------------- yordamchilar
def _s(v, n=300):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _list(v, n=40, m=300):
    return [x for x in (_s(i, m) for i in (v if isinstance(v, list) else [])[:n]) if x]


def _rows(v, keys, n=30, m=300):
    out = []
    for r in (v if isinstance(v, list) else [])[:n]:
        if not isinstance(r, dict):
            continue
        row = {k: _s(r.get(k), m) for k in keys}
        if any(row.values()):
            out.append(row)
    return out


def _today():
    t = dt.date.today()
    return "%02d.%02d.%d" % (t.day, t.month, t.year)


def parse(key, raw):
    """JSON matnni tekshirib, toza lug'atga aylantiradi. Xato bo'lsa ValueError."""
    try:
        d = json.loads(raw)
        if not isinstance(d, dict):
            raise ValueError
    except Exception:  # noqa: BLE001
        raise ValueError("Forma ma'lumoti o'qilmadi. Sahifani yangilab qayta urining.")
    if key == "rezyume":
        out = {
            "fio": _s(d.get("fio"), 120), "maqsad": _s(d.get("maqsad"), 120), "tel": _s(d.get("tel"), 60),
            "email": _s(d.get("email"), 100), "manzil": _s(d.get("manzil"), 160), "tugilgan": _s(d.get("tugilgan"), 40),
            "haqida": _s(d.get("haqida"), 900),
            "edu": _rows(d.get("edu"), ("yil", "joy", "yonalish")),
            "work": _rows(d.get("work"), ("davr", "joy", "lavozim", "vazifa"), 12, 400),
            "skills": _list(d.get("skills")), "langs": _rows(d.get("langs"), ("til", "daraja"), 10),
            "extra": _list(d.get("extra")),
        }
        if len(out["fio"]) < 5:
            raise ValueError("F.I.Sh. ni to'liq yozing.")
        if not (out["tel"] or out["email"]):
            raise ValueError("Telefon yoki e-pochtani yozing.")
        if not out["edu"] and not out["work"]:
            raise ValueError("Kamida bitta ta'lim yoki ish joyini kiriting.")
        out["_title"] = out["fio"]
        return out
    if key == "ariza":
        out = {
            "kimga_lavozim": _s(d.get("kimga_lavozim"), 200), "kimga_fio": _s(d.get("kimga_fio"), 100),
            "kimdan_fio": _s(d.get("kimdan_fio"), 120), "kimdan_info": _s(d.get("kimdan_info"), 200),
            "tel": _s(d.get("tel"), 60), "tur": _s(d.get("tur"), 20), "dan": _s(d.get("dan"), 40),
            "gacha": _s(d.get("gacha"), 40), "lavozim": _s(d.get("lavozim"), 150), "sabab": _s(d.get("sabab"), 400),
            "matn": _s(d.get("matn"), 1500),
        }
        if not out["kimga_lavozim"]:
            raise ValueError("«Kimga» (lavozim va tashkilot) ni yozing.")
        if len(out["kimdan_fio"]) < 5:
            raise ValueError("F.I.Sh. ni to'liq yozing.")
        if out["tur"] not in ("ishga", "tatil", "ketish", "akademik", "moddiy", "boshqa"):
            raise ValueError("Ariza turini tanlang.")
        if out["tur"] == "boshqa" and len(out["matn"]) < 10:
            raise ValueError("Ariza matnini yozing.")
        if out["tur"] == "ishga" and not out["lavozim"]:
            raise ValueError("Qaysi lavozimga ekanini yozing.")
        if out["tur"] == "tatil" and not (out["dan"] and out["gacha"]):
            raise ValueError("Ta'til sanalarini (dan va gacha) yozing.")
        if out["tur"] == "ketish" and not out["dan"]:
            raise ValueError("Ishdan bo'shash sanasini yozing.")
        out["_title"] = "Ariza - " + out["kimdan_fio"]
        return out
    if key == "tarjimai":
        out = {
            "fio": _s(d.get("fio"), 120), "sana": _s(d.get("sana"), 20), "joy": _s(d.get("joy"), 160),
            "millat": _s(d.get("millat"), 40), "manzil": _s(d.get("manzil"), 200),
            "edu": _rows(d.get("edu"), ("yil", "joy", "yonalish")),
            "work": _rows(d.get("work"), ("davr", "joy")),
            "ota": _s(d.get("ota"), 300), "ona": _s(d.get("ona"), 300), "oila": _s(d.get("oila"), 600),
            "qoshimcha": _s(d.get("qoshimcha"), 600),
        }
        if len(out["fio"]) < 5:
            raise ValueError("F.I.Sh. ni to'liq yozing.")
        if not re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", out["sana"]):
            raise ValueError("Tug'ilgan sana kun.oy.yil ko'rinishida bo'lsin. Masalan: 27.02.1972")
        if not out["joy"]:
            raise ValueError("Tug'ilgan joyini yozing.")
        out["_title"] = "Tarjimai hol - " + out["fio"]
        return out
    if key == "motiv":
        out = {"kimga": _s(d.get("kimga"), 200), "fio": _s(d.get("fio"), 120), "maqsad": _s(d.get("maqsad"), 160),
               "nega": _s(d.get("nega"), 900), "tajriba": _s(d.get("tajriba"), 900), "kuchli": _s(d.get("kuchli"), 600),
               "tel": _s(d.get("tel"), 60), "email": _s(d.get("email"), 100)}
        if len(out["fio"]) < 5:
            raise ValueError("F.I.Sh. ni to'liq yozing.")
        if not out["kimga"] or not out["maqsad"]:
            raise ValueError("«Kimga» va «nima uchun» (lavozim yoki dastur) ni yozing.")
        if len(out["nega"]) < 20:
            raise ValueError("«Nima uchun aynan shu joy» qismini kamida bir-ikki gap bilan yozing.")
        out["_title"] = "Motivatsion xat - " + out["fio"]
        return out
    if key == "tushuntirish":
        out = {"kimga": _s(d.get("kimga"), 200), "kimga_fio": _s(d.get("kimga_fio"), 100), "fio": _s(d.get("fio"), 120),
               "info": _s(d.get("info"), 200), "sana": _s(d.get("sana"), 40), "voqea": _s(d.get("voqea"), 1200),
               "sabab": _s(d.get("sabab"), 800), "chora": _s(d.get("chora"), 400)}
        if not out["kimga"]:
            raise ValueError("«Kimga» (lavozim va tashkilot) ni yozing.")
        if len(out["fio"]) < 5:
            raise ValueError("F.I.Sh. ni to'liq yozing.")
        if len(out["voqea"]) < 10 or len(out["sabab"]) < 5:
            raise ValueError("Nima bo'lganini va sababini yozing.")
        out["_title"] = "Tushuntirish xati - " + out["fio"]
        return out
    if key == "tavsifnoma":
        out = {"fio": _s(d.get("fio"), 120), "yil": _s(d.get("yil"), 10), "joy": _s(d.get("joy"), 200),
               "muddat": _s(d.get("muddat"), 120), "sifat": _s(d.get("sifat"), 900), "yutuq": _s(d.get("yutuq"), 700),
               "kimga": _s(d.get("kimga"), 200), "imzo": _s(d.get("imzo"), 200)}
        if len(out["fio"]) < 5:
            raise ValueError("F.I.Sh. ni to'liq yozing.")
        if not out["joy"]:
            raise ValueError("Ish yoki o'qish joyini yozing.")
        if len(out["sifat"]) < 15:
            raise ValueError("Shaxsning sifatlarini bir-ikki gap bilan yozing.")
        out["_title"] = "Tavsifnoma - " + out["fio"]
        return out
    if key == "ishonchnoma":
        out = {"fio": _s(d.get("fio"), 120), "fio_info": _s(d.get("fio_info"), 200), "vakil": _s(d.get("vakil"), 120),
               "vakil_info": _s(d.get("vakil_info"), 200), "vakolat": _s(d.get("vakolat"), 1200), "muddat": _s(d.get("muddat"), 80),
               "joy": _s(d.get("joy"), 120)}
        if len(out["fio"]) < 5 or len(out["vakil"]) < 5:
            raise ValueError("Ikkala tomonning F.I.Sh. ini to'liq yozing.")
        if len(out["vakolat"]) < 10:
            raise ValueError("Ishonchli shaxs nima qilishga vakolatli ekanini yozing.")
        out["_title"] = "Ishonchnoma - " + out["fio"]
        return out
    raise ValueError("Bunday hujjat yo'q")


# ---------------------------------------------------------------- Word yordamchilari
def _doc(margins=(2, 2, 2, 2), size=12):
    doc = Document()
    for s in doc.sections:
        s.page_width, s.page_height = Cm(21), Cm(29.7)
        s.top_margin, s.bottom_margin, s.left_margin, s.right_margin = [Cm(m) for m in margins]
    st = doc.styles["Normal"]
    st.font.name = FONT
    st.font.size = Pt(size)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    st.paragraph_format.space_after = Pt(0)
    return doc


def _p(doc_or_cell, text="", bold=False, size=None, align=None, after=4, before=0, italic=False, color=None, first=False):
    p = doc_or_cell.paragraphs[0] if first else doc_or_cell.add_paragraph()
    if text:
        r = p.add_run(text)
        r.bold, r.italic = bold, italic
        r.font.name = FONT
        if size:
            r.font.size = Pt(size)
        if color:
            r.font.color.rgb = RGBColor(*color)
    if align == "c":
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif align == "r":
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    elif align == "j":
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.space_before = Pt(before)
    return p


def _borders(cell, **kw):
    tcPr = cell._tc.get_or_add_tcPr()
    b = OxmlElement("w:tcBorders")
    for side in ("top", "left", "bottom", "right"):
        e = OxmlElement("w:" + side)
        e.set(qn("w:val"), kw.get(side, "nil"))
        if kw.get(side, "nil") != "nil":
            e.set(qn("w:sz"), "6")
            e.set(qn("w:color"), "444444")
        b.append(e)
    tcPr.append(b)


def _shade(cell, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:color"), "auto")
    sh.set(qn("w:fill"), fill)
    tcPr.append(sh)


def _hline(par, color="1F3864"):
    pPr = par._p.get_or_add_pPr()
    b = OxmlElement("w:pBdr")
    e = OxmlElement("w:bottom")
    e.set(qn("w:val"), "single")
    e.set(qn("w:sz"), "8")
    e.set(qn("w:space"), "1")
    e.set(qn("w:color"), color)
    b.append(e)
    pPr.append(b)


def _grid(doc, head, rows, widths):
    t = doc.add_table(rows=1, cols=len(head))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(head):
        c = t.rows[0].cells[i]
        _shade(c, "E8EDF5")
        _p(c, h, bold=True, size=11, align="c", after=2, first=True)
    for r in rows:
        cells = t.add_row().cells
        for i, v in enumerate(r):
            _p(cells[i], v or "-", size=11, after=2, first=True)
    for row in t.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Cm(w)
    return t


def _photo_cell(cell, photo, w=3.0, h=4.0):
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    if photo:
        try:
            p.add_run().add_picture(io.BytesIO(photo), width=Cm(w), height=Cm(h))
            return
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- REZYUME
def build_rezyume(d, photo=None):
    doc = _doc((1.6, 1.6, 2, 1.8), 11)
    head = doc.add_table(rows=1, cols=2)
    head.alignment = WD_TABLE_ALIGNMENT.CENTER
    head.autofit = False
    head.columns[0].width, head.columns[1].width = Cm(14), Cm(3.6)
    left, right = head.rows[0].cells
    left.width, right.width = Cm(14), Cm(3.6)
    _p(left, d["fio"].upper(), bold=True, size=20, after=2, first=True, color=(0x1F, 0x38, 0x64))
    if d["maqsad"]:
        _p(left, d["maqsad"], size=12.5, after=6, italic=True)
    for lab, val in (("Telefon", d["tel"]), ("E-pochta", d["email"]), ("Manzil", d["manzil"]), ("Tug'ilgan sana", d["tugilgan"])):
        if val:
            p = _p(left, "", after=1)
            r = p.add_run(lab + ": ")
            r.bold = True
            r.font.size = Pt(11)
            r2 = p.add_run(val)
            r2.font.size = Pt(11)
    if photo:
        _photo_cell(right, photo)

    def section(title):
        p = _p(doc, title.upper(), bold=True, size=12, before=10, after=4, color=(0x1F, 0x38, 0x64))
        _hline(p)

    if d["haqida"]:
        section("Men haqimda")
        _p(doc, d["haqida"], size=11, align="j")
    if d["work"]:
        section("Ish tajribasi")
        for w in d["work"]:
            p = _p(doc, "", after=0, before=3)
            r = p.add_run(w["lavozim"] or w["joy"])
            r.bold = True
            if w["joy"] and w["lavozim"]:
                p.add_run(" — " + w["joy"])
            _p(doc, w["davr"], italic=True, size=10.5, after=1, color=(0x55, 0x55, 0x55))
            if w["vazifa"]:
                for line in [x.strip(" -•") for x in re.split(r"[;\n]", w["vazifa"]) if x.strip(" -•")][:8]:
                    _p(doc, "• " + line, size=10.5, after=0)
    if d["edu"]:
        section("Ta'lim")
        for e in d["edu"]:
            p = _p(doc, "", after=0, before=3)
            r = p.add_run(e["joy"] or "-")
            r.bold = True
            if e["yonalish"]:
                p.add_run(" — " + e["yonalish"])
            _p(doc, e["yil"], italic=True, size=10.5, after=1, color=(0x55, 0x55, 0x55))
    if d["skills"]:
        section("Ko'nikmalar")
        _p(doc, " • ".join(d["skills"]), size=11)
    if d["langs"]:
        section("Tillar")
        _p(doc, "; ".join("%s%s" % (x["til"], (" — " + x["daraja"]) if x["daraja"] else "") for x in d["langs"]), size=11)
    if d["extra"]:
        section("Qo'shimcha ma'lumot")
        for x in d["extra"]:
            _p(doc, "• " + x, size=11, after=1)
    return doc


# ---------------------------------------------------------------- ARIZA
def _ariza_body(d):
    t, dan, gacha, sabab = d["tur"], d["dan"], d["gacha"], d["sabab"]
    if t == "ishga":
        s = "Meni %s lavozimiga ishga qabul qilishingizni so'rayman." % d["lavozim"]
        if sabab:
            s += " " + sabab
        return [s]
    if t == "tatil":
        s = "Meni %s dan %s gacha" % (dan, gacha)
        s += (" (%s)" % sabab) if sabab else ""
        return [s + " mehnat ta'tiliga chiqarishingizni so'rayman."]
    if t == "ketish":
        s = "Meni %s dan boshlab o'z xohishimga ko'ra ishdan bo'shatishingizni so'rayman." % dan
        return [s + ((" " + sabab) if sabab else "")]
    if t == "akademik":
        s = "Quyidagi sababga ko'ra"
        s += (" (%s)" % sabab) if sabab else ""
        s += " menga akademik ta'til berishingizni so'rayman."
        if dan and gacha:
            s += " Muddati: %s dan %s gacha." % (dan, gacha)
        return [s]
    if t == "moddiy":
        why = sabab or "moddiy qiyinchilik"
        return ["%s munosabati bilan menga moddiy yordam ajratishingizni so'rayman." % (why[:1].upper() + why[1:])]
    return [x.strip() for x in d["matn"].split("\n") if x.strip()] or [d["matn"]]


def build_ariza(d, photo=None):
    doc = _doc((2, 2, 3, 1.5), 14)
    right = []
    right.append(d["kimga_lavozim"])
    if d["kimga_fio"]:
        right.append(d["kimga_fio"] + "ga")
    right.append("")
    right.append("%s tomonidan" % d["kimdan_fio"])
    if d["kimdan_info"]:
        right.append(d["kimdan_info"])
    if d["tel"]:
        right.append("Tel: " + d["tel"])
    t = doc.add_table(rows=1, cols=2)
    t.autofit = False
    t.columns[0].width, t.columns[1].width = Cm(7), Cm(9.5)
    t.rows[0].cells[0].width, t.rows[0].cells[1].width = Cm(7), Cm(9.5)
    c = t.rows[0].cells[1]
    for i, line in enumerate(right):
        _p(c, line, size=13, after=0, first=(i == 0))
    _p(doc, "", after=18)
    _p(doc, "ARIZA", bold=True, size=16, align="c", after=14)
    for para in _ariza_body(d):
        p = _p(doc, para, size=14, align="j", after=8)
        p.paragraph_format.first_line_indent = Cm(1.25)
        p.paragraph_format.line_spacing = 1.4
    _p(doc, "", after=28)
    tt = doc.add_table(rows=1, cols=2)
    a, b = tt.rows[0].cells
    _p(a, _today(), size=13, first=True)
    _p(b, "Imzo: ____________", size=13, align="r", first=True)
    return doc


# ---------------------------------------------------------------- TARJIMAI HOL
def _uz_date(s):
    dd, mm, yy = [int(x) for x in s.split(".")]
    if not 1 <= mm <= 12:
        return s
    return "%d-yil %d-%s" % (yy, dd, MONTHS[mm - 1])


def build_tarjimai(d, photo=None):
    doc = _doc((2, 2, 3, 1.5), 14)
    _p(doc, "TARJIMAI HOL", bold=True, size=16, align="c", after=14)
    intro = "Men, %s, %sda tug'ilganman. Tug'ilgan joyim: %s." % (d["fio"], _uz_date(d["sana"]), d["joy"])
    if d["millat"]:
        intro += " Millatim: %s." % d["millat"]
    p = _p(doc, intro, size=14, align="j", after=8)
    p.paragraph_format.first_line_indent = Cm(1.25)
    p.paragraph_format.line_spacing = 1.4
    if d["edu"]:
        p = _p(doc, "Ma'lumotim va o'qish joylarim:", bold=True, size=14, after=4, before=4)
        for e in d["edu"]:
            line = "%s — %s%s" % (e["yil"] or "", e["joy"] or "", (" (%s)" % e["yonalish"]) if e["yonalish"] else "")
            _p(doc, "• " + line.strip(" —"), size=14, after=2)
    if d["work"]:
        _p(doc, "Mehnat faoliyatim:", bold=True, size=14, after=4, before=8)
        for w in d["work"]:
            _p(doc, "• %s — %s" % (w["davr"], w["joy"]) if w["davr"] else "• " + w["joy"], size=14, after=2)
    fam = []
    if d["ota"]:
        fam.append("Otam: " + d["ota"])
    if d["ona"]:
        fam.append("Onam: " + d["ona"])
    if d["oila"]:
        fam.append(d["oila"])
    if fam:
        _p(doc, "Oilam haqida:", bold=True, size=14, after=4, before=8)
        for x in fam:
            p = _p(doc, x, size=14, align="j", after=4)
            p.paragraph_format.line_spacing = 1.3
    if d["qoshimcha"]:
        _p(doc, "Qo'shimcha:", bold=True, size=14, after=4, before=8)
        _p(doc, d["qoshimcha"], size=14, align="j", after=4)
    if d["manzil"]:
        _p(doc, "Hozirgi turar joyim: %s." % d["manzil"], size=14, before=8, after=4)
    _p(doc, "", after=24)
    tt = doc.add_table(rows=1, cols=2)
    a, b = tt.rows[0].cells
    _p(a, _today(), size=13, first=True)
    _p(b, "Imzo: ____________", size=13, align="r", first=True)
    return doc


# ---------------------------------------------------------------- YANGI HUJJATLAR
def _sign(doc, left_text=None):
    _p(doc, "", after=24)
    tt = doc.add_table(rows=1, cols=2)
    a, b = tt.rows[0].cells
    _p(a, left_text or _today(), size=13, first=True)
    _p(b, "Imzo: ____________", size=13, align="r", first=True)


def _body(doc, text, size=14, indent=True, after=8):
    for para in [x.strip() for x in str(text).split("\n") if x.strip()]:
        p = _p(doc, para, size=size, align="j", after=after)
        if indent:
            p.paragraph_format.first_line_indent = Cm(1.25)
        p.paragraph_format.line_spacing = 1.4


def _addr_block(doc, lines):
    t = doc.add_table(rows=1, cols=2)
    t.autofit = False
    t.columns[0].width, t.columns[1].width = Cm(7), Cm(9.5)
    t.rows[0].cells[0].width, t.rows[0].cells[1].width = Cm(7), Cm(9.5)
    c = t.rows[0].cells[1]
    for i, line in enumerate([x for x in lines if x is not None]):
        _p(c, line, size=13, after=0, first=(i == 0))
    _p(doc, "", after=18)


def build_motiv(d, photo=None):
    doc = _doc((2, 2, 3, 1.5), 13)
    _p(doc, d["fio"], bold=True, size=14, after=0)
    for x in (d["tel"], d["email"]):
        if x:
            _p(doc, x, size=12, after=0)
    _p(doc, "", after=10)
    _p(doc, _today(), size=12, align="r", after=10)
    _p(doc, d["kimga"], bold=True, size=13, after=14)
    _p(doc, "MOTIVATSION XAT", bold=True, size=15, align="c", after=12)
    _p(doc, "Hurmatli qabul komissiyasi a'zolari!", size=13, after=8)
    _body(doc, "Men, %s, %s uchun o'z nomzodimni taqdim etaman." % (d["fio"], d["maqsad"]), 13)
    _body(doc, d["nega"], 13)
    if d["tajriba"]:
        _body(doc, d["tajriba"], 13)
    if d["kuchli"]:
        _body(doc, "Mening kuchli tomonlarim: " + d["kuchli"], 13)
    _body(doc, "Nomzodimni ko'rib chiqqaningiz uchun oldindan minnatdorchilik bildiraman. Suhbatga kelib, o'zim haqimda batafsil gapirib berishdan xursand bo'lardim.", 13)
    _p(doc, "", after=10)
    _p(doc, "Hurmat bilan,", size=13, after=2)
    _p(doc, d["fio"], bold=True, size=13, after=0)
    return doc


def build_tushuntirish(d, photo=None):
    doc = _doc((2, 2, 3, 1.5), 14)
    right = [d["kimga"]]
    if d["kimga_fio"]:
        right.append(d["kimga_fio"] + "ga")
    right += ["", "%s tomonidan" % d["fio"]]
    if d["info"]:
        right.append(d["info"])
    _addr_block(doc, right)
    _p(doc, "TUSHUNTIRISH XATI", bold=True, size=16, align="c", after=14)
    first = "Men, %s," % d["fio"]
    if d["sana"]:
        first += " %s sanasida sodir bo'lgan holat bo'yicha" % d["sana"]
    else:
        first += " yuzaga kelgan holat bo'yicha"
    first += " quyidagilarni tushuntiraman."
    _body(doc, first)
    _body(doc, d["voqea"])
    _body(doc, "Sababi: " + d["sabab"])
    if d["chora"]:
        _body(doc, d["chora"])
    else:
        _body(doc, "Kelgusida bunday holat takrorlanmasligi uchun zarur choralarni ko'raman.")
    _sign(doc)
    return doc


def build_tavsifnoma(d, photo=None):
    doc = _doc((2, 2, 3, 1.5), 14)
    _p(doc, "TAVSIFNOMA", bold=True, size=16, align="c", after=14)
    s = d["fio"]
    if d["yil"]:
        s += ", %s-yilda tug'ilgan," % d["yil"]
    s += " hozirda %s." % d["joy"]
    if d["muddat"]:
        s += " Mazkur faoliyat muddati: %s." % d["muddat"]
    _body(doc, s)
    _body(doc, d["sifat"])
    if d["yutuq"]:
        _body(doc, "Erishgan yutuqlari: " + d["yutuq"])
    _body(doc, "Tavsifnoma %s taqdim etish uchun berildi." % (d["kimga"] or "talab qilingan joyga"))
    _p(doc, "", after=22)
    tt = doc.add_table(rows=1, cols=2)
    a, b = tt.rows[0].cells
    _p(a, (d["imzo"] or "Rahbar") + "\n" + _today(), size=13, first=True)
    _p(b, "Imzo: ____________", size=13, align="r", first=True)
    return doc


def build_ishonchnoma(d, photo=None):
    doc = _doc((2, 2, 3, 1.5), 14)
    _p(doc, "ISHONCHNOMA", bold=True, size=16, align="c", after=6)
    _p(doc, "%s, %s" % (d["joy"] or "Toshkent shahri", _today()), size=13, align="c", after=14)
    a = "Men, %s%s, ushbu ishonchnoma orqali %s%s ga quyidagi ishlarni bajarishga ishonch bildiraman:" % (
        d["fio"], (" (%s)" % d["fio_info"]) if d["fio_info"] else "", d["vakil"], (" (%s)" % d["vakil_info"]) if d["vakil_info"] else "")
    _body(doc, a)
    _body(doc, d["vakolat"])
    _body(doc, "Ishonchnoma %s muddatga beriladi." % (d["muddat"] or "bir yil"))
    _body(doc, "Eslatma: ayrim harakatlar uchun ishonchnoma notarial tasdiqlanishi talab qilinishi mumkin.", 12, False)
    _sign(doc, "Ishonch bildiruvchi: " + d["fio"])
    return doc


BUILD = {"rezyume": build_rezyume, "ariza": build_ariza, "tarjimai": build_tarjimai, "motiv": build_motiv,
         "tushuntirish": build_tushuntirish, "tavsifnoma": build_tavsifnoma, "ishonchnoma": build_ishonchnoma}
NAME = {"rezyume": "Rezyume", "ariza": "Ariza", "tarjimai": "Tarjimai_hol", "motiv": "Motivatsion_xat", "tushuntirish": "Tushuntirish_xati",
        "tavsifnoma": "Tavsifnoma", "ishonchnoma": "Ishonchnoma"}


def build(key, d, photo=None):
    """(docx baytlari, fayl nomi)"""
    doc = BUILD[key](d, photo)
    buf = io.BytesIO()
    doc.save(buf)
    safe = re.sub(r"[^A-Za-z0-9_'-]+", "_", d.get("fio") or d.get("kimdan_fio") or "")[:40].strip("_") or "hujjat"
    return buf.getvalue(), "%s_%s.docx" % (NAME[key], safe)
