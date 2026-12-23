"""Titul varaqlari: shablonlar (titles/*.docx) ni to'ldirish, Word ishiga qo'shish va slaydga birinchi slayd qilib qo'yish.

Kitob (portret) shablonlar — mustaqil ish / referat uchun, albom (landshaft) shablonlar — slayd uchun.
Til: ishning tili (uz / ru / en) bo'yicha shablonlar chiqadi.
"""
import copy
import datetime as dt
import io
import logging
import os
import re
import zipfile

log = logging.getLogger(__name__)
DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "titles")

# kalit: (fayl, til, albom?, tugma nomi, slayddagi sarlavha)
CATALOG = {
    "uz_mustaqil":   ("uz", False, "Mustaqil ish", "MUSTAQIL ISH"),
    "uz_qayta":      ("uz", False, "Qayta topshirish", "QAYTA TOPSHIRISH"),
    "uz_referat":    ("uz", False, "Referat", "REFERAT"),
    "ru_samost":     ("ru", False, "Самостоятельная работа", "САМОСТОЯТЕЛЬНАЯ РАБОТА"),
    "ru_otrabotka":  ("ru", False, "Отработка", "ОТРАБОТКА"),
    "ru_referat":    ("ru", False, "Реферат", "РЕФЕРАТ"),
    "en_indep":      ("en", False, "Independent work", "INDEPENDENT WORK"),
    "uz_mustaqil_l": ("uz", True, "Mustaqil ish", "MUSTAQIL ISH"),
    "uz_prez_l":     ("uz", True, "Prezentatsiya", "PRESENTATSIYA"),
    "ru_samost_l":   ("ru", True, "Самостоятельная работа", "САМОСТОЯТЕЛЬНАЯ РАБОТА"),
    "ru_prez_l":     ("ru", True, "Презентация", "ПРЕЗЕНТАЦИЯ"),
    "en_indep_l":    ("en", True, "Independent work", "INDEPENDENT WORK"),
}

# To'ldiriladigan maydonlar va savollar (til bo'yicha)
FIELDS = ["fak", "kaf", "name", "group", "teacher"]
ASK_FIELDS = ["otm", "city"]      # talabadan so'raladigan yagona maydonlar (qolganini qo'lda yozadi)
ASK = {
    "uz": {"otm": ("Universitet (OTM) nomi", "Masalan: Samarqand davlat universiteti"), "city": ("Shahar", "Masalan: Samarqand"),
           "fak": ("Fakultet nomi", "Masalan: Vagonlar"), "kaf": ("Kafedra nomi", "Masalan: Vagonlar va vagon xo'jaligi"),
           "name": ("Talabaning ism-familiyasi", "Masalan: Karimov Ali"), "group": ("Guruh raqami", "Masalan: 21-01"),
           "teacher": ("Qabul qiluvchi o'qituvchi", "Masalan: Rahimov B.")},
    "ru": {"otm": ("Название вуза", "Например: Самаркандский государственный университет"), "city": ("Город", "Например: Самарканд"),
           "fak": ("Факультет", "Например: Вагоны"), "kaf": ("Название кафедры", "Например: Вагоны и вагонное хозяйство"),
           "name": ("Фамилия и имя студента", "Например: Каримов Али"), "group": ("Номер группы", "Например: 21-01"),
           "teacher": ("Преподаватель (проверил)", "Например: Рахимов Б.")},
    "en": {"otm": ("University name", "e.g. Samarkand State University"), "city": ("City", "e.g. Samarkand"),
           "fak": ("Faculty name", "e.g. Wagons"), "kaf": ("Department name", "e.g. Wagons and wagon facilities"),
           "name": ("Student's full name", "e.g. Karimov Ali"), "group": ("Group number", "e.g. 21-01"),
           "teacher": ("Teacher (accepted by)", "e.g. Rahimov B.")},
}
NEEDS_FAK = {"uz", "en"}     # ruscha shablonlarda fakultet yo'q


