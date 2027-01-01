# -*- coding: utf-8 -*-
"""Kurs ishi / kurs loyihasi: topshiriq + namuna asosida hisob-kitob hujjati (docx) va AutoCAD chizmalari (DXF + PDF).

Bot oqimi (bitta handler, group -3, user_data["ks"] holati bilan):
  tur -> chizma (bor/yo'q) -> [format A1..A4, varaqlar soni] -> topshiriq -> namuna (majburiy) -> mavzu -> narx -> tayyor.
"""
import asyncio
import contextvars
import copy
import html
import io
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.constants import ParseMode
from telegram.ext import (ApplicationHandlerStop, CallbackQueryHandler, ContextTypes, MessageHandler, filters)

import dwg

log = logging.getLogger(__name__)
LABEL = "🔵 🎓 Kurs ishi / loyiha"


def _env(name, default):
    raw = re.sub(r"\D", "", str(os.environ.get(name) or ""))   # "10 000" kabi yozuvlar ham to'g'ri o'qiladi
    return int(raw) if raw else default


PRICE_BASE = {"ish": _env("KURS_ISHI_PRICE", 60000), "loyiha": _env("KURS_LOYIHA_PRICE", 90000)}
PRICE_SHEET = {"A4": _env("KURS_A4_PRICE", 15000), "A3": _env("KURS_A3_PRICE", 20000),
               "A2": _env("KURS_A2_PRICE", 30000), "A1": _env("KURS_A1_PRICE", 40000)}


# ----------------------------------------------------------------------------- AI
def _norm(s):
    return str(s or "").replace("\\\\", "@").replace("\\", "@")


class _CV:
    """Har bir buyurtma (oqim) uchun alohida qiymat: bir vaqtda ishlayotgan foydalanuvchilar aralashmasligi uchun."""

    def __init__(self, name, default):
        self._v = contextvars.ContextVar("kurs_" + name, default=default)

    def __getitem__(self, _i):
        return self._v.get()

    def __setitem__(self, _i, val):
        self._v.set(val)


_LANG = _CV("lang", "uz")
_LANGTXT = {"uz": "Matn o'zbek tilida (amaldagi lotin imlosi).", "uzc": "Matn o'zbek tilida (amaldagi lotin imlosi).",
            "uzn": "Matn o'zbek tilida (amaldagi lotin imlosi).",
            "ru": "ВЕСЬ текст, заголовки, подписи таблиц, метки (например «Актуальность темы.») и список литературы — на РУССКОМ языке."}
RU_L = {"O‘ZBEKISTON RESPUBLIKASI": "РЕСПУБЛИКА УЗБЕКИСТАН", "kafedrasi": "кафедра", "ta’lim yo‘nalishi": "направление",
        "-kurs talabasi": "курс, студент(ка)", "fanidan": "по дисциплине", "KURS LOYIHASI": "КУРСОВОЙ ПРОЕКТ",
        "KURS ISHI": "КУРСОВАЯ РАБОТА", "Mavzu: ": "Тема: ", "Ilmiy rahbar: ": "Научный руководитель: ",
        "kafedrasi mudiri": "заведующий кафедрой", "y.": "г.", "MUNDARIJA": "СОДЕРЖАНИЕ", "KIRISH": "ВВЕДЕНИЕ",
        "XULOSA": "ЗАКЛЮЧЕНИЕ", "FOYDALANILGAN ADABIYOTLAR RO‘YXATI": "СПИСОК ИСПОЛЬЗОВАННОЙ ЛИТЕРАТУРЫ",
        "-jadval.": "-таблица.", "Chizdi": "Разраб.", "Tekshirdi": "Проверил", "T.kontr.": "Т.контр.", "Tasdiq.": "Утв.",
        "Masshtab: ": "Масштаб: ", "Varaq: ": "Лист: "}


def _L(text):
    if _LANG[0] != "ru":
        return text
    t = str(text)
    for a, b in sorted(RU_L.items(), key=lambda kv: -len(kv[0])):
        t = t.replace(a, b)
    return t


_RULES = """Formulalar LaTeX'da, lekin teskari chiziq (\\) o'rniga "@" yoz (@frac{a}{b}, @sum, @alpha, @cdot, @sqrt{x}).
Matn ichidagi qisqa formulalar $...$ ichida. Sonlarni aniq hisobla, o'lchov birligini yoz."""


def _ctx(task, sample, topic):
    return (_LANGTXT.get(_LANG[0], "") + "\nFAN: %s\nMAVZU: %s\nSOHA TURI: %s\nTOPSHIRIQ (zadaniya):\n%s\n\nNAMUNA (tuzilish va uslub shu namunadagidek bo'lsin):\n%s"
            % (_FAN[0], topic, _AREA_TXT.get(_AREA[0], ""), task[:5000] if task else "(topshiriq berilmagan: mavzu va fan bo'yicha o'zing mos boshlang'ich ma'lumotlarni tanla)",
               (sample[:4000] if (sample or "").strip() else "(namuna berilmagan: odatiy kurs ishi tuzilishi va ilmiy uslubga amal qil)")))


_FAN = _CV("fan", "")
_AREA = _CV("area", "calc")
_AREA_TXT = {"calc": "hisob-kitobli (amaliy fan): formulalar va raqamli hisob bo'ladi",
             "it": "dasturlash (IT): amaliy qism kod yozish va ishga tushirish natijalari; chizma yo'q",
             "theory": "nazariy / gumanitar (masalan huquq): hisob-kitob va chizma yo'q, tahlil va asoslash"}


def plan(task, sample, topic, kind, hint=""):
    import ai_engine
    what = "kurs loyihasi" if kind == "loyiha" else "kurs ishi"
    area = _AREA[0]
    if area == "theory":
        cats = "[\"I. Normativ-huquqiy hujjatlar\",\"II. Xalqaro hujjatlar va xorijiy qonunchilik\",\"III. Ilmiy adabiyotlar\",\"IV. Sud amaliyoti\",\"V. Internet manbalari\"]"
        bob2 = "II bob — tahliliy/amaliy-huquqiy qism (xorijiy tajriba, milliy mexanizmlar, takliflar)"
    elif area == "it":
        cats = "[\"I. Normativ hujjatlar va standartlar\",\"II. Darslik va o'quv qo'llanmalar\",\"III. Rasmiy texnik hujjatlar (documentation)\",\"IV. Internet manbalari\"]"
        bob2 = "II bob — amaliy qism: loyihalash, dasturni ishlab chiqish (kod, arxitektura, sinov, natijalar)"
    else:
        cats = "[\"I. Normativ hujjatlar va standartlar (ShNK, GOST, O'zDSt)\",\"II. Darslik va o'quv qo'llanmalar\",\"III. Ilmiy maqolalar\",\"IV. Internet manbalari\"]"
        bob2 = "II bob — HISOB (raschot) qismi: boshlang'ich ma'lumotlar, hisob sxemasi, asosiy hisoblar, tekshiruvlar, natijalar tahlili"
    p = ("Sen oliy o'quv yurti o'qituvchisisan. Talabaga %s uchun reja tuz.\n%s\n\n"
         "Namuna berilgan bo'lsa uning tuzilishiga, berilmagan bo'lsa odatiy tuzilishga amal qil: Kirish, I bob (2-3 band), II bob (2-3 band), Xulosa, Foydalanilgan adabiyotlar. "
         "I bob — nazariy asoslar; %s.\n"
         "Topshiriqdagi barcha boshlang'ich ma'lumotlarni 'params'ga yoz.\n"
         "JSON: {\"title\":\"ish nomi\",\"params\":\"boshlang'ich ma'lumotlar, qisqa\","
         "\"bob1\":{\"title\":\"I BOB. ... (bosh harflarda)\",\"subs\":[{\"title\":\"1.1. ...\",\"points\":[\"6-8 ta aniq masala\"]},{\"title\":\"1.2. ...\",\"points\":[...]}]},"
         "\"bob2\":{\"title\":\"II BOB. ...\",\"subs\":[{\"title\":\"2.1. ...\",\"points\":[...]},{\"title\":\"2.2. ...\",\"points\":[...]}]},"
         "\"literature\":{\"kategoriya nomi\":[\"to'liq bibliografik yozuv\", \"...\"]}}\n"
         "Adabiyot kategoriyalari: %s. Jami 25-35 ta manba. FAQAT haqiqatan mavjud: qonun, farmon, qaror, davlat standartlari (ShNK, GOST, O'zDSt) va taniqli darslik/monografiyalar (muallif, nomi, shahar, nashriyot, yil). ISBN, aniq sahifa raqami va havola (URL) YOZMA. Aniq bilmagan manbani yozma — kamroq bo'lsa ham mayli."
         % (what, _ctx(task, sample, topic), bob2, cats))
    if hint:
        p += "\n\nQO'SHIMCHA TALAB (albatta hisobga ol): " + str(hint)[:1500]
    d = ai_engine._json_call(p, max_tokens=5000, temperature=0.3)
    if not isinstance(d, dict) or not (d.get("bob1") or {}).get("subs") or not (d.get("bob2") or {}).get("subs"):
        raise ValueError("Reja tuzilmadi")
    return d


