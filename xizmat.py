# -*- coding: utf-8 -*-
"""🎒 Maktab o'quvchilari va 👩‍🏫 O'qituvchilar uchun xizmatlar (Word .docx).

Maktab: Insho, Asar tahlili, Ingliz tili matni.
O'qituvchi: Kalendar-tematik reja, Ma'ruza matni, Fan dasturi, Amaliy topshiriqlar (javobi bilan),
            Tezis, Annotatsiya (3 tilda).
Narxlar muhit o'zgaruvchilari bilan o'zgartiriladi, masalan XIZMAT_INSHO=3000, XIZMAT_MARUZA_3=4000.
"""
import asyncio
import html
import io
import logging
import os
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, KeyboardButton, ReplyKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters

log = logging.getLogger("xizmat")

MAKTAB_LABEL = "🎒 Maktab o'quvchilari"
OQ_LABEL = "👩‍🏫 O'qituvchilar"
BACK_LABEL = "⬅️ Orqaga"

# Bot.py dagi mavjud tugmalar (matni aynan bir xil bo'lishi shart)
SHORT_PREZ = "🔵 📊 Prezentatsiya"
SHORT_SOLVE = "🔵 🧮 Misol yechish"
SHORT_QUIZ = "📝 Savol va test"
SHORT_OBY = "📋 Obyektivka"

LANGS = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "uzc": "🇺🇿 Ўзбекча (кирилл)", "uzn": "🇺🇿 Yangi alifbo"}
LANG_TXT = {"uz": "O'zbek tilida (lotin yozuvi) yoz.", "uzc": "O'zbek tilida (lotin yozuvi) yoz.",
            "uzn": "O'zbek tilida (lotin yozuvi) yoz.", "ru": "Пиши на русском языке."}
NOTE_REF = "Eslatma: adabiyotlar ro'yxatini ishlatishdan oldin tekshirib oling."


def _env(name, default):
    raw = re.sub(r"\D", "", str(os.environ.get(name) or ""))
    return int(raw) if raw else default


def _money(n):
    return "{:,}".format(int(n)).replace(",", " ")



# ------------------------------------------------------------------ DTM
SUBJ = {"mat": "Matematika", "fiz": "Fizika", "kim": "Kimyo", "bio": "Biologiya", "ona": "Ona tili va adabiyot",
        "tar": "O'zbekiston tarixi", "geo": "Geografiya", "ing": "Ingliz tili", "rus": "Rus tili va adabiyot", "huq": "Huquq"}
SUBJ_OPTS = [(v, k) for k, v in SUBJ.items()]
LANG2 = [("🇺🇿 O'zbekcha", "uz"), ("🇷🇺 Русский", "ru")]
GUIDE = {
    "mat": "maktab matematika kursi: algebra, funksiya, tenglama va tengsizlik, progressiya, logarifm, trigonometriya, "
           "planimetriya, stereometriya, ehtimollik; asosan hisoblashga oid savollar",
    "fiz": "mexanika, molekulyar fizika, termodinamika, elektr, magnetizm, optika, atom fizikasi; formulali masalalar va nazariy savollar",
    "kim": "umumiy, anorganik va organik kimyo; reaksiya tenglamalari, mol hisobi, eritmalar, davriy jadval; masalalar va nazariya",
    "bio": "botanika, zoologiya, odam anatomiyasi va fiziologiyasi, sitologiya, genetika, evolyutsiya, ekologiya",
    "ona": "ona tili (fonetika, imlo, leksika, so'z yasalishi, morfologiya, sintaksis, uslubiyat) va o'zbek adabiyoti "
           "(mualliflar, asarlar, adabiy atamalar)",
    "tar": "O'zbekiston tarixi: qadimgi davr, o'rta asrlar, Temuriylar, xonliklar, mustamlaka davri, mustaqillik yillari; "
           "sana, shaxs, voqea",
    "geo": "tabiiy va iqtisodiy geografiya: O'zbekiston va dunyo, iqlim, relyef, aholi, xo'jalik",
    "ing": "Ingliz tili: grammar (tenses, conditionals, modals, passive, articles, prepositions), vocabulary, word formation, "
           "qisqa matn bo'yicha savollar. Savollar va variantlar INGLIZ tilida bo'lsin",
    "rus": "Русский язык и литература: орфография, пунктуация, грамматика, лексика, русская литература. Вопросы на русском языке",
    "huq": "Huquq asoslari: Konstitutsiya, huquq tarmoqlari, fuqarolik, oila, mehnat va jinoyat huquqi asoslari, O'zbekiston qonunchiligi",
}
LEVEL_TXT = {"oddiy": "oson va o'rta qiyinlikda", "dtm": "haqiqiy DTM darajasida (taxminan 30% oson, 50% o'rta, 20% qiyin)",
             "qiyin": "murakkab, yuqori ball uchun raqobatbardosh"}


def _qlang(subj, lang):
    if subj == "ing":
        return "Savollar va variantlar ingliz tilida."
    if subj == "rus":
        return "Savollar rus tilida."
    if subj == "ona":
        return "Savollar o'zbek tilida (lotin)."
    return "Savollar rus tilida." if lang == "ru" else "Savollar o'zbek tilida (lotin yozuvi)."


def _clean_opt(x):
    x = _str(x)
    return re.sub(r"^\s*[A-Da-d][\)\.:]\s+", "", x).strip()