def available(lang, landscape):
    """[(kalit, tugma nomi)] — ish tili va yo'nalishi bo'yicha."""
    lang = lang if lang in ("uz", "ru", "en") else "uz"
    return [(k, v[2]) for k, v in CATALOG.items() if v[0] == lang and v[1] == bool(landscape)]


def fields_for(key):
    return list(ASK_FIELDS)


# sarlavha (universitet nomi) paragraflari: (birinchi, oxirgi) indeks
_HEADP = {"uz_mustaqil": (0, 3), "uz_qayta": (0, 3), "uz_referat": (0, 3), "uz_mustaqil_l": (0, 0), "uz_prez_l": (0, 0),
          "ru_samost": (0, 0), "ru_otrabotka": (0, 0), "ru_referat": (0, 0), "ru_samost_l": (0, 0), "ru_prez_l": (0, 0),
          "en_indep": (0, 2), "en_indep_l": (0, 2)}
_CITY_WORDS = ("Toshkent", "Ташкент", "Tashkent")


def _otm_text(vals):
    v = (vals.get("otm") or "").strip()
    return v.upper() if v else "_" * 34


def _city_text(vals):
    v = (vals.get("city") or "").strip()
    return v if v else "_" * 12


def _set_header(paras, key, vals):
    """TDTU nomi va logotipini olib tashlab, o'rniga talaba yozgan OTM nomini qo'yadi."""
    a, b = _HEADP[key]
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    for i in range(a, b + 1):
        p = paras[i]
        for hl in p._p.findall(W + "hyperlink"):      # havola ichidagi yozuvni ochamiz
            for ch in list(hl):
                hl.addprevious(ch)
            hl.getparent().remove(hl)
        runs = list(p.runs)
        keep = next((r for r in runs if (r.text or "").strip()), runs[0] if runs else None)
        keep_xml = keep._r if keep is not None else None
        for r in runs:                       # logotip (drawing) ham shu yerda o'chadi
            if r._r is not keep_xml:
                r._r.getparent().remove(r._r)
        if keep_xml is not None:
            for ch in list(keep_xml):
                if ch.tag in (W + "drawing", W + "pict", W + "br", W + "tab"):
                    keep_xml.remove(ch)
            for t in keep_xml.findall(W + "t"):
                t.getparent().remove(t)
            if i == a:
                from docx.text.run import Run
                Run(keep_xml, p).text = _otm_text(vals)


# ----------------------------------------------------------------------------- docx to'ldirish
# paragraf indeksi -> shablon. {nom:kenglik}; {gap} = asl nusxadagi katta bo'shliq.
_UZ_P = {5: "«{fak:24}» fakulteti", 6: "«{kaf:24}» kafedrasi", 11: "Mavzu: {mavzu:70}",
         15: "Bajardi: {group:8} guruh talabasi", 16: "{name:30}", 17: "Qabul qildi: {teacher:22}", 22: "Toshkent – {year}"}
_UZ_L = {2: "«{fak:24}» fakulteti", 3: "«{kaf:24}» kafedrasi", 7: "Mavzu: {mavzu:70}",
         9: "Bajardi: {group:8} guruh talabasi", 10: "{name:30}", 11: "Qabul qildi: {teacher:22}", 14: "Toshkent – {year}"}
_RU_P = {2: "«{kaf:32}» Кафедра", 10: "НА ТЕМУ: {mavzu:50}", 11: "", 15: "Выполнил: {name:28}",
         16: "{group:36}", 17: "Проверил: {teacher:28}", 22: "Ташкент {year}"}