def intro(pl, task, sample, kind, topic):
    import ai_engine
    nm = "kurs loyihasining" if kind == "loyiha" else "kurs ishining"
    p = ("«%s» mavzusidagi %s KIRISH qismini yoz (fan: %s). Boshlang'ich ma'lumotlar: %s\n%s\n"
         "Har bir element — qalin yorliq + matn. Elementlar tartibi: Mavzuning dolzarbligi (3 abzats); Muammoning qo'yilishi; "
         "Mavzuning o'rganilganlik darajasi (olimlar/asarlar nomi bilan); %s maqsadi va vazifalari (vazifalar 'bullets' ro'yxatida, 5 ta); "
         "Tadqiqot obyekti va predmeti; Tadqiqot metodlari; %s nazariy va amaliy ahamiyati; %s tuzilishi.\n"
         "Hajm: 900-1200 so'z. {LANG} Hujjatda $...$ formula ishlatma.\n"
         "JSON: {\"items\":[{\"label\":\"Mavzuning dolzarbligi.\",\"text\":\"...\",\"bullets\":[]}]}"
         % (pl.get("title") or topic, nm, _FAN[0], str(pl.get("params"))[:800], _AREA_TXT.get(_AREA[0], ""),
            nm, nm, nm))
    p = p.replace("{LANG}", _LANGTXT.get(_LANG[0], ""))
    d = ai_engine._json_call(p, max_tokens=6000, temperature=0.3)
    return [it for it in (d.get("items") or []) if isinstance(it, dict)][:12]


def conclusion(pl, kind, summary):
    import ai_engine
    p = ("«%s» ishining XULOSA qismini yoz. Fan: %s.\nIsh tarkibi: %s\n"
         "Tuzilishi: umumiy xulosa abzatsi; 'Birinchidan, Ikkinchidan, ...' (6-8 ta xulosa); "
         "'Shu asosda quyidagi takliflar ilgari suriladi:' va 3-5 ta taklif (bullets); yakuniy abzats. Hajm 600-800 so'z. Hisob bo'lsa asosiy natijalarni sonlari bilan yoz.\n"
         "JSON: {\"paras\":[\"...\"],\"bullets\":[\"taklif...\"],\"final\":\"yakuniy abzats\"}\n{LANG}"
         % (pl.get("title"), _FAN[0], summary[:1800]))
    p = p.replace("{LANG}", _LANGTXT.get(_LANG[0], ""))
    d = ai_engine._json_call(p, max_tokens=4500, temperature=0.3)
    return d if isinstance(d, dict) else {}