def gen_questions(subj, count, level, lang, used, chunk=15):
    """DTM formatidagi test: [{"s": savol, "o": [4 variant], "a": to'g'ri javob indeksi}]. used: takrorlanmaslik uchun ro'yxat."""
    import random
    out = []
    tries = 0
    while len(out) < count and tries < (count // chunk) + 4:
        tries += 1
        need = min(chunk, count - len(out))
        avoid = ""
        if used:
            avoid = "Bu savollar allaqachon yozilgan, takrorlama: " + " | ".join(u[:45] for u in used[-30:]) + "\n"
        p = ("O'zbekiston DTM (oliygohlarga kirish) test formatida %d ta savol tuz.\nFan: %s\nMavzular: %s\n"
             "Daraja: %s.\n%s\n%s"
             "Qoidalar: har savolda 4 ta variant, bitta to'g'ri javob; yolg'on variantlar ishonarli bo'lsin; savollar xilma-xil "
             "mavzulardan va maktab dasturi (5-11 sinf) bo'yicha; asl DTM savollarini ko'chirma, o'zing yangi yoz. "
             "Har bir savolni o'zing yechib tekshir: to'g'ri javob aniq va bahssiz bo'lsin, shubhali savol yozma. "
             "Variant matniga A), B) kabi harf qo'shma. Markdown yo'q. Faqat JSON.\n"
             "JSON: {\"q\":[{\"s\":\"savol\",\"o\":[\"variant\",\"variant\",\"variant\",\"variant\"],\"a\":0}]} "
             "(a — o massivida to'g'ri javobning indeksi 0-3)."
             % (need, SUBJ[subj], GUIDE[subj], LEVEL_TXT.get(level, LEVEL_TXT["dtm"]), _qlang(subj, lang), avoid))
        d = _call(p, min(6500, 900 + need * 330))
        for x in _list(d.get("q")):
            if not isinstance(x, dict):
                continue
            q = _str(x.get("s"))
            opts = [_clean_opt(o) for o in _list(x.get("o"))]
            try:
                a = int(x.get("a"))
            except (TypeError, ValueError):
                continue
            if not q or len(opts) != 4 or not all(opts) or len(set(o.lower() for o in opts)) != 4 or not 0 <= a <= 3:
                continue
            key = re.sub(r"\W+", "", q.lower())[:80]
            if any(key == re.sub(r"\W+", "", u.lower())[:80] for u in used):
                continue
            right = opts[a]
            random.shuffle(opts)
            out.append({"s": q, "o": opts, "a": opts.index(right)})
            used.append(q)
            if len(out) >= count:
                break
    if len(out) < max(1, int(count * 0.9)):
        raise ValueError("Savollar yetarli tuzilmadi (%d/%d)" % (len(out), count))
    return out


def gen_dtm(v):
    subj, n = v["fan"], int(v["n"])
    qs = gen_questions(subj, n, v.get("level", "dtm"), v.get("lang", "uz"), [])
    return {"sections": [{"name": SUBJ[subj], "ball": None, "qs": qs}], "mode": "mashq", "level": v.get("level", "dtm")}


def gen_blok(v):
    f1, f2, lang = v["fan1"], v["fan2"], v.get("lang", "uz")
    used = {}
    sections = []
    for name, subj, cnt, ball, ck in (("Majburiy fan: Ona tili", "ona", 10, 1.1, 10), ("Majburiy fan: Matematika", "mat", 10, 1.1, 10),
                                      ("Majburiy fan: O'zbekiston tarixi", "tar", 10, 1.1, 10),
                                      ("1-fan: " + SUBJ[f1], f1, 30, 3.1, 15), ("2-fan: " + SUBJ[f2], f2, 30, 2.1, 15)):
        qs = gen_questions(subj, cnt, "dtm", lang, used.setdefault(subj, []), chunk=ck)
        sections.append({"name": name, "ball": ball, "qs": qs})
    return {"sections": sections, "mode": "blok", "level": "dtm"}


LET = "ABCD"


def _two_cols(doc):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    sect = doc.sections[0]._sectPr
    cols = sect.find(qn("w:cols"))
    if cols is None:
        cols = OxmlElement("w:cols")
        sect.append(cols)
    cols.set(qn("w:num"), "2")
    cols.set(qn("w:space"), "500")


def doc_dtm(d, v):
    from docx.shared import Cm, Pt
    doc = _new_doc()
    st = doc.styles["Normal"]
    st.font.size = Pt(11.5)
    st.paragraph_format.line_spacing = 1.0
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Cm(1.5)
    sec.top_margin = sec.bottom_margin = Cm(1.5)
    blok = d["mode"] == "blok"
    if blok:
        title = "DTM blok test (90 ta savol)"
        info = ("1-fan: %s (har biri 3,1 ball) · 2-fan: %s (har biri 2,1 ball) · majburiy fanlar (har biri 1,1 ball). "
                "Eng ko'p ball: 189." % (SUBJ[v["fan1"]], SUBJ[v["fan2"]]))
    else:
        title = "DTM mashq testi: %s" % SUBJ[v["fan"]]
        info = "Savollar soni: %d. Daraja: %s." % (len(d["sections"][0]["qs"]), {"oddiy": "oddiy", "dtm": "DTM", "qiyin": "qiyin"}.get(d["level"], "DTM"))
    _title(doc, title, 15)
    _para(doc, info, indent=False)
    _para(doc, "Eslatma: bu rasmiy DTM savollari emas, DTM formatiga mos mashq testlari. Har savolda bitta to'g'ri javob bor.", indent=False)
    _two_cols(doc)
    no = 0
    for sc in d["sections"]:
        h = sc["name"] + ("  (%d ta, har biri %s ball)" % (len(sc["qs"]), str(sc["ball"]).replace(".", ",")) if sc["ball"] else "")
        _head(doc, h)
        for q in sc["qs"]:
            no += 1
            p = doc.add_paragraph()
            r = p.add_run("%d. %s" % (no, q["s"]))
            r.bold = True
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_before = Pt(4)
            for i, o in enumerate(q["o"]):
                po = doc.add_paragraph("%s) %s" % (LET[i], o))
                po.paragraph_format.left_indent = Cm(0.5)
                po.paragraph_format.keep_with_next = i < 3
    doc.add_page_break()
    _title(doc, "Javoblar kaliti", 14)
    no = 0
    for sc in d["sections"]:
        _head(doc, sc["name"])
        row = []
        for q in sc["qs"]:
            no += 1
            row.append("%d-%s" % (no, LET[q["a"]]))
        for i in range(0, len(row), 10):
            doc.add_paragraph("   ".join(row[i:i + 10]))
    _note(doc, "Javoblar kaliti tizim tomonidan tuzilgan. Bahsli savol bo'lsa, o'qituvchi bilan tekshiring.")
    if blok:
        _note(doc, "Ball: majburiy fanlar 1,1; 1-fan 3,1; 2-fan 2,1 (eng ko'p 189).")
    return _save(doc, title)


# ------------------------------------------------------------------ xizmatlar tavsifi
# steps: ("t", kalit, savol, min_uzunlik, max_uzunlik) | ("c", kalit, savol, [(matn, qiymat)]) | ("lang",)
SIN = [("5–6-sinf", "5-6"), ("7–8-sinf", "7-8"), ("9-sinf", "9"), ("10–11-sinf", "10-11")]
SERVICES = {
    "dtmblok": dict(
        label="🏆 DTM blok test (90 ta)", group="maktab", title="DTM blok test",
        about="Abituriyentlar uchun to'liq blok test: 3 ta majburiy fan va 2 ta yo'nalish fani (jami 90 ta savol), javoblar kaliti bilan.",
        steps=[("c", "fan1", "🥇 <b>1-fan</b>ni tanlang (har bir savoli 3,1 ball):", SUBJ_OPTS),
               ("c", "fan2", "🥈 <b>2-fan</b>ni tanlang (har bir savoli 2,1 ball):", SUBJ_OPTS),
               ("c", "lang", "🌐 Test tili:", LANG2)],
        price=lambda v: _env("XIZMAT_DTM_BLOK", 10000), timeout=1200, wait="4–8 daqiqa"),
    "dtm": dict(
        label="🎯 DTM mashq testi", group="maktab", title="DTM mashq testi",
        about="Bitta fandan DTM formatidagi mashq testi (10, 20 yoki 30 ta savol), javoblar kaliti bilan.",
        steps=[("c", "fan", "📚 Qaysi fandan?", SUBJ_OPTS),
               ("c", "n", "🔢 Nechta savol?", [("10 ta", "10"), ("20 ta", "20"), ("30 ta", "30")]),
               ("c", "level", "📈 Qiyinlik darajasi:", [("Oddiy", "oddiy"), ("DTM darajasi", "dtm"), ("Qiyin", "qiyin")]),
               ("c", "lang", "🌐 Test tili:", LANG2)],
        price=lambda v: {"10": _env("XIZMAT_DTM_10", 2000), "20": _env("XIZMAT_DTM_20", 3000),
                         "30": _env("XIZMAT_DTM_30", 4000)}.get(v.get("n"), 3000), timeout=900, wait="2–4 daqiqa"),
    "insho": dict(
        label="✍️ Insho", group="maktab", title="Insho",
        about="Mavzu bo'yicha insho: kirish, asosiy qism, xulosa bilan.",
        steps=[("t", "topic", "✍️ Insho <b>mavzusini</b> yozing.\nMasalan: <i>Mening Vatanim</i>", 3, 200),
               ("c", "sinf", "🏫 Qaysi sinf uchun?", SIN),
               ("c", "pages", "📄 Hajmi qancha bo'lsin?", [("1 bet", "1"), ("2 bet", "2"), ("3 bet", "3")]),
               ("lang",)],
        price=lambda v: _env("XIZMAT_INSHO", 3000)),
    "asar": dict(
        label="📖 Asar tahlili", group="maktab", title="Asar tahlili",
        about="Adabiyot darsi uchun asar tahlili: muallif, mazmun, g'oya, qahramonlar.",
        steps=[("t", "topic", "📖 <b>Asar nomi va muallifini</b> yozing.\nMasalan: <i>«O'tkan kunlar» — Abdulla Qodiriy</i>", 3, 200),
               ("c", "sinf", "🏫 Qaysi sinf uchun?", SIN),
               ("lang",)],
        price=lambda v: _env("XIZMAT_ASAR", 3000)),
    "english": dict(
        label="🇬🇧 Ingliz tili matni", group="maktab", title="Ingliz tili matni",
        about="Mavzu bo'yicha ingliz tilida kompozitsiya, o'zbekcha tarjimasi va yangi so'zlar ro'yxati.",
        steps=[("t", "topic", "🇬🇧 <b>Mavzuni</b> yozing.\nMasalan: <i>My family</i> yoki <i>My school</i>", 2, 150),
               ("c", "sinf", "🏫 Qaysi sinf uchun?", SIN)],
        price=lambda v: _env("XIZMAT_ENGLISH", 2000)),
    "kalendar": dict(
        label="🗓 Kalendar-tematik reja", group="oqituvchi", title="Kalendar-tematik reja",
        about="Fan bo'yicha mavzular, soatlar, dars turi va adabiyotlar bilan jadval.",
        steps=[("t", "fan", "📚 <b>Fan nomini</b> yozing.\nMasalan: <i>Informatika</i>", 2, 100),
               ("c", "daraja", "🏫 Ta'lim darajasi:", [("Maktab", "maktab"), ("Kollej", "kollej"), ("Universitet", "universitet")]),
               ("c", "soat", "⏱ Jami soat:", [("16", "16"), ("32", "32"), ("48", "48"), ("72", "72")]),
               ("lang",)],
        price=lambda v: _env("XIZMAT_KALENDAR", 5000)),
    "maruza": dict(
        label="📘 Ma'ruza matni", group="oqituvchi", title="Ma'ruza matni",
        about="Ma'ruza: reja, bo'limlar bo'yicha matn, nazorat savollari va adabiyotlar.",
        steps=[("t", "fan", "📚 <b>Fan nomini</b> yozing.", 2, 100),
               ("t", "topic", "📌 <b>Ma'ruza mavzusini</b> yozing.", 3, 250),
               ("c", "pages", "📄 Hajmi:", [("3 bet", "3"), ("5 bet", "5"), ("8 bet", "8")]),
               ("lang",)],
        price=lambda v: {"3": _env("XIZMAT_MARUZA_3", 4000), "5": _env("XIZMAT_MARUZA_5", 6000),
                         "8": _env("XIZMAT_MARUZA_8", 8000)}.get(v.get("pages"), 6000)),
    "dastur": dict(
        label="📋 Fan dasturi", group="oqituvchi", title="Fan dasturi",
        about="Fan dasturi (sillabus): maqsad, vazifalar, natijalar, mavzular, baholash, adabiyotlar.",
        steps=[("t", "fan", "📚 <b>Fan nomini</b> yozing.", 2, 100),
               ("c", "daraja", "🏫 Ta'lim darajasi:", [("Bakalavr", "bakalavr"), ("Magistratura", "magistratura"), ("Kollej", "kollej")]),
               ("c", "soat", "⏱ Jami soat:", [("32", "32"), ("48", "48"), ("72", "72"), ("108", "108")]),
               ("lang",)],
        price=lambda v: _env("XIZMAT_DASTUR", 8000)),
    "amaliy": dict(
        label="🧪 Amaliy topshiriqlar", group="oqituvchi", title="Amaliy topshiriqlar",
        about="Mavzu bo'yicha amaliy/laboratoriya topshiriqlari va javoblar kaliti.",
        steps=[("t", "fan", "📚 <b>Fan nomini</b> yozing.", 2, 100),
               ("t", "topic", "📌 <b>Mavzuni</b> yozing.", 3, 250),
               ("c", "n", "🔢 Nechta topshiriq?", [("5 ta", "5"), ("10 ta", "10"), ("15 ta", "15")]),
               ("lang",)],
        price=lambda v: {"5": _env("XIZMAT_AMALIY_5", 4000), "10": _env("XIZMAT_AMALIY_10", 6000),
                         "15": _env("XIZMAT_AMALIY_15", 8000)}.get(v.get("n"), 6000)),
    "tezis": dict(
        label="📰 Tezis", group="oqituvchi", title="Tezis",
        about="Konferensiya uchun tezis: annotatsiya, kalit so'zlar, matn, adabiyotlar.",
        steps=[("t", "topic", "📌 Tezis <b>mavzusini</b> yozing.", 5, 250),
               ("t", "fan", "🔬 <b>Soha/yo'nalishni</b> yozing.\nMasalan: <i>pedagogika</i>", 2, 100),
               ("lang",)],
        price=lambda v: _env("XIZMAT_TEZIS", 6000)),
    "annot": dict(
        label="🔤 Annotatsiya", group="oqituvchi", title="Annotatsiya",
        about="Annotatsiya va kalit so'zlar: o'zbek, rus va ingliz tillarida.",
        steps=[("t", "topic", "🔤 Maqola <b>mavzusini yoki qisqacha mazmunini</b> yozing.", 5, 2500)],
        price=lambda v: _env("XIZMAT_ANNOT", 2000)),
}
MAKTAB_KEYS = [k for k, s in SERVICES.items() if s["group"] == "maktab"]
OQ_KEYS = [k for k, s in SERVICES.items() if s["group"] == "oqituvchi"]
BY_LABEL = {s["label"]: k for k, s in SERVICES.items()}
ALL_LABELS = [MAKTAB_LABEL, OQ_LABEL] + [s["label"] for s in SERVICES.values()]


# ------------------------------------------------------------------ menyular
def _kb_rows(labels):
    rows = []
    for i in range(0, len(labels), 2):
        rows.append([KeyboardButton(x) for x in labels[i:i + 2]])
    return rows


def maktab_menu():
    labels = [SERVICES[k]["label"] for k in MAKTAB_KEYS] + [SHORT_SOLVE, SHORT_PREZ, SHORT_QUIZ, BACK_LABEL]
    return ReplyKeyboardMarkup(_kb_rows(labels), resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Xizmatni tanlang...")


def oqituvchi_menu():
    labels = [SERVICES[k]["label"] for k in OQ_KEYS] + [SHORT_PREZ, SHORT_QUIZ, SHORT_OBY, BACK_LABEL]
    return ReplyKeyboardMarkup(_kb_rows(labels), resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Xizmatni tanlang...")


def menu_text(group):
    keys = MAKTAB_KEYS if group == "maktab" else OQ_KEYS
    head = "🎒 <b>Maktab o'quvchilari va abituriyentlar uchun</b>" if group == "maktab" else "👩‍🏫 <b>O'qituvchilar uchun</b>"
    lines = [head, ""]
    for k in keys:
        s = SERVICES[k]
        lines.append("%s — %s" % (s["label"], s["about"]))
    if group == "maktab":
        lines += [SHORT_SOLVE + " — uy vazifasi, misol va masalalar", SHORT_PREZ + " — slaydlar",
                  SHORT_QUIZ + " — mashq testlari (javoblari bilan)"]
    else:
        lines += [SHORT_PREZ + " — ma'ruza uchun slaydlar", SHORT_QUIZ + " — test va nazorat savollari",
                  SHORT_OBY + " — obyektivka"]
    lines += ["", "Kerakli xizmatni tanlang 👇"]
    return "\n".join(lines)


# ------------------------------------------------------------------ matn yaratish
def _norm(text):
    text = (text or "")
    for a in ("ʻ", "ʼ", "‘", "’", "`"):
        text = text.replace(a, "'")
    return text.replace(" ", " ")


def _walk(obj, fn):
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, list):
        return [_walk(x, fn) for x in obj]
    if isinstance(obj, dict):
        return {k: _walk(v, fn) for k, v in obj.items()}
    return obj


def _str(v, default=""):
    return str(v).strip() if isinstance(v, (str, int, float)) and str(v).strip() else default


def _list(v):
    return [x for x in v if x] if isinstance(v, list) else []


def _call(prompt, max_tokens):
    import ai_engine
    d = ai_engine._json_call(prompt, max_tokens=max_tokens, temperature=0.5)
    if not isinstance(d, dict) or not d:
        raise ValueError("Matn tuzilmadi")
    return d


COMMON = ("Ma'lumotlar aniq, fanga mos va tushunarli bo'lsin. Uydirma fakt, soxta havola yoki mavjud bo'lmagan manba YOZMA. "
          "Markdown belgilari (*, #) ishlatma. Faqat JSON qaytar.\n")


def gen_insho(v):
    pages = int(v["pages"])
    p = ("Maktab o'quvchisi uchun insho yoz.\nMavzu: %s\nSinf: %s\nHajm: taxminan %d so'z (%d bet). %s\n"
         "Tuzilma: kirish, asosiy qism (2-4 abzats), xulosa. Uslub: sinfga mos, ravon, sodda, o'xshatish va "
         "maqol/iboralar bilan, o'quvchi o'zi yozgandek. %s"
         "JSON: {\"title\":\"sarlavha\",\"p\":[\"abzats\",\"abzats\"]}"
         % (v["topic"], v["sinf"], pages * 250, pages, LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, min(6500, 1200 + pages * 1500))
    paras = [_str(x) for x in _list(d.get("p")) if _str(x)]
    if not paras:
        raise ValueError("Insho bo'sh")
    return {"title": _str(d.get("title"), v["topic"]), "p": paras}


ASAR_SECTIONS = ["Muallif haqida qisqacha", "Asarning yozilish tarixi", "Qisqacha mazmuni", "Asarning g'oyasi va mavzusi",
                 "Bosh qahramonlar tavsifi", "Badiiy xususiyatlari", "Xulosa"]


def gen_asar(v):
    p = ("Adabiyot darsi uchun asar tahlilini yoz.\nAsar va muallif: %s\nSinf: %s\n%s\n"
         "Bo'limlar (aynan shu tartibda, har biri 1-2 abzats): %s.\nAgar asarni aniq bilmasang, taxmin qilma, "
         "umumiy va ishonchli ma'lumot yoz. %s"
         "JSON: {\"title\":\"sarlavha\",\"sections\":[{\"h\":\"bo'lim nomi\",\"p\":\"matn\"}]}"
         % (v["topic"], v["sinf"], LANG_TXT.get(v["lang"], LANG_TXT["uz"]), "; ".join(ASAR_SECTIONS), COMMON))
    d = _call(p, 5000)
    secs = [{"h": _str(x.get("h")), "p": _str(x.get("p"))} for x in _list(d.get("sections")) if isinstance(x, dict) and _str(x.get("p"))]
    if not secs:
        raise ValueError("Tahlil bo'sh")
    return {"title": _str(d.get("title"), "Asar tahlili: " + v["topic"]), "sections": secs}


def gen_english(v):
    p = ("Write a short English composition for a school student.\nTopic: %s\nGrade: %s\n"
         "Rules: 120-200 words, simple vocabulary and grammar suitable for the grade, natural and correct English. "
         "Then give an Uzbek translation (Latin script) and 10-12 new words with Uzbek meanings. %s"
         "JSON: {\"title\":\"English title\",\"text\":\"English text\",\"tr\":\"Uzbek translation\","
         "\"words\":[{\"w\":\"word\",\"t\":\"o'zbekcha ma'nosi\"}]}" % (v["topic"], v["sinf"], COMMON))
    d = _call(p, 3500)
    if not _str(d.get("text")):
        raise ValueError("Matn bo'sh")
    words = [{"w": _str(x.get("w")), "t": _str(x.get("t"))} for x in _list(d.get("words")) if isinstance(x, dict) and _str(x.get("w"))]
    return {"title": _str(d.get("title"), v["topic"]), "text": _str(d.get("text")), "tr": _str(d.get("tr")), "words": words}


def gen_kalendar(v):
    hours = int(v["soat"])
    n = max(6, hours // 2)
    p = ("O'qituvchi uchun kalendar-tematik reja tuz.\nFan: %s\nTa'lim darajasi: %s\nJami soat: %d\n%s\n"
         "Jadval: aynan %d ta qator, har qator odatda 2 soat (jami %d soat). Mavzular mantiqiy ketma-ketlikda "
         "(kirish mavzudan boshlab, oxirida takrorlash/nazorat). Dars turi: Ma'ruza, Amaliy, Seminar yoki Laboratoriya "
         "(fanga mos aralash). Shakl/usul: qisqa (masalan: savol-javob, guruhda ishlash, taqdimot). Resurs: qisqa "
         "(masalan: darslik, slayd, tarqatma material). %s"
         "JSON: {\"title\":\"sarlavha\",\"rows\":[{\"t\":\"mavzu\",\"h\":2,\"k\":\"Ma'ruza\",\"f\":\"usul\",\"a\":\"resurs\"}]}"
         % (v["fan"], v["daraja"], hours, LANG_TXT.get(v["lang"], LANG_TXT["uz"]), n, hours, COMMON))
    d = _call(p, min(7000, 800 + n * 120))
    rows = []
    for x in _list(d.get("rows")):
        if isinstance(x, dict) and _str(x.get("t")):
            try:
                h = max(1, int(x.get("h") or 2))
            except (TypeError, ValueError):
                h = 2
            rows.append({"t": _str(x.get("t")), "h": h, "k": _str(x.get("k"), "Ma'ruza"), "f": _str(x.get("f")), "a": _str(x.get("a"))})
    if not rows:
        raise ValueError("Reja bo'sh")
    tot = sum(r["h"] for r in rows)
    while tot > hours and len(rows) > 1:      # ortiqcha qatorlarni olib tashlash
        tot -= rows.pop()["h"]
    if tot < hours:                             # yetmasa oxirgi qatorga qo'shiladi
        rows[-1]["h"] += hours - tot
    return {"title": _str(d.get("title"), "Kalendar-tematik reja"), "rows": rows, "hours": hours}


def gen_maruza(v):
    pages = int(v["pages"])
    words = pages * 250
    p = ("Universitet o'qituvchisi uchun ma'ruza matnini yoz.\nFan: %s\nMavzu: %s\nHajm: taxminan %d so'z (%d bet). %s\n"
         "Tuzilma: ma'ruza rejasi (3-5 band), har band uchun bo'lim va matn (abzatslarda), nazorat savollari (5-7 ta), "
         "foydalanish mumkin bo'lgan adabiyotlar (3-5 ta, faqat mashhur va haqiqiy). Ilmiy-ommabop, aniq uslub. %s"
         "JSON: {\"title\":\"sarlavha\",\"reja\":[\"band\"],\"sections\":[{\"h\":\"bo'lim nomi\",\"p\":[\"abzats\"]}],"
         "\"savollar\":[\"savol\"],\"adabiyot\":[\"manba\"]}"
         % (v["fan"], v["topic"], words, pages, LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, min(7000, 1500 + pages * 650))
    secs = []
    for x in _list(d.get("sections")):
        if isinstance(x, dict):
            ps = [_str(t) for t in _list(x.get("p")) if _str(t)] if isinstance(x.get("p"), list) else ([_str(x.get("p"))] if _str(x.get("p")) else [])
            if ps:
                secs.append({"h": _str(x.get("h")), "p": ps})
    if not secs:
        raise ValueError("Ma'ruza bo'sh")
    return {"title": _str(d.get("title"), v["topic"]), "reja": [_str(x) for x in _list(d.get("reja")) if _str(x)],
            "sections": secs, "savollar": [_str(x) for x in _list(d.get("savollar")) if _str(x)],
            "adabiyot": [_str(x) for x in _list(d.get("adabiyot")) if _str(x)]}


def gen_dastur(v):
    hours = int(v["soat"])
    p = ("Fan dasturini (sillabus) tuz.\nFan: %s\nTa'lim darajasi: %s\nJami soat: %d\n%s\n"
         "Bo'limlar: fanning maqsadi (2-3 gap), vazifalari (4-6 band), o'quv natijalari (4-6 band), mavzular ro'yxati "
         "(8-14 ta; har birining soati, jami %d soatga teng; tur: Ma'ruza/Amaliy/Seminar), baholash mezonlari "
         "(4-5 band, ballar bilan, jami 100), tavsiya etiladigan adabiyotlar (4-6 ta, faqat mashhur va haqiqiy). %s"
         "JSON: {\"title\":\"sarlavha\",\"maqsad\":\"matn\",\"vazifalar\":[\"band\"],\"natijalar\":[\"band\"],"
         "\"mavzular\":[{\"t\":\"mavzu\",\"h\":2,\"k\":\"Ma'ruza\"}],\"baholash\":[{\"t\":\"mezon\",\"b\":\"ball\"}],\"adabiyot\":[\"manba\"]}"
         % (v["fan"], v["daraja"], hours, LANG_TXT.get(v["lang"], LANG_TXT["uz"]), hours, COMMON))
    d = _call(p, 5500)
    mav = []
    for x in _list(d.get("mavzular")):
        if isinstance(x, dict) and _str(x.get("t")):
            try:
                h = max(1, int(x.get("h") or 2))
            except (TypeError, ValueError):
                h = 2
            mav.append({"t": _str(x.get("t")), "h": h, "k": _str(x.get("k"), "Ma'ruza")})
    if not mav:
        raise ValueError("Dastur bo'sh")
    tot = sum(m["h"] for m in mav)
    if tot != hours:
        mav[-1]["h"] = max(1, mav[-1]["h"] + hours - tot)
    bal = [{"t": _str(x.get("t")), "b": _str(x.get("b"))} for x in _list(d.get("baholash")) if isinstance(x, dict) and _str(x.get("t"))]
    return {"title": _str(d.get("title"), "Fan dasturi: " + v["fan"]), "maqsad": _str(d.get("maqsad")),
            "vazifalar": [_str(x) for x in _list(d.get("vazifalar")) if _str(x)],
            "natijalar": [_str(x) for x in _list(d.get("natijalar")) if _str(x)],
            "mavzular": mav, "baholash": bal, "adabiyot": [_str(x) for x in _list(d.get("adabiyot")) if _str(x)], "hours": hours}


def gen_amaliy(v):
    n = int(v["n"])
    p = ("Amaliy/laboratoriya topshiriqlari to'plamini tuz.\nFan: %s\nMavzu: %s\nTopshiriqlar soni: %d\n%s\n"
         "Topshiriqlar oddiydan murakkabga qarab tartiblangan, aniq va bajarilishi mumkin bo'lsin. Har biriga to'liq "
         "javob/yechim yoz (hisob-kitob bo'lsa qadamlarini ko'rsat). Raqamli javoblarni ehtiyotkorlik bilan hisobla. %s"
         "JSON: {\"title\":\"sarlavha\",\"tasks\":[{\"q\":\"topshiriq\",\"a\":\"javob yoki yechim\"}]}"
         % (v["fan"], v["topic"], n, LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, min(7000, 1000 + n * 380))
    tasks = [{"q": _str(x.get("q")), "a": _str(x.get("a"))} for x in _list(d.get("tasks")) if isinstance(x, dict) and _str(x.get("q"))]
    if not tasks:
        raise ValueError("Topshiriqlar bo'sh")
    return {"title": _str(d.get("title"), v["topic"]), "tasks": tasks}


def gen_tezis(v):
    p = ("Ilmiy konferensiya uchun tezis yoz (2-3 bet).\nMavzu: %s\nSoha: %s\n%s\n"
         "Tuzilma: qisqa annotatsiya (3-4 gap), kalit so'zlar (5-7 ta), asosiy matn (dolzarblik, muammo, tahlil, xulosa; "
         "5-7 abzats), adabiyotlar (3-5 ta, faqat mashhur va haqiqiy). %s"
         "JSON: {\"title\":\"sarlavha\",\"annot\":\"matn\",\"kalit\":[\"so'z\"],\"p\":[\"abzats\"],\"adabiyot\":[\"manba\"]}"
         % (v["topic"], v["fan"], LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, 5500)
    paras = [_str(x) for x in _list(d.get("p")) if _str(x)]
    if not paras:
        raise ValueError("Tezis bo'sh")
    return {"title": _str(d.get("title"), v["topic"]), "annot": _str(d.get("annot")),
            "kalit": [_str(x) for x in _list(d.get("kalit")) if _str(x)], "p": paras,
            "adabiyot": [_str(x) for x in _list(d.get("adabiyot")) if _str(x)]}


def gen_annot(v):
    p = ("Quyidagi mavzu/mazmun bo'yicha annotatsiya va kalit so'zlarni 3 tilda yoz: o'zbek (lotin), rus, ingliz.\n"
         "Mavzu/mazmun: %s\nHar til uchun: annotatsiya (3-5 gap) va 5-7 ta kalit so'z. Uchala til mazmunan bir xil bo'lsin. %s"
         "JSON: {\"uz\":{\"a\":\"matn\",\"k\":[\"so'z\"]},\"ru\":{\"a\":\"текст\",\"k\":[\"слово\"]},\"en\":{\"a\":\"text\",\"k\":[\"word\"]}}"
         % (v["topic"], COMMON))
    d = _call(p, 3500)
    out = {}
    for k in ("uz", "ru", "en"):
        x = d.get(k) if isinstance(d.get(k), dict) else {}
        out[k] = {"a": _str(x.get("a")), "k": [_str(t) for t in _list(x.get("k")) if _str(t)]}
    if not any(out[k]["a"] for k in out):
        raise ValueError("Annotatsiya bo'sh")
    return out


# ------------------------------------------------------------------ Word hujjat
def _new_doc(landscape=False):
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.font.size = Pt(14)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    st.paragraph_format.line_spacing = 1.5
    st.paragraph_format.space_after = Pt(0)
    sec = doc.sections[0]
    if landscape:
        sec.orientation = WD_ORIENT.LANDSCAPE
        sec.page_width, sec.page_height = sec.page_height, sec.page_width
    sec.left_margin, sec.right_margin = Cm(3), Cm(1.5)
    sec.top_margin = sec.bottom_margin = Cm(2)
    if landscape:
        sec.left_margin = sec.right_margin = Cm(1.5)
    return doc


def _title(doc, text, size=16):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(text)
    r.bold = True
    r.font.size = Pt(size)
    p.paragraph_format.space_after = Pt(8)
    return p


def _head(doc, text):
    from docx.shared import Pt
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.bold = True
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(6)
    return p


def _para(doc, text, indent=True):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm
    p = doc.add_paragraph(text)
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    if indent:
        p.paragraph_format.first_line_indent = Cm(1.25)
    return p


def _items(doc, items, numbered=True):
    from docx.shared import Cm
    for i, t in enumerate(items, 1):
        p = doc.add_paragraph(("%d. %s" % (i, t)) if numbered else ("– " + t))
        p.paragraph_format.left_indent = Cm(0.75)
        p.paragraph_format.first_line_indent = Cm(-0.6)


def _table(doc, head, rows, widths_cm=None, size=12):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt
    t = doc.add_table(rows=1, cols=len(head))
    t.style = "Table Grid"
    for i, h in enumerate(head):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(h)
        r.bold = True
        r.font.size = Pt(size)
        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    for row in rows:
        cells = t.add_row().cells
        for i, val in enumerate(row):
            cells[i].text = ""
            r = cells[i].paragraphs[0].add_run(str(val))
            r.font.size = Pt(size)
    for row in t.rows:
        for c in row.cells:
            c.paragraphs[0].paragraph_format.line_spacing = 1.0
    if widths_cm:
        for row in t.rows:
            for i, w in enumerate(widths_cm):
                row.cells[i].width = Cm(w)
    return t


def _note(doc, text):
    from docx.shared import Pt
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.italic = True
    r.font.size = Pt(11)
    return p


def _save(doc, title):
    try:
        doc.core_properties.title = (title or "")[:200]
    except Exception:  # noqa: BLE001
        pass
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def doc_insho(d, v):
    doc = _new_doc()
    _title(doc, d["title"])
    for p in d["p"]:
        _para(doc, p)
    return _save(doc, d["title"])


def doc_asar(d, v):
    doc = _new_doc()
    _title(doc, d["title"])
    for s in d["sections"]:
        if s["h"]:
            _head(doc, s["h"])
        _para(doc, s["p"])
    return _save(doc, d["title"])


def doc_english(d, v):
    doc = _new_doc()
    _title(doc, d["title"])
    _para(doc, d["text"])
    if d["tr"]:
        _head(doc, "O'zbekcha tarjimasi")
        _para(doc, d["tr"])
    if d["words"]:
        _head(doc, "Yangi so'zlar")
        _table(doc, ["So'z", "Ma'nosi"], [(w["w"], w["t"]) for w in d["words"]], [6, 9])
    return _save(doc, d["title"])


def doc_kalendar(d, v):
    doc = _new_doc(landscape=True)
    _title(doc, "%s — %s" % (d["title"], v["fan"]), 15)
    _para(doc, "Ta'lim darajasi: %s. Jami: %d soat." % (v["daraja"], d["hours"]), indent=False)
    rows = [(i, r["t"], r["h"], r["k"], r["f"], r["a"]) for i, r in enumerate(d["rows"], 1)]
    rows.append(("", "Jami", d["hours"], "", "", ""))
    _table(doc, ["№", "Mavzu", "Soat", "Dars turi", "Shakl va usul", "Resurs / adabiyot"], rows, [1.2, 9.5, 1.6, 3.2, 5.0, 5.0])
    return _save(doc, d["title"])


def doc_maruza(d, v):
    doc = _new_doc()
    _title(doc, d["title"])
    _para(doc, "Fan: %s" % v["fan"], indent=False)
    if d["reja"]:
        _head(doc, "Ma'ruza rejasi")
        _items(doc, d["reja"])
    for s in d["sections"]:
        if s["h"]:
            _head(doc, s["h"])
        for p in s["p"]:
            _para(doc, p)
    if d["savollar"]:
        _head(doc, "Nazorat savollari")
        _items(doc, d["savollar"])
    if d["adabiyot"]:
        _head(doc, "Adabiyotlar")
        _items(doc, d["adabiyot"])
        _note(doc, NOTE_REF)
    return _save(doc, d["title"])


def doc_dastur(d, v):
    doc = _new_doc()
    _title(doc, d["title"])
    _para(doc, "Ta'lim darajasi: %s. Jami: %d soat." % (v["daraja"], d["hours"]), indent=False)
    if d["maqsad"]:
        _head(doc, "Fanning maqsadi")
        _para(doc, d["maqsad"])
    if d["vazifalar"]:
        _head(doc, "Fanning vazifalari")
        _items(doc, d["vazifalar"], numbered=False)
    if d["natijalar"]:
        _head(doc, "O'quv natijalari")
        _items(doc, d["natijalar"], numbered=False)
    _head(doc, "Mavzular ro'yxati")
    rows = [(i, m["t"], m["h"], m["k"]) for i, m in enumerate(d["mavzular"], 1)]
    rows.append(("", "Jami", d["hours"], ""))
    _table(doc, ["№", "Mavzu", "Soat", "Turi"], rows, [1.2, 10.0, 1.8, 3.0])
    if d["baholash"]:
        _head(doc, "Baholash mezonlari")
        _table(doc, ["Mezon", "Ball"], [(b["t"], b["b"]) for b in d["baholash"]], [11, 3])
    if d["adabiyot"]:
        _head(doc, "Adabiyotlar")
        _items(doc, d["adabiyot"])
        _note(doc, NOTE_REF)
    return _save(doc, d["title"])


def doc_amaliy(d, v):
    doc = _new_doc()
    _title(doc, d["title"])
    _para(doc, "Fan: %s" % v["fan"], indent=False)
    _head(doc, "Topshiriqlar")
    for i, t in enumerate(d["tasks"], 1):
        _para(doc, "%d. %s" % (i, t["q"]), indent=False)
    doc.add_page_break()
    _title(doc, "Javoblar kaliti", 14)
    for i, t in enumerate(d["tasks"], 1):
        _para(doc, "%d. %s" % (i, t["a"]), indent=False)
    return _save(doc, d["title"])


def doc_tezis(d, v):
    doc = _new_doc()
    _title(doc, d["title"])
    if d["annot"]:
        _head(doc, "Annotatsiya")
        _para(doc, d["annot"])
    if d["kalit"]:
        _para(doc, "Kalit so'zlar: " + ", ".join(d["kalit"]), indent=False)
    for p in d["p"]:
        _para(doc, p)
    if d["adabiyot"]:
        _head(doc, "Adabiyotlar")
        _items(doc, d["adabiyot"])
        _note(doc, NOTE_REF)
    return _save(doc, d["title"])


def doc_annot(d, v):
    doc = _new_doc()
    _title(doc, "Annotatsiya", 16)
    for key, name, kw in (("uz", "O'zbekcha", "Kalit so'zlar"), ("ru", "Русский", "Ключевые слова"), ("en", "English", "Keywords")):
        if d[key]["a"]:
            _head(doc, name)
            _para(doc, d[key]["a"])
            if d[key]["k"]:
                _para(doc, "%s: %s" % (kw, ", ".join(d[key]["k"])), indent=False)
    return _save(doc, "Annotatsiya")


GEN = {"insho": (gen_insho, doc_insho), "asar": (gen_asar, doc_asar), "english": (gen_english, doc_english),
       "kalendar": (gen_kalendar, doc_kalendar), "maruza": (gen_maruza, doc_maruza), "dastur": (gen_dastur, doc_dastur),
       "amaliy": (gen_amaliy, doc_amaliy), "tezis": (gen_tezis, doc_tezis), "annot": (gen_annot, doc_annot),
       "dtm": (gen_dtm, doc_dtm), "dtmblok": (gen_blok, doc_dtm)}


def build(key, v):
    """(docx bayt, fayl nomi). Barcha matn uz-lotin/ru/uzc/uzn tilida."""
    gen, mk = GEN[key]
    v = dict(v)
    v.setdefault("lang", "uz")
    data = gen(v)
    lang = v.get("lang", "uz")
    if key in ("english", "dtm", "dtmblok"):
        data = _walk(data, _norm)
    elif lang in ("uzc", "uzn"):
        try:
            import uzscript
            data = _walk(data, lambda s: uzscript.convert(_norm(s), lang))
        except Exception:  # noqa: BLE001
            log.warning("Skript o'tkazish xatosi", exc_info=True)
    else:
        data = _walk(data, _norm)
    blob = mk(data, v)
    base = v.get("topic") or SUBJ.get(v.get("fan") or "", v.get("fan")) or SERVICES[key]["title"]
    if key == "dtmblok":
        base = "%s_%s" % (SUBJ.get(v.get("fan1"), ""), SUBJ.get(v.get("fan2"), ""))
    name = re.sub(r"[^\w\-]+", "_", "%s_%s" % (SERVICES[key]["title"], base), flags=re.U)[:60].strip("_") or key
    return blob, name + ".docx"


# ------------------------------------------------------------------ suhbat
def _ikb(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in row] for row in rows])


def _steps(key):
    return SERVICES[key]["steps"]


def _prompt(st):
    step = _steps(st["svc"])[st["i"]]
    if step[0] == "t":
        return step[2] + "\n\nBekor qilish: /cancel", None
    if step[0] == "c":
        opts = step[3]
        rows, row = [], []
        for text, val in opts:
            row.append((text, "xz:c:%s" % val))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([("❌ Bekor qilish", "xz:x")])
        return step[2], _ikb(rows)
    rows = [[(LANGS["uz"], "xz:c:uz"), (LANGS["ru"], "xz:c:ru")], [(LANGS["uzc"], "xz:c:uzc"), (LANGS["uzn"], "xz:c:uzn")],
            [("❌ Bekor qilish", "xz:x")]]
    return "🌐 Hujjat tilini tanlang:", _ikb(rows)


def _summary(st):
    key, v = st["svc"], st["v"]
    s = SERVICES[key]
    lines = ["%s <b>%s</b>" % (s["label"].split(" ")[0], s["title"]), ""]
    names = {"topic": "Mavzu", "fan": "Fan", "sinf": "Sinf", "pages": "Hajm (bet)", "soat": "Soat", "n": "Soni",
             "daraja": "Daraja", "fan1": "1-fan", "fan2": "2-fan", "level": "Qiyinlik"}
    lv = {"oddiy": "oddiy", "dtm": "DTM darajasi", "qiyin": "qiyin"}
    for k, val in v.items():
        if k == "lang":
            lines.append("Til: %s" % ({"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский"}.get(val) or LANGS.get(val, val)))
        elif k in ("fan", "fan1", "fan2") and val in SUBJ:
            lines.append("%s: %s" % (names[k], SUBJ[val]))
        elif k == "level":
            lines.append("%s: %s" % (names[k], lv.get(val, val)))
        else:
            lines.append("%s: %s" % (names.get(k, k), html.escape(str(val))))
    return "\n".join(lines)


class Flow:
    def __init__(self, H):
        self.H = H

    def _price(self, st):
        return int(SERVICES[st["svc"]]["price"](st["v"]))

    async def start(self, update, context, key):
        s = SERVICES[key]
        context.user_data["xz"] = {"svc": key, "i": 0, "v": {}}
        text, kb = _prompt(context.user_data["xz"])
        base = ("%s <b>%s</b>\n%s\n💰 Narxi: <b>%s so'mdan</b> (tanlovga qarab)\n\n"
                % (s["label"].split(" ")[0], s["title"], s["about"],
                   _money(min(s["price"](dict(v)) for v in self._variants(key)))))
        await update.effective_message.reply_text(base + text, reply_markup=kb, parse_mode=ParseMode.HTML)

    def _variants(self, key):
        """Narxning eng kichik qiymatini topish uchun variantlar."""
        out = [{}]
        for step in _steps(key):
            if step[0] == "c":
                out = [dict(o, **{step[1]: val}) for o in out for _t, val in step[3]]
        return out

    async def on_msg(self, update, context):
        msg = update.effective_message
        text = (msg.text or "").strip() if msg else ""
        if text in BY_LABEL:
            context.user_data.pop("xz", None)
            await self.start(update, context, BY_LABEL[text])
            raise ApplicationHandlerStop
        st = context.user_data.get("xz")
        if not st:
            return
        if text.startswith("/"):
            context.user_data.pop("xz", None)
            if text.split()[0].split("@")[0] == "/cancel":
                await msg.reply_text("❌ Bekor qilindi.", reply_markup=self.H["bottom_menu"]())
                raise ApplicationHandlerStop
            return
        if text in self.H["labels"]():
            context.user_data.pop("xz", None)
            return
        step = _steps(st["svc"])[st["i"]]
        if step[0] != "t":
            await msg.reply_text("Yuqoridagi tugmalardan tanlang yoki /cancel bosing.")
            raise ApplicationHandlerStop
        if len(text) < step[3]:
            await msg.reply_text("Biroz to'liqroq yozing.")
            raise ApplicationHandlerStop
        st["v"][step[1]] = text[:step[4]]
        await self._next(msg, st, context)
        raise ApplicationHandlerStop

    async def _next(self, target, st, context, edit=False):
        st["i"] += 1
        if st["i"] >= len(_steps(st["svc"])):
            st["stage"] = "confirm"
            price = self._price(st)
            txt = _summary(st) + "\n\n💰 Narxi: <b>%s so'm</b>" % _money(price)
            kb = _ikb([[("✅ To'lash va boshlash", "xz:go")], [("❌ Bekor qilish", "xz:x")]])
        else:
            txt, kb = _prompt(st)
        parse = ParseMode.HTML
        if edit:
            await target.edit_text(txt, reply_markup=kb, parse_mode=parse)
        else:
            await target.reply_text(txt, reply_markup=kb, parse_mode=parse)

    async def on_cb(self, update, context):
        q = update.callback_query
        await self.H["safe_answer"](q)
        st = context.user_data.get("xz")
        act = q.data.split(":", 2)
        if not st:
            try:
                await q.message.edit_text("Seans tugagan. Menyudan xizmatni qayta tanlang.")
            except Exception:  # noqa: BLE001
                pass
            raise ApplicationHandlerStop
        if act[1] == "x":
            context.user_data.pop("xz", None)
            await q.message.edit_text("❌ Bekor qilindi.")
        elif act[1] == "c":
            if st.get("stage") == "confirm" or st["i"] >= len(_steps(st["svc"])):
                raise ApplicationHandlerStop
            step = _steps(st["svc"])[st["i"]]
            val = act[2] if len(act) > 2 else ""
            if step[0] == "lang":
                if val not in LANGS:
                    raise ApplicationHandlerStop
                st["v"]["lang"] = val
            elif step[0] == "c":
                if val not in {x[1] for x in step[3]}:
                    raise ApplicationHandlerStop
                if step[1] == "fan2" and val == st["v"].get("fan1"):
                    await q.message.reply_text("1-fan bilan 2-fan bir xil bo'lmasin. Boshqa fanni tanlang.")
                    raise ApplicationHandlerStop
                st["v"][step[1]] = val
            else:
                raise ApplicationHandlerStop
            await self._next(q.message, st, context, edit=True)
        elif act[1] == "go":
            await self._go(update, context, st)
        raise ApplicationHandlerStop

    async def _go(self, update, context, st):
        q = update.callback_query
        uid = update.effective_user.id
        pay = self.H["payments"]
        if st.get("busy"):
            return
        key = st["svc"]
        price = self._price(st)
        charged = False
        if not self.H["is_free"](uid) and price > 0:
            if pay.get_balance(uid) < price or not pay.take_balance(uid, price, reason="xizmat:%s" % key):
                await q.message.reply_text(
                    "💳 Balans yetarli emas. Kerak: <b>%s</b> so'm.\n«💳 Balans va to'lov» orqali hisobni to'ldiring, "
                    "so'ng qayta urinib ko'ring." % _money(price), parse_mode=ParseMode.HTML)
                return
            charged = True
        st["busy"] = True
        await q.message.edit_text("⏳ Tayyorlanmoqda... %s. Natija shu yerga keladi." % SERVICES[key].get("wait", "1–3 daqiqa"))
        try:
            blob, fname = await asyncio.wait_for(asyncio.to_thread(build, key, st["v"]), timeout=SERVICES[key].get("timeout", 600))
        except Exception as exc:  # noqa: BLE001
            log.exception("Xizmat xatosi: %s", key)
            if charged:
                try:
                    pay.add_balance(uid, price, "xizmat:refund")
                except Exception:  # noqa: BLE001
                    log.warning("Qaytarib bo'lmadi", exc_info=True)
            context.user_data.pop("xz", None)
            await q.message.reply_text("❌ Tayyorlab bo'lmadi%s. Qayta urinib ko'ring.\n%s"
                                       % (", pul balansga qaytarildi" if charged else "", str(exc)[:100]))
            return
        await context.bot.send_document(
            update.effective_chat.id, InputFile(io.BytesIO(blob), filename=fname),
            caption="✅ %s tayyor. Word'da ochib tahrirlashingiz mumkin." % SERVICES[key]["title"],
            reply_markup=self.H["bottom_menu"]())
        log_fn = self.H.get("log_work")
        if log_fn:
            try:
                log_fn(uid, key, str(st["v"].get("topic") or st["v"].get("fan") or ""), fname)
            except Exception:  # noqa: BLE001
                pass
        context.user_data.pop("xz", None)


def install(app, helpers):
    f = Flow(helpers)
    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, f.on_msg), group=-19)
    app.add_handler(CallbackQueryHandler(f.on_cb, pattern="^xz:"), group=-19)
    return f