_SPEC = {
    "uz_mustaqil": _UZ_P,
    "uz_referat": _UZ_P,
    "uz_qayta": {5: "«{fak:24}» fakulteti", 6: "«{kaf:24}» kafedrasi", 11: "Mavzu: {mavzu:70}",
                 13: "Bajardi: {group:8} guruh talabasi", 14: "{name:30}", 15: "Qabul qildi: {teacher:22}",
                 20: "Toshkent – {year}"},
    "uz_mustaqil_l": _UZ_L,
    "uz_prez_l": {2: "«{fak:24}» fakulteti", 3: "«{kaf:24}» kafedrasi", 7: "Mavzu: {mavzu:70}",
                  9: "Bajardi: {group:8} guruh talabasi", 10: "{name:30}", 11: "Qabul qildi: {teacher:22}",
                  14: "Toshkent – {year}"},
    "en_indep": {4: "«{fak:24}» faculty", 5: "«{kaf:24}» department", 10: "Theme: {mavzu:70}",
                 13: "Done by: {group:8} group student", 14: "{name:30}", 15: "Accepted: {teacher:22}",
                 20: "Tashkent – {year}"},
    "en_indep_l": {9: "Written by: {group:8} group student", 10: "{name:30}", 11: "Checked by: {teacher:22}",
                   14: "Tashkent – {year}"},
    "ru_referat": _RU_P,
    "ru_samost": _RU_P,
    "ru_otrabotka": {1: "!«{kaf:20}»", 8: "НА ТЕМУ: {mavzu:50}", 9: "", 12: "Выполнил: {name:28}",
                     13: "{group:24}{gap}Проверил: {teacher:16}", 19: "Ташкент {year}"},
    "ru_samost_l": {1: "«{kaf:32}»", 8: "НА ТЕМУ: {mavzu:50}", 9: "", 11: "Выполнил: {name:28}{gap}Проверил: {teacher:24}",
                    14: "Ташкент {year}"},
    "ru_prez_l": {1: "«{kaf:32}»", 8: "НА ТЕМУ: {mavzu:50}", 9: "", 11: "Выполнил: {name:28}{gap}Проверил: {teacher:24}",
                  14: "Ташкент {year}"},
}
_TOK = re.compile(r"\{(\w+)(?::(\d+))?\}")


def _label_rpr(p):
    """Paragrafdagi yozuv (label) uslubi: harf bor birinchi run, bo'lmasa birinchisi."""
    runs = [r for r in p.runs if r._r is not None]
    pick = next((r for r in runs if re.search(r"[^\W\d_]", r.text or "")), runs[0] if runs else None)
    if pick is None or pick._r.rPr is None:
        return None
    return copy.deepcopy(pick._r.rPr)


def _clear_text_runs(p):
    for r in list(p.runs):
        if r._r.find(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}drawing") is not None:
            continue                      # logotipni saqlaymiz
        r._r.getparent().remove(r._r)


def _set_par(p, tpl, vals):
    from docx.oxml.ns import qn
    text = p.text
    lead = re.match(r"^[ \t\xa0]*", text).group(0)
    if tpl.startswith("!"):          # boshidagi bo'shliqlarni olib tashlash
        tpl, lead = tpl[1:], ""
    gaps = re.findall(r"[ \t\xa0]{12,}", text)
    gap = max(gaps, key=len) if gaps else "          "
    rpr = _label_rpr(p)
    _clear_text_runs(p)

    def add(txt, underline=False):
        if not txt:
            return
        r = p.add_run(txt)
        if rpr is not None:
            old = r._r.rPr
            if old is not None:
                r._r.remove(old)
            r._r.insert(0, copy.deepcopy(rpr))
        if underline:
            r.underline = True

    if lead:
        add(lead)
    pos = 0
    for m in _TOK.finditer(tpl):
        add(tpl[pos:m.start()])
        name, width = m.group(1), int(m.group(2) or 0)
        if name == "gap":
            add(gap)
        else:
            v = (vals.get(name) or "").strip()
            if v and name == "year":
                add(v)
            elif v:
                add(v + " " * max(0, width - len(v)), underline=True)
            else:
                add("_" * width)
        pos = m.end()
    add(tpl[pos:])


def fill(key, fields, out_path):
    """Shablonni to'ldirib saqlaydi. fields: fak, kaf, mavzu, name, group, teacher, year."""
    import docx
    lang = CATALOG[key][0]
    d = docx.Document(os.path.join(DIR, key + ".docx"))
    vals = dict(fields or {})
    vals.setdefault("year", str(dt.date.today().year))
    spec = _SPEC[key]
    paras = d.paragraphs
    city = _city_text(vals)
    for idx, tpl in spec.items():
        if idx < len(paras):
            for w in _CITY_WORDS:
                tpl = tpl.replace(w, city)
            _set_par(paras[idx], tpl, vals)
    _set_header(paras, key, vals)
    d.save(out_path)
    return out_path