def sub_part(pl, bob, sub, part, nparts, task, prev_tail="", extra=False, variant=False):
    """Band qismi (bloklar ro'yxati)."""
    import ai_engine
    area = _AREA[0]
    pts = [str(x) for x in (sub.get("points") or [])]
    half = max(1, len(pts) // nparts)
    mine = pts[(part - 1) * half: (part * half if part < nparts else len(pts))] or pts
    style = {"theory": "Huquqiy tahlil: normativ hujjat moddalari, doktrina, amaliyot misollari; kerak bo'lsa 1 ta qiyosiy jadval ('table' bloki).",
             "it": "Dasturiy loyihalash: arxitektura, ma'lumotlar tuzilishi, ishlaydigan KOD bloklari ('code', har biri 15-40 qator, oldidan tushuntirish), sinov natijalari; 1 ta jadval.",
             "calc": "Muhandislik/amaliy hisob: har bir hisob bosqichi — formula ('calc' bloki, 'eqs' da LaTeX), sonlarni qo'yish, natija; hisob sxemasi tavsifi; natijalar jadvali ('table'); tekshiruv va xulosa."}[area]
    if variant:
        more_v = " Bu bandni QAYTA yozish: oldingi variantdan farqli tuzilma, boshqa misollar va boshqa so'zlar ishlat."
    else:
        more_v = ""
    more = ("Bu bandning DAVOMI: oldingi matnni takrorlama, yangi masalalarni chuqurroq yoz." if extra
            else ("Bu bandning %d-qismi (jami %d)." % (part, nparts))) + more_v
    p = ("Ish: «%s», fan: %s. Boshlang'ich ma'lumotlar: %s\nBob: %s\nBand: «%s». %s\nShu qismda yoritiladigan masalalar: %s\n"
         "Oldingi qism oxiri (davomiylik uchun): %s\n\n%s\n%s\nUslub: ilmiy-rasmiy, aniq, faktlarga tayangan; zanjirsimon mantiq.\n"
         "HAJM: kamida 1400 so'z (matn bloklari, formulalar/kod bundan tashqari). Qisqa yozma.\n"
         "JSON: {\"blocks\":[{\"type\":\"p\",\"text\":\"abzats ($..$ formulalar)\"},"
         "{\"type\":\"table\",\"caption\":\"jadval nomi\",\"header\":[\"..\"],\"rows\":[[\"..\"]]},"
         "{\"type\":\"calc\",\"text\":\"hisob qadami\",\"eqs\":[\"LaTeX\"]},"
         "{\"type\":\"code\",\"text\":\"kod\\nqatorlari\",\"lang\":\"python\"},"
         "{\"type\":\"list\",\"items\":[\"band\"]}]}\n"
         "Bandning sarlavhasini yozma (u avtomatik)."
         % (pl.get("title"), _FAN[0], str(pl.get("params"))[:1200], bob.get("title"), sub.get("title"), more,
            "; ".join(mine)[:900], prev_tail[:400] or "—", _RULES, style))
    p = p.replace("{LANG}", _LANGTXT.get(_LANG[0], ""))
    d = ai_engine._json_call(p, max_tokens=9000, temperature=0.35)
    blocks = []
    for b in (d.get("blocks") or [])[:80]:
        if not isinstance(b, dict):
            continue
        typ = str(b.get("type") or "p")
        if typ == "code":
            blocks.append({"type": "code", "text": str(b.get("text") or ""), "lang": str(b.get("lang") or "")})
        elif typ == "table":
            hd = [str(x) for x in (b.get("header") or [])][:6]
            rows = [[str(c) for c in r][:len(hd) or 6] for r in (b.get("rows") or []) if isinstance(r, list)][:14]
            if hd and rows:
                blocks.append({"type": "table", "caption": str(b.get("caption") or ""), "header": hd, "rows": rows})
        elif typ == "list":
            blocks.append({"type": "list", "items": [_norm(x) for x in (b.get("items") or [])][:12]})
        else:
            blocks.append({"type": typ if typ in ("p", "calc") else "p", "text": _norm(b.get("text")),
                           "eqs": [_norm(e) for e in (b.get("eqs") or [])][:8]})
    return blocks


def _tail(blocks):
    for b in reversed(blocks or []):
        if b.get("type") == "p" and b.get("text"):
            return b["text"][-300:]
    return ""


def est_words(blocks):
    n = 0
    for b in blocks or []:
        t = b.get("type")
        if t in ("p", "calc"):
            n += len((b.get("text") or "").split()) + 14 * len(b.get("eqs") or [])
        elif t == "code":
            n += 7 * len((b.get("text") or "").splitlines())
        elif t == "list":
            n += sum(len(x.split()) + 6 for x in b.get("items") or [])
        elif t == "table":
            n += 20 + sum(len(" ".join(r).split()) + 4 for r in b.get("rows") or [])
    return n


def project_files(pl, task, sample):
    import ai_engine
    p = ("Dasturlash kurs ishi: «%s». Boshlang'ich ma'lumotlar: %s\nTopshiriq:\n%s\n\n"
         "Ishlaydigan loyiha fayllarini yoz (Python va/yoki HTML+CSS+JS; qo'shimcha kutubxonasiz yoki oddiy). "
         "JSON: {\"files\":[{\"name\":\"main.py\",\"content\":\"to'liq kod\"}]} — 2-6 ta fayl, izohlar o'zbekcha, README.txt ni ham qo'sh."
         % (pl.get("title"), str(pl.get("params"))[:1200], task[:2500]))
    d = ai_engine._json_call(p, max_tokens=9000, temperature=0.2)
    out = []
    for f in (d.get("files") or [])[:8]:
        if isinstance(f, dict) and f.get("name") and f.get("content"):
            nm = re.sub(r"[^A-Za-z0-9._-]", "_", str(f["name"]))[:60]
            out.append((nm, str(f["content"])))
    return out


def drawings(pl, task, sample, fmt, n, w, h):
    import ai_engine
    p = ("Sen AutoCAD'da chizma chizuvchi muhandissan. Topshiriq asosida %d ta chizma varag'ini tasvirla (format %s).\n"
         "Chizish maydoni: %d x %d mm; koordinata boshi — maydonning pastki chap burchagi. Chizmani shu maydon ichiga SIG'DIR "
         "(masshtabni o'zing tanla va varaqda 'scale' deb yoz; barcha koordinatalar qog'ozdagi mm).\n"
         "Elementlar: {\"t\":\"line\",\"x1\":..,\"y1\":..,\"x2\":..,\"y2\":..,\"layer\":\"THICK|THIN|CENTER|HIDDEN\"}, "
         "{\"t\":\"rect\",\"x\":..,\"y\":..,\"w\":..,\"h\":..,\"layer\":..}, {\"t\":\"circle\",\"cx\":..,\"cy\":..,\"r\":..}, "
         "{\"t\":\"arc\",\"cx\":..,\"cy\":..,\"r\":..,\"a1\":..,\"a2\":..}, {\"t\":\"text\",\"x\":..,\"y\":..,\"h\":3.5,\"s\":\"matn\"}, "
         "{\"t\":\"dim\",\"x1\":..,\"y1\":..,\"x2\":..,\"y2\":..,\"offset\":8,\"text\":\"1200\"}, "
         "{\"t\":\"polyline\",\"pts\":[[x,y],...],\"closed\":false}.\n"
         "Qoidalar: GOST/ESKD — asosiy kontur THICK, o'lchamlar dim bilan (haqiqiy o'lcham yozuvi), o'q chiziqlari CENTER, "
         "ko'rinmas konturlar HIDDEN, kerakli kesim/ko'rinishlar, pozitsiya raqamlari va qisqa texnik talablar. "
         "Chizmadagi o'lchamlar hisob natijalari bilan mos bo'lsin. Yozuvlar tili: {DL}.\n\n"
         "Boshlang'ich ma'lumotlar: %s\nTopshiriq:\n%s\nNamuna:\n%s\n\n"
         "JSON: {\"sheets\":[{\"title\":\"varaq nomi\",\"subtitle\":\"ish nomi\",\"scale\":\"1:10\",\"entities\":[...]}]}"
         % (n, fmt, w, h, str(pl.get("params"))[:1500], task[:2500], sample[:1500]))
    p = p.replace("{DL}", "rus" if _LANG[0] == "ru" else "o'zbek (lotin)")
    out = []
    for attempt in range(2):
        d = ai_engine._json_call(p, max_tokens=12000, temperature=0.2)
        if isinstance(d, list):
            d = {"sheets": d}
        lst = d.get("sheets") or d.get("drawings") or d.get("varaqlar") or ([d] if d.get("entities") else [])
        out = [x for x in lst if isinstance(x, dict) and (x.get("entities") or x.get("elements"))]
        for x in out:
            if "entities" not in x:
                x["entities"] = x.get("elements")
        if out:
            break
        p += "\nMUHIM: 'sheets' ro'yxatida har bir varaqda kamida 30 ta element bo'lgan 'entities' massivi bo'lsin."
    return out[:n]


# ----------------------------------------------------------------------------- docx
PAGE_WORDS = 200          # 14 pt, 1,5 interval, 30/15/20/20 mm: bir betga taxminan so'z
MIN_PAGES = {"theory": 42, "calc": 42, "it": 42}


def _est_pages(intro_items, subs_blocks, concl, nlit):
    w = sum(len((i.get("text") or "").split()) + 6 * len(i.get("bullets") or []) for i in intro_items)
    pages = 2 + max(1, -(-w // PAGE_WORDS))                       # titul + mundarija + kirish
    pages += 0
    bobs = []
    for bob_subs in subs_blocks:
        tot = sum(est_words(b) for b in bob_subs)
        bobs.append(max(1, -(-tot // PAGE_WORDS)))
    cw = sum(len(x.split()) for x in concl.get("paras") or []) + sum(len(x.split()) + 6 for x in concl.get("bullets") or [])
    cw += len((concl.get("final") or "").split())
    return pages, bobs, max(1, -(-cw // PAGE_WORDS)), max(1, -(-(nlit * 22) // PAGE_WORDS))


def _fld(run, kind):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    e = OxmlElement("w:fldChar")
    e.set(qn("w:fldCharType"), kind)
    run._r.append(e)


def _toc(doc, entries):
    """Word TOC maydoni (ochilganda yangilanadi) + taxminiy sahifa raqamlari bilan tayyor ko'rinish."""
    from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
    from docx.oxml import OxmlElement
    from docx.shared import Mm, Pt
    first = True
    last = None
    for level, text, page in entries:
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.first_line_indent = 0
        pf.left_indent = Mm(0 if level == 1 else 8)
        pf.right_indent = Mm(8)
        pf.tab_stops.add_tab_stop(Mm(165), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
        if first:
            r0 = p.add_run()
            _fld(r0, "begin")
            r1 = p.add_run()
            it = OxmlElement("w:instrText")
            it.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            it.text = ' TOC \\o "1-2" \\h \\z \\u '
            r1._r.append(it)
            _fld(p.add_run(), "separate")
            first = False
        r = p.add_run(text + "\t" + str(page))
        r.bold = (level == 1)
        last = p
    if last is not None:
        _fld(last.add_run(), "end")


def _heading(doc, text, level, page_break=False):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm
    p = doc.add_paragraph(text, style="Heading %d" % level)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.page_break_before = page_break
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.first_line_indent = 0
    p.paragraph_format.space_before = 0
    p.paragraph_format.space_after = 0
    return p


def _table(doc, blk, number):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.first_line_indent = 0
    cap.paragraph_format.keep_with_next = True
    r = cap.add_run(("%d" % number) + _L("-jadval.") + " %s" % (blk.get("caption") or ""))
    r.bold = True
    hd, rows = blk["header"], blk["rows"]
    t = doc.add_table(rows=1 + len(rows), cols=len(hd))
    t.style = "Table Grid"
    for j, h in enumerate(hd):
        c = t.rows[0].cells[j]
        c.text = ""
        pr = c.paragraphs[0]
        pr.paragraph_format.first_line_indent = 0
        pr.paragraph_format.line_spacing = 1.0
        pr.alignment = WD_ALIGN_PARAGRAPH.CENTER
        rr = pr.add_run(h)
        rr.bold, rr.font.size = True, Pt(12)
        sh = OxmlElement("w:shd")
        sh.set(qn("w:val"), "clear")
        sh.set(qn("w:color"), "auto")
        sh.set(qn("w:fill"), "E7E6E6")
        c._tc.get_or_add_tcPr().append(sh)
    trpr = t.rows[0]._tr.get_or_add_trPr()
    trpr.append(OxmlElement("w:tblHeader"))
    for i, row in enumerate(rows, 1):
        for j in range(len(hd)):
            c = t.rows[i].cells[j]
            c.text = ""
            pr = c.paragraphs[0]
            pr.paragraph_format.first_line_indent = 0
            pr.paragraph_format.line_spacing = 1.0
            pr.alignment = WD_ALIGN_PARAGRAPH.LEFT
            pr.add_run(row[j] if j < len(row) else "").font.size = Pt(12)
    doc.add_paragraph("").paragraph_format.first_line_indent = 0


def _render_blocks(doc, blocks, counter):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt
    import nazmex
    for b in blocks:
        typ = b.get("type")
        if typ == "table":
            counter[0] += 1
            _table(doc, b, counter[0])
        elif typ == "code":
            p = doc.add_paragraph()
            p.paragraph_format.first_line_indent = 0
            p.paragraph_format.line_spacing = 1.0
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(b.get("text") or "")
            r.font.name, r.font.size = "Courier New", Pt(10)
        elif typ == "list":
            for it in b.get("items") or []:
                p = doc.add_paragraph()
                p.paragraph_format.first_line_indent = Mm(12.5)
                nazmex._add_text_with_math(p, "— " + str(it))
        elif typ == "calc":
            p = doc.add_paragraph()
            nazmex._add_text_with_math(p, b.get("text") or "")
            for eq in b.get("eqs") or []:
                q = nazmex._display(doc, eq)
                q.paragraph_format.first_line_indent = 0
        else:
            p = doc.add_paragraph()
            nazmex._add_text_with_math(p, b.get("text") or "")


def build_docx(pl, kind, fan, topic, intro_items, bobs, concl, est_pages_list):
    """bobs: [(bob_dict, [(sub_dict, blocks), ...]), ...]; est_pages_list: mundarija uchun taxminiy sahifalar."""
    import datetime
    import docx
    from docx.enum.section import WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt
    doc = docx.Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Mm(30), Mm(15), Mm(20), Mm(20)
    sec.footer_distance = Mm(10)
    sec.different_first_page_header_footer = True
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _fld(fp.add_run(), "begin")
    from docx.oxml import OxmlElement
    ir = fp.add_run()
    it = OxmlElement("w:instrText")
    it.text = "PAGE"
    ir._r.append(it)
    _fld(fp.add_run(), "end")
    nm = doc.styles["Normal"]
    nm.font.name, nm.font.size = "Times New Roman", Pt(14)
    nm.element.rPr.rFonts.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}eastAsia", "Times New Roman")
    nm.paragraph_format.line_spacing = 1.5
    nm.paragraph_format.space_after = Pt(0)
    nm.paragraph_format.first_line_indent = Mm(12.5)
    nm.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    from docx.shared import RGBColor
    for name in ("Heading 1", "Heading 2"):
        st = doc.styles[name]
        st.font.name, st.font.size, st.font.bold = "Times New Roman", Pt(14), True
        st.font.color.rgb = RGBColor(0, 0, 0)
        st.element.rPr.rFonts.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}asciiTheme", "") if False else None
    # ---- titul (namuna bo'yicha; qolganini talaba qo'lda to'ldiradi)
    yr = datetime.date.today().year

    def tl(text, bold=True, align="c", blank=0):
        p = doc.add_paragraph()
        p.paragraph_format.first_line_indent = 0
        p.alignment = {"c": WD_ALIGN_PARAGRAPH.CENTER, "r": WD_ALIGN_PARAGRAPH.RIGHT, "l": WD_ALIGN_PARAGRAPH.LEFT}[align]
        if text:
            p.add_run(text).bold = bold
        for _ in range(blank):
            doc.add_paragraph("").paragraph_format.first_line_indent = 0
        return p
    tl(_L("O‘ZBEKISTON RESPUBLIKASI"))
    tl("_" * 38)
    tl("_" * 38)
    tl("", blank=0)
    tl("«" + "_" * 28 + "»")
    tl(_L("kafedrasi"))
    tl("")
    tl("_" * 20 + " " + _L("ta’lim yo‘nalishi"))
    tl("___ " + _L("-kurs talabasi") + " " + "_" * 24 + ("" if _LANG[0] == "ru" else " ning"))
    tl(("%s «%s»" % (_L("fanidan"), fan)) if _LANG[0] == "ru" else "«%s» fanidan" % fan)
    tl("")
    tl(_L("KURS LOYIHASI") if kind == "loyiha" else _L("KURS ISHI"))
    tl(_L("Mavzu: ") + topic)
    tl("")
    tl(_L("Ilmiy rahbar: ") + "_" * 26, align="r")
    tl("_" * 38, align="r")
    tl("")
    tl("«" + "_" * 20 + "»", align="l")
    tl(_L("kafedrasi mudiri") + "  " + "_" * 16, align="l")
    tl("%d %s  «_____»__________" % (yr, _L("y.")), align="l")
    for _ in range(5):
        tl("")
    tl("_" * 14 + " – %d" % yr)
    # ---- mundarija
    p = doc.add_paragraph()
    p.paragraph_format.page_break_before = True
    p.paragraph_format.first_line_indent = 0
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run(_L("MUNDARIJA")).bold = True
    entries = [(1, _L("KIRISH"), est_pages_list["kirish"])]
    for (bob, subs), pg in zip(bobs, est_pages_list["bobs"]):
        entries.append((1, bob.get("title"), pg[0]))
        for (sub, _), spg in zip(subs, pg[1:]):
            entries.append((2, sub.get("title"), spg))
    entries.append((1, _L("XULOSA"), est_pages_list["xulosa"]))
    entries.append((1, _L("FOYDALANILGAN ADABIYOTLAR RO‘YXATI"), est_pages_list["lit"]))
    _toc(doc, entries)
    # ---- kirish
    _heading(doc, _L("KIRISH"), 1, True)
    for it in intro_items:
        p = doc.add_paragraph()
        if it.get("label"):
            p.add_run(str(it["label"]).strip() + " ").bold = True
        import nazmex
        nazmex._add_text_with_math(p, _norm(it.get("text")))
        for bl in it.get("bullets") or []:
            q = doc.add_paragraph()
            q.paragraph_format.first_line_indent = Mm(12.5)
            q.add_run("— " + str(bl).strip())
    counter = [0]
    for bob, subs in bobs:
        _heading(doc, bob.get("title") or "", 1, True)
        for sub, blocks in subs:
            _heading(doc, sub.get("title") or "", 2)
            _render_blocks(doc, blocks, counter)
    # ---- xulosa
    _heading(doc, _L("XULOSA"), 1, True)
    for t in concl.get("paras") or []:
        doc.add_paragraph(str(t))
    if concl.get("bullets"):
        for i, t in enumerate(concl["bullets"], 1):
            q = doc.add_paragraph()
            q.add_run("%d) %s" % (i, str(t).strip()))
    if concl.get("final"):
        doc.add_paragraph(str(concl["final"]))
    # ---- adabiyotlar
    _heading(doc, _L("FOYDALANILGAN ADABIYOTLAR RO‘YXATI"), 1, True)
    n = 0
    lit = pl.get("literature") or {}
    if isinstance(lit, list):
        lit = {"": lit}
    for cat, items in lit.items():
        if cat:
            c = doc.add_paragraph()
            c.alignment = WD_ALIGN_PARAGRAPH.CENTER
            c.paragraph_format.first_line_indent = 0
            c.add_run(str(cat)).bold = True
        for s_ in items or []:
            n += 1
            q = doc.add_paragraph("%d. %s" % (n, str(s_).strip()))
            q.paragraph_format.first_line_indent = Mm(12.5)
    # mundarija maydoni Word ochilganda yangilansin
    st_el = doc.settings.element
    uf = OxmlElement("w:updateFields")
    uf.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", "true")
    st_el.append(uf)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ----------------------------------------------------------------------------- hajm, narx
SIZES = {
    "s": {"min": 30, "np": 2, "delta": -_env("KURS_SIZE_S_OFF", 10000), "label": "30+ bet", "time": "6–10"},
    "m": {"min": 42, "np": 2, "delta": 0, "label": "42+ bet (standart)", "time": "8–15"},
    "l": {"min": 56, "np": 3, "delta": _env("KURS_SIZE_L_ADD", 15000), "label": "56+ bet", "time": "12–20"},
}
PRICE_DEFENSE = _env("KURS_DEFENSE_PRICE", 5000)
PRICE_REWRITE = _env("KURS_REWRITE_PRICE", 3000)


def price(st):
    p = PRICE_BASE.get(st.get("kind"), PRICE_BASE["ish"])
    p += SIZES.get(st.get("size") or "m", SIZES["m"])["delta"]
    if st.get("draw"):
        p += PRICE_SHEET.get(st.get("fmt", "A3"), 20000) * int(st.get("sheets") or 1)
    if st.get("defense"):
        p += PRICE_DEFENSE
    return max(p, 1000)


# ----------------------------------------------------------------------------- yordamchilar
def _ctx_of(st):
    ui = st.get("ui")
    return {"fan": st.get("fan", ""), "area": st.get("area", "calc"), "ui": ui if ui in ("ru", "uzc", "uzn") else "uz"}


def _apply_ctx(c):
    _FAN[0] = c.get("fan", "")
    _AREA[0] = c.get("area", "calc")
    _LANG[0] = c.get("ui", "uz")


def _submit(ex, fn, *a):
    """Oqim ichida ham joriy buyurtma konteksti (fan, til, soha) saqlansin."""
    ctx = contextvars.copy_context()
    return ex.submit(ctx.run, fn, *a)


def _retry(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception as exc:  # noqa: BLE001
        log.warning("%s xatosi, qayta uriniladi: %s", getattr(fn, "__name__", "fn"), exc)
        return fn(*a, **kw)


_LIT_HOSTS = ("lex.uz", "gov.uz", "stat.uz", "norma.uz", "ziyonet.uz", "edu.uz", "un.org", "unesco.org", "worldbank.org", "who.int")


def _clean_lit_item(x):
    t = str(x or "").strip()
    t = re.sub(r"\s*ISBN[\s:\-]*[0-9Xx\-\s]{8,}", "", t)
    def _url(m):
        u = m.group(0)
        host = re.sub(r"^https?://", "", u).split("/")[0].lower()
        return u if any(host == h or host.endswith("." + h) for h in _LIT_HOSTS) else ""
    t = re.sub(r"https?://\S+", _url, t)
    t = re.sub(r"\s{2,}", " ", t).strip(" ,;")
    return t


def _clean_lit(pl):
    lit = pl.get("literature")
    seen = set()

    def fix(items):
        out = []
        for x in items or []:
            t = _clean_lit_item(x)
            key = re.sub(r"\W+", "", t.lower())[:60]
            if len(t) < 12 or key in seen:
                continue
            seen.add(key)
            out.append(t)
        return out[:14]
    if isinstance(lit, dict):
        new = {}
        for k, v in lit.items():
            v = fix(v if isinstance(v, list) else [])
            if v:
                new[str(k)] = v
        pl["literature"] = new
    elif isinstance(lit, list):
        pl["literature"] = {"": fix(lit)}
    else:
        pl["literature"] = {}
    return pl


def _nlit(pl):
    lit = pl.get("literature") or {}
    return sum(len(v) for v in lit.values()) if isinstance(lit, dict) else len(lit)


def _fix_plan(pl):
    for k in ("bob1", "bob2"):
        pl[k]["subs"] = [x for x in (pl[k].get("subs") or []) if isinstance(x, dict) and x.get("title")][:3]
        for x in pl[k]["subs"]:
            x["points"] = [str(p) for p in (x.get("points") or [])][:10]
        if not pl[k]["subs"]:
            raise ValueError("Reja tuzilmadi")
    pl["title"] = str(pl.get("title") or "")[:300]
    return _clean_lit(pl)


def plan_for(st, hint=""):
    """Reja (to'lovdan oldin ko'rsatish uchun)."""
    _apply_ctx(_ctx_of(st))
    pl = _retry(plan, st.get("task", ""), st.get("sample", ""), st.get("topic", ""), st.get("kind", "ish"), hint)
    return _fix_plan(pl)


def revise_plan(st, pl, instruction):
    """Foydalanuvchi talabi bo'yicha bob/band tuzilmasini o'zgartirish. Adabiyot va ma'lumotlar saqlanadi."""
    import ai_engine
    _apply_ctx(_ctx_of(st))
    cur = {"title": pl.get("title"), "bob1": {"title": pl["bob1"].get("title"), "subs": pl["bob1"]["subs"]},
           "bob2": {"title": pl["bob2"].get("title"), "subs": pl["bob2"]["subs"]}}
    import json
    p = ("Kurs ishi rejasi (JSON):\n%s\n\nFoydalanuvchi talabi: %s\n\n"
         "Rejani shu talab bo'yicha o'zgartir. Har bir bobda 2-3 band bo'lsin, har bandda 'points' (6-8 ta aniq masala). "
         "Talab bilan bog'liq bo'lmagan qismlarni o'zgartirma. %s\nFan: %s. Mavzu: %s.\n"
         "JSON (xuddi shu tuzilma): {\"title\":\"..\",\"bob1\":{\"title\":\"I BOB. ..\",\"subs\":[{\"title\":\"1.1. ..\",\"points\":[\"..\"]}]},"
         "\"bob2\":{\"title\":\"II BOB. ..\",\"subs\":[...]}}"
         % (json.dumps(cur, ensure_ascii=False)[:6000], instruction[:1500], _LANGTXT.get(_LANG[0], ""), _FAN[0], st.get("topic", "")))
    d = _retry(ai_engine._json_call, p, max_tokens=4000, temperature=0.3)
    if not isinstance(d, dict) or not (d.get("bob1") or {}).get("subs") or not (d.get("bob2") or {}).get("subs"):
        raise ValueError("Reja o'zgarmadi")
    new = copy.deepcopy(pl)
    new["title"] = d.get("title") or pl.get("title")
    for k in ("bob1", "bob2"):
        new[k] = {"title": str((d[k] or {}).get("title") or pl[k].get("title")), "subs": d[k].get("subs")}
    return _fix_plan(new)


def plan_text(pl):
    e = html.escape
    lines = ["📌 <b>%s</b>" % e(str(pl.get("title") or "")), "", "• KIRISH"]
    for k in ("bob1", "bob2"):
        lines.append("• <b>%s</b>" % e(str(pl[k].get("title") or "")))
        for sub in pl[k]["subs"]:
            lines.append("     – %s" % e(str(sub.get("title") or "")))
    lines += ["• XULOSA", "• FOYDALANILGAN ADABIYOTLAR (%d ta)" % _nlit(pl)]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- yig'ish va generatsiya
def _assemble(state):
    """Holatdan Word hujjat yig'adi (mundarija sahifalari bilan). -> (docx_bytes, taxminiy_bet)"""
    _apply_ctx(state["ctx"])
    pl, bobs_in, sb = state["pl"], state["bobs"], state["blocks"]
    intro_items, concl = state["intro"], state["concl"]
    nlit = _nlit(pl)
    pg = 3
    est = {"kirish": pg}
    pg += max(1, -(-sum(len((i.get("text") or "").split()) + 6 * len(i.get("bullets") or []) for i in intro_items) // PAGE_WORDS))
    est["bobs"] = []
    bobs_out = []
    for bi, b in enumerate(bobs_in):
        subs_out = [(sub, sb[(bi, si)]) for si, sub in enumerate(b["subs"])]
        cur = [pg, pg] + [int(pg + sum(est_words(sb[(bi, k)]) for k in range(1, si + 1)) / PAGE_WORDS)
                          for si in range(1, len(b["subs"]))]
        est["bobs"].append(cur)
        bobs_out.append((b, subs_out))
        pg += max(1, -(-sum(est_words(sb[(bi, k)]) for k in range(len(b["subs"]))) // PAGE_WORDS))
    est["xulosa"] = pg
    pg += max(1, -(-(sum(len(x.split()) for x in concl.get("paras") or []) + 120) // PAGE_WORDS))
    est["lit"] = pg
    docx_bytes = build_docx(pl, state["kind"], state["fan"], state["topic"] or pl.get("title") or "",
                            intro_items, bobs_out, concl, est)
    pages_est = pg + max(1, -(-(nlit * 22) // PAGE_WORDS))
    warn = []
    if state["ctx"]["ui"] in ("uzc", "uzn"):
        try:
            import uzscript
            docx_bytes = uzscript.convert_docx_bytes(docx_bytes, state["ctx"]["ui"])
        except Exception:  # noqa: BLE001
            log.warning("Yozuvga o'girib bo'lmadi", exc_info=True)
            warn.append("yozuvni o'girib bo'lmadi")
    return docx_bytes, pages_est, warn


def generate(task, sample, topic, st, progress=None):
    """Qaytaradi: {"docx", "dxf", "pdf", "warn", "files", "pages", "state"}"""
    def say(s):
        if progress:
            try:
                progress(s)
            except Exception:  # noqa: BLE001
                pass
    kind = st.get("kind", "ish")
    ctx = _ctx_of(st)
    _apply_ctx(ctx)
    size = SIZES.get(st.get("size") or "m", SIZES["m"])
    NP = size["np"]
    warn = []
    if st.get("plan"):
        pl = copy.deepcopy(st["plan"])
    else:
        say("1/5 Reja tuzilmoqda...")
        pl = plan_for(st)
    bobs_in = [pl["bob1"], pl["bob2"]]
    for b in bobs_in:
        b["subs"] = list(b["subs"])[:3]
    flat = [(bi, si) for bi, b in enumerate(bobs_in) for si in range(len(b["subs"]))]
    say("2/5 Matn yozilmoqda (kirish va boblar)...")
    results = {}
    failed = 0
    total_jobs = len(flat) * NP
    with ThreadPoolExecutor(max_workers=4) as ex:
        fi = _submit(ex, _retry, intro, pl, task, sample, kind, topic)
        futs = {}
        for bi, si in flat:
            for part in range(1, NP + 1):
                futs[(bi, si, part)] = _submit(ex, _retry, sub_part, pl, bobs_in[bi], bobs_in[bi]["subs"][si], part, NP, task)
        try:
            intro_items = fi.result(timeout=420)
        except Exception as exc:  # noqa: BLE001
            log.warning("Kirish xatosi: %s", exc)
            intro_items = []
            warn.append("kirish yozilmadi")
        for key, f in futs.items():
            try:
                results[key] = f.result(timeout=600)
            except Exception as exc:  # noqa: BLE001
                log.warning("Band qismi xatosi %s: %s", key, exc)
                results[key] = []
                failed += 1
                warn.append("%s-band %d-qism yozilmadi" % (bobs_in[key[0]]["subs"][key[1]].get("title", "")[:30], key[2]))
    if failed > max(2, total_jobs // 3) or not intro_items and failed:
        raise ValueError("Matnning katta qismi yozilmadi")
    sub_blocks = {(bi, si): [] for bi, si in flat}
    for (bi, si, part), bl in sorted(results.items()):
        sub_blocks[(bi, si)] += bl
    if not any(sub_blocks.values()):
        raise ValueError("Matn yozilmadi")
    nlit = _nlit(pl)

    def total_pages():
        by_bob = [[sub_blocks[(bi, si)] for si in range(len(b["subs"]))] for bi, b in enumerate(bobs_in)]
        base, bp, cp, lp = _est_pages(intro_items, by_bob, {"paras": ["x " * 650]}, nlit)
        return base + sum(bp) + cp + lp
    target = size["min"]
    rounds = 0
    while total_pages() < target and rounds < 3:
        rounds += 1
        say("3/5 Hajm to'ldirilmoqda (%d)..." % rounds)
        with ThreadPoolExecutor(max_workers=4) as ex:
            ff = {}
            for bi, si in flat:
                ff[(bi, si)] = _submit(ex, sub_part, pl, bobs_in[bi], bobs_in[bi]["subs"][si], 1, 1, task,
                                       _tail(sub_blocks[(bi, si)]), True)
            for key, f in ff.items():
                try:
                    sub_blocks[key] += f.result(timeout=600)
                except Exception as exc:  # noqa: BLE001
                    log.warning("To'ldirish xatosi: %s", exc)
    say("4/5 Xulosa va hujjat tayyorlanmoqda...")
    summary = "; ".join("%s: %s" % (b.get("title"), ", ".join(str(s.get("title")) for s in b["subs"])) for b in bobs_in)
    try:
        concl = _retry(conclusion, pl, kind, summary + ". " + str(pl.get("params"))[:600])
    except Exception as exc:  # noqa: BLE001
        log.warning("Xulosa xatosi: %s", exc)
        concl = {}
        warn.append("xulosa yozilmadi")
    state = {"pl": pl, "kind": kind, "fan": st.get("fan", ""), "topic": topic, "intro": intro_items, "bobs": bobs_in,
             "blocks": sub_blocks, "concl": concl, "ctx": ctx, "task": task}
    docx_bytes, pages_est, w2 = _assemble(state)
    warn += w2
    if pages_est < size["min"] * 0.8:
        warn.append("hajm taxminan %d bet (so'ralgan %d+): kerak bo'lsa bandlarni qayta yozdiring" % (pages_est, size["min"]))
    if nlit < 15:
        warn.append("adabiyotlar soni kam (%d ta): o'zingiz qo'shing" % nlit)
    dxf, pdf, files = [], None, []
    if st.get("area") == "it":
        say("5/5 Dastur fayllari yozilmoqda...")
        try:
            files = _retry(project_files, pl, task, sample)
        except Exception as exc:  # noqa: BLE001
            log.warning("Kod fayllari xatosi: %s", exc)
            warn.append("dastur fayllari yozilmadi")
    if st.get("draw"):
        say("5/5 Chizmalar chizilmoqda...")
        fmt = st.get("fmt", "A3")
        n = int(st.get("sheets") or 1)
        probe = dwg.Sheet(fmt)
        w, h = int(probe.ax1 - probe.ax0), int(probe.ay1 - probe.ay0)
        try:
            specs = drawings(pl, task, sample, fmt, n, w, h)
        except Exception as exc:  # noqa: BLE001
            log.warning("Chizma xatosi: %s", exc)
            specs = []
            warn.append("chizmalar chizilmadi (%s)" % str(exc)[:60])
        if not specs and not any("chizmalar" in x for x in warn):
            warn.append("chizmalar chizilmadi: qayta urinib ko'ring")
        sheets = []
        for i, sp in enumerate(specs, 1):
            sp["number"] = str(i)
            _sh = dwg.from_spec(sp, fmt)
            if _LANG[0] in ("uzc", "uzn"):
                import uzscript
                _sh.conv = lambda t, _l=_LANG[0]: uzscript.convert(t, _l)
            elif _LANG[0] == "ru":
                _sh.conv = _L
            sheets.append(_sh)
        for i, sh in enumerate(sheets, 1):
            dxf.append(("kurs_chizma_%d_%s.dxf" % (i, fmt), sh.to_dxf()))
        if sheets:
            pdf = dwg.sheets_to_pdf(sheets)
    return {"docx": docx_bytes, "dxf": dxf, "pdf": pdf, "warn": warn, "files": files, "pages": pages_est, "state": state}


def rewrite_sub(state, bi, si):
    """Bitta bandni qayta yozadi va yangi Word hujjat qaytaradi. Muvaffaqiyatda state yangilanadi."""
    _apply_ctx(state["ctx"])
    pl, bob = state["pl"], state["bobs"][bi]
    sub = bob["subs"][si]
    NP = 2
    with ThreadPoolExecutor(max_workers=2) as ex:
        fs = [_submit(ex, _retry, sub_part, pl, bob, sub, part, NP, state.get("task", ""), "", False, True)
              for part in range(1, NP + 1)]
        new = []
        for f in fs:
            new += f.result(timeout=600)
    if est_words(new) < 400:
        raise ValueError("Yangi matn yozilmadi")
    trial = dict(state)
    trial["blocks"] = dict(state["blocks"])
    trial["blocks"][(bi, si)] = new
    docx_bytes, pages_est, _w = _assemble(trial)
    state["blocks"][(bi, si)] = new
    return docx_bytes, pages_est


def defense(state):
    """Himoya paketi: slaydlar rejasi + nutq matni + komissiya savollari (Word)."""
    import ai_engine
    _apply_ctx(state["ctx"])
    pl = state["pl"]
    toc = "; ".join("%s: %s" % (b.get("title"), ", ".join(str(s.get("title")) for s in b["subs"])) for b in state["bobs"])
    p = ("«%s» kurs ishini HIMOYA qilish uchun tayyorla. Fan: %s. Ish tarkibi: %s\nBoshlang'ich ma'lumotlar: %s\n"
         "Slaydlar (10 ta): 1 Mavzu va dolzarbligi; 2 Maqsad va vazifalar; 3-4 I bob asosiy fikrlari; 5-7 II bob (hisob/amaliy qism) va natijalar; "
         "8 Asosiy natijalar; 9 Xulosa va takliflar; 10 E'tiboringiz uchun rahmat.\n"
         "Har slayd: 'title', 'bullets' (3-4 ta qisqa band) va 'speech' (talaba aytadigan matn, 60-90 so'z, jami nutq 3-4 daqiqa). "
         "Yana komissiya beradigan 10 ta ehtimoliy savol va qisqa javoblari ('qa', javob 2-4 jumla). "
         "Raqam va faktlar faqat ishdagi ma'lumotlarga mos bo'lsin, to'qima ma'lumot yozma. %s\n"
         "JSON: {\"slides\":[{\"title\":\"..\",\"bullets\":[\"..\"],\"speech\":\"..\"}],\"qa\":[{\"q\":\"..\",\"a\":\"..\"}]}"
         % (pl.get("title"), _FAN[0], toc[:1800], str(pl.get("params"))[:800], _LANGTXT.get(_LANG[0], "")))
    d = _retry(ai_engine._json_call, p, max_tokens=7000, temperature=0.4)
    slides = [x for x in (d.get("slides") or []) if isinstance(x, dict) and x.get("title")] if isinstance(d, dict) else []
    qa = [x for x in (d.get("qa") or []) if isinstance(x, dict) and x.get("q")] if isinstance(d, dict) else []
    if len(slides) < 6:
        raise ValueError("Himoya matni yozilmadi")
    import docx
    from docx.shared import Mm, Pt
    doc = docx.Document()
    sec = doc.sections[0]
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Mm(25), Mm(15), Mm(20), Mm(20)
    nm = doc.styles["Normal"]
    nm.font.name, nm.font.size = "Times New Roman", Pt(14)
    nm.paragraph_format.line_spacing = 1.15
    doc.add_heading("Himoya paketi: " + str(pl.get("title") or state.get("topic") or ""), level=1)
    doc.add_paragraph("Slaydlar rejasi va nutq matni. Slaydlarni botdagi «Prezentatsiya» bo‘limi orqali ham tayyorlashingiz mumkin.")
    for i, sl in enumerate(slides[:12], 1):
        doc.add_heading("%d-slayd. %s" % (i, str(sl.get("title"))), level=2)
        for b in (sl.get("bullets") or [])[:6]:
            doc.add_paragraph(str(b), style="List Bullet")
        if sl.get("speech"):
            r = doc.add_paragraph().add_run("Nutq: ")
            r.bold = True
            doc.paragraphs[-1].add_run(str(sl["speech"]))
    if qa:
        doc.add_heading("Komissiya savollari va javoblar", level=1)
        for i, x in enumerate(qa[:12], 1):
            r = doc.add_paragraph().add_run("%d. %s" % (i, str(x.get("q"))))
            r.bold = True
            doc.add_paragraph(str(x.get("a") or ""))
    out = io.BytesIO()
    doc.save(out)
    data = out.getvalue()
    if state["ctx"]["ui"] in ("uzc", "uzn"):
        try:
            import uzscript
            data = uzscript.convert_docx_bytes(data, state["ctx"]["ui"])
        except Exception:  # noqa: BLE001
            log.warning("Himoya yozuvini o'girib bo'lmadi", exc_info=True)
    return data


# ----------------------------------------------------------------------------- bot oqimi
def _kb(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in row] for row in rows])


def _money(n):
    return "{:,}".format(int(n)).replace(",", " ")


class Flow:
    """H — bot.py'dan beriladigan yordamchilar (circular import bo'lmasligi uchun)."""

    def __init__(self, H):
        self.H = H

    # ---- boshlash
    async def start(self, update, context):
        context.user_data["ks"] = {"stage": "kind", "ui": context.user_data.get("ui") or "uz"}
        await update.message.reply_text(
            "🎓 <b>Kurs ishi / kurs loyihasi</b>\n\nQaysi turini tayyorlaymiz?\n\n"
            "• <b>Kurs ishi</b> — %s so'mdan\n• <b>Kurs loyihasi</b> — %s so'mdan\n"
            "Chizma bo'lsa varaq narxi qo'shiladi.\n"
            "To'lashdan oldin <b>rejani ko'rib</b>, o'zgartirishingiz mumkin.\n\nBekor qilish: /cancel"
            % (_money(PRICE_BASE["ish"]), _money(PRICE_BASE["loyiha"])),
            reply_markup=_kb([[("📘 Kurs ishi", "ks:kind:ish"), ("📐 Kurs loyihasi", "ks:kind:loyiha")]]),
            parse_mode=ParseMode.HTML)

    # ---- tugmalar
    async def on_cb(self, update, context):
        q = update.callback_query
        await self.H["safe_answer"](q)
        parts = q.data.split(":")
        act = parts[1] if len(parts) > 1 else ""
        if act in ("rw", "rwp", "rwx"):
            await self._rewrite_cb(update, context, parts)
            raise ApplicationHandlerStop
        st = context.user_data.get("ks")
        if not st:
            await q.message.edit_text("Seans tugagan. Pastdagi «Kurs ishi / loyiha» tugmasini qayta bosing.")
            raise ApplicationHandlerStop
        stage = st.get("stage")
        if act == "kind":
            st["kind"] = parts[2]
            st["stage"] = "fan"
            await q.message.edit_text("📚 <b>Fan nomini</b> yozing (majburiy).\nMasalan: <i>Mashina detallari, Fuqarolik huquqi, Web dasturlash</i>\n\nBekor qilish: /cancel",
                                      parse_mode=ParseMode.HTML)
        elif act == "area":
            st["area"] = parts[2]
            st["stage"] = "hastask"
            await q.message.edit_text("📋 Sizda <b>topshiriq (zadaniya)</b> bormi?",
                                      reply_markup=_kb([[("✅ Bor", "ks:ht:1"), ("➖ Yo'q", "ks:ht:0")]]), parse_mode=ParseMode.HTML)
        elif act == "ht":
            if parts[2] == "1":
                await self._ask_task(q.message, st)
            else:
                st["task"] = ""
                await self._after_task(q.message, st)
        elif act == "tdone":
            if stage != "task":
                raise ApplicationHandlerStop
            if len(st.get("task", "")) < 20:
                await q.answer("Topshiriq juda qisqa.", show_alert=True)
                raise ApplicationHandlerStop
            await self._after_task(q.message, st)
        elif act == "draw":
            st["draw"] = parts[2] == "1"
            if st["draw"]:
                st["stage"] = "fmt"
                rows = [[("%s — %s so'm/varaq" % (f, _money(PRICE_SHEET[f])), "ks:fmt:" + f)] for f in ("A1", "A2", "A3", "A4")]
                await q.message.edit_text("Chizma formatini tanlang:", reply_markup=_kb(rows))
            else:
                await self._ask_size(q.message, st, edit=True)
        elif act == "fmt":
            st["fmt"] = parts[2]
            st["stage"] = "sheets"
            await q.message.edit_text("Nechta chizma varag'i kerak?",
                                      reply_markup=_kb([[(str(i), "ks:sh:%d" % i) for i in (1, 2, 3, 4)]]))
        elif act == "sh":
            st["sheets"] = int(parts[2])
            await self._ask_size(q.message, st, edit=True)
        elif act == "size":
            if parts[2] in SIZES and stage == "size":
                st["size"] = parts[2]
                await self._ask_sample(q.message, st, edit=True)
        elif act == "nosample":
            if stage == "sample":
                st["sample"] = ""
                try:
                    await q.message.edit_reply_markup(reply_markup=None)
                except Exception:  # noqa: BLE001
                    pass
                await self._make_plan(q.message, st)
        elif act == "pok":
            if stage == "plan_ready":
                await q.message.edit_reply_markup(reply_markup=None)
                await self._confirm(q.message, context, st, uid=update.effective_user.id)
        elif act == "pedit":
            if stage == "plan_ready" and st.get("plan_n", 0) < 5:
                st["stage"] = "planedit"
                await q.message.reply_text("✏️ Rejada nimani o'zgartiray? Yozing.\nMasalan: <i>1.2-bandni olib tashla</i> yoki "
                                           "<i>2-bobga «Iqtisodiy samaradorlik» bandini qo'sh</i>\n\nBekor qilish: /cancel",
                                           parse_mode=ParseMode.HTML)
        elif act == "pnew":
            if stage == "plan_ready" and st.get("plan_n", 0) < 5:
                await q.message.edit_reply_markup(reply_markup=None)
                await self._make_plan(q.message, st, hint="Oldingi rejadan farqli, boshqa tuzilma taklif qil. Oldingi: "
                                      + "; ".join(str(s.get("title")) for k in ("bob1", "bob2") for s in st["plan"][k]["subs"])[:600])
        elif act == "def":
            if stage == "confirm":
                st["defense"] = not st.get("defense")
                await self._confirm(q.message, context, st, uid=update.effective_user.id, edit=True)
        elif act == "pay":
            await self._pay(update, context, st)
        elif act == "cancel":
            if stage in ("run", "plan"):
                await q.answer("Jarayon ketmoqda, kuting.", show_alert=True)
                raise ApplicationHandlerStop
            context.user_data.pop("ks", None)
            await q.message.edit_text("❌ Bekor qilindi.")
        raise ApplicationHandlerStop

    # ---- savollar
    async def _ask_area(self, msg, st):
        st["stage"] = "area"
        await msg.reply_text(
            "Ishning <b>amaliy qismi</b> qanday?\n\n"
            "🧮 <b>Hisob-kitobli</b> — amaliy/texnik fanlar (formulalar, hisob; chizma ixtiyoriy)\n"
            "💻 <b>Dasturlash</b> — IT: Python, HTML, CSS (kod va natijalar, chizma yo'q)\n"
            "📖 <b>Nazariy</b> — huquq, iqtisod va boshqa gumanitar fanlar (hisob ham, chizma ham yo'q)",
            reply_markup=_kb([[("🧮 Hisob-kitobli", "ks:area:calc")], [("💻 Dasturlash (IT)", "ks:area:it")],
                              [("📖 Nazariy", "ks:area:theory")]]), parse_mode=ParseMode.HTML)

    async def _ask_task(self, msg, st):
        st["stage"] = "task"
        st["task"] = ""
        await msg.edit_text(
            "📋 <b>Topshiriq (zadaniya)</b>ni yuboring: rasm, PDF/Word fayl yoki matn.\n"
            "Bir nechta xabar yuborishingiz mumkin; tugagach «✅ Davom etish» ni bosing.\n\nBekor qilish: /cancel",
            parse_mode=ParseMode.HTML)

    async def _after_task(self, msg, st):
        if st.get("area") == "calc":
            st["stage"] = "draw"
            await msg.edit_text("Chizma kerakmi? (AutoCAD uchun DXF fayl + PDF ko'rinishi beriladi)",
                                reply_markup=_kb([[("📐 Chizmali", "ks:draw:1"), ("📄 Chizmasiz", "ks:draw:0")]]))
        else:
            st["draw"] = False
            await self._ask_size(msg, st, edit=True)

    async def _ask_size(self, msg, st, edit=False):
        st["stage"] = "size"
        rows = []
        for k in ("s", "m", "l"):
            d = SIZES[k]["delta"]
            extra = "" if not d else (" (%s%s so'm)" % ("+" if d > 0 else "−", _money(abs(d))))
            rows.append([("%s%s" % (SIZES[k]["label"], extra), "ks:size:" + k)])
        text = "📏 <b>Ish hajmini</b> tanlang:"
        if edit:
            await msg.edit_text(text, reply_markup=_kb(rows), parse_mode=ParseMode.HTML)
        else:
            await msg.reply_text(text, reply_markup=_kb(rows), parse_mode=ParseMode.HTML)

    async def _ask_sample(self, msg, st, edit=False):
        st["stage"] = "sample"
        text = ("📎 <b>Namuna</b> (ixtiyoriy): shu fandagi tayyor kurs ishi/loyihasi "
                "(rasm, PDF, Word yoki matn) bo'lsa yuboring — bo'lim tartibi va uslub shundan olinadi.\n"
                "Namuna bo'lmasa, pastdagi tugmani bosing.\n\nBekor qilish: /cancel")
        kb = _kb([[("⏭ Namunasiz davom etish", "ks:nosample")]])
        if edit:
            await msg.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def _text_of(self, update, context):
        msg = update.message
        if getattr(msg, "photo", None) or getattr(msg, "document", None):
            name, raw = await self.H["download"](update, context)
            low = (name or "").lower()
            if low.endswith((".docx", ".txt", ".pdf")):
                t = self.H["extract_sample_text"](raw, name)
                if len((t or "").strip()) >= 5:
                    return t
            return await self.H["read_image"](raw)
        return (msg.text or "").strip()

    # ---- reja (to'lovdan oldin)
    async def _make_plan(self, msg, st, hint="", instruction=None):
        st["stage"] = "plan"
        st["plan_n"] = st.get("plan_n", 0) + 1
        wait = await msg.reply_text("⏳ Reja tuzilmoqda (1–2 daqiqa)...")
        try:
            if instruction is not None:
                pl = await asyncio.wait_for(asyncio.to_thread(revise_plan, st, st["plan"], instruction), timeout=300)
            else:
                pl = await asyncio.wait_for(asyncio.to_thread(plan_for, st, hint), timeout=300)
        except Exception:  # noqa: BLE001
            log.warning("Reja tuzilmadi", exc_info=True)
            try:
                await wait.delete()
            except Exception:  # noqa: BLE001
                pass
            if st.get("plan"):
                st["stage"] = "plan_ready"
                await msg.reply_text("⚠️ Rejani o'zgartirib bo'lmadi. Boshqacha yozib ko'ring yoki joriy rejani tasdiqlang.",
                                     reply_markup=self._plan_kb(st))
            else:
                st["stage"] = "sample"
                await msg.reply_text("⚠️ Reja tuzilmadi (pul yechilmadi). Namunani qayta yuboring, namunasiz davom eting yoki /cancel.")
            return
        st["plan"] = pl
        st["stage"] = "plan_ready"
        try:
            await wait.delete()
        except Exception:  # noqa: BLE001
            pass
        await msg.reply_text("📋 <b>Ish rejasi</b>\n\n%s\n\nMos bo'lsa «Davom etish»ni bosing. Hali pul yechilmagan."
                             % plan_text(pl), reply_markup=self._plan_kb(st), parse_mode=ParseMode.HTML)

    def _plan_kb(self, st):
        rows = [[("✅ Reja yoqdi — davom etish", "ks:pok")]]
        if st.get("plan_n", 0) < 5:
            rows.append([("✏️ O'zgartirish", "ks:pedit"), ("🔄 Boshqa reja", "ks:pnew")])
        rows.append([("❌ Bekor qilish", "ks:cancel")])
        return _kb(rows)

    # ---- xabarlar
    async def on_msg(self, update, context):
        msg = update.message
        text = (msg.text or "").strip()
        if text == LABEL:
            await self.start(update, context)
            raise ApplicationHandlerStop
        st = context.user_data.get("ks")
        if not st:
            return
        if text.startswith("/"):
            context.user_data.pop("ks", None)
            if text.split()[0].split("@")[0] == "/cancel":
                await msg.reply_text("❌ Bekor qilindi.", reply_markup=self.H["bottom_menu"]())
                raise ApplicationHandlerStop
            return
        if text in self.H["labels"]:
            context.user_data.pop("ks", None)
            return
        stage = st.get("stage")
        if stage == "task":
            try:
                t = await self._text_of(update, context)
            except Exception:  # noqa: BLE001
                log.warning("Topshiriq o'qilmadi", exc_info=True)
                t = ""
            if len((t or "").strip()) < 5:
                await msg.reply_text("Matn o'qilmadi. Rasmni aniqroq yuboring yoki matn qilib yozing.")
            else:
                st["task"] = (st.get("task", "") + "\n" + t.strip())[:8000]
                await msg.reply_text("✅ Qabul qilindi (%d belgi). Yana yuborishingiz yoki davom etishingiz mumkin." % len(st["task"]),
                                     reply_markup=_kb([[("✅ Davom etish", "ks:tdone")]]))
        elif stage == "fan":
            if len(text) < 2:
                await msg.reply_text("Fan nomini yozing.")
            else:
                st["fan"] = text[:120]
                st["stage"] = "topic"
                await msg.reply_text("📌 Fan: <b>%s</b>\n\nEndi <b>mavzuni</b> yozing (majburiy)." % html.escape(st["fan"]),
                                     parse_mode=ParseMode.HTML)
        elif stage == "topic":
            if len(text) < 3:
                await msg.reply_text("Mavzuni to'liqroq yozing (kamida 3 belgi).")
            else:
                st["topic"] = text[:300]
                await self._ask_area(msg, st)
        elif stage == "sample":
            try:
                t = await self._text_of(update, context)
            except Exception:  # noqa: BLE001
                t = ""
            if len((t or "").strip()) < 20:
                await msg.reply_text("Namuna juda qisqa yoki o'qilmadi. To'liqroq yuboring yoki «⏭ Namunasiz davom etish» ni bosing.",
                                     reply_markup=_kb([[("⏭ Namunasiz davom etish", "ks:nosample")]]))
            else:
                st["sample"] = t.strip()[:6000]
                await self._make_plan(msg, st)
        elif stage == "planedit":
            if len(text) < 4:
                await msg.reply_text("Nimani o'zgartirishni to'liqroq yozing.")
            else:
                await self._make_plan(msg, st, instruction=text)
        elif stage in ("plan", "run"):
            await msg.reply_text("⏳ Iltimos, kuting — jarayon ketmoqda.")
        else:
            return
        raise ApplicationHandlerStop

    # ---- tasdiqlash
    def _confirm_text(self, st, uid):
        p = price(st)
        st["price"] = p
        bal = self.H["payments"].get_balance(uid)
        size = SIZES.get(st.get("size") or "m", SIZES["m"])
        lines = ["🎓 <b>%s</b>" % ("Kurs loyihasi" if st["kind"] == "loyiha" else "Kurs ishi"),
                 "Hajm: %s" % size["label"],
                 "Chizma: %s" % ("%d varaq, %s" % (st.get("sheets", 1), st.get("fmt")) if st.get("draw") else "yo'q"),
                 "Fan: %s" % html.escape(st.get("fan", "")),
                 "Mavzu: %s" % html.escape(st.get("topic", "")),
                 "Turi: %s" % {"calc": "hisob-kitobli", "it": "dasturlash", "theory": "nazariy"}.get(st.get("area"), ""),
                 "Topshiriq: %s" % ("bor" if st.get("task") else "yo'q"),
                 "Himoya paketi: %s" % ("✅ ha" if st.get("defense") else "yo'q"),
                 "", "💰 Narx: <b>%s so'm</b>  (balans: %s)" % (_money(p), _money(bal)),
                 "⏱ Tayyorlash %s daqiqa. Natija: Word fayl%s%s." % (
                     size["time"], " + AutoCAD DXF + PDF ko'rinishi" if st.get("draw") else (" + dastur fayllari (zip)" if st.get("area") == "it" else ""),
                     " + himoya paketi" if st.get("defense") else "")]
        ok = self.H["is_free"](uid) or bal >= p
        rows = [[("✅ Tasdiqlash", "ks:pay")] if ok else [("💳 Balans yetmaydi — to'ldiring", "ks:cancel")],
                [("%s Himoya paketi (+%s so'm): slayd rejasi, nutq, savol-javob" % ("☑️" if st.get("defense") else "⬜", _money(PRICE_DEFENSE)), "ks:def")],
                [("❌ Bekor qilish", "ks:cancel")]]
        return "\n".join(lines), _kb(rows)

    async def _confirm(self, msg, context, st, uid=None, edit=False):
        st["stage"] = "confirm"
        uid = uid or msg.chat.id
        text, kb = self._confirm_text(st, uid)
        if edit:
            try:
                await msg.edit_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
                return
            except Exception:  # noqa: BLE001
                pass
        await msg.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)

    # ---- to'lov va generatsiya
    async def _pay(self, update, context, st):
        q = update.callback_query
        uid = update.effective_user.id
        pay = self.H["payments"]
        if st.get("busy") or st.get("stage") != "confirm":
            await q.answer("Jarayon ketmoqda.", show_alert=True)
            return
        st["busy"] = True
        p = int(st.get("price") or price(st))
        charged = False
        try:
            if not self.H["is_free"](uid) and p > 0:
                if pay.get_balance(uid) < p or not pay.take_balance(uid, p, reason="kurs"):
                    st["busy"] = False
                    await q.answer("Balans yetmaydi.", show_alert=True)
                    return
                charged = True
        except Exception:  # noqa: BLE001
            st["busy"] = False
            raise
        st["stage"] = "run"
        size = SIZES.get(st.get("size") or "m", SIZES["m"])
        base_msg = "⏳ Tayyorlanmoqda... Bu %s daqiqa oladi (%s). Natija shu yerga keladi." % (size["time"], size["label"])
        await q.message.edit_text(base_msg)
        loop = asyncio.get_running_loop()
        box = {"t": 0.0, "s": ""}

        async def _upd(s):
            try:
                await q.message.edit_text(base_msg + "\n\n▫️ " + s)
            except Exception:  # noqa: BLE001
                pass

        def progress(s):
            now = time.time()
            if s == box["s"] or now - box["t"] < 6:
                return
            box["s"], box["t"] = s, now
            asyncio.run_coroutine_threadsafe(_upd(s), loop)
        try:
            res = await asyncio.wait_for(asyncio.to_thread(
                generate, st.get("task", ""), st.get("sample", ""), st.get("topic", ""), st, progress), timeout=2700)
        except Exception as exc:  # noqa: BLE001
            log.exception("Kurs ishi xatosi")
            if charged:
                try:
                    pay.add_balance(uid, p, "kurs:refund")
                except Exception:  # noqa: BLE001
                    log.warning("Qaytarib bo'lmadi", exc_info=True)
            context.user_data.pop("ks", None)
            await q.message.reply_text("❌ Tayyorlab bo'lmadi, pul balansga qaytarildi.\n" + _friendly(exc))
            return
        chat = update.effective_chat.id
        await context.bot.send_document(chat, InputFile(io.BytesIO(res["docx"]), filename="kurs_ishi.docx"),
                                        caption="✅ Hisob-kitob va matn (Word)")
        for name, data in res["dxf"]:
            await context.bot.send_document(chat, InputFile(io.BytesIO(data), filename=name),
                                            caption="📐 AutoCAD fayli (DXF) — AutoCAD'da oching")
        if res["pdf"]:
            await context.bot.send_document(chat, InputFile(io.BytesIO(res["pdf"]), filename="kurs_chizmalar.pdf"),
                                            caption="🖨 Chizmalar PDF ko'rinishida")
        if res.get("files"):
            import zipfile
            zb = io.BytesIO()
            with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as z:
                for nm, content in res["files"]:
                    z.writestr(nm, content)
            await context.bot.send_document(chat, InputFile(io.BytesIO(zb.getvalue()), filename="dastur_fayllari.zip"),
                                            caption="💻 Dastur fayllari (Python / HTML / CSS)")
        warn = list(res["warn"])
        if st.get("defense"):
            try:
                dd = await asyncio.wait_for(asyncio.to_thread(defense, res["state"]), timeout=600)
                await context.bot.send_document(chat, InputFile(io.BytesIO(dd), filename="himoya_paketi.docx"),
                                                caption="🎤 Himoya paketi: slaydlar rejasi, nutq matni, komissiya savollari")
            except Exception:  # noqa: BLE001
                log.warning("Himoya paketi yozilmadi", exc_info=True)
                if charged:
                    try:
                        pay.add_balance(uid, PRICE_DEFENSE, "kurs:defense_refund")
                        warn.append("himoya paketi yozilmadi, %s so'm qaytarildi" % _money(PRICE_DEFENSE))
                    except Exception:  # noqa: BLE001
                        log.warning("Himoya puli qaytmadi", exc_info=True)
                else:
                    warn.append("himoya paketi yozilmadi")
        note = "📄 Taxminan %s bet. Word'da ochilganda «maydonlarni yangilash» so'ralsa «Ha» deng, mundarija sahifa raqamlari to'g'rilanadi.\n" % res.get("pages", "40+")
        note += "Tekshirib chiqing: manbalar (adabiyotlar) va raqamlar va chizma o'lchamlarini o'qituvchi talabiga moslang. Titul varag'ini to'ldiring."
        if warn:
            note += "\n⚠️ " + "; ".join(warn)
        # bandni qayta yozish uchun holatni saqlaymiz (24 soat)
        store = context.application.bot_data.setdefault("ks_last", {})
        now = time.time()
        for k in [k for k, v in store.items() if now - v["t"] > 86400]:
            store.pop(k, None)
        if len(store) > 150:
            store.pop(min(store, key=lambda k: store[k]["t"]), None)
        store[uid] = {"t": now, "state": res["state"], "busy": False}
        rows = [[("🔁 Bandni qayta yozish — %s so'm" % _money(PRICE_REWRITE), "ks:rw")]]
        await context.bot.send_message(chat, note, reply_markup=self.H["bottom_menu"]())
        await context.bot.send_message(chat, "Biror band yoqmadimi? Faqat o'sha bandni qayta yozib beraman (24 soat ichida).",
                                       reply_markup=_kb(rows))
        context.user_data.pop("ks", None)

    # ---- bandni qayta yozish
    async def _rewrite_cb(self, update, context, parts):
        q = update.callback_query
        uid = update.effective_user.id
        act = parts[1]
        if act == "rwx":
            try:
                await q.message.delete()
            except Exception:  # noqa: BLE001
                pass
            return
        store = context.application.bot_data.get("ks_last", {})
        last = store.get(uid)
        if not last or time.time() - last["t"] > 86400:
            await q.message.reply_text("Bu ish endi xotirada yo'q (24 soatdan oshgan yoki bot yangilangan). Qayta yozib bo'lmaydi.")
            return
        state = last["state"]
        if act == "rw":
            rows = []
            for bi, b in enumerate(state["bobs"]):
                for si, sub in enumerate(b["subs"]):
                    rows.append([(str(sub.get("title"))[:55], "ks:rwp:%d:%d" % (bi, si))])
            rows.append([("❌ Yopish", "ks:rwx")])
            await q.message.reply_text("Qaysi bandni qayta yozay? Narx: %s so'm (har safar)." % _money(PRICE_REWRITE),
                                       reply_markup=_kb(rows))
            return
        # rwp:bi:si
        try:
            bi, si = int(parts[2]), int(parts[3])
            state["bobs"][bi]["subs"][si]
        except (IndexError, ValueError, KeyError):
            await q.message.reply_text("Band topilmadi.")
            return
        if last.get("busy"):
            await q.answer("Jarayon ketmoqda.", show_alert=True)
            return
        last["busy"] = True
        pay = self.H["payments"]
        charged = False
        try:
            if not self.H["is_free"](uid) and PRICE_REWRITE > 0:
                if pay.get_balance(uid) < PRICE_REWRITE or not pay.take_balance(uid, PRICE_REWRITE, reason="kurs:rewrite"):
                    await q.answer("Balans yetmaydi.", show_alert=True)
                    return
                charged = True
            title = str(state["bobs"][bi]["subs"][si].get("title"))
            await q.message.edit_text("⏳ «%s» qayta yozilmoqda (2–4 daqiqa)..." % html.escape(title), parse_mode=ParseMode.HTML)
            try:
                data, pages = await asyncio.wait_for(asyncio.to_thread(rewrite_sub, state, bi, si), timeout=900)
            except Exception as exc:  # noqa: BLE001
                log.exception("Band qayta yozilmadi")
                if charged:
                    try:
                        pay.add_balance(uid, PRICE_REWRITE, "kurs:rewrite_refund")
                    except Exception:  # noqa: BLE001
                        log.warning("Qaytarib bo'lmadi", exc_info=True)
                await q.message.reply_text("❌ Qayta yozib bo'lmadi, pul qaytarildi.\n" + _friendly(exc))
                return
            await context.bot.send_document(update.effective_chat.id, InputFile(io.BytesIO(data), filename="kurs_ishi_yangi.docx"),
                                            caption="✅ «%s» qayta yozildi. Taxminan %s bet." % (title[:80], pages))
            await context.bot.send_message(update.effective_chat.id, "Yana bandni qayta yozdirasizmi?",
                                           reply_markup=_kb([[("🔁 Bandni qayta yozish — %s so'm" % _money(PRICE_REWRITE), "ks:rw")]]))
        finally:
            last["busy"] = False


def install(app, helpers):
    f = Flow(helpers)
    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, f.on_msg), group=-3)
    app.add_handler(CallbackQueryHandler(f.on_cb, pattern="^ks:"), group=-3)
    return f


def _friendly(exc):
    try:
        import aikey
        return aikey.friendly(exc)
    except Exception:  # noqa: BLE001
        return "Qayta urinib ko'ring."