# ----------------------------------------------------------------------------- Word ishiga qo'shish
def prepend_docx(body_path, key, fields, out_path=None):
    """Tayyor ish (docx) ning boshiga to'ldirilgan titul varaqni alohida bo'lim sifatida qo'yadi."""
    import docx
    from docx.oxml.ns import qn
    out_path = out_path or body_path
    tmp = body_path + ".titul.docx"
    fill(key, fields, tmp)
    tdoc = docx.Document(tmp)
    body = docx.Document(body_path)
    tbody = tdoc.element.body
    sect = tbody.find(qn("w:sectPr"))
    elems = [e for e in tbody if e.tag != qn("w:sectPr")]
    # titul bo'limi oxiri: sectPr oxirgi paragraf ichiga (keyingi sahifadan boshlanadi)
    last_p = [e for e in elems if e.tag == qn("w:p")][-1]
    new_sect = copy.deepcopy(sect)
    for tag in ("w:headerReference", "w:footerReference"):
        for x in new_sect.findall(qn(tag)):
            new_sect.remove(x)
    for x in new_sect.findall(qn("w:type")):
        new_sect.remove(x)
    ppr = last_p.find(qn("w:pPr"))
    if ppr is None:
        from docx.oxml import OxmlElement
        ppr = OxmlElement("w:pPr")
        last_p.insert(0, ppr)
    ppr.append(new_sect)
    # rasm (logotip) bog'lanishlarini ko'chirish
    rmap = {}
    for e in elems:
        for blip in e.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
            rid = blip.get(qn("r:embed"))
            if rid and rid not in rmap:
                part = tdoc.part.related_parts[rid]
                new_rid, _ = body.part.get_or_add_image(io.BytesIO(part.blob))
                rmap[rid] = new_rid
            if rid:
                blip.set(qn("r:embed"), rmap[rid])
    first = body.element.body[0]
    # ishning o'z boshidagi bo'sh "yangi sahifa" paragrafi bo'lsa — olib tashlaymiz (bo'sh varaq chiqmasin)
    if first.tag == qn("w:p") and not "".join(first.itertext()).strip() \
            and any(b.get(qn("w:type")) == "page" for b in first.iter(qn("w:br"))):
        body.element.body.remove(first)
        first = body.element.body[0]
    for e in elems:
        first.addprevious(copy.deepcopy(e))
    body.save(out_path)
    try:
        os.remove(tmp)
    except OSError:
        pass
    return out_path


# ----------------------------------------------------------------------------- slayd
def _logo_bytes(key):
    with zipfile.ZipFile(os.path.join(DIR, key + ".docx")) as z:
        for n in z.namelist():
            if n.startswith("word/media/"):
                return z.read(n)
    return None


_HEAD = {
    "uz": ["O'ZBEKISTON RESPUBLIKASI TRANSPORT VAZIRLIGI", "TOSHKENT DAVLAT TRANSPORT UNIVERSITETI"],
    "ru": ["ТАШКЕНТСКИЙ ГОСУДАРСТВЕННЫЙ ТРАНСПОРТНЫЙ УНИВЕРСИТЕТ"],
    "en": ["MINISTRY OF TRANSPORT OF THE REPUBLIC OF UZBEKISTAN", "TASHKENT STATE TRANSPORT UNIVERSITY"],
}
_WORDS = {
    "uz": dict(fak="«%s» fakulteti", kaf="«%s» kafedrasi", theme="Mavzu: ", by="Bajardi: ", grp="%s guruh talabasi",
               acc="Qabul qildi: ", city="Toshkent – "),
    "ru": dict(fak="", kaf="«%s» кафедра", theme="НА ТЕМУ: ", by="Выполнил: ", grp="гр. %s",
               acc="Проверил: ", city="Ташкент "),
    "en": dict(fak="«%s» faculty", kaf="«%s» department", theme="Theme: ", by="Done by: ", grp="%s group student",
               acc="Accepted: ", city="Tashkent – "),
}


def _build_slide(prs, key, fields):
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Emu, Inches, Pt
    lang, _l, _label, big = CATALOG[key]
    W = _WORDS[lang]
    f = dict(fields or {})
    year = f.get("year") or str(dt.date.today().year)
    sw, sh = prs.slide_width, prs.slide_height
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    k = sw / Inches(13.333)          # 16:9 dan boshqa o'lchamlar uchun moslash

    def box(x, y, w, h, text, size, bold=False, italic=False, align=PP_ALIGN.LEFT, underline=False, anchor=MSO_ANCHOR.TOP):
        tb = slide.shapes.add_textbox(int(Inches(x) * k), int(Inches(y) * k), int(Inches(w) * k), int(Inches(h) * k))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        p = tf.paragraphs[0]
        p.alignment = align
        r = p.add_run()
        r.text = text
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.italic = italic
        r.font.underline = underline
        r.font.name = "Times New Roman"
        r.font.color.rgb = RGBColor(0, 0, 0)
        return tb

    heads = [_otm_text(f)]
    box(0.8, 0.85, 11.7, 0.5, heads[0], 18, bold=True, align=PP_ALIGN.CENTER)
    ry = 1.95
    if lang in NEEDS_FAK and (f.get("fak") or True):
        v = (f.get("fak") or "").strip() or "_" * 22
        box(7.6, ry, 5.2, 0.35, W["fak"] % v, 12, italic=True, align=PP_ALIGN.RIGHT)
        ry += 0.35
    v = (f.get("kaf") or "").strip() or "_" * 22
    box(6.6 if lang == "ru" else 7.6, ry, 6.2 if lang == "ru" else 5.2, 0.35, W["kaf"] % v, 12, italic=True, align=PP_ALIGN.RIGHT)
    box(0.8, 2.75, 11.7, 0.95, big, 38, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    topic = (f.get("mavzu") or "").strip()
    box(1.2, 3.85, 10.9, 0.9, W["theme"] + (topic or "_" * 60), 18, bold=True)
    name = (f.get("name") or "").strip() or "_" * 22
    group = (f.get("group") or "").strip()
    teacher = (f.get("teacher") or "").strip() or "_" * 22
    gtxt = W["grp"] % group if group else (W["grp"] % ("_" * 6))
    if lang == "ru":
        box(6.2, 5.0, 6.6, 0.35, W["by"] + name + ((", " + gtxt) if group else ""), 14, align=PP_ALIGN.RIGHT)
        box(6.2, 5.4, 6.6, 0.35, W["acc"] + teacher, 14, align=PP_ALIGN.RIGHT)
    else:
        box(6.2, 5.0, 6.6, 0.35, W["by"] + gtxt, 14, align=PP_ALIGN.RIGHT)
        box(6.2, 5.38, 6.6, 0.35, name, 14, align=PP_ALIGN.RIGHT)
        box(6.2, 5.76, 6.6, 0.35, W["acc"] + teacher, 14, align=PP_ALIGN.RIGHT)
    box(0.8, 6.7, 11.7, 0.4, W["city"].replace("Toshkent", _city_text(f)).replace("Ташкент", _city_text(f)).replace("Tashkent", _city_text(f)) + year, 14, bold=True, align=PP_ALIGN.CENTER)
    return slide


def apply_pptx(path, key, fields, replace_cover=True):
    """Tayyor slayd faylining birinchi slaydini titul slayd bilan almashtiradi (yoki oldiga qo'shadi)."""
    from pptx import Presentation
    prs = Presentation(path)
    _build_slide(prs, key, fields)
    lst = prs.slides._sldIdLst
    ids = list(lst)
    new = ids[-1]
    lst.remove(new)
    lst.insert(0, new)
    if replace_cover and len(ids) > 1:
        old = list(lst)[1]
        rid = old.rId
        lst.remove(old)
        try:
            prs.part.drop_rel(rid)
        except Exception:  # noqa: BLE001
            pass
    prs.save(path)
    return path
