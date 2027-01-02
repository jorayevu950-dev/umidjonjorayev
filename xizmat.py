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
import json
import logging
import os
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, KeyboardButton, ReplyKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters

log = logging.getLogger("xizmat")

MAKTAB_LABEL = "🎒 Maktab o'quvchilari"
OQ_LABEL = "👩‍🏫 O'qituvchilar"
OTA_LABEL = "👨‍👩‍👧 Ota-onalar uchun"
BACK_LABEL = "⬅️ Orqaga"

# Bot.py dagi mavjud tugmalar (matni aynan bir xil bo'lishi shart)
SHORT_PREZ = "🔵 📊 Prezentatsiya"
SHORT_SOLVE = "🔵 🧮 Misol yechish"
SHORT_QUIZ = "📝 Savol va test"
SHORT_OBY = "📋 Obyektivka"

LANGS = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "uzc": "🇺🇿 Ўзбекча (кирилл)", "uzn": "🇺🇿 Yangi alifbo"}
LANG_TXT = {"uz": "O'zbek tilida (lotin yozuvi) yoz.", "uzc": "O'zbek tilida (lotin yozuvi) yoz.",
            "uzn": "O'zbek tilida (lotin yozuvi) yoz.", "ru": "Пиши на русском языке."}
CHARS_PER_PAGE = 1800
MAX_TR_CHARS = 185000         # ~100 varoq
MAX_TR_PAGES = 100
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
             "qiyin": "murakkab, yuqori ball uchun raqobatbardosh",
             "orta": "o'rtacha qiyinlikda (maktab dasturi darajasida, oddiy va murakkab savollar aralash)",
             "blok": "JUDA MURAKKAB (taxminan 10% o'rta, 50% qiyin, 40% juda qiyin): ko'p bosqichli hisob-kitob, bir necha qoida yoki "
                     "tushunchani birlashtirish, nostandart va tahlil talab qiladigan savollar; oddiy esdan chiqarib javob beradigan, "
                     "bir qadamlik yoki formulaga qo'yib chiqariladigan savollar bo'lmasin; yolg'on variantlar odatiy xatolardan kelib chiqsin"}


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


def _verify(subj, qs):
    """Har savolni alohida yechib ko'radi. Qaytaradi: tasdiqlangan savollar ro'yxati (kalit mos kelganlar).
    Tekshiruv ishlamasa (xato) — savollar o'zgarishsiz qaytariladi, lekin shubhali emas deb hisoblanmaydi."""
    if not qs:
        return []
    lines = []
    for i, q in enumerate(qs, 1):
        lines.append("%d. %s\n%s" % (i, q["s"], "\n".join("%s) %s" % (LET[j], o) for j, o in enumerate(q["o"]))))
    p = ("Quyida %s fanidan test savollari berilgan. Har birini MUSTAQIL, ehtiyotkorlik bilan yech (hisob-kitoblarni qadamma-qadam bajar), "
         "keyin to'g'ri variant harfini ayt.\n"
         "Agar savolda xato bo'lsa (hech bir variant to'g'ri emas, bir nechta variant to'g'ri, savol noaniq yoki bahsli) — ok=false qil.\n\n%s\n\n"
         "Markdown yo'q. Faqat JSON: {\"r\":[{\"n\":1,\"h\":\"qisqa yechim\",\"a\":\"B\",\"ok\":true}]}"
         % (SCH_SUBJ.get(subj) or SUBJ[subj], "\n\n".join(lines)))
    try:
        d = _call(p, min(7000, 600 + len(qs) * 260), temperature=0.1)
    except Exception:  # noqa: BLE001
        log.warning("Savollarni tekshirib bo'lmadi", exc_info=True)
        return None
    res = {}
    for x in _list(d.get("r")):
        if not isinstance(x, dict):
            continue
        try:
            n = int(x.get("n"))
        except (TypeError, ValueError):
            continue
        res[n] = (_str(x.get("a")).strip().upper()[:1], x.get("ok") is not False)
    good = []
    for i, q in enumerate(qs, 1):
        got = res.get(i)
        if got and got[1] and got[0] == LET[q["a"]]:
            good.append(q)
    return good


def gen_questions(subj, count, level, lang, used, chunk=15, ctx=None):
    """DTM formatidagi test: [{"s": savol, "o": [4 variant], "a": to'g'ri javob indeksi}].
    Har bir savol ikkinchi marta mustaqil yechilib tekshiriladi; kalit mos kelmagan savollar tashlab yuboriladi."""
    import random
    out = []
    tries = 0
    dropped = 0
    while len(out) < count and tries < (count // chunk) + 8:
        tries += 1
        remain = count - len(out)
        need = min(chunk, remain + (3 if tries == 1 else max(3, remain // 2)))   # tashlab yuboriladiganlar uchun zaxira
        avoid = ""
        if used:
            avoid = "Bu savollar allaqachon yozilgan, takrorlama: " + " | ".join(u[:45] for u in used[-30:]) + "\n"
        if ctx:
            head = ctx.format(n=need) + "\nDaraja: %s.\n%s\n%s" % (LEVEL_TXT.get(level, LEVEL_TXT["orta"]), _qlang(subj, lang), avoid)
            tail = ("Savollar berilgan mavzu(lar) bo'yicha, mavzular o'rtasida teng taqsimlansin va O'zbekiston maktab dasturiga mos bo'lsin. ")
        else:
            head = ("O'zbekiston DTM (oliygohlarga kirish) test formatida %d ta savol tuz.\nFan: %s\nMavzular: %s\n"
                    "Daraja: %s.\n%s\n%s" % (need, SUBJ[subj], GUIDE[subj], LEVEL_TXT.get(level, LEVEL_TXT["dtm"]), _qlang(subj, lang), avoid))
            tail = ("savollar xilma-xil mavzulardan va maktab dasturi (5-11 sinf) bo'yicha; asl DTM savollarini ko'chirma, o'zing yangi yoz. ")
        p = (head +
             "Qoidalar: har savolda 4 ta variant, bitta to'g'ri javob; yolg'on variantlar ishonarli bo'lsin; " + tail +
             "Har bir savolni o'zing yechib tekshir: to'g'ri javob aniq va bahssiz bo'lsin, aynan bitta variant to'g'ri bo'lsin, "
             "shubhali yoki bahsli savol yozma. Ona tili savollarida misol so'zlar/gaplar haqiqatan shartga mos kelishini tekshir. "
             "Variant matniga A), B) kabi harf qo'shma. Markdown yo'q. Faqat JSON.\n"
             "JSON: {\"q\":[{\"s\":\"savol\",\"o\":[\"variant\",\"variant\",\"variant\",\"variant\"],\"a\":0}]} "
             "(a — o massivida to'g'ri javobning indeksi 0-3).")
        d = _call(p, min(6500, 900 + need * 330))
        batch = []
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
            if any(key == re.sub(r"\W+", "", u.lower())[:80] for u in used) or any(key == re.sub(r"\W+", "", b["s"].lower())[:80] for b in batch):
                continue
            right = opts[a]
            random.shuffle(opts)
            batch.append({"s": q, "o": opts, "a": opts.index(right)})
        ok = _verify(subj, batch)
        if ok is None:          # tekshiruv ishlamadi — savollarni o'zgarishsiz olamiz
            ok = batch
        dropped += len(batch) - len(ok)
        for q in ok:
            if len(out) >= count:
                break
            out.append(q)
            used.append(q["s"])
        for q in batch:
            if q not in ok and q["s"] not in used:
                used.append(q["s"])          # rad etilgan savol qayta chiqmasin
    log.info("DTM %s: %d ta savol, tekshiruvda %d ta tashlandi", subj, len(out), dropped)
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
        qs = gen_questions(subj, cnt, "blok", lang, used.setdefault(subj, []), chunk=ck)
        sections.append({"name": name, "ball": ball, "qs": qs})
    return {"sections": sections, "mode": "blok", "level": "blok"}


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
    if blok and v.get("_nokey"):
        _note(doc, "Javoblar kaliti fayl ichida berilmaydi. Javoblaringizni botga yuboring, tizim tekshirib, ballingizni aytadi.")
        return _save(doc, title)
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
        about="Abituriyentlar uchun murakkab blok test: 3 ta majburiy fan va 2 ta yo'nalish fani (jami 90 ta savol). Javoblaringizni botga yuborasiz, tizim tekshirib ball beradi (kalit oldindan berilmaydi).",
        steps=[("c", "fan1", "🥇 <b>1-fan</b>ni tanlang (har bir savoli 3,1 ball):", SUBJ_OPTS),
               ("c", "fan2", "🥈 <b>2-fan</b>ni tanlang (har bir savoli 2,1 ball):", SUBJ_OPTS),
               ("c", "lang", "🌐 Test tili:", LANG2)],
        price=lambda v: _env("XIZMAT_DTM_BLOK", 10000), timeout=1900, wait="6–12 daqiqa"),
    "dtm": dict(
        label="🎯 DTM mashq testi", group="maktab", title="DTM mashq testi",
        about="Bitta fandan DTM formatidagi mashq testi (10, 20 yoki 30 ta savol), javoblar kaliti bilan.",
        steps=[("c", "fan", "📚 Qaysi fandan?", SUBJ_OPTS),
               ("c", "n", "🔢 Nechta savol?", [("10 ta", "10"), ("20 ta", "20"), ("30 ta", "30")]),
               ("c", "level", "📈 Qiyinlik darajasi:", [("Oddiy", "oddiy"), ("DTM darajasi", "dtm"), ("Qiyin", "qiyin")]),
               ("c", "lang", "🌐 Test tili:", LANG2)],
        price=lambda v: {"10": _env("XIZMAT_DTM_10", 2000), "20": _env("XIZMAT_DTM_20", 3000),
                         "30": _env("XIZMAT_DTM_30", 4000)}.get(v.get("n"), 3000), timeout=1200, wait="3–6 daqiqa"),
    "insho": dict(
        label="✍️ Insho", group="maktab", title="Insho",
        about="Mavzu bo'yicha insho: kirish, asosiy qism, xulosa bilan.",
        steps=[("t", "topic", "✍️ Insho <b>mavzusini</b> yozing.\nMasalan: <i>Mening Vatanim</i>", 3, 200),
               ("c", "sinf", "🏫 Qaysi sinf uchun?", SIN),
               ("c", "pages", "📄 Hajmi qancha bo'lsin?", [("1 bet", "1"), ("2 bet", "2"), ("3 bet", "3")]),
               ("lang",)],
        price=lambda v: _env("XIZMAT_INSHO", 3000), timeout=1200, wait="2–5 daqiqa"),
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
                         "8": _env("XIZMAT_MARUZA_8", 8000)}.get(v.get("pages"), 6000), timeout=1500, wait="3–8 daqiqa"),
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
    "tarjima": dict(
        label="🌐 Tarjima", group="qoshimcha", title="Tarjima",
        about="Matn yoki Word faylni o'zbek (lotin, yangi alifbo, kirill), rus va ingliz tillariga tarjima qiladi. Manba tili o'zi aniqlanadi.",
        steps=[("t", "topic", "🌐 Tarjima qilinadigan <b>matnni yozing</b> yoki <b>Word (.docx) / .txt fayl</b> yuboring.\n"
                "Hajmi 100 varoqqacha. Varoq ko'p bo'lsa, har bir varoq narxi arzonlashadi.", 10, MAX_TR_CHARS),
               ("c", "to", "🎯 Qaysi tilga tarjima qilinsin?", [("🇺🇿 O'zbekcha (lotin)", "uz"), ("🇺🇿 Yangi alifbo", "uzn"), ("🇺🇿 Ўзбекча (кирилл)", "uzc"), ("🇷🇺 Русский", "ru"), ("🇬🇧 English", "en")])],
        price=lambda v: _tr_price(v),
        timeout=3600, wait="2–15 daqiqa (hajmga qarab)"),
    "unik": dict(
        label="♻️ Matnni qayta yozish", group="qoshimcha", title="Qayta yozilgan matn",
        about="Tayyor matningizni mazmunini saqlab, o'z so'zlarimiz bilan qayta yozib beradi (unikallik oshadi).",
        steps=[("t", "topic", "♻️ Qayta yozilishi kerak bo'lgan <b>matnni</b> shu yerga yuboring (200–3500 belgi).\n"
                "Uzunroq matnni qismlarga bo'lib, har birini alohida buyurtma qiling.", 200, 3500),
               ("c", "uslub", "✍️ Qanday uslubda yozilsin?", [("Oddiy", "oddiy"), ("Ilmiy", "ilmiy"), ("Soddaroq", "sodda")])],
        price=lambda v: _env("XIZMAT_UNIK", 3000), timeout=420, wait="1–3 daqiqa"),
    "annot": dict(
        label="🔤 Annotatsiya", group="oqituvchi", title="Annotatsiya",
        about="Annotatsiya va kalit so'zlar: o'zbek, rus va ingliz tillarida.",
        steps=[("t", "topic", "🔤 Maqola <b>mavzusini yoki qisqacha mazmunini</b> yozing.", 5, 2500)],
        price=lambda v: _env("XIZMAT_ANNOT", 2000)),
}
SERVICES["excel"] = dict(
    label="📊 Excel jadval", group="qoshimcha", title="Excel jadval",
    about="Topshiriq bo'yicha tayyor Excel (.xlsx) fayl: jadval, formulalar (jami, o'rtacha, ko'paytma), chiroyli dizayn va diagramma.",
    steps=[("c", "tur", "📊 Qanday jadval kerak?", [("🧮 Hisob-kitob (formulalar)", "hisob"), ("📋 Ro'yxat / jadval", "jadval"),
                                                   ("💰 Byudjet / xarajatlar", "byudjet"), ("🗓 Reja-jadval", "reja"),
                                                   ("📈 Statistika + diagramma", "stat")]),
           ("t", "topic", "📊 Jadval <b>mavzusi yoki topshirig'ini</b> yozing.\nMasalan: <i>Do'konning oylik savdo hisobi</i> yoki "
            "<i>Talabalar guruhining baholari jadvali</i>", 5, 400),
           ("c", "rows", "📏 Taxminan nechta qator bo'lsin?", [("10", "10"), ("20", "20"), ("30", "30"), ("50", "50")]),
           ("lang",)],
    price=lambda v: _env("XIZMAT_EXCEL", 3000), timeout=420, wait="1–3 daqiqa")
SERVICES["chizma"] = dict(
    label="📐 Chizma (AutoCAD)", group="qoshimcha", title="Chizma",
    about="Topshiriq rasmini yuboring (yoki detalni so'z bilan tasvirlang): 3 ta ko'rinish, o'lchamlar, GOST ramka va shtamp bilan AutoCAD (.dxf) fayl.",
    steps=[("t", "topic",
            "📐 <b>Detalni tasvirlang</b> (o'lchamlari mm da).\n"
            "Masalan: <i>Asosi 100x60x15 mm plita, markazida diametri 40 mm, balandligi 30 mm silindr, markazidan diametri 20 mm teshik o'tgan, "
            "ikki burchagida diametri 8 mm teshiklar</i>.\n"
            "Yoki ikki ko'rinishni tasvirlab, <i>«chap ko'rinishini chizing»</i> deb yozing.\n\n"
            "🖼 <b>Eng oson yo'l: topshiriq rasmini yuboring</b> (daftar yoki kitobdagi chizma, ikki ko'rinish berilgan). "
            "Rasm tagiga qo'shimcha izoh yozsangiz bo'ladi. Bot rasmdagi detalni tushunib, uchinchi ko'rinishni chizadi. "
            "Rasm aniq va to'g'ri tushirilgan bo'lsin.", 15, 1800),
           ("c", "lang", "🌐 Ramka va shtamp tili:", [("🇺🇿 Lotin (o'zbekcha)", "uz"), ("🇷🇺 Русский (кирилл)", "ru")])],
    price=lambda v: _env("XIZMAT_CHIZMA", 7000), timeout=420, wait="1–3 daqiqa", ext=".dxf",
    caption="✅ Chizma tayyor. AutoCAD (yoki boshqa CAD dastur)da .dxf faylni oching. Pastdagi rasm oldindan ko'rinishi. "
            "Tekshirib chiqing: noto'g'ri bo'lsa, detalni aniqroq tasvirlab qayta buyurtma bering.")
SERVICES["sxema"] = dict(
    label="🧩 Sxema (Visio)", group="qoshimcha", title="Sxema",
    about="Blok-sxema (algoritm), UML sinf, ER diagramma yoki tuzilma sxemasi: tahrirlanadigan fayl (Visio'ga o'tkaziladi) va tayyor rasm.",
    steps=[("c", "tur", "🧩 Qanday sxema kerak?", [("🔷 Blok-sxema (algoritm)", "algoritm"), ("🧱 UML sinf diagrammasi", "sinf"),
                                                  ("🗄 ER diagramma (ma'lumotlar bazasi)", "er"), ("🏢 Tuzilma / jarayon sxemasi", "tuzilma")]),
           ("t", "topic", "🧩 Sxema <b>mavzusi yoki topshirig'ini</b> yozing.\nMasalan: <i>Ikki sondan kattasini topish algoritmi</i> yoki "
            "<i>Kutubxona ma'lumotlar bazasi: kitob, o'quvchi, olish</i>", 5, 600),
           ("lang",)],
    price=lambda v: _env("XIZMAT_SXEMA", 3000), timeout=300, wait="1–2 daqiqa", ext=".drawio",
    caption="✅ Sxema tayyor. Faylni diagrams.net (draw.io) saytida oching: tahrirlash mumkin, «File → Export as → VSDX» bilan Visio fayli ham olinadi. "
            "Pastdagi rasm tayyor ko'rinishi.")
SERVICES["kitob"] = dict(
    label="📘 Kitob: Kompyuter savodxonligi", group="qoshimcha", title="Kitob",
    about="«Kompyuter savodxonligi»: noldan boshlovchilar uchun amaliy qo'llanma (265 bet, PDF). "
          "Windows 10/11, Word, Excel, PowerPoint, AutoCAD, Photoshop va sun'iy intellekt. Mashqlar va nazorat savollari bilan.",
    steps=[("c", "fmt", "📘 <b>Kompyuter savodxonligi</b> (265 bet, PDF)\n"
            "Mualliflar: Jo'rayev U., Rajabov A.\n\n"
            "Mundarija: Windows, Word, Excel, PowerPoint, AutoCAD, Photoshop, sun'iy intellekt. Rasmlar, jadvallar, amaliy ishlar va nazorat savollari bor.",
            [("📥 Kitobni olish (PDF)", "pdf")])],
    price=lambda v: _env("XIZMAT_KITOB", 10000), timeout=120, wait="bir necha soniya", ext=".pdf",
    caption="✅ Kitob tayyor: «Kompyuter savodxonligi» (PDF). Foydali bo'lsin! Fayl faqat shaxsiy foydalanish uchun, tarqatmang.")

SIN_ALL = [("%d-sinf" % n, str(n)) for n in range(5, 12)]
SCH_SUBJ = dict(SUBJ, inf="Informatika")
SCH_OPTS = [(v, k) for k, v in SCH_SUBJ.items()]
SERVICES["uyvazifa"] = dict(
    label="🧠 Uy vazifasi yordamchisi", group="maktab", title="Uy vazifasi yechimi",
    about="Masala yoki topshiriqni yozing yoki rasmini yuboring: tizim yechimni bosqichma-bosqich tushuntiradi (faqat javob emas, yo'li bilan), "
          "oxirida o'xshash mustaqil mashq beradi.",
    steps=[("c", "sinf", "🏫 Nechanchi sinf?", SIN_ALL),
           ("c", "fan", "📚 Qaysi fan?", SCH_OPTS),
           ("t", "topic", "✍️ <b>Masala yoki topshiriqni yozing</b>.\n\n🖼 Yoki <b>daftar/kitobdagi topshiriq rasmini yuboring</b> "
            "(aniq, to'g'ri tushirilgan bo'lsin; rasm tagiga izoh yozsangiz bo'ladi).", 5, 2500),
           ("lang",)],
    price=lambda v: _env("XIZMAT_UYVAZIFA", 2000), timeout=300, wait="1–2 daqiqa")
SERVICES["xulosa"] = dict(
    label="📄 Mavzu xulosasi (shpargalka)", group="maktab", title="Mavzu xulosasi",
    about="Mavzu bo'yicha 1–2 betlik xulosa: asosiy tushunchalar, qoida va formulalar, misollar, odatiy xatolar va o'zingizni tekshirish savollari.",
    steps=[("c", "sinf", "🏫 Nechanchi sinf?", SIN_ALL),
           ("c", "fan", "📚 Qaysi fan?", SCH_OPTS),
           ("t", "topic", "📌 <b>Mavzu nomini</b> yozing.\nMasalan: <i>Kvadrat tenglamalar</i> yoki <i>Nyuton qonunlari</i>", 3, 200),
           ("lang",)],
    price=lambda v: _env("XIZMAT_XULOSA", 2000), timeout=300, wait="1–2 daqiqa")
SERVICES["olimp"] = dict(
    label="🏅 Olimpiada savollari", group="maktab", title="Olimpiada savollari",
    about="Fan olimpiadasiga tayyorlanish: murakkab masalalar, to'liq yechim va javoblar bilan.",
    steps=[("c", "sinf", "🏫 Nechanchi sinf?", SIN_ALL),
           ("c", "fan", "📚 Qaysi fan?", SCH_OPTS),
           ("t", "topic", "📌 <b>Mavzu yoki bo'limni</b> yozing (umumiy bo'lsa «hammasi»).", 3, 200),
           ("c", "level", "📈 Bosqich:", [("Maktab", "maktab"), ("Tuman/shahar", "tuman"), ("Viloyat/respublika", "respublika")]),
           ("c", "n", "🔢 Nechta masala?", [("5 ta", "5"), ("10 ta", "10")]),
           ("lang",)],
    price=lambda v: {"5": _env("XIZMAT_OLIMP_5", 4000), "10": _env("XIZMAT_OLIMP_10", 7000)}.get(v.get("n"), 4000),
    timeout=900, wait="3–6 daqiqa")

SCH_SUBJ["gm"] = "Geometriya"
SCH_OPTS = [(v, k) for k, v in SCH_SUBJ.items()]
SIN_T = [("%d-sinf" % n, str(n)) for n in range(1, 12)]
FMT = [("📲 Botda yechish", "bot"), ("📄 PDF", "pdf"), ("📝 Word", "docx")]
LEVEL3 = [("Oson", "oddiy"), ("O'rta", "orta"), ("Qiyin", "qiyin")]
_STD = [("c", "sinf", "🏫 Nechanchi sinf?", SIN_ALL), ("c", "fan", "📚 Qaysi fan?", SCH_OPTS)]
_STD_T = [("c", "sinf", "🏫 Nechanchi sinf?", SIN_T), ("c", "fan", "📚 Qaysi fan?", SCH_OPTS)]
_TOPIC = ("t", "topic", "📌 <b>Mavzuni</b> yozing.\nMasalan: <i>Kvadrat tenglamalar</i>", 3, 250)


def _svc(key, label, group, title, about, steps, price, also=(), **kw):
    SERVICES[key] = dict(label=label, group=group, also=also, title=title, about=about, steps=steps, price=price, **kw)


_svc("mavzutest", "🧪 Mavzu testlari", "maktab", "Mavzu testi",
     "Sinf, fan va mavzu(lar) bo'yicha test: botning o'zida yechish (tugmalar bilan, natija va xatolar ko'rsatiladi) yoki PDF/Word fayl (javoblar kaliti bilan). "
     "Bir nechta mavzuni vergul bilan yozish mumkin.",
     _STD + [("t", "topic", "📌 <b>Mavzu(lar)ni</b> yozing. Bir nechta bo'lsa, vergul bilan ajrating.\n"
              "Masalan: <i>Kasrlar, Foizlar, Proporsiya</i>", 3, 400),
             ("c", "n", "🔢 Nechta savol?", [("10 ta", "10"), ("20 ta", "20"), ("30 ta", "30")]),
             ("c", "level", "📈 Qiyinlik:", LEVEL3), ("c", "fmt", "📎 Testni qanday olasiz?", FMT), ("c", "lang", "🌐 Test tili:", LANG2)],
     lambda v: {"10": _env("XIZMAT_MTEST_10", 2000), "20": _env("XIZMAT_MTEST_20", 3000), "30": _env("XIZMAT_MTEST_30", 4000)}.get(v.get("n"), 3000),
     also=("oqituvchi",), timeout=1200, wait="2–5 daqiqa", pdf_ok=True)
_svc("ingtekshir", "🇬🇧 Ingliz tili: matnni tekshirish", "maktab", "Ingliz tili matn tekshiruvi",
     "Ingliz tilida yozgan matningizni yuboring: tizim xatolarini topib, tuzatadi va qoidasini tushuntiradi.",
     [("c", "sinf", "🏫 Nechanchi sinf?", SIN_ALL),
      ("t", "topic", "✍️ Ingliz tilida yozgan <b>matningizni</b> yuboring (30–3000 belgi).", 30, 3000)],
     lambda v: _env("XIZMAT_INGTEKSHIR", 2000), timeout=300, wait="1–2 daqiqa")
_svc("geometriya", "📐 Geometriya masalasi (rasm)", "maktab", "Geometriya masalasi yechimi",
     "Geometriya masalasini yozing yoki rasmini yuboring: tizim bosqichma-bosqich yechib tushuntiradi.",
     [("c", "sinf", "🏫 Nechanchi sinf?", SIN_ALL),
      ("t", "topic", "📐 <b>Masala shartini yozing</b>.\n\n🖼 Yoki <b>masala rasmini yuboring</b> (chizmasi bilan, aniq tushirilgan bo'lsin).", 5, 2500),
      ("lang",)],
     lambda v: _env("XIZMAT_GEOMETRIYA", 2000), timeout=300, wait="1–2 daqiqa")
_svc("referat_m", "📑 Referat (maktab)", "maktab", "Referat",
     "Maktab uslubidagi referat: titul, reja, kirish, asosiy qism, xulosa.",
     _STD + [_TOPIC, ("c", "pages", "📄 Hajmi:", [("3 bet", "3"), ("5 bet", "5"), ("7 bet", "7")]), ("lang",)],
     lambda v: {"3": _env("XIZMAT_REFERATM_3", 3000), "5": _env("XIZMAT_REFERATM_5", 4000), "7": _env("XIZMAT_REFERATM_7", 5000)}.get(v.get("pages"), 4000),
     timeout=1500, wait="3–8 daqiqa")
_svc("taqdimot_m", "🖥 Taqdimot (maktab)", "maktab", "Taqdimot",
     "Maktab darsi uchun PowerPoint taqdimot: sarlavha, mazmunli slaydlar, xulosa.",
     _STD + [_TOPIC, ("c", "n", "🖼 Nechta slayd?", [("8 ta", "8"), ("10 ta", "10"), ("12 ta", "12")]), ("lang",)],
     lambda v: _env("XIZMAT_TAQDIMOTM", 4000), timeout=600, wait="2–4 daqiqa", ext=".pptx",
     caption="✅ Taqdimot tayyor. PowerPoint'da ochib, kerak bo'lsa rasm va ma'lumot qo'shing.")
_svc("krossvord", "🧩 Krossvord", "maktab", "Krossvord",
     "Mavzu bo'yicha krossvord: katak jadvali, savollar (gorizontal va vertikal) va javoblar varag'i.",
     _STD_T + [("t", "topic", "📌 <b>Mavzuni</b> yozing.\nMasalan: <i>Hayvonot dunyosi</i>", 3, 200),
               ("c", "n", "🔢 Nechta so'z?", [("10 ta", "10"), ("15 ta", "15"), ("20 ta", "20")]), ("lang",)],
     lambda v: _env("XIZMAT_KROSSVORD", 3000), also=("oqituvchi",), timeout=420, wait="1–3 daqiqa")
# ---- o'qituvchi
_svc("dars", "📝 Dars ishlanmasi", "oqituvchi", "Dars ishlanmasi",
     "Dars ishlanmasi: maqsadlar, jihozlar, dars bosqichlari jadvali (vaqt, o'qituvchi va o'quvchi faoliyati), mustahkamlash, uy vazifasi, baholash.",
     _STD_T + [_TOPIC, ("lang",)], lambda v: _env("XIZMAT_DARS", 5000), timeout=600, wait="2–4 daqiqa")
_svc("nazorat", "✅ Nazorat ishi variantlari", "oqituvchi", "Nazorat ishi",
     "Nazorat ishi: A, B, C variantlar, o'qituvchi uchun javoblar va baholash mezoni.",
     _STD_T + [_TOPIC, ("c", "vars", "🔀 Nechta variant?", [("2 ta", "2"), ("3 ta", "3"), ("4 ta", "4")]),
               ("c", "n", "🔢 Har variantda nechta topshiriq?", [("5 ta", "5"), ("8 ta", "8"), ("10 ta", "10")]), ("lang",)],
     lambda v: _env("XIZMAT_NAZORAT", 5000), timeout=900, wait="3–6 daqiqa")
_svc("ochiqdars", "🎤 Ochiq dars ssenariysi", "oqituvchi", "Ochiq dars ssenariysi",
     "Ochiq dars uchun ssenariy: kirish, faol usullar, o'yin, savollar, refleksiya va slayd rejasi.",
     _STD_T + [_TOPIC, ("lang",)], lambda v: _env("XIZMAT_OCHIQDARS", 6000), timeout=600, wait="2–4 daqiqa")
_svc("yigilish", "👥 Ota-onalar yig'ilishi", "oqituvchi", "Ota-onalar yig'ilishi",
     "Ota-onalar yig'ilishi: reja, so'zlanadigan matn, tavsiyalar, qaror loyihasi va bayonnoma namunasi.",
     [("c", "sinf", "🏫 Nechanchi sinf?", SIN_T),
      ("t", "topic", "📌 Yig'ilish <b>mavzusini</b> yozing.\nMasalan: <i>Chorak yakunlari va davomat</i>", 3, 250), ("lang",)],
     lambda v: _env("XIZMAT_YIGILISH", 4000), timeout=420, wait="1–3 daqiqa")
_svc("sinfhujjat", "📋 Sinf rahbari hujjatlari", "oqituvchi", "Sinf rahbari hujjati",
     "Sinf rahbari uchun: o'quvchi tavsifnomasi, yillik ish rejasi, choraklik hisobot, ota-onalar bilan ish rejasi.",
     [("c", "tur", "📋 Qaysi hujjat?", [("O'quvchi tavsifnomasi", "tavsif"), ("Yillik ish rejasi", "reja"), ("Choraklik hisobot", "hisobot"),
                                       ("Ota-onalar bilan ish rejasi", "otaona")]),
      ("c", "sinf", "🏫 Nechanchi sinf?", SIN_T),
      ("t", "topic", "✍️ <b>Ma'lumot</b> yozing: tavsifnomada o'quvchining ismi, yoshi, o'qishi, xulq-atvori; hisobotda sinf, o'quvchilar soni, "
       "asosiy natijalar. Qisqa bo'lsa ham bo'ladi.", 10, 1500), ("lang",)],
     lambda v: _env("XIZMAT_SINFHUJJAT", 4000), timeout=420, wait="1–3 daqiqa")
_svc("attestatsiya", "🏅 Attestatsiya va portfolio", "oqituvchi", "Attestatsiya hujjati",
     "Attestatsiya va portfolio hujjatlari: o'z-o'zini tahlil, faoliyat hisoboti, metodik tahlil, ochiq dars tahlili, portfolio tuzilmasi.",
     [("c", "tur", "🏅 Qaysi hujjat?", [("O'z-o'zini tahlil", "tahlil"), ("Faoliyat hisoboti", "hisobot"), ("Metodik tahlil", "metodik"),
                                       ("Ochiq dars tahlili", "ochiq"), ("Portfolio tuzilmasi", "portfolio")]),
      ("c", "fan", "📚 Qaysi fan?", SCH_OPTS),
      ("t", "topic", "✍️ <b>Tajribangiz</b> haqida qisqa yozing: necha yillik staj, sinflar, yutuqlar, o'quvchilar natijalari.", 10, 1500), ("lang",)],
     lambda v: _env("XIZMAT_ATTEST", 6000), timeout=600, wait="2–4 daqiqa")
# ---- ota-ona
_svc("otatest", "👨‍👩‍👧 Ota-onalar: farzand bilimini tekshirish", "maktab", "Bilimni tekshirish testi",
     "Farzandingiz mavzuni qanchalik bilishini tekshirish testi (PDF yoki Word) va natijaga qarab nimani takrorlash kerakligi bo'yicha tavsiya.",
     _STD + [("t", "topic", "📌 Tekshiriladigan <b>mavzu(lar)ni</b> yozing (bir nechta bo'lsa, vergul bilan).", 3, 400),
             ("c", "n", "🔢 Nechta savol?", [("10 ta", "10"), ("15 ta", "15")]), ("c", "fmt", "📎 Testni qanday olasiz?", FMT), ("lang",)],
     lambda v: {"10": _env("XIZMAT_OTATEST_10", 2000), "15": _env("XIZMAT_OTATEST_15", 3000)}.get(v.get("n"), 2000),
     timeout=900, wait="2–4 daqiqa", pdf_ok=True)
DOC_FORM_KEYS = ("rezyume", "ariza", "tarjimai", "motiv", "tushuntirish", "tavsifnoma", "ishonchnoma")
_svc("obyektivka", "🧾 Obyektivka (sayt formasi)", "sayt", "Obyektivka (ma'lumotnoma)",
     "Obyektivka Word (tahrirlash uchun) va PDF (chop etish uchun) shaklida. Ma'lumotlarni jadval-forma orqali kiritasiz, 3x4 rasm qo'shiladi.",
     [("t", "topic", "Obyektivka ma'lumotlari", 20, 14000)],
     lambda v: _env("XIZMAT_OBYEKTIVKA", 5000), timeout=180, wait="bir necha soniya", custom="oby")
_svc("rezyume", "🌐 Rezyume (sayt)", "sayt", "Rezyume (CV)",
     "Chiroyli rezyume: shaxsiy ma'lumot, ish tajribasi, ta'lim, ko'nikmalar, tillar. Rasm ixtiyoriy. Word va PDF.",
     [("t", "topic", "Rezyume ma'lumotlari", 20, 20000)],
     lambda v: _env("XIZMAT_REZYUME", 5000), timeout=180, wait="bir necha soniya", custom="form")
_svc("ariza", "🌐 Ariza (sayt)", "sayt", "Ariza",
     "Rasmiy ariza: ishga qabul, ta'til, ishdan bo'shash, akademik ta'til, moddiy yordam yoki o'z matningiz. Word va PDF.",
     [("t", "topic", "Ariza ma'lumotlari", 20, 20000)],
     lambda v: _env("XIZMAT_ARIZA", 5000), timeout=180, wait="bir necha soniya", custom="form")
_svc("tarjimai", "🌐 Tarjimai hol (sayt)", "sayt", "Tarjimai hol",
     "Rasmiy tarjimai hol: tug'ilgan joy, ta'lim, mehnat faoliyati, oila. Word va PDF.",
     [("t", "topic", "Tarjimai hol ma'lumotlari", 20, 20000)],
     lambda v: _env("XIZMAT_TARJIMAI", 5000), timeout=180, wait="bir necha soniya", custom="form")
_svc("motiv", "🌐 Motivatsion xat (sayt)", "sayt", "Motivatsion xat",
     "Ishga yoki o'qishga topshirish uchun motivatsion xat: kimga, nima uchun, tajriba va kuchli tomonlaringiz. Word va PDF.",
     [("t", "topic", "Motivatsion xat ma'lumotlari", 20, 20000)],
     lambda v: _env("XIZMAT_MOTIV", 5000), timeout=180, wait="bir necha soniya", custom="form")
_svc("tushuntirish", "🌐 Tushuntirish xati (sayt)", "sayt", "Tushuntirish xati",
     "Kechikish, qoldirilgan dars yoki boshqa holat bo'yicha rasmiy tushuntirish xati. Word va PDF.",
     [("t", "topic", "Tushuntirish xati ma'lumotlari", 20, 20000)],
     lambda v: _env("XIZMAT_TUSHUNTIRISH", 5000), timeout=180, wait="bir necha soniya", custom="form")
_svc("tavsifnoma", "🌐 Tavsifnoma (sayt)", "sayt", "Tavsifnoma",
     "Ishchi yoki talabaga tavsifnoma (xarakteristika): sifatlari va yutuqlari. Word va PDF.",
     [("t", "topic", "Tavsifnoma ma'lumotlari", 20, 20000)],
     lambda v: _env("XIZMAT_TAVSIFNOMA", 5000), timeout=180, wait="bir necha soniya", custom="form")
_svc("ishonchnoma", "🌐 Ishonchnoma (sayt)", "sayt", "Ishonchnoma",
     "Oddiy yozma ishonchnoma: kim kimga nima qilishga ishonch bildiradi. Word va PDF.",
     [("t", "topic", "Ishonchnoma ma'lumotlari", 20, 20000)],
     lambda v: _env("XIZMAT_ISHONCHNOMA", 5000), timeout=180, wait="bir necha soniya", custom="form")
# ---- botdagi hujjat formalari (savol-javob shaklida, Word + PDF, narxi 5 000)
class DocInputError(ValueError):
    """Foydalanuvchi kiritgan ma'lumot yetarli emas: xabar o'zi ko'rsatiladi."""


HUJ_LABEL = "📑 Hujjatlar (Word+PDF)"
PEREV_LABEL = "🌐 Perevodchik (bepul)"
_SK = "\n<code>-</code> yozsangiz, o'tkazib yuboriladi."
_BOT_DOCS = {
    "rezyume": ("📄 Rezyume (CV)", "Rezyume (CV)", "Chiroyli rezyume: shaxsiy ma'lumot, ish tajribasi, ta'lim, ko'nikmalar, tillar. Word va PDF.", [
        ("fio", "👤 <b>F.I.Sh.</b> ni yozing.\nMasalan: <i>Karimov Aziz Bahodirovich</i>", 5, 120, "s"),
        ("maqsad", "🎯 Qaysi <b>lavozimga</b> topshiryapsiz?\nMasalan: <i>Frontend dasturchi</i>" + _SK, 1, 120, "s"),
        ("aloqa", "📞 <b>Telefon va/yoki e-pochta</b> (kamida bittasi)\nMasalan: <i>+998901234567, aziz@mail.com</i>", 5, 160, "aloqa"),
        ("manzil", "🏠 <b>Yashash joyi</b>\nMasalan: <i>Toshkent shahri, Chilonzor tumani</i>" + _SK, 1, 160, "s"),
        ("tugilgan", "🎂 <b>Tug'ilgan sana</b> (kun.oy.yil)" + _SK, 1, 40, "s"),
        ("haqida", "✍️ Qisqacha <b>o'zingiz haqingizda</b> (2-3 gap)" + _SK, 1, 900, "s"),
        ("work", "💼 <b>Ish tajribasi.</b> Har bir ish joyi alohida qatorda:\n<code>davr | tashkilot | lavozim | vazifalar (; bilan)</code>\n"
                 "Masalan: <i>2021-hozir | Tech LLC | Dasturchi | Sayt yaratish; Xatolarni tuzatish</i>" + _SK, 1, 3000, "rows:davr,joy,lavozim,vazifa"),
        ("edu", "🎓 <b>Ta'lim.</b> Har biri alohida qatorda:\n<code>yillar | o'quv yurti | yo'nalish</code>\n"
                "Masalan: <i>2020-2024 | TATU | Dasturiy injiniring</i>" + _SK, 1, 2000, "rows:yil,joy,yonalish"),
        ("skills", "🛠 <b>Ko'nikmalar</b> (vergul bilan)\nMasalan: <i>Python, Excel, Ingliz tili</i>" + _SK, 1, 600, "list"),
        ("langs", "🌍 <b>Tillar.</b> Har biri alohida qatorda: <code>til | daraja</code>\nMasalan: <i>Ingliz tili | B2</i>" + _SK, 1, 500, "rows:til,daraja"),
        ("extra", "➕ <b>Qo'shimcha ma'lumot</b> (har biri alohida qatorda)" + _SK, 1, 800, "list")]),
    "ariza": ("✉️ Ariza", "Ariza", "Rasmiy ariza: ishga qabul, ta'til, ishdan bo'shash, akademik ta'til, moddiy yordam yoki o'z matningiz. Word va PDF.", [
        ("kimga_lavozim", "🏢 <b>Kimga</b> (lavozim va tashkilot)\nMasalan: <i>Toshkent davlat transport universiteti rektori</i>", 3, 200, "s"),
        ("kimga_fio", "👤 Rahbarning <b>F.I.Sh.</b> (masalan: <i>A.B. Aliyev</i>)" + _SK, 1, 100, "s"),
        ("kimdan_fio", "✍️ <b>Sizning F.I.Sh.</b>\nMasalan: <i>Jorayev Navro'zbek Ikromovich</i>", 5, 120, "s"),
        ("kimdan_info", "🎓 Lavozimingiz yoki guruhingiz\nMasalan: <i>Yurisprudensiya yo'nalishi 1-kurs talabasi</i>" + _SK, 1, 200, "s"),
        ("tel", "📞 <b>Telefon</b>" + _SK, 1, 60, "s"),
        ("tur", "📋 Ariza turi?", 0, 0, ("c", [("Ishga qabul", "ishga"), ("Mehnat ta'tili", "tatil"), ("Ishdan bo'shash", "ketish"),
                                            ("Akademik ta'til", "akademik"), ("Moddiy yordam", "moddiy"), ("Boshqa", "boshqa")])),
        ("tafsilot", "📝 <b>Tafsilot</b> (turiga qarab, bitta xabarda):\n"
                     "• Ishga qabul: <code>lavozim | izoh</code>\n"
                     "• Ta'til: <code>01.02.2027 | 14.02.2027 | izoh</code>\n"
                     "• Ishdan bo'shash: <code>01.02.2027 | izoh</code>\n"
                     "• Akademik ta'til: <code>01.02.2027 | 30.06.2027 | sabab</code>\n"
                     "• Moddiy yordam: <code>sabab</code>\n"
                     "• Boshqa: arizaning o'z matni\nIzoh bo'lmasa, faqat birinchi qismni yozing.", 2, 1500, "ariza")]),
    "tarjimai": ("📝 Tarjimai hol", "Tarjimai hol", "Rasmiy tarjimai hol: tug'ilgan joy, ta'lim, mehnat faoliyati, oila. Word va PDF.", [
        ("fio", "👤 <b>F.I.Sh.</b>\nMasalan: <i>Jorayev Navro'zbek Ikromovich</i>", 5, 120, "s"),
        ("sana", "🎂 <b>Tug'ilgan sana</b> (kun.oy.yil)\nMasalan: <i>20.03.2007</i>", 8, 20, "s"),
        ("joy", "📍 <b>Tug'ilgan joyi</b>\nMasalan: <i>Buxoro viloyati, Olot tumani</i>", 2, 160, "s"),
        ("millat", "🏷 <b>Millati</b>" + _SK, 1, 40, "s"),
        ("edu", "🎓 <b>O'qish joylari.</b> Har biri alohida qatorda:\n<code>yillar | o'quv yurti | yo'nalish</code>\n"
                "Masalan: <i>2013-2024 | 26-maktab | </i>" + _SK, 1, 2000, "rows:yil,joy,yonalish"),
        ("work", "💼 <b>Mehnat faoliyati.</b> Har biri alohida qatorda: <code>yillar | ish joyi va lavozimi</code>" + _SK, 1, 2000, "rows:davr,joy"),
        ("ota", "👨 <b>Otasi</b> (ism, tug'ilgan yili, kasbi)" + _SK, 1, 300, "s"),
        ("ona", "👩 <b>Onasi</b> (ism, tug'ilgan yili, kasbi)" + _SK, 1, 300, "s"),
        ("oila", "👪 Turmush o'rtog'i, farzandlar, aka-uka, opa-singillar" + _SK, 1, 600, "s"),
        ("manzil", "🏠 <b>Hozirgi yashash manzili</b>" + _SK, 1, 200, "s"),
        ("qoshimcha", "➕ Qo'shimcha (mukofot, yutuq)" + _SK, 1, 600, "s")]),
    "motiv": ("💌 Motivatsion xat", "Motivatsion xat", "Ishga yoki o'qishga topshirish uchun motivatsion xat. Word va PDF.", [
        ("fio", "👤 <b>F.I.Sh.</b>", 5, 120, "s"),
        ("aloqa", "📞 Telefon va/yoki e-pochta" + _SK, 1, 160, "aloqa"),
        ("kimga", "🏢 <b>Kimga</b> (kompaniya yoki universitet)\nMasalan: <i>Tech Uz kompaniyasi HR bo'limi</i>", 3, 200, "s"),
        ("maqsad", "🎯 Nimaga topshiryapsiz?\nMasalan: <i>Frontend dasturchi lavozimi</i>", 3, 160, "s"),
        ("nega", "💭 Nima uchun aynan shu joy? (bir-ikki gap)", 20, 900, "s"),
        ("tajriba", "📚 Tajriba va ta'lim" + _SK, 1, 900, "s"),
        ("kuchli", "💪 Kuchli tomonlaringiz" + _SK, 1, 600, "s")]),
    "tushuntirish": ("🗒 Tushuntirish xati", "Tushuntirish xati", "Kechikish, qoldirilgan dars yoki boshqa holat bo'yicha tushuntirish xati. Word va PDF.", [
        ("kimga", "🏢 <b>Kimga</b> (lavozim va tashkilot)\nMasalan: <i>Fakultet dekani</i>", 3, 200, "s"),
        ("kimga_fio", "👤 Rahbar F.I.Sh." + _SK, 1, 100, "s"),
        ("fio", "✍️ <b>Sizning F.I.Sh.</b>", 5, 120, "s"),
        ("info", "🎓 Lavozimingiz yoki guruhingiz" + _SK, 1, 200, "s"),
        ("sana", "📅 Holat sanasi" + _SK, 1, 40, "s"),
        ("voqea", "📝 <b>Nima bo'ldi?</b>", 10, 1200, "s"),
        ("sabab", "❓ <b>Sababi</b>", 5, 800, "s"),
        ("chora", "✅ Kelgusi chora" + _SK, 1, 400, "s")]),
    "tavsifnoma": ("🏅 Tavsifnoma", "Tavsifnoma", "Ishchi yoki talabaga tavsifnoma (xarakteristika). Word va PDF.", [
        ("fio", "👤 Kim haqida? <b>F.I.Sh.</b>", 5, 120, "s"),
        ("yil", "🎂 Tug'ilgan yili (masalan: <i>2004</i>)" + _SK, 1, 10, "s"),
        ("joy", "🏢 Ish yoki o'qish joyi va lavozimi (kursi)\nMasalan: <i>TATU 2-kurs talabasi</i>", 3, 200, "s"),
        ("muddat", "⏳ Muddati" + _SK, 1, 120, "s"),
        ("sifat", "💬 Shaxsiy va kasbiy sifatlari (bir-ikki gap)", 15, 900, "s"),
        ("yutuq", "🏆 Yutuqlari" + _SK, 1, 700, "s"),
        ("kimga", "📮 Qayerga taqdim etiladi" + _SK, 1, 200, "s"),
        ("imzo", "✒️ Imzo qo'yuvchi lavozimi (masalan: <i>Fakultet dekani</i>)" + _SK, 1, 200, "s")]),
    "ishonchnoma": ("📑 Ishonchnoma", "Ishonchnoma", "Oddiy yozma ishonchnoma. Word va PDF.", [
        ("fio", "👤 <b>Ishonch bildiruvchi</b> F.I.Sh.", 5, 120, "s"),
        ("fio_info", "ℹ️ Qo'shimcha ma'lumot (manzil va h.k.)" + _SK, 1, 200, "s"),
        ("vakil", "🤝 <b>Ishonchli shaxs</b> F.I.Sh.", 5, 120, "s"),
        ("vakil_info", "ℹ️ Ishonchli shaxs haqida (qarindoshligi va h.k.)" + _SK, 1, 200, "s"),
        ("vakolat", "📝 <b>Nimaga vakolat beriladi?</b>\nMasalan: <i>mening nomimdan dekanatda hujjatlarimni olish va topshirish</i>", 10, 1200, "s"),
        ("muddat", "⏳ Muddati (masalan: <i>6 oy</i>)" + _SK, 1, 80, "s"),
        ("joy", "📍 Shahar" + _SK, 1, 120, "s")]),
}
BOT_DOC_KEYS = []
for _rk, (_lab, _title, _about, _spec) in _BOT_DOCS.items():
    _steps_ = []
    for _f, _pr, _mn, _mx, _kind in _spec:
        if isinstance(_kind, tuple):
            _steps_.append(("c", _f, _pr, _kind[1]))
        else:
            _steps_.append(("t", _f, _pr, _mn, _mx))
    _svc("b_" + _rk, _lab, "hujjat", _title, _about, _steps_,
         (lambda _r: (lambda v: _env("XIZMAT_HUJJAT_" + _r.upper(), _env("XIZMAT_HUJJAT", 5000))))(_rk),
         timeout=180, wait="bir necha soniya", botonly=True, also_pdf=True)
    BOT_DOC_KEYS.append("b_" + _rk)
_svc("perevod", PEREV_LABEL, "perevod", "Perevodchik",
     "Qisqa matnni zumda tarjima qiladi: o'zbek, rus, ingliz. Bepul.", [("t", "topic", "Matn", 1, 3500)],
     lambda v: 0, timeout=120, wait="bir necha soniya", botonly=True)
_svc("otatushun", "👨‍👩‍👧 Ota-onalar: mavzuni bolaga tushuntirish", "maktab", "Ota-onalar uchun qo'llanma",
     "Farzandingizga mavzuni uyda oson tushuntirish qo'llanmasi: qadamlar, o'yin va mashqlar, odatiy xatolar.",
     _STD + [_TOPIC, ("lang",)], lambda v: _env("XIZMAT_OTATUSHUN", 3000), timeout=420, wait="1–3 daqiqa")

# ---- 8-13 g'oyalar
_svc("sorov", "📊 So'rovnoma (anketa)", "oqituvchi", "So'rovnoma",
     "Tayyor anketa va natijalarni tahlil qilish jadvali: o'quvchilar yoki ota-onalar uchun.",
     [("c", "tur", "📊 Kim uchun anketa?", [("O'quvchilar uchun", "oquvchi"), ("Ota-onalar uchun", "otaona"), ("O'qituvchilar uchun", "oqituvchi")]),
      ("c", "sinf", "🏫 Nechanchi sinf?", SIN_T),
      ("t", "topic", "📌 Anketa <b>mavzusi</b>. Masalan: <i>O'qishga munosabat</i>, <i>Maktab ovqatlanishi</i>, <i>Uy vazifasi yuklamasi</i>", 3, 250), ("lang",)],
     lambda v: _env("XIZMAT_SOROV", 3000), timeout=420, wait="1–3 daqiqa")
_svc("tarbiya", "👨‍👩‍👧 Ota-onalar: tarbiyaviy qo'llanma", "maktab", "Tarbiyaviy qo'llanma",
     "Ota-onalar uchun qisqa amaliy qo'llanma: telefon va ekran vaqti, uy vazifasi, o'smirlik davri, stress va boshqa mavzular.",
     [("c", "mavzu", "📌 Mavzuni tanlang:", [("Telefon va ekran vaqti", "tel"),
                                            ("Dars qilish odati", "dars"),
                                            ("O'smirlik davri", "osmir"),
                                            ("Imtihon stressi", "stress"),
                                            ("Kitob o'qish", "kitob")]),
      ("c", "sinf", "🏫 Farzandingiz nechanchi sinfda?", SIN_T), ("lang",)],
     lambda v: _env("XIZMAT_TARBIYA", 2000), timeout=420, wait="1–3 daqiqa")
_svc("hujjat", "📄 Hujjat shablonlari", "maktab", "Hujjat",
     "Maktabga oid tayyor hujjatlar: ariza, tushuntirish xati, ruxsat so'rash va boshqalar (chop etishga tayyor).",
     [("c", "tur", "📄 Qaysi hujjat?", [("Ruxsat so'rab ariza (kasallik/oilaviy)", "ruxsat"),
                                       ("Tushuntirish xati", "tushun"),
                                       ("Boshqa sinfga/maktabga o'tish", "otish"),
                                       ("Ota-ona roziligi", "rozilik"),
                                       ("Ma'lumotnoma so'rash", "malumot")]),
      ("t", "topic", "✍️ <b>Ma'lumotlarni</b> yozing: kim (F.I.Sh., sinf), qaysi maktab, sana/sabab. Bo'lmagan joyni bo'sh qoldiramiz.", 10, 800), ("lang",)],
     lambda v: _env("XIZMAT_HUJJAT", 2000), also=("oqituvchi",), timeout=300, wait="1–2 daqiqa")
_svc("sinftest", "🔗 Sinf uchun test (havola bilan)", "oqituvchi", "Sinf testi",
     "Test tuzing va havolani sinfga yuboring: o'quvchilar botda yechadi, natijalar sizga keladi (ro'yxat va reyting).",
     _STD_T + [("t", "topic", "📌 <b>Mavzu(lar)ni</b> yozing (bir nechta bo'lsa, vergul bilan).", 3, 400),
               ("c", "n", "🔢 Nechta savol?", [("10 ta", "10"), ("15 ta", "15"), ("20 ta", "20")]),
               ("c", "level", "📈 Qiyinlik:", LEVEL3), ("c", "lang", "🌐 Test tili:", LANG2)],
     lambda v: {"10": _env("XIZMAT_SINFTEST_10", 3000), "15": _env("XIZMAT_SINFTEST_15", 4000), "20": _env("XIZMAT_SINFTEST_20", 5000)}.get(v.get("n"), 3000),
     timeout=900, wait="2–5 daqiqa", botonly=True)
_svc("hisobot", "📈 Natijalarim (hisobot)", "maktab", "Natijalar hisoboti",
     "Botdagi testlardagi natijalaringiz hisoboti: qaysi fan va mavzuda kuchli, nimani takrorlash kerak. Ota-onaga ko'rsatish uchun qulay. Bepul.",
     [("c", "davr", "📅 Qaysi davr?", [("Oxirgi 7 kun", "7"), ("Oxirgi 30 kun", "30")])],
     lambda v: 0, timeout=120, wait="1 daqiqa", botonly=True)

# ------------------------------------------------------------------ kalendar-tematik reja va hujjat shablonlari
_svc("kalendar_m", "🗓 Kalendar-tematik reja (maktab)", "oqituvchi", "Kalendar-tematik reja",
     "Fan, sinf va haftalik soat bo'yicha kalendar-tematik reja jadvali (mavzu, soat, dars turi, sana ustuni). Chorak yoki butun yil.",
     _STD_T + [("c", "soat", "⏱ Haftada necha soat?", [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4"), ("5", "5")]),
               ("c", "davr", "📅 Qaysi davr?", [("1-chorak", "1"), ("2-chorak", "2"), ("3-chorak", "3"), ("4-chorak", "4"), ("Butun yil", "all")]),
               ("lang",)],
     lambda v: _env("XIZMAT_KALENDARM_YIL", 8000) if v.get("davr") == "all" else _env("XIZMAT_KALENDARM", 3000),
     timeout=1500, wait="2–8 daqiqa")
_svc("hujjat_r", "✍️ Boshqa hujjat (o'z matnim)", "hujjat", "Rasmiy hujjat",
     "Ariza, tushuntirish xati, ma'lumotnoma, ishonchnoma, tavsifnoma va xizmat xati: rasmiy shaklda, chop etishga tayyor.",
     [("c", "tur", "📄 Qaysi hujjat?", [("Ariza", "ariza"), ("Tushuntirish xati", "tushuntirish"), ("Ma'lumotnoma", "malumotnoma"),
                                       ("Ishonchnoma", "ishonchnoma"), ("Tavsifnoma", "tavsifnoma"), ("Xizmat xati", "xat")]),
      ("t", "topic", "✍️ <b>Ma'lumotlarni</b> yozing: kim (ism-familiya, lavozim), kimga, nima haqida, sana va boshqa tafsilotlar. "
       "Yozilmagan joy ____ bo'lib qoladi.", 10, 1500),
      ("c", "lang", "🌐 Til:", LANG2)],
     lambda v: _env("XIZMAT_HUJJATR", 2000), timeout=300, wait="1–2 daqiqa")

# ------------------------------------------------------------------ 10-11-12: didaktik material, javob varaqlari, sinf jurnali
_svc("didakt", "🃏 Didaktik materiallar", "oqituvchi", "Didaktik material",
     "Dars uchun tayyor tarqatma: kesib ishlatiladigan kartochkalar, ish varag'i yoki qiziqarli topshiriqlar (javoblari bilan).",
     _STD_T + [("t", "topic", "📌 <b>Mavzuni</b> yozing.", 3, 250),
               ("c", "tur", "🧩 Qaysi turda?", [("Kartochkalar (kesib beriladi)", "kart"), ("Ish varag'i", "varaq"), ("Qiziqarli topshiriqlar", "qiziq")]),
               ("c", "n", "🔢 Nechta topshiriq?", [("6 ta", "6"), ("10 ta", "10"), ("16 ta", "16")]), ("lang",)],
     lambda v: _env("XIZMAT_DIDAKT", 3000), timeout=600, wait="1–3 daqiqa")
_svc("javobvaraq", "🖨 Javob varag'i (chop etish uchun)", "oqituvchi", "Javob varag'i",
     "Testlar uchun bo'sh javob varag'i: ism, sinf, sana va A B C D doirachalar. Chop etib o'quvchilarga bering, keyin rasmini «Javob varaqlarini tekshirish» ga yuboring.",
     [("c", "n", "🔢 Nechta savol?", [("20 ta", "20"), ("30 ta", "30"), ("45 ta", "45"), ("90 ta", "90")]),
      ("c", "ch", "🔤 Nechta variant?", [("A B C D", "4"), ("A B C D E", "5")])],
     lambda v: _env("XIZMAT_JAVOBVARAQ", 1000), timeout=120, wait="1 daqiqa", ext=".docx", botonly=True)
_svc("tekshir", "✅ Javob varaqlarini tekshirish", "oqituvchi", "Javob varaqlari tekshiruvi",
     "Kalitni yozing va to'ldirilgan javob varaqlarining rasmini yuboring: tizim har o'quvchining javobini o'qib, ball va baho jadvalini Excel'da beradi.",
     [("t", "key", "🔑 <b>Test kalitini</b> yozing: harflar ketma-ket, masalan <code>ABCDDBAC...</code> (5–100 ta). Hamma o'quvchida bir xil variant bo'lishi kerak.", 5, 300),
      ("p", "imgs", "📷 <b>Javob varaqlari rasmini</b> yuboring (bir nechta rasm mumkin; bitta rasmda bir yoki bir nechta varaq bo'lishi mumkin). "
       "Rasm aniq, yorug' va to'liq ko'rinsin. Hammasini yuborib bo'lgach «Tayyor» tugmasini bosing."),
      ],
     lambda v: max(2000, 300 * len(v.get("_imgs") or [])), timeout=900, wait="2–6 daqiqa", ext=".xlsx", botonly=True,
     caption="✅ Natijalar jadvali tayyor. Sariq katak — rasmdan aniq o'qib bo'lmagan javob: o'zingiz tekshirib oling.")
_svc("jurnal", "📒 Sinf jurnali (Excel)", "oqituvchi", "Sinf jurnali",
     "Avtomatik hisoblaydigan Excel: baho jurnali (o'rtacha, chorak bahosi), davomat va o'zlashtirish ko'rsatkichlari. O'quvchilar ro'yxatini yozasiz.",
     [("c", "tur", "📒 Nima kerak?", [("Baho jurnali", "baho"), ("Davomat", "dav"), ("Ikkalasi + ko'rsatkichlar", "hammasi")]),
      ("c", "sinf", "🏫 Nechanchi sinf?", SIN_T),
      ("t", "royxat", "👥 <b>O'quvchilar ro'yxatini</b> yozing (har biri yangi qatorda) yoki faqat <b>sonini</b> yozing (masalan <code>25</code>).", 1, 3000)],
     lambda v: _env("XIZMAT_JURNAL", 2000), timeout=120, wait="1 daqiqa", ext=".xlsx", botonly=True)


def gen_didakt(v):
    tur = {"kart": "KARTOCHKALAR: har biri alohida qisqa topshiriq (t) va javob (j); kesib beriladi",
           "varaq": "ISH VARAG'I: 1 dan n gacha tartib bilan topshiriqlar (t) sodda dan murakkabga, javoblar (j)",
           "qiziq": "QIZIQARLI TOPSHIRIQLAR: o'yin, topishmoq, mantiqiy savol, juftlash, rebus kabi turli ko'rinishdagi topshiriqlar (t) va javoblar (j)"}[v["tur"]]
    n = int(v["n"])
    p = ("%s uchun dars tarqatma materiali tuz. Mavzu: %s.\nTuri: %s.\nAynan %d ta topshiriq. Topshiriq matni to'liq va o'zi tushunarli bo'lsin "
         "(javob variantlari, jadval o'rniga matn bilan). Javoblar aniq va to'g'ri bo'lsin, ularni o'zing qayta tekshir.\n"
         "JSON: {\"title\":\"sarlavha\",\"intro\":\"o'quvchiga qisqa ko'rsatma (1 gap)\",\"cards\":[{\"t\":\"topshiriq\",\"j\":\"javob\"}]}\n%s\n%s"
         % (_sch_ctx(v), v["topic"], tur, n, LANG_TXT.get(v.get("lang", "uz"), LANG_TXT["uz"]), COMMON))
    d = _call(p, 4500, temperature=0.5)
    cards = [{"t": _str(c.get("t")), "j": _str(c.get("j"))} for c in _list(d.get("cards")) if isinstance(c, dict) and _str(c.get("t"))]
    if len(cards) < 3:
        raise ValueError("Topshiriqlar tuzilmadi")
    return {"title": _str(d.get("title"), v["topic"])[:120], "intro": _str(d.get("intro")), "cards": cards[:n]}


def doc_didakt(d, v):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt
    doc = _new_doc()
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Cm(1.8)
    for p in doc.styles["Normal"], :
        p.font.size = Pt(13)
        p.paragraph_format.line_spacing = 1.15
    _title(doc, d["title"], 15)
    subj = "%s, %s-sinf" % (SCH_SUBJ.get(v.get("fan"), ""), v.get("sinf"))
    if v["tur"] == "kart":
        _para(doc, "%s. Kartochkalarni qirqib, o'quvchilarga bering." % subj, indent=False)
        cards = d["cards"]
        rows = (len(cards) + 1) // 2
        t = doc.add_table(rows=rows, cols=2)
        t.style = "Table Grid"
        for i, c in enumerate(cards):
            cell = t.rows[i // 2].cells[i % 2]
            cell.text = ""
            r = cell.paragraphs[0].add_run("%d. " % (i + 1))
            r.bold = True
            cell.paragraphs[0].add_run(c["t"])
            cell.paragraphs[0].paragraph_format.space_before = Pt(6)
            cell.paragraphs[0].paragraph_format.space_after = Pt(6)
        for row in t.rows:
            trPr = row._tr.get_or_add_trPr()
            h = OxmlElement("w:trHeight")
            h.set(qn("w:val"), "2300")
            h.set(qn("w:hRule"), "atLeast")
            trPr.append(h)
            cs = OxmlElement("w:cantSplit")
            trPr.append(cs)
            for cell in row.cells:
                cell.width = Cm(8.7)
    else:
        if v["tur"] == "varaq":
            _para(doc, "Ism-familiya: ______________________   Sinf: ________   Sana: ____________", indent=False)
        else:
            _para(doc, subj, indent=False)
        if d.get("intro"):
            _para(doc, d["intro"], indent=False)
        for i, c in enumerate(d["cards"], 1):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(8)
            r = p.add_run("%d. " % i)
            r.bold = True
            p.add_run(c["t"])
            if v["tur"] == "varaq":
                a = doc.add_paragraph("Javob: ______________________________________________")
                a.paragraph_format.space_before = Pt(4)
    doc.add_page_break()
    _head(doc, "O'qituvchi uchun javoblar")
    for i, c in enumerate(d["cards"], 1):
        _para(doc, "%d. %s" % (i, c["j"]), indent=False)
    return _save(doc, d["title"])


def gen_javobvaraq(v):
    return {}


def doc_javobvaraq(d, v):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt
    n, ch = int(v["n"]), int(v["ch"])
    letters = "ABCDE"[:ch]
    doc = _new_doc()
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Cm(1.5)
    sec.top_margin = sec.bottom_margin = Cm(1.2)
    st = doc.styles["Normal"]
    st.font.size = Pt(11)
    st.paragraph_format.line_spacing = 1.0
    _title(doc, "JAVOB VARAG'I", 15)
    _para(doc, "F.I.Sh.: ____________________________   Sinf: ______   Sana: __________   Variant: ______", indent=False)
    _note(doc, "Javobni to'liq bo'yash bilan belgilang (●). Bir savolga bitta javob. Rasmga olinganda butun varaq ko'rinsin.")
    cols = 3 if n > 30 else 2 if n > 20 else 1
    per = -(-n // cols)
    t = doc.add_table(rows=per, cols=cols * 2)
    t.autofit = False
    circ = {"A": "Ⓐ", "B": "Ⓑ", "C": "Ⓒ", "D": "Ⓓ", "E": "Ⓔ"}
    for k in range(n):
        r, c = k % per, k // per
        a, b = t.rows[r].cells[c * 2], t.rows[r].cells[c * 2 + 1]
        a.text = ""
        rr = a.paragraphs[0].add_run(str(k + 1))
        rr.bold = True
        a.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
        b.text = ""
        b.paragraphs[0].add_run(" ".join(circ[x] for x in letters)).font.size = Pt(13)
        b.paragraphs[0].paragraph_format.space_after = Pt(3)
    for i in range(cols * 2):
        t.columns[i].width = Cm(0.9 if i % 2 == 0 else (18.0 / cols - 0.9))
    for row in t.rows:
        for i, cell in enumerate(row.cells):
            cell.width = Cm(0.9 if i % 2 == 0 else (18.0 / cols - 0.9))
    return _save(doc, "Javob varag'i")


def _clean_key(s):
    s = (s or "").translate(_CYR).upper()
    return re.sub(r"[^A-E]", "", s)


def _read_sheet(raw, nq, letters):
    prompt = ("Rasmda test javob varag'i (yoki varaqlari) bor. Rasmdagi HAR BIR o'quvchi varag'ini alohida o'qi. "
              "Har o'quvchi uchun: 'name' — varaqdagi ism-familiya (o'qib bo'lmasa bo'sh qator), 'answers' — aynan %d ta belgidan iborat qator: "
              "1-savoldan boshlab har savol uchun belgilangan variant harfi (%s). Belgilanmagan savol uchun '-', bir nechta belgilangan yoki "
              "aniq o'qib bo'lmaydigan savol uchun '?'. Taxmin qilma: ishonching komil bo'lmasa '?' yoz. Varaq bo'lmasa, 'students' bo'sh bo'lsin.\n"
              "Faqat JSON: {\"students\":[{\"name\":\"...\",\"answers\":\"ABCD-?...\"}]}" % (nq, ", ".join(letters)))
    d = _vision_call([{"type": "text", "text": prompt}, _img_block(raw)], max_tokens=4000, timeout=150)
    out = []
    for s in _list(d.get("students")):
        if not isinstance(s, dict):
            continue
        a = re.sub(r"[^A-E\-?]", "", _str(s.get("answers")).upper().replace("—", "-"))
        a = (a + "?" * nq)[:nq]
        out.append({"name": _str(s.get("name")), "a": a})
    return out


def gen_tekshir(v):
    from concurrent.futures import ThreadPoolExecutor
    key = _clean_key(v.get("key"))
    if not (5 <= len(key) <= 100):
        raise ValueError("Kalit 5–100 ta harfdan (A–E) iborat bo'lishi kerak")
    imgs = v.get("_imgs") or []
    if not imgs:
        raise ValueError("Rasm yuborilmagan")
    letters = "ABCDE" if "E" in key else "ABCD"

    def one(raw):
        for _ in range(2):
            try:
                return _read_sheet(raw, len(key), letters)
            except Exception:  # noqa: BLE001
                log.warning("Javob varag'i o'qilmadi", exc_info=True)
        return None

    with ThreadPoolExecutor(max_workers=4) as ex:
        res = list(ex.map(one, imgs))
    students, bad = [], 0
    for r in res:
        if r is None:
            bad += 1
        else:
            students += r
    if not students:
        raise ValueError("Rasmlardan javob varag'i o'qib bo'lmadi. Aniqroq, yorug' rasm yuboring")
    for i, s in enumerate(students, 1):
        if not s["name"]:
            s["name"] = "O'quvchi %d" % i
    return {"key": key, "students": students, "bad": bad}


def _grade(pct):
    return 5 if pct >= 86 else 4 if pct >= 71 else 3 if pct >= 56 else 2


def doc_tekshir(d, v):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter as L
    key, sts = d["key"], d["students"]
    n = len(key)
    green, red, yel, hdr = (PatternFill("solid", fgColor=c) for c in ("C6EFCE", "FFC7CE", "FFEB9C", "D9E1F2"))
    ctr = Alignment(horizontal="center", vertical="center")
    wb = Workbook()
    ws = wb.active
    ws.title = "Natijalar"
    head = ["№", "O'quvchi", "To'g'ri", "Foiz", "Baho"] + list(range(1, n + 1))
    ws.append(head)
    ws.append(["", "KALIT", "", "", ""] + list(key))
    for c in ws[1] + ws[2]:
        c.font = Font(bold=True)
        c.fill = hdr
        c.alignment = ctr
    qok = [0] * n
    unclear = 0
    for i, s in enumerate(sts, 1):
        ok = sum(1 for j in range(n) if s["a"][j] == key[j])
        pct = round(ok * 100 / n)
        ws.append([i, s["name"], ok, pct / 100, _grade(pct)] + list(s["a"]))
        r = ws.max_row
        ws.cell(r, 4).number_format = "0%"
        for j in range(n):
            c = ws.cell(r, 6 + j)
            c.alignment = ctr
            if s["a"][j] == key[j]:
                c.fill = green
                qok[j] += 1
            elif s["a"][j] == "?":
                c.fill = yel
                unclear += 1
            else:
                c.fill = red
        for k in (1, 3, 4, 5):
            ws.cell(r, k).alignment = ctr
    ws.column_dimensions["A"].width = 5
    ws.column_dimensions["B"].width = 28
    for k in "CDE":
        ws.column_dimensions[k].width = 8
    for j in range(n):
        ws.column_dimensions[L(6 + j)].width = 4.2
    ws.freeze_panes = "F3"
    r = ws.max_row + 2
    ws.cell(r, 2, "Baho me'yori: 86%+ → 5, 71–85% → 4, 56–70% → 3, qolgani → 2").font = Font(italic=True)
    ws.cell(r + 1, 2, "Sariq katak — aniq o'qib bo'lmagan javob (xato hisoblangan). Tekshirib, qo'lda tuzating.").font = Font(italic=True)
    w2 = wb.create_sheet("Savollar tahlili")
    w2.append(["Savol", "Kalit", "To'g'ri javob bergan", "Foiz"])
    for c in w2[1]:
        c.font = Font(bold=True)
        c.fill = hdr
        c.alignment = ctr
    for j in range(n):
        p = qok[j] / len(sts)
        w2.append([j + 1, key[j], qok[j], p])
        w2.cell(w2.max_row, 4).number_format = "0%"
        w2.cell(w2.max_row, 4).fill = green if p >= 0.7 else yel if p >= 0.4 else red
    w2.append([])
    avg = sum(qok) / len(sts) / n
    w2.append(["", "O'rtacha", "", avg])
    w2.cell(w2.max_row, 4).number_format = "0%"
    w2.append(["", "Eng qiyin savollar: " + ", ".join(str(j + 1) for j in sorted(range(n), key=lambda x: qok[x])[:5])])
    for k, w in zip("ABCD", (8, 8, 20, 10)):
        w2.column_dimensions[k].width = w
    w3 = wb.create_sheet("Baholar")
    w3.append(["Baho", "Soni"])
    for c in w3[1]:
        c.font = Font(bold=True)
        c.fill = hdr
    for g in (5, 4, 3, 2):
        w3.append([g, "=COUNTIF(Natijalar!E3:E%d,%d)" % (2 + len(sts), g)])
    w3.append(["Sifat (4 va 5), %", "=ROUND((B2+B3)*100/SUM(B2:B5),1)"])
    w3.append(["O'zlashtirish (3+), %", "=ROUND((B2+B3+B4)*100/SUM(B2:B5),1)"])
    w3.column_dimensions["A"].width = 24
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def gen_jurnal(v):
    s = (v.get("royxat") or "").strip()
    if re.fullmatch(r"\d{1,2}", s):
        names = ["%d-o'quvchi" % i for i in range(1, min(int(s), 45) + 1)]
    else:
        names = [re.sub(r"^\s*\d+[.)\-\s]+", "", x).strip() for x in re.split(r"[\n;]+", s)]
        names = [x for x in names if x][:45]
    if not names:
        raise ValueError("Ro'yxat bo'sh")
    return {"names": names}


def doc_jurnal(d, v):
    from openpyxl import Workbook
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as L
    names = d["names"]
    N = len(names)
    tur = v.get("tur", "hammasi")
    hdr = PatternFill("solid", fgColor="D9E1F2")
    ctr = Alignment(horizontal="center", vertical="center")
    thin = Side(style="thin", color="999999")
    brd = Border(left=thin, right=thin, top=thin, bottom=thin)
    wb = Workbook()
    wb.remove(wb.active)
    sub = "%s-sinf" % v.get("sinf")

    def top(ws, title, ncol):
        ws["A1"] = "%s — %s" % (title, sub)
        ws["A1"].font = Font(bold=True, size=14)
        ws["A2"] = "Fan: ____________   O'qituvchi: ____________________   Chorak: ____"
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)

    if tur in ("baho", "hammasi"):
        ws = wb.create_sheet("Baho")
        nd = 20
        top(ws, "Baho jurnali", nd + 4)
        ws.append([])
        ws.append(["№", "O'quvchi"] + [""] * nd + ["O'rtacha", "Chorak bahosi"])
        ws.cell(4, 2).value = "O'quvchi  /  sana →"
        for r, nm in enumerate(names, 5):
            ws.cell(r, 1, r - 4)
            ws.cell(r, 2, nm)
            a, b = L(3), L(2 + nd)
            ws.cell(r, nd + 3, '=IFERROR(ROUND(AVERAGE(%s%d:%s%d),2),"")' % (a, r, b, r))
            ws.cell(r, nd + 4, '=IF(%s%d="","",ROUND(%s%d,0))' % (L(nd + 3), r, L(nd + 3), r))
        for r in range(4, 5 + N):
            for c in range(1, nd + 5):
                cell = ws.cell(r, c)
                cell.border = brd
                if c != 2:
                    cell.alignment = ctr
                if r == 4:
                    cell.font = Font(bold=True)
                    cell.fill = hdr
        ws.column_dimensions["A"].width = 4
        ws.column_dimensions["B"].width = 28
        for c in range(3, nd + 3):
            ws.column_dimensions[L(c)].width = 5
        ws.column_dimensions[L(nd + 3)].width = 10
        ws.column_dimensions[L(nd + 4)].width = 14
        ws.freeze_panes = "C5"
        ws.cell(N + 7, 2, "Sana ustuniga kun.oy (masalan 12.09) yozing, kataklarga 2–5 baho kiriting.").font = Font(italic=True)
        rng = "%s5:%s%d" % (L(3), L(2 + nd), 4 + N)
        ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=["2"], fill=PatternFill("solid", bgColor="FFC7CE")))
        ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=["5"], fill=PatternFill("solid", bgColor="C6EFCE")))
    if tur in ("dav", "hammasi"):
        ws = wb.create_sheet("Davomat")
        top(ws, "Davomat jurnali", 36)
        ws.cell(2, 1).value = "Oy: ____________   Belgi: n — kelmagan, k — kasal, s — sababli"
        ws.append([])
        ws.append(["№", "O'quvchi"] + list(range(1, 32)) + ["n", "k", "s"])
        for r, nm in enumerate(names, 5):
            ws.cell(r, 1, r - 4)
            ws.cell(r, 2, nm)
            rg = "C%d:AG%d" % (r, r)
            for i, ch in enumerate("nks"):
                ws.cell(r, 34 + i, '=COUNTIF(%s,"%s")' % (rg, ch))
        for r in range(4, 5 + N):
            for c in range(1, 37):
                cell = ws.cell(r, c)
                cell.border = brd
                if c != 2:
                    cell.alignment = ctr
                if r == 4:
                    cell.font = Font(bold=True)
                    cell.fill = hdr
        ws.column_dimensions["A"].width = 4
        ws.column_dimensions["B"].width = 28
        for c in range(3, 37):
            ws.column_dimensions[L(c)].width = 3.6
        ws.freeze_panes = "C5"
    if tur == "hammasi":
        ws = wb.create_sheet("Ko'rsatkichlar")
        ws.append(["O'zlashtirish ko'rsatkichlari (Baho varag'idagi chorak baholari asosida)"])
        ws["A1"].font = Font(bold=True, size=13)
        ws.append([])
        ws.append(["Baho", "O'quvchilar soni"])
        for c in ws[3]:
            c.font = Font(bold=True)
            c.fill = hdr
        col = L(nd + 4)
        for g in (5, 4, 3, 2):
            ws.append([g, "=COUNTIF(Baho!%s5:%s%d,%d)" % (col, col, 4 + N, g)])
        ws.append(["Jami baholanganlar", "=SUM(B4:B7)"])
        ws.append(["Sifat ko'rsatkichi, % (4 va 5)", '=IFERROR(ROUND((B4+B5)*100/B8,1),"")'])
        ws.append(["O'zlashtirish, % (3 va undan yuqori)", '=IFERROR(ROUND((B4+B5+B6)*100/B8,1),"")'])
        ws.append(["Kelmagan kunlar (jami)", "=SUM(Davomat!AH5:AJ%d)" % (4 + N)])
        ws.column_dimensions["A"].width = 38
        ws.column_dimensions["B"].width = 18
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _in_group(s, g):
    return s["group"] == g or g in s.get("also", ())


# Olib tashlangan xizmatlar (bot menyusi va saytda ko'rinmaydi)
HIDDEN_SERVICES = ("referat_m", "amaliy", "tezis")
for _hk in HIDDEN_SERVICES:
    SERVICES.pop(_hk, None)

MAKTAB_KEYS = [k for k, s in SERVICES.items() if _in_group(s, "maktab")]
OTA_KEYS = [k for k, s in SERVICES.items() if _in_group(s, "otaona")]
OQ_KEYS = [k for k, s in SERVICES.items() if _in_group(s, "oqituvchi")]
EXTRA_KEYS = [k for k, s in SERVICES.items() if s["group"] == "qoshimcha"]
HUJ_KEYS = [k for k, s in SERVICES.items() if s["group"] == "hujjat"]
EXTRA_SVC_LABELS = [SERVICES[k]["label"] for k in EXTRA_KEYS]
BY_LABEL = {s["label"]: k for k, s in SERVICES.items()}
ALL_LABELS = [MAKTAB_LABEL, OQ_LABEL] + [s["label"] for s in SERVICES.values()]


# ------------------------------------------------------------------ menyular
def _kb_rows(labels):
    rows = []
    for i in range(0, len(labels), 2):
        rows.append([KeyboardButton(x) for x in labels[i:i + 2]])
    return rows


def maktab_menu():
    labels = [SERVICES[k]["label"] for k in MAKTAB_KEYS] + [BACK_LABEL]
    return ReplyKeyboardMarkup(_kb_rows(labels), resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Xizmatni tanlang...")


def oqituvchi_menu():
    labels = [SERVICES[k]["label"] for k in OQ_KEYS] + [BACK_LABEL]
    return ReplyKeyboardMarkup(_kb_rows(labels), resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Xizmatni tanlang...")


def hujjat_menu():
    labels = ["📋 Obyektivka"] + [SERVICES[k]["label"] for k in HUJ_KEYS] + [BACK_LABEL]
    return ReplyKeyboardMarkup(_kb_rows(labels), resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Hujjatni tanlang...")


def hujjat_text():
    pr = _money(_env("XIZMAT_HUJJAT", 5000))
    return ("📑 <b>Hujjatlar (Word + PDF)</b>\n\nSavollarga javob berasiz, tayyor hujjatni Word (tahrirlash uchun) va PDF (chop etish uchun) "
            "ko'rinishida olasiz. Narxi: <b>%s so'm</b>.\n\nKerakli hujjatni tanlang 👇" % pr)


def ota_menu():
    labels = [SERVICES[k]["label"] for k in OTA_KEYS] + [BACK_LABEL]
    return ReplyKeyboardMarkup(_kb_rows(labels), resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Xizmatni tanlang...")


def menu_text(group):
    keys = {"maktab": MAKTAB_KEYS, "oqituvchi": OQ_KEYS, "otaona": OTA_KEYS}[group]
    head = {"maktab": "🎒 <b>Maktab o'quvchilari uchun (5–11-sinf)</b>", "oqituvchi": "👩‍🏫 <b>O'qituvchilar uchun</b>",
            "otaona": "👨‍👩‍👧 <b>Ota-onalar uchun</b>"}[group]
    lines = [head, ""]
    for k in keys:
        s = SERVICES[k]
        lines.append("%s — %s" % (s["label"], s["about"]))
    lines += ["", "Kerakli xizmatni tanlang 👇"]
    return "\n".join(lines)


# ------------------------------------------------------------------ matn yaratish
_SUP = str.maketrans("0123456789+-=()nixyabcdtk", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱˣʸᵃᵇᶜᵈᵗᵏ")
_SUB = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_RX_SUP = [re.compile(r"\^\{([^{}]{1,12})\}"), re.compile(r"\^\(([^()]{1,12})\)"),
           re.compile(r"\^([+\-−]?\d{1,3})(?!\d)"), re.compile(r"\^([+\-−]?[nixyabcdtk])(?![A-Za-z0-9])"), re.compile(r"(?<=[\w\)])\*\*(\d{1,3})(?!\d)")]
_RX_SUB = [re.compile(r"(?<=[A-Za-z\)])_\{([^{}]{1,8})\}"), re.compile(r"(?<=[A-Za-z\)])_(\d{1,3})(?![0-9_])")]


def _supsub(text):
    """x^2 -> x², x^-1 -> x⁻¹, a_1 -> a₁, H_2O -> H₂O. Hamma joyda (bot, Word, PDF) darajalar chiroyli chiqadi."""
    if "^" not in text and "**" not in text and "_" not in text:
        return text

    def sup(m):
        t = m.group(1).replace("−", "-")
        out = t.translate(_SUP)
        return out if all(c in "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱˣʸᵃᵇᶜᵈᵗᵏ" for c in out) else m.group(0)

    def sub(m):
        out = m.group(1).translate(_SUB)
        return out if all(c in "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎" for c in out) else m.group(0)
    for rx in _RX_SUP:
        text = rx.sub(sup, text)
    for rx in _RX_SUB:
        text = rx.sub(sub, text)
    return text


def _norm(text):
    text = (text or "")
    for a in ("ʻ", "ʼ", "‘", "’", "`"):
        text = text.replace(a, "'")
    return _supsub(text.replace(" ", " "))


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


def _call(prompt, max_tokens, temperature=0.5):
    import ai_engine
    d = ai_engine._json_call(prompt, max_tokens=max_tokens, temperature=temperature)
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
         % (v["topic"], v["sinf"], pages * WPP, pages, LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, min(6500, 1200 + pages * 1500))
    paras = [_str(x) for x in _list(d.get("p")) if _str(x)]
    if not paras:
        raise ValueError("Insho bo'sh")
    return {"title": _str(d.get("title"), v["topic"]), "p": paras}


ASAR_SECTIONS = ["Muallif haqida qisqacha", "Asarning yozilish tarixi", "Qisqacha mazmuni (asosiy voqealar tartibi bilan)",
                 "Asarning g'oyasi va mavzusi", "Bosh qahramonlar tavsifi (ismlari bilan)", "Kompozitsiya va badiiy xususiyatlari",
                 "Asarning bugungi kundagi ahamiyati", "Xulosa"]


def _http_json(url, timeout=8):
    import json
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "MaximusXBot/1.0 (education)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _wiki_context(topic, limit=7000):
    """Asar/muallif haqida Vikipediyadan ishonchli matn (uz, keyin ru). Topilmasa bo'sh qaytaradi."""
    import urllib.parse
    out, seen = [], set()
    for lang in ("uz", "ru"):
        try:
            q = urllib.parse.quote(topic[:120])
            r = _http_json("https://%s.wikipedia.org/w/api.php?action=query&list=search&srsearch=%s&srlimit=3&format=json" % (lang, q))
            hits = [x.get("title") for x in (r.get("query") or {}).get("search") or [] if x.get("title")]
            for t in hits[:2]:
                if t in seen:
                    continue
                seen.add(t)
                e = _http_json("https://%s.wikipedia.org/w/api.php?action=query&prop=extracts&explaintext=1&exlimit=1&titles=%s&format=json"
                               % (lang, urllib.parse.quote(t)))
                pages = (e.get("query") or {}).get("pages") or {}
                for pg in pages.values():
                    txt = (pg.get("extract") or "").strip()
                    if len(txt) > 200:
                        out.append("[%s.wikipedia: %s]\n%s" % (lang, t, txt[:3500]))
        except Exception:  # noqa: BLE001
            log.info("Vikipediya so'rovi muvaffaqiyatsiz (%s)", lang, exc_info=False)
        if sum(len(x) for x in out) > 2500:
            break
    return "\n\n".join(out)[:limit]


def gen_asar(v):
    sinf = v["sinf"]
    words = {"5-6": 450, "7-8": 600, "9": 800, "10-11": 1000}.get(sinf, 700)
    src = _wiki_context(v["topic"])
    if src:
        base = ("MANBA (Vikipediyadan, ishonchli): faqat shu manbadagi va o'zing 100%% aniq bilgan ma'lumotlardan foydalan; "
                "manbada bo'lmagan ismlar, sanalar va voqealarni to'qima.\n\"\"\"\n%s\n\"\"\"\n" % src)
    else:
        base = ("MANBA topilmadi. Faqat o'zing 100% aniq bilgan ma'lumotlarni yoz. Asar yoki muallif haqida ishonching komil bo'lmasa, "
                "qahramon ismi, sana, voqea to'qima va 'low' maydoniga true qo'y.\n")
    p = ("Adabiyot darsi uchun asar tahlilini yoz.\nAsar va muallif: %s\nSinf: %s\nHajm: taxminan %d so'z.\n%s\n%s"
         "Bo'limlar (aynan shu tartibda, har biri 2-3 abzats): %s.\n"
         "Muallifning tug'ilgan/vafot yili, asar yozilgan yil, qahramonlar ismi va asosiy voqealar aniq va to'g'ri bo'lsin. "
         "Asardan to'g'ri iqtibos keltirishga ishonching komil bo'lmasa, iqtibos yozma. %s"
         "JSON: {\"title\":\"sarlavha\",\"low\":false,\"sections\":[{\"h\":\"bo'lim nomi\",\"p\":\"matn (abzatslar \\n bilan)\"}]}"
         % (v["topic"], sinf, words, LANG_TXT.get(v["lang"], LANG_TXT["uz"]), base, "; ".join(ASAR_SECTIONS), COMMON))
    d = _call(p, min(7000, 1500 + words * 4), temperature=0.3)
    secs = [{"h": _str(x.get("h")), "p": _str(x.get("p"))} for x in _list(d.get("sections")) if isinstance(x, dict) and _str(x.get("p"))]
    if not secs:
        raise ValueError("Tahlil bo'sh")
    return {"title": _str(d.get("title"), "Asar tahlili: " + v["topic"]), "sections": secs,
            "low": bool(d.get("low")) and not src, "grounded": bool(src)}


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
    words = pages * WPP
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




def _tr_pages(v):
    """Hujjat hajmi (varoq): Word fayldagi sahifa soni, bo'lmasa belgilar soniga qarab."""
    pg = v.get("_pg")
    if isinstance(pg, int) and pg > 0:
        return pg
    return max(1, -(-len(v.get("topic") or "") // CHARS_PER_PAGE))


def _tr_price(v):
    n = len(v.get("topic") or "")
    p = _tr_pages(v)
    if v.get("_pg") is None and n <= 3500:
        return _env("XIZMAT_TARJIMA_1", 3000)          # qisqa matn (2 varoqgacha)
    if p <= 10:
        return _env("XIZMAT_TARJIMA_2", 5000)
    if p <= 15:
        return _env("XIZMAT_TARJIMA_3", 8000)
    base = _env("XIZMAT_TARJIMA_4", 12000)          # 16–40 varoq
    if p <= 40:
        return base
    # 40 dan oshganda har bir qo'shimcha varoq arzonlashadi (o'rtacha varoq narxi kamayib boradi)
    r1, r2 = _env("XIZMAT_TARJIMA_5", 250), _env("XIZMAT_TARJIMA_6", 200)
    return base + r1 * (min(p, 60) - 40) + r2 * max(0, min(p, 100) - 60)


TO_NAME = {"uz": "o'zbek tili (lotin yozuvi)", "uzn": "o'zbek tili (lotin yozuvi)", "uzc": "o'zbek tili (lotin yozuvi)",
           "ru": "rus tili", "en": "ingliz tili"}


def _chunks(text, size=2500):
    parts, cur = [], ""
    for para in [x for x in text.split("\n")]:
        while len(para) > size:                    # juda uzun abzatsni gap bo'yicha bo'lish
            cut = max(para.rfind(". ", 0, size), para.rfind(" ", 0, size))
            cut = cut if cut > size // 3 else size
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(para[:cut + 1].strip())
            para = para[cut + 1:]
        if len(cur) + len(para) + 1 > size and cur:
            parts.append(cur)
            cur = para
        else:
            cur = (cur + "\n" + para) if cur else para
    if cur.strip():
        parts.append(cur)
    return parts


def quick_translate(text, to):
    """Saytdagi bepul «Perevodchik»: qisqa matnni tezda tarjima qiladi."""
    text = (text or "").strip()
    if len(text) < 2:
        raise ValueError("Tarjima uchun matn yozing.")
    if len(text) > 3500:
        raise ValueError("Matn 3500 belgidan oshmasin. Uzunroq matn uchun «Tarjima» xizmatidan foydalaning.")
    if to not in TO_NAME:
        raise ValueError("Tilni tanlang.")
    out = _tr_one(text, to)
    if to in ("uzc", "uzn"):
        import uzscript
        out = uzscript.convert(out, to)
    return out


def _tr_one(chunk, to):
    p = ("Quyidagi matnni %s ga tarjima qil. Manba tilini o'zing aniqla.\n"
         "Qoidalar: mazmun, sonlar, sanalar, ismlar va atamalar aniq saqlansin; hech narsani tushirib qoldirma va qo'shma; "
         "abzatslar tartibi va soni saqlansin; faqat tarjimani yoz, izoh yozma; markdown ishlatma.\n"
         "JSON: {\"t\":\"tarjima (abzatslar \\n bilan)\"}\n\nMATN:\n\"\"\"\n%s\n\"\"\"" % (TO_NAME[to], chunk))
    last = None
    for _ in range(2):
        try:
            d = _call(p, min(7000, 900 + len(chunk) * 3), temperature=0.2)
            out = _str(d.get("t"))
            if out and len(out) >= 0.25 * len(chunk):
                return out
            last = ValueError("Tarjima to'liq emas")
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise last or ValueError("Tarjima bo'lmadi")


_LET = re.compile(r"[^\W\d_]", re.U)


def _tr_batch(items, to):
    """items: {"1": "matn", ...} -> {"1": "tarjima", ...}. Yetishmaganlari alohida tarjima qilinadi."""
    import json
    p = ("Quyidagi JSON dagi har bir matnni %s ga tarjima qil. Manba tilini o'zing aniqla.\n"
         "Qoidalar: kalitlar (raqamlar) o'zgarmasin, har bir kalit uchun bitta tarjima; mazmun, sonlar, sanalar, ismlar va atamalar aniq "
         "saqlansin; matn bo'laklari alohida abzats/sarlavha/ro'yxat qatori ekanini hisobga ol (qisqa sarlavha qisqa qolsin); "
         "raqamlash (1.1., I BOB, a) kabi) va tinish belgilari saqlansin; izoh yozma; markdown ishlatma.\n"
         "JSON: {\"r\":{\"1\":\"tarjima\"}}\n\nMATNLAR:\n%s" % (TO_NAME[to], json.dumps(items, ensure_ascii=False)))
    got = {}
    try:
        d = _call(p, min(7500, 900 + sum(len(x) for x in items.values()) * 3), temperature=0.2)
        r = d.get("r") if isinstance(d, dict) else None
        if isinstance(r, dict):
            for k, val in r.items():
                if str(k) in items and isinstance(val, str) and val.strip():
                    got[str(k)] = val
    except Exception:  # noqa: BLE001
        log.warning("Paketli tarjima xatosi, alohida qilinadi", exc_info=True)
    for k, src in items.items():
        if k not in got:
            got[k] = _tr_one(src, to)
    return got


def _rpr_sig(t):
    from lxml import etree
    from docx.oxml.ns import qn
    run = t.getparent()
    rpr = run.find(qn("w:rPr"))
    return etree.tostring(rpr) if rpr is not None else b""


def _split_words(text, weights):
    """Matnni so'z chegarasida og'irliklarga mutanosib bo'laklarga bo'ladi."""
    total = sum(weights) or 1
    out, pos, acc = [], 0, 0
    for i, w in enumerate(weights):
        if i == len(weights) - 1:
            out.append(text[pos:])
            break
        acc += w
        cut = int(round(len(text) * acc / total))
        cut = max(cut, pos)
        sp = text.find(" ", cut)
        back = text.rfind(" ", pos, cut + 1)
        if back > pos and (sp < 0 or cut - back <= sp - cut):
            cut = back + 1
        elif sp >= 0:
            cut = sp + 1
        else:
            cut = len(text)
        out.append(text[pos:cut])
        pos = cut
    return out


def _set_t(t, text):
    t.text = text
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _segments(root):
    """Matn bo'laklari: [[w:t, w:t, ...], ...]. Bo'lak - tab, qator uzilishi, rasm, maydon (field) bilan uzilmagan ketma-ket matn."""
    from docx.oxml.ns import qn
    stop = (qn("w:tab"), qn("w:br"), qn("w:drawing"), qn("w:pict"), qn("w:fldChar"), qn("w:instrText"),
            qn("w:sym"), qn("w:object"), qn("w:cr"), qn("w:ptab"))
    segs = []
    for p in root.iter(qn("w:p")):
        cur = []
        for r in p.iter(qn("w:r")):
            anc = r.xpath("ancestor::w:p[1]")
            if not anc or anc[0] is not p:        # ichma-ich abzats (matn maydoni) o'zi alohida qayta ishlanadi
                continue
            ts = r.findall(qn("w:t"))
            breaker = any(ch.tag in stop for ch in r)
            if not breaker:
                cur.extend(ts)
                continue
            if cur:
                segs.append(cur)
                cur = []
            for t in ts:                  # run ichida tab/rasm bor: har bir matn alohida bo'lak
                segs.append([t])
        if cur:
            segs.append(cur)
    return segs


def translate_docx_inplace(raw, to):
    """Word faylni asl holida (shrift, o'lcham, rasm, sarlavha, mundarija, kolontitul saqlangan holda) tarjima qiladi."""
    import docx
    from concurrent.futures import ThreadPoolExecutor
    from docx.oxml.ns import qn
    d = docx.Document(io.BytesIO(raw))
    roots = [d.element.body]
    seen = set()
    for sec in d.sections:
        for part in (sec.header, sec.footer, sec.first_page_header, sec.first_page_footer, sec.even_page_header, sec.even_page_footer):
            try:
                if part.is_linked_to_previous:        # mavjud bo'lmagan kolontitulni yaratib yubormaslik uchun
                    continue
                el = part._element
                if id(el) not in seen:
                    seen.add(id(el))
                    roots.append(el)
            except Exception:  # noqa: BLE001
                pass
    segs = []
    for root in roots:
        segs.extend(_segments(root))
    jobs = []                                 # (seg, matn, bosh_bo'shliq, oxirgi_bo'shliq)
    for seg in segs:
        full = "".join(t.text or "" for t in seg)
        core = full.strip()
        if not core or not _LET.search(core):
            continue
        lead = full[:len(full) - len(full.lstrip())]
        trail = full[len(full.rstrip()):]
        jobs.append((seg, core, lead, trail))
    if not jobs:
        raise ValueError("Faylda tarjima qilinadigan matn topilmadi")
    # paketlash
    batches, cur, size = [], {}, 0
    for i, (_seg, core, _l, _t) in enumerate(jobs):
        if cur and (size + len(core) > 2800 or len(cur) >= 40):
            batches.append(cur)
            cur, size = {}, 0
        cur[str(i)] = core
        size += len(core)
    if cur:
        batches.append(cur)
    res = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for part in ex.map(lambda b: _tr_batch(b, to), batches):
            res.update(part)
    for i, (seg, core, lead, trail) in enumerate(jobs):
        new = lead + res[str(i)].strip() + trail
        if len(seg) == 1 or len({_rpr_sig(t) for t in seg}) == 1:
            _set_t(seg[0], new)
            for t in seg[1:]:
                t.text = ""
        else:
            weights = [len(t.text or "") for t in seg]
            for t, piece in zip(seg, _split_words(new, weights)):
                _set_t(t, piece)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def gen_tarjima(v):
    if v.get("_raw"):
        to = v.get("to", "uz")
        blob = translate_docx_inplace(v["_raw"], to if to in TO_NAME else "uz")
        if to in ("uzc", "uzn"):
            import uzscript
            blob = uzscript.convert_docx_bytes(blob, to)
        return {"docx": blob, "to": to}
    from concurrent.futures import ThreadPoolExecutor
    to = v.get("to", "uz")
    src = v["topic"].strip()
    chunks = _chunks(src)
    with ThreadPoolExecutor(max_workers=6) as ex:
        outs = list(ex.map(lambda c: _tr_one(c, to), chunks))
    text = "\n".join(outs)
    if to in ("uzc", "uzn"):
        import uzscript
        text = uzscript.convert(text, to)
    return {"title": "Tarjima", "text": text, "to": to}


def gen_unik(v):
    src = v["topic"].strip()
    style = {"oddiy": "oddiy, tushunarli adabiy uslubda", "ilmiy": "ilmiy-rasmiy uslubda", "sodda": "juda sodda, qisqa gaplar bilan"}.get(v.get("uslub"), "oddiy uslubda")
    p = ("Quyidagi matnni %s QAYTA YOZ.\nTalablar: mazmun, faktlar, sonlar, sanalar, ismlar va atamalar AYNAN saqlansin; "
         "gap tuzilishi, so'z tanlovi va abzatslar tartibi o'zgarsin (sinonimlar, gaplarni birlashtirish yoki bo'lish); "
         "yangi ma'lumot qo'shma va hech narsani tushirib qoldirma; hajmi asl matnga yaqin bo'lsin (±15%%); "
         "matn qaysi tilda bo'lsa, shu tilda va shu yozuvda yoz. %s\n"
         "JSON: {\"text\":\"qayta yozilgan matn (abzatslar \\n bilan)\"}\n\nASL MATN:\n\"\"\"\n%s\n\"\"\"" % (style, COMMON, src))
    d = _call(p, min(7000, 800 + len(src) * 3), temperature=0.7)
    out = _str(d.get("text"))
    if not out:
        raise ValueError("Natija bo'sh")
    ratio = len(out) / max(1, len(src))
    if ratio < 0.6 or ratio > 1.6:
        raise ValueError("Natija asl matndan juda farq qildi")
    a, b = re.sub(r"\W+", "", src.lower()), re.sub(r"\W+", "", out.lower())
    if a == b:
        raise ValueError("Matn o'zgarmadi")
    return {"title": "Qayta yozilgan matn", "text": out}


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
        t.autofit = False
        for i, w in enumerate(widths_cm):
            t.columns[i].width = Cm(w)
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
    if d.get("low"):
        _note(doc, "Diqqat: bu asar haqida aniq ma'lumot topilmadi, matn umumiy yozilgan. Asarni o'qib, qahramon ismlari, sanalar va voqealarni to'ldiring.")
    for s in d["sections"]:
        if s["h"]:
            _head(doc, s["h"])
        for part in [x.strip() for x in s["p"].split("\n") if x.strip()]:
            _para(doc, part)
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


def doc_tarjima(d, v):
    if d.get("docx"):
        return d["docx"]
    doc = _new_doc()
    _title(doc, "Tarjima: " + {"uz": "o'zbekcha", "uzn": "yangi alifbo", "uzc": "ўзбекча", "ru": "ruscha", "en": "inglizcha"}.get(d.get("to"), ""))
    for part in [x.strip() for x in d["text"].split("\n") if x.strip()]:
        _para(doc, part, indent=False)
    _note(doc, "Eslatma: muhim hujjatlarda (rasmiy, yuridik) tarjimani mutaxassis bilan tekshirib oling.")
    return _save(doc, "Tarjima")


def doc_unik(d, v):
    doc = _new_doc()
    _title(doc, d["title"])
    for part in [x.strip() for x in d["text"].split("\n") if x.strip()]:
        _para(doc, part)
    _note(doc, "Eslatma: mazmun, sonlar va ismlarni asl matn bilan solishtirib chiqing. "
               "Unikallik tekshiruv dasturiga qarab farq qilishi mumkin.")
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


EXCEL_TURLAR = {
    "hisob": "hisob-kitob jadvali: miqdor, narx kabi ustunlar va ulardan hisoblanadigan ustunlar (calc) hamda jami qator",
    "jadval": "oddiy ma'lumotlar jadvali (ro'yxat), kerak bo'lsa 1-2 ta hisoblanadigan ustun",
    "byudjet": "byudjet / xarajatlar jadvali: moddalar, rejalashtirilgan va haqiqiy summa, farq (calc), jami qator",
    "reja": "reja-jadval: ish/bosqich, mas'ul, boshlanish va tugash sanasi (matn ko'rinishida), holat",
    "stat": "statistik jadval: toifalar va ko'rsatkichlar, jami va o'rtacha qator hamda diagramma (chart)",
}


def gen_excel(v):
    n = int(v.get("rows") or 20)
    tur = EXCEL_TURLAR.get(v.get("tur"), EXCEL_TURLAR["jadval"])
    p = ("Excel fayl uchun jadval tuzilmasini tuz.\nTopshiriq: %s\nJadval turi: %s\nQatorlar soni: taxminan %d.\n%s\n"
         "Qoidalar: 3-9 ta ustun. Raqamli ustunlarda faqat sonlar (matn emas, birlik belgisi yo'q; birlikni sarlavhada yoz). "
         "Ma'lumotlar mavzuga mos va ishonarli namunaviy bo'lsin (foydalanuvchi keyin o'zi almashtiradi). Formulani O'ZING YOZMA: "
         "hisoblanadigan ustunlarni calc orqali, jami/o'rtacha qatorlarni total_cols/avg_cols orqali ber (ustun raqamlari 1 dan boshlanadi, "
         "headers bo'yicha). calc ustunlari headers dan KEYIN qo'shiladi (rows ga ularni yozma). "
         "calc elementi: {\"header\":\"Summa\",\"op\":\"mul|add|sub|div|sum|avg\",\"cols\":[2,3]}. "
         "chart ixtiyoriy: {\"type\":\"bar|line|pie\",\"cat_col\":1,\"val_cols\":[2],\"title\":\"...\"}. %s"
         "JSON: {\"title\":\"Sarlavha\",\"headers\":[\"Ustun1\",\"Ustun2\"],\"rows\":[[\"a\",1],[\"b\",2]],"
         "\"calc\":[],\"total_cols\":[],\"avg_cols\":[],\"chart\":null,\"note\":\"qisqa izoh yoki bo'sh\"}"
         % (v["topic"], tur, n, LANG_TXT.get(v.get("lang"), LANG_TXT["uz"]), COMMON))
    d = _call(p, min(8000, 1500 + n * 90))
    heads = [_str(x) for x in _list(d.get("headers"))][:9]
    rows = [r for r in _list(d.get("rows")) if isinstance(r, list)][:80]
    if len(heads) < 2 or not rows:
        raise ValueError("Jadval tuzilmadi")
    return {"title": _str(d.get("title"), v["topic"])[:120], "headers": heads, "rows": rows,
            "calc": [c for c in _list(d.get("calc")) if isinstance(c, dict)][:4],
            "total_cols": [c for c in _list(d.get("total_cols")) if isinstance(c, int)],
            "avg_cols": [c for c in _list(d.get("avg_cols")) if isinstance(c, int)],
            "chart": d.get("chart") if isinstance(d.get("chart"), dict) else None,
            "note": _str(d.get("note"))[:300]}


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return x
    t = str(x).strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
    try:
        f = float(t)
        return int(f) if f == int(f) and "." not in t else f
    except (ValueError, OverflowError):
        return None


def doc_excel(d, v):
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as L
    heads, rows = list(d["headers"]), d["rows"]
    nh = len(heads)
    calc = []
    for c in d["calc"]:
        cols = [i for i in _list(c.get("cols")) if isinstance(i, int) and 1 <= i <= nh]
        op = c.get("op")
        if cols and op in ("mul", "add", "sub", "div", "sum", "avg") and (len(cols) >= 2 or op in ("sum", "avg")):
            calc.append((_str(c.get("header"), "Hisob"), op, cols))
    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\[\]:*?/\\]", " ", d["title"])[:28].strip() or "Jadval"
    thin = Side(style="thin", color="BFC9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="1F3A68")
    zebra = PatternFill("solid", fgColor="F2F6FC")
    total_fill = PatternFill("solid", fgColor="DDE7F5")
    allheads = heads + [c[0] for c in calc]
    ncol = len(allheads)
    ws.cell(row=1, column=1, value=d["title"]).font = Font(bold=True, size=14, color="1F3A68")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(ncol, 2))
    hr = 3
    for j, h in enumerate(allheads, 1):
        c = ws.cell(row=hr, column=j, value=h)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border
    ws.row_dimensions[hr].height = 30
    numeric = [False] * ncol
    first = hr + 1
    for i, r in enumerate(rows):
        rr = first + i
        for j in range(nh):
            raw = r[j] if j < len(r) else ""
            nv = _num(raw)
            val = nv if nv is not None else (_str(raw) if raw is not None else "")
            if nv is not None:
                numeric[j] = True
            c = ws.cell(row=rr, column=j + 1, value=val)
            c.border = border
            c.alignment = Alignment(vertical="center", wrap_text=True, horizontal="right" if nv is not None else "left")
            if i % 2:
                c.fill = zebra
        for k, (_h, op, cols) in enumerate(calc):
            refs = ["%s%d" % (L(ci), rr) for ci in cols]
            f = {"mul": "*".join(refs), "add": "+".join(refs), "sub": "-".join(refs),
                 "div": "%s/%s" % (refs[0], refs[1]) if len(refs) > 1 else refs[0],
                 "sum": "SUM(%s)" % ",".join(refs), "avg": "AVERAGE(%s)" % ",".join(refs)}[op]
            if op == "div":
                f = "IFERROR(%s,0)" % f
            c = ws.cell(row=rr, column=nh + k + 1, value="=" + f)
            c.border = border
            c.alignment = Alignment(horizontal="right", vertical="center")
            numeric[nh + k] = True
            if i % 2:
                c.fill = zebra
    last = first + len(rows) - 1
    tr = last + 1
    tcols = sorted(set(c for c in d["total_cols"] if 1 <= c <= nh and numeric[c - 1]) | set(range(nh + 1, ncol + 1)) if d["total_cols"] else set())
    acols = [c for c in d["avg_cols"] if 1 <= c <= nh and numeric[c - 1]]
    extra = 0
    if tcols:
        ws.cell(row=tr, column=1, value="Jami")
        for c in tcols:
            ws.cell(row=tr, column=c, value="=SUM(%s%d:%s%d)" % (L(c), first, L(c), last))
        extra += 1
    if acols:
        ar = tr + extra
        ws.cell(row=ar, column=1, value="O'rtacha")
        for c in acols:
            ws.cell(row=ar, column=c, value="=AVERAGE(%s%d:%s%d)" % (L(c), first, L(c), last))
        extra += 1
    for rr in range(tr, tr + extra):
        for j in range(1, ncol + 1):
            c = ws.cell(row=rr, column=j)
            c.font = Font(bold=True)
            c.fill = total_fill
            c.border = border
            if j > 1:
                c.alignment = Alignment(horizontal="right")
    for j in range(1, ncol + 1):
        width = max([len(str(allheads[j - 1]))] + [len(str((r[j - 1] if j - 1 < len(r) else ""))) for r in rows[:60]])
        ws.column_dimensions[L(j)].width = min(46, max(11, width + 3))
        if numeric[j - 1]:
            for rr in range(first, tr + extra):
                ws.cell(row=rr, column=j).number_format = "#,##0.##"
    ws.freeze_panes = ws.cell(row=first, column=1)
    ws.auto_filter.ref = "A%d:%s%d" % (hr, L(ncol), last)
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ch = d.get("chart")
    if ch and rows:
        cat = ch.get("cat_col") if isinstance(ch.get("cat_col"), int) else 1
        vals = [c for c in _list(ch.get("val_cols")) if isinstance(c, int) and 1 <= c <= ncol and numeric[c - 1]][:3]
        if vals and 1 <= cat <= nh:
            typ = ch.get("type")
            chart = {"line": LineChart, "pie": PieChart}.get(typ, BarChart)()
            chart.title = _str(ch.get("title"), d["title"])[:80]
            for c in vals:
                chart.add_data(Reference(ws, min_col=c, min_row=hr, max_row=last), titles_from_data=True)
            chart.set_categories(Reference(ws, min_col=cat, min_row=first, max_row=last))
            chart.height, chart.width = 9, 17
            ws.add_chart(chart, "%s%d" % (L(min(ncol + 2, 12)), hr))
    if d.get("note"):
        nr = tr + extra + 2
        ws.cell(row=nr, column=1, value=d["note"]).font = Font(italic=True, color="5B6B82")
    wb.properties.title = d["title"][:200]
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


CHIZMA_PROMPT = (
    "Sen muhandislik grafikasi yordamchisisan. Foydalanuvchi detalni tasvirlaydi (yoki ikki ko'rinishini berib uchinchisini so'raydi). "
    "Detalni PRIMITIVLARDAN yig'ilgan 3D jism sifatida JSON ko'rinishida ber, dastur undan old, ust va chap ko'rinishlarni chizadi.\n"
    "Koordinatalar (mm): x = kenglik (old ko'rinishda chapdan o'ngga), y = chuqurlik (0 = old yuza, orqaga oshadi), z = balandlik (0 = pastki yuza).\n"
    "ops - tartib bilan bajariladi. Birinchi 'add' asos. 'add' qo'shadi, 'cut' kesib olib tashlaydi.\n"
    "Shakllar: box: {\"op\":\"add\"|\"cut\",\"shape\":\"box\",\"x\":[x0,x1],\"y\":[y0,y1],\"z\":[z0,z1]}; "
    "silindr: {\"op\":...,\"shape\":\"cyl\",\"axis\":\"x\"|\"y\"|\"z\",\"c\":[a,b],\"r\":radius,\"range\":[t0,t1]}, bunda c = o'qqa "
    "perpendikulyar ikki koordinata markazi: axis z -> [x,y]; axis x -> [y,z]; axis y -> [x,z]; range = silindr o'q bo'ylab qayerdan qayergacha. "
    "Teshik uchun 'cut' silindr ishlat va range ni jismdan biroz uzunroq qil (teshik to'liq o'tsa).\n"
    "Qoidalar: faqat to'g'ri to'rtburchak va silindr (yoy, qiya kesim, rezba yo'q); butun sonli o'lchamlar; 12 tadan ko'p amal ishlatma; "
    "o'lcham 250 mm dan oshmasin. O'lcham berilmasa, mutanosib yaxlit sonlarni o'zing tanla. "
    "Ikki ko'rinish berilgan bo'lsa, ikkalasiga mos keladigan jismni tuz. "
    "Faqat JSON qaytar: {\"title\":\"detal nomi (30 belgigacha, lotin harflarida)\",\"ops\":[...]}. "
    "Agar matn detal tasviri bo'lmasa: {\"error\":\"sabab\"}.\n\nTASVIR:\n%s")


CHIZMA_IMG_EXTRA = (
    "\n\nRASM: ilova qilingan rasmda detalning ikki ko'rinishi (odatda old va ust, GOST bo'yicha ust ko'rinish old ko'rinish tagida) berilgan; "
    "talaba uchinchi (chap) ko'rinishni chizishi kerak. Rasmdagi hamma o'lchamlarni (mm) o'qi. Ikkala ko'rinishni birga tahlil qilib, 3D jismni tikla: "
    "old ko'rinishdagi chiziqlar x va z ni, ust ko'rinishdagi chiziqlar x va y ni beradi; punktir (uzilgan) chiziqlar ko'rinmas teshik, "
    "pog'ona yoki bo'shliq; ichma-ich aylanalar teshik yoki silindr; o'q-nuqta chiziqlar markazni bildiradi. "
    "Rasmda o'lcham bo'lmasa, mutanosib yaxlit sonlarni tanla. Rasmdagi har bir chiziq sening jismingda ham bo'lsin."
)


def _jparse(out):
    out = out or ""
    a, b = out.find("{"), out.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("JSON topilmadi")
    return json.loads(out[a:b + 1])


def _vision_call(content, max_tokens=3000, timeout=90):
    import ai_engine
    import config
    models = ai_engine._models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""), [config.ANTHROPIC_MODEL])
    last = None
    models = list(models[:2])
    own = os.environ.get("CHIZMA_MODEL", "").strip()
    if own:
        models = [own] + [m for m in models if m != own]     # faqat chizma uchun alohida (arzonroq) model
    fb = os.environ.get("ANTHROPIC_FALLBACK_MODEL", "claude-sonnet-5-5")
    if fb and fb not in models:
        models.append(fb)      # sozlangan model topilmasa (404), zaxira model bilan urinadi
    for model in models:
        try:
            return _jparse(ai_engine._anthropic_raw(model, content, max_tokens, "Faqat JSON qaytar.", timeout))
        except Exception as exc:  # noqa: BLE001
            last = exc
            log.warning("chizma vision xatosi (%s): %s", model, str(exc)[:300])
    raise ValueError("Rasmni o'qib bo'lmadi: %s" % str(last)[:80])


def _img_block(raw):
    import base64
    import visionread
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(visionread._jpeg(raw)).decode("ascii")}}


def _gen_chizma_img(v, tl):
    import chizma
    topic = v["topic"]
    base = (CHIZMA_PROMPT % topic) + "\ntitle (detal nomi) tili: " + tl + "." + CHIZMA_IMG_EXTRA
    d = _vision_call([{"type": "text", "text": base}, _img_block(v["_img"])])
    if d.get("error"):
        raise ValueError("Rasmdagi detal tushunarsiz. Aniqroq rasm yuboring yoki so'z bilan tasvirlang.")
    chizma.clean_spec(d)
    # tekshiruv: yig'ilgan jismning old va ust ko'rinishi asl rasmga mos keladimi
    if os.environ.get("CHIZMA_CHECK", "1") == "0":
        return d
    try:
        _dxf, png, _sz = chizma.make(d, d.get("title"), "uz")
        chk = ("Birinchi rasm: talabaning asl topshirig'i. Ikkinchi rasm: men shu topshiriq bo'yicha tiklagan jismdan chizilgan chizma "
               "(old ko'rinish chap-yuqorida, ust ko'rinish uning tagida, chap ko'rinish o'ngda). Mening old va ust ko'rinishlarim asl rasmdagi "
               "ikki ko'rinishga to'liq mos keladimi (shakl, pog'onalar, teshiklar, punktirlar, o'lchamlar)? Mos bo'lsa, quyidagi JSON ni "
               "o'zgartirmay qaytar. Mos kelmasa, farqni tuzatib, to'g'rilangan to'liq JSON ni qaytar (format o'sha). Faqat JSON.\n\n"
               + json.dumps({"title": d.get("title"), "ops": d.get("ops")}, ensure_ascii=False))
        d2 = _vision_call([{"type": "text", "text": chk}, _img_block(v["_img"]), _img_block(png)])
        if not d2.get("error"):
            chizma.clean_spec(d2)
            chizma.make(d2, d2.get("title"), "uz")  # chizilishini tekshirish
            d = d2
    except Exception as exc:  # noqa: BLE001
        log.warning("chizma tekshiruvi o'tmadi, birinchi variant ishlatiladi: %s", str(exc)[:150])
    return d


def gen_chizma(v):
    tl = "RUSCHA, kirill harflarida" if v.get("lang") == "ru" else "o'zbekcha, lotin harflarida"
    if v.get("_img"):
        d = _gen_chizma_img(v, tl)
    else:
        d = _call((CHIZMA_PROMPT % v["topic"]) + "\ntitle (detal nomi) tili: " + tl + ".", 2500, temperature=0.2)
        if d.get("error"):
            raise ValueError("Detal tasviri tushunarsiz. Aniqroq yozing.")
    import chizma
    chizma.clean_spec(d)  # tekshiruv
    return {"title": _str(d.get("title"), "Detal")[:30], "ops": d.get("ops")}


def doc_chizma(d, v):
    import chizma
    dxf, png, _size = chizma.make(d, d.get("title"), "ru" if v.get("lang") == "ru" else "uz")
    d["_preview"] = png
    return dxf


SXEMA_HINTS = {
    "algoritm": "Blok-sxema (GOST 19.701). Tugun turlari: start (Boshlash), end (Tugatish), process (amal), decision (shart; chiqish bog'lanishlari t='Ha' va t=\"Yo'q\"), io (kiritish/chiqarish). Sikl bo'lsa shart orqaga qaytadigan bog'lanish bilan.",
    "sinf": "UML sinf diagrammasi. Hamma tugun k='class'. t = birinchi qator sinf nomi, keyingi qatorlar (\\n bilan) atributlar va metodlar (masalan 'nom: str', 'hisoblash(): float'). Meros bog'lanishi: s='inherit' (a - bola sinf, b - ota sinf). Boshqa aloqalar: s='plain' yoki bog'lanish nomi t da.",
    "er": "ER diagramma. Ob'ektlar k='entity': t = birinchi qator nomi, keyingi qatorlar atributlar (birlamchi kalit oldiga 'PK ' yoz). Munosabatlar k='rel' (romb, masalan 'oladi'); ob'ekt-munosabat bog'lanishlarida t='1' yoki t='N' (s='plain').",
    "tuzilma": "Tashkiliy tuzilma yoki jarayon sxemasi. Tugunlar k='box' (yoki jarayon bo'lsa k='process'), yuqoridan pastga ierarxiya yoki ketma-ketlik.",
}


def gen_sxema(v):
    lang = LANG_TXT.get(v.get("lang", "uz"), LANG_TXT["uz"])
    d = _call("Sxema (diagramma) tuz. Turi: %s\n"
              "Tugunlar soni 5 dan 25 gacha. Matnlar qisqa. %s\n"
              "JSON: {\"nodes\":[{\"id\":\"n1\",\"t\":\"matn\",\"k\":\"start|end|process|decision|io|class|entity|rel|box\"}],"
              "\"edges\":[{\"a\":\"n1\",\"b\":\"n2\",\"t\":\"yorliq (ixtiyoriy)\",\"s\":\"inherit|dep|plain (ixtiyoriy)\"}]}. "
              "id faqat lotin harf va raqam. Mavzu: %s\n%s" % (SXEMA_HINTS.get(v.get("tur"), SXEMA_HINTS["algoritm"]), lang, v["topic"], COMMON), 3500, temperature=0.3)
    import sxema
    sxema.clean(d)
    return {"nodes": d.get("nodes"), "edges": d.get("edges")}


def doc_sxema(d, v):
    import sxema
    xml, png = sxema.render(d, "TB")
    d["_preview"] = png
    return xml


def gen_kitob(v):
    return {"file": "Kompyuter_savodxonligi.pdf"}


def doc_kitob(d, v):
    import os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "books", d.get("file") or "Kompyuter_savodxonligi.pdf")
    if not os.path.isfile(p):
        raise ValueError("Kitob fayli serverda topilmadi (books papkasi).")
    with open(p, "rb") as f:
        return f.read()


# ------------------------------------------------------------------ maktab: uy vazifasi, xulosa, olimpiada
def _sch_ctx(v):
    return "%s-sinf, fan: %s" % (v.get("sinf"), SCH_SUBJ.get(v.get("fan"), v.get("fan")))


def gen_uyvazifa(v):
    p = ("%s o'quvchisiga uy vazifasini TUSHUNTIR. Maqsad: o'quvchi yo'lini o'rganib, o'zi yecha olsin (faqat javob yozma).\n"
         "Topshiriq: %s\n%s\n"
         "Tuzilma: 'given' (shart qisqacha / berilgan va topish kerak), 'steps' (2-8 bosqich, har biri: t = qisqa sarlavha, x = nima va nima uchun qilinayotgani, "
         "hisob-kitobni oxirigacha ko'rsat), 'answer' (yakuniy javob), 'tip' (1-2 gap: shu turdagi masalalarda eslab qolish kerak bo'lgan qoida), "
         "'practice' (o'xshash 2 ta mashq: q — savol, a — qisqa javob). Hisobni ehtiyotkorlik bilan qayta tekshir, xato qilma. "
         "Sinf darajasiga mos sodda til. %s"
         "Agar topshiriq o'qib bo'lmasa yoki mazmunsiz bo'lsa: {\"error\":\"sabab\"}.\n"
         "JSON: {\"title\":\"qisqa sarlavha\",\"given\":\"\",\"steps\":[{\"t\":\"\",\"x\":\"\"}],\"answer\":\"\",\"tip\":\"\","
         "\"practice\":[{\"q\":\"\",\"a\":\"\"}]}"
         % (_sch_ctx(v), v["topic"], LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    if v.get("_img"):
        d = _vision_call([{"type": "text", "text": p + "\nTopshiriq rasmda ham berilgan, rasmni diqqat bilan o'qi."}, _img_block(v["_img"])],
                         max_tokens=3500, timeout=120)
    else:
        d = _call(p, 3500, temperature=0.2)
    if d.get("error") or not _list(d.get("steps")):
        raise ValueError("Topshiriq tushunarsiz. Aniqroq yozing yoki rasmni yaxshiroq tushiring.")
    return {"title": _str(d.get("title"), "Uy vazifasi")[:80], "given": _str(d.get("given")),
            "steps": [{"t": _str(x.get("t")), "x": _str(x.get("x"))} for x in _list(d.get("steps")) if isinstance(x, dict)],
            "answer": _str(d.get("answer")), "tip": _str(d.get("tip")),
            "practice": [{"q": _str(x.get("q")), "a": _str(x.get("a"))} for x in _list(d.get("practice")) if isinstance(x, dict)]}


def doc_uyvazifa(d, v):
    doc = _new_doc()
    _title(doc, d["title"], 15)
    _note(doc, _sch_ctx(v))
    if d["given"]:
        _head(doc, "Shart")
        _para(doc, d["given"], indent=False)
    _head(doc, "Yechim bosqichlari")
    for i, st in enumerate(d["steps"], 1):
        _head(doc, "%d-qadam. %s" % (i, st["t"]) if st["t"] else "%d-qadam" % i)
        _para(doc, st["x"], indent=False)
    if d["answer"]:
        _head(doc, "Javob")
        _para(doc, d["answer"], indent=False)
    if d["tip"]:
        _head(doc, "Eslab qoling")
        _para(doc, d["tip"], indent=False)
    if d["practice"]:
        _head(doc, "O'zingiz yeching")
        for i, x in enumerate(d["practice"], 1):
            _para(doc, "%d. %s" % (i, x["q"]), indent=False)
        _head(doc, "Mashq javoblari (yechib bo'lgach tekshiring)")
        for i, x in enumerate(d["practice"], 1):
            _para(doc, "%d. %s" % (i, x["a"]), indent=False)
    _note(doc, "Tizim yechimi: muhim ishlarda o'qituvchi bilan tekshiring.")
    return _save(doc, d["title"])


def gen_xulosa(v):
    p = ("Maktab o'quvchisi uchun mavzu xulosasi (shpargalka) tuz: %s. Mavzu: %s.\n%s\n"
         "Hajm: 1–2 bet, ixcham va tizimli. Maktab dasturiga (O'zbekiston) mos. "
         "Maydonlar: 'intro' (2-3 gap: mavzu nima haqida), 'terms' (asosiy tushunchalar: t — atama, x — izoh), "
         "'rules' (qoida va formulalar, har biri bitta qisqa gap/formula; tarix/adabiyotda esa asosiy sana va faktlar), "
         "'examples' (2-3 ta misol: q, a — yechim yoki izoh bilan), 'mistakes' (3-4 ta odatiy xato), 'check' (5 ta o'zini tekshirish savoli: q, a). "
         "Aniq faktlar, xatosiz hisob. %s"
         "JSON: {\"title\":\"\",\"intro\":\"\",\"terms\":[{\"t\":\"\",\"x\":\"\"}],\"rules\":[\"\"],"
         "\"examples\":[{\"q\":\"\",\"a\":\"\"}],\"mistakes\":[\"\"],\"check\":[{\"q\":\"\",\"a\":\"\"}]}"
         % (_sch_ctx(v), v["topic"], LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, 4500, temperature=0.3)
    if not _list(d.get("rules")) and not _list(d.get("terms")):
        raise ValueError("Xulosa bo'sh chiqdi")
    qa = lambda L: [{"q": _str(x.get("q")), "a": _str(x.get("a"))} for x in _list(L) if isinstance(x, dict)]
    return {"title": _str(d.get("title"), v["topic"])[:100], "intro": _str(d.get("intro")),
            "terms": [{"t": _str(x.get("t")), "x": _str(x.get("x"))} for x in _list(d.get("terms")) if isinstance(x, dict)],
            "rules": [_str(x) for x in _list(d.get("rules")) if _str(x)], "examples": qa(d.get("examples")),
            "mistakes": [_str(x) for x in _list(d.get("mistakes")) if _str(x)], "check": qa(d.get("check"))}


def doc_xulosa(d, v):
    from docx.shared import Pt
    doc = _new_doc()
    doc.styles["Normal"].font.size = Pt(12)
    doc.styles["Normal"].paragraph_format.line_spacing = 1.15
    _title(doc, d["title"], 15)
    _note(doc, _sch_ctx(v))
    if d["intro"]:
        _para(doc, d["intro"], indent=False)
    if d["terms"]:
        _head(doc, "Asosiy tushunchalar")
        for t in d["terms"]:
            _para(doc, "%s — %s" % (t["t"], t["x"]) if t["t"] else t["x"], indent=False)
    if d["rules"]:
        _head(doc, "Qoida va formulalar")
        _items(doc, d["rules"], numbered=False)
    if d["examples"]:
        _head(doc, "Misollar")
        for i, x in enumerate(d["examples"], 1):
            _para(doc, "%d. %s" % (i, x["q"]), indent=False)
            _para(doc, "Yechim: %s" % x["a"], indent=False)
    if d["mistakes"]:
        _head(doc, "Odatiy xatolar")
        _items(doc, d["mistakes"], numbered=False)
    if d["check"]:
        _head(doc, "O'zingizni tekshiring")
        for i, x in enumerate(d["check"], 1):
            _para(doc, "%d. %s" % (i, x["q"]), indent=False)
        _head(doc, "Javoblar")
        _para(doc, "   ".join("%d) %s" % (i, x["a"]) for i, x in enumerate(d["check"], 1)), indent=False)
    return _save(doc, d["title"])


OLIMP_LEVEL = {"maktab": "maktab olimpiadasi (birinchi bosqich), qiyin, lekin dastur doirasida",
               "tuman": "tuman/shahar bosqichi: nostandart, mantiqiy fikrlash talab qiladigan masalalar",
               "respublika": "viloyat/respublika bosqichi: eng murakkab, ko'p bosqichli, nostandart masalalar"}


def _olimp_verify(v, qs):
    if not qs:
        return qs
    body = "\n\n".join("%d. %s\nYechim: %s\nJavob: %s" % (i, q["s"], q["y"], q["j"]) for i, q in enumerate(qs, 1))
    p = ("Quyida %s bo'yicha olimpiada masalalari yechim va javob bilan berilgan. Har birini MUSTAQIL yech, so'ng berilgan javob va yechim "
         "to'g'ri ekanini tekshir. Masala noaniq, xato yoki javob noto'g'ri bo'lsa ok=false.\n\n%s\n\n"
         "Faqat JSON: {\"r\":[{\"n\":1,\"ok\":true}]}" % (_sch_ctx(v), body))
    try:
        d = _call(p, 800 + len(qs) * 120, temperature=0.1)
    except Exception:  # noqa: BLE001
        return qs
    bad = set()
    for x in _list(d.get("r")):
        try:
            if isinstance(x, dict) and x.get("ok") is False:
                bad.add(int(x.get("n")))
        except (TypeError, ValueError):
            pass
    return [q for i, q in enumerate(qs, 1) if i not in bad]


def gen_olimp(v):
    need = int(v["n"])
    out, tries = [], 0
    while len(out) < need and tries < 3:
        tries += 1
        k = need - len(out) + (2 if tries == 1 else 1)
        avoid = ("Bu masalalarni takrorlama: " + " | ".join(q["s"][:50] for q in out) + "\n") if out else ""
        p = ("%s uchun %d ta olimpiada masalasi tuz.\nMavzu: %s\nBosqich: %s.\n%s"
             "Har masala: 's' (shart, aniq va to'liq), 'y' (to'liq yechim bosqichma-bosqich), 'j' (qisqa yakuniy javob). "
             "Masalalar bitta mazmunli javobga ega bo'lsin, ba'zilari fanning turli bo'limlaridan. Har birini o'zing yechib tekshir. %s%s"
             "JSON: {\"q\":[{\"s\":\"\",\"y\":\"\",\"j\":\"\"}]}"
             % (_sch_ctx(v), k, v["topic"], OLIMP_LEVEL.get(v.get("level"), OLIMP_LEVEL["maktab"]), avoid,
                LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
        d = _call(p, min(7000, 1000 + k * 700), temperature=0.4)
        batch = [{"s": _str(x.get("s")), "y": _str(x.get("y")), "j": _str(x.get("j"))} for x in _list(d.get("q")) if isinstance(x, dict)]
        batch = [q for q in batch if q["s"] and q["j"]]
        out += _olimp_verify(v, batch)
    if len(out) < max(1, int(need * 0.8)):
        raise ValueError("Masalalar yetarli tuzilmadi (%d/%d)" % (len(out), need))
    return {"qs": out[:need]}


def doc_olimp(d, v):
    doc = _new_doc()
    _title(doc, "Olimpiada masalalari", 15)
    _note(doc, "%s. Mavzu: %s. Bosqich: %s." % (_sch_ctx(v), v.get("topic"), {"maktab": "maktab", "tuman": "tuman/shahar", "respublika": "viloyat/respublika"}.get(v.get("level"), "")))
    for i, q in enumerate(d["qs"], 1):
        _para(doc, "%d. %s" % (i, q["s"]), indent=False)
    doc.add_page_break()
    _title(doc, "Yechimlar va javoblar", 14)
    for i, q in enumerate(d["qs"], 1):
        _head(doc, "%d-masala" % i)
        _para(doc, q["y"], indent=False)
        _para(doc, "Javob: %s" % q["j"], indent=False)
    _note(doc, "Masalalar tizim tomonidan tuzilgan. Bahsli holatlarda o'qituvchi bilan tekshiring.")
    return _save(doc, "Olimpiada masalalari")


# ------------------------------------------------------------------ rol bo'yicha yangi xizmatlar
def _topics_ctx(v):
    return ("{n} ta test savoli tuz.\nSinf va fan: %s\nMavzu(lar): %s" % (_sch_ctx(v), v.get("topic")))


def gen_mavzutest(v):
    n = int(v["n"])
    qs = gen_questions(v["fan"], n, v.get("level", "orta"), v.get("lang", "uz"), [], chunk=15, ctx=_topics_ctx(v))
    return {"sections": [{"name": v["topic"][:80], "ball": None, "qs": qs}], "mode": "mashq", "level": v.get("level", "orta"),
            "meta": {"fan": v.get("fan"), "sinf": v.get("sinf"), "topic": v.get("topic")}}


def doc_mavzutest(d, v):
    from docx.shared import Cm, Pt
    doc = _new_doc()
    st = doc.styles["Normal"]
    st.font.size = Pt(11.5)
    st.paragraph_format.line_spacing = 1.0
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Cm(1.8)
    sec.top_margin = sec.bottom_margin = Cm(1.5)
    ota = v.get("_ota")
    _title(doc, ("Bilimni tekshirish testi" if ota else "Mavzu testi") + ": %s" % SCH_SUBJ.get(v.get("fan"), ""), 14)
    _para(doc, "%s. Mavzu(lar): %s. Savollar soni: %d." % (_sch_ctx(v), v.get("topic"), len(d["sections"][0]["qs"])), indent=False)
    _para(doc, "Ism-familiya: ______________________   Sana: ____________   Natija: ____ / %d" % len(d["sections"][0]["qs"]), indent=False)
    _two_cols(doc)
    no = 0
    for q in d["sections"][0]["qs"]:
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
    row = ["%d-%s" % (i + 1, LET[q["a"]]) for i, q in enumerate(d["sections"][0]["qs"])]
    for i in range(0, len(row), 10):
        doc.add_paragraph("   ".join(row[i:i + 10]))
    if ota:
        n = len(row)
        _head(doc, "Natijani baholash")
        _table(doc, ["To'g'ri javoblar", "Daraja", "Tavsiya"], [
            ["%d–%d" % (max(1, round(n * .9)), n), "A'lo", "Mavzu yaxshi o'zlashtirilgan. Murakkabroq masalalar bering."],
            ["%d–%d" % (max(1, round(n * .7)), max(1, round(n * .9)) - 1), "Yaxshi", "Xato qilingan savollar mavzusini darslikdan takrorlang."],
            ["%d–%d" % (max(1, round(n * .5)), max(1, round(n * .7)) - 1), "O'rta", "Mavzuni qaytadan o'qib, misollar bilan mustahkamlang, 1 haftadan so'ng yana tekshiring."],
            ["0–%d" % (max(1, round(n * .5)) - 1), "Takrorlash kerak", "Mavzuni noldan tushuntiring (qo'llanmamizdan foydalaning), o'qituvchi bilan maslahatlashing."]], size=11)
        _note(doc, "Xato qilingan savol raqamlarini yozib qo'ying: ular farzandingizga qaysi qism qiyin ekanini ko'rsatadi.")
    _note(doc, "Test tizim tomonidan tuzilgan. Bahsli savol bo'lsa, o'qituvchi bilan tekshiring.")
    return _save(doc, "Mavzu testi")


def gen_otatest(v):
    return gen_mavzutest(dict(v, level="orta", lang=v.get("lang", "uz") if v.get("lang") in ("uz", "ru") else "uz", _ota=True))


def doc_otatest(d, v):
    return doc_mavzutest(d, dict(v, _ota=True))


# ---- umumiy "bo'limlar" hujjati
SECFMT = ("\nJSON: {\"title\":\"sarlavha\",\"sections\":[{\"h\":\"bo'lim sarlavhasi\",\"p\":[\"abzats\"],\"li\":[\"band\"],"
          "\"tbl\":{\"head\":[\"ustun\"],\"rows\":[[\"katak\"]]}}]} (p, li, tbl dan faqat kerakligini ishlat; jadvalni kerak joyda ishlat).")
_SEC = {}


def _sec(key, tokens=5000, temp=0.4):
    def deco(fn):
        _SEC[key] = (fn, tokens, temp)
        return fn
    return deco


# ------------------------------------------------------------------ darslik (PDF) asosida ishlanma
_BOOK_CACHE = {}


def _book_pages(fan, sinf):
    """books/darslik/<fan>_<sinf>*.pdf fayllaridan sahifalar matni: [(fayl, bet, matn)]. Fayl yo'q bo'lsa — []."""
    import glob
    import subprocess
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "books", "darslik")
    files = sorted(glob.glob(os.path.join(base, "%s_%s*.pdf" % (fan, sinf))))
    out = []
    for f in files:
        if f not in _BOOK_CACHE:
            try:
                txt = subprocess.run(["pdftotext", "-layout", f, "-"], capture_output=True, timeout=120).stdout.decode("utf-8", "ignore")
            except Exception:  # noqa: BLE001
                txt = ""
            _BOOK_CACHE[f] = txt.split("\f")
        out += [(os.path.basename(f), i + 1, t) for i, t in enumerate(_BOOK_CACHE[f])]
    return out


def _bnorm(t):
    return re.sub(r"[‘’ʻʼ`´]", "'", t or "").lower()


def _book_ctx(v, limit=7000):
    """Mavzuga eng mos darslik sahifalari matni (bo'lmasa bo'sh qator)."""
    try:
        pages = _book_pages(v.get("fan"), v.get("sinf"))
    except Exception:  # noqa: BLE001
        return ""
    if not pages or sum(len(p[2].strip()) for p in pages) < 2000:
        return ""
    topic = _bnorm(v.get("topic"))
    words = [w for w in re.findall(r"[\w']+", topic) if len(w) >= 4]
    if not words:
        return ""
    best, bi = 0, -1
    for i, (_f, _n, t) in enumerate(pages):
        low = _bnorm(t)
        if len(low) < 200:
            continue
        sc = sum(min(low.count(w[:max(4, len(w) - 2)]), 6) for w in words)
        head = low[:300]
        sc += 8 * sum(1 for w in words if w[:max(4, len(w) - 2)] in head)
        if topic and topic in low:
            sc += 15
        if sc > best:
            best, bi = sc, i
    if bi < 0 or best < 6:
        return ""
    txt, used = "", []
    for j in range(bi, min(len(pages), bi + 5)):
        part = re.sub(r"[ \t]+", " ", pages[j][2]).strip()
        if len(txt) + len(part) > limit and txt:
            break
        txt += "\n[%d-bet]\n%s" % (pages[j][1], part)
        used.append(pages[j][1])
    return ("\n\nDARSLIK MATNI (rasmiy darslikdan parcha, %s-%s betlar). Ishlanmani AYNAN shu darslik mazmuniga tayanib yoz: "
            "atamalar, ta'riflar, qoidalar, misollar va mashqlar darslikdagidek bo'lsin, darslikka zid narsa yozma; "
            "ishlanma ichida 'Darslik: %s-%s betlar' deb ko'rsat.\n%s" % (used[0], used[-1], used[0], used[-1], txt))


BOOK_KEYS = ("dars", "ochiqdars", "nazorat")



def _gen_sec(key, v):
    fn, tokens, temp = _SEC[key]
    p = fn(v) + "\n" + LANG_TXT.get(v.get("lang", "uz"), LANG_TXT["uz"]) + "\n" + COMMON + SECFMT
    if key in BOOK_KEYS:
        p += _book_ctx(v)
    d = _call(p, tokens, temperature=temp)
    secs = []
    for x in _list(d.get("sections")):
        if not isinstance(x, dict):
            continue
        t = x.get("tbl") if isinstance(x.get("tbl"), dict) else None
        tbl = None
        if t and _list(t.get("head")) and _list(t.get("rows")):
            head = [_str(h) for h in _list(t["head"])]
            rows = [[_str(c) for c in r][:len(head)] + [""] * max(0, len(head) - len(r)) for r in _list(t["rows"]) if isinstance(r, list)]
            tbl = {"head": head, "rows": rows} if rows else None
        secs.append({"h": _str(x.get("h")), "p": [_str(i) for i in _list(x.get("p")) if _str(i)],
                     "li": [_str(i) for i in _list(x.get("li")) if _str(i)], "tbl": tbl})
    if not secs or not any(s["p"] or s["li"] or s["tbl"] for s in secs):
        raise ValueError("Hujjat bo'sh chiqdi")
    return {"title": _str(d.get("title"), SERVICES[key]["title"])[:150], "sections": secs}


def _put_sections(doc, d, size=None):
    for s in d["sections"]:
        if s["h"]:
            _head(doc, s["h"])
        for p in s["p"]:
            _para(doc, p, indent=False)
        if s["li"]:
            _items(doc, s["li"], numbered=False)
        if s["tbl"]:
            _table(doc, s["tbl"]["head"], s["tbl"]["rows"], size=size or 10.5)
            doc.add_paragraph()


def doc_sec(d, v):
    from docx.shared import Pt
    doc = _new_doc()
    doc.styles["Normal"].font.size = Pt(12)
    doc.styles["Normal"].paragraph_format.line_spacing = 1.15
    _title(doc, d["title"], 15)
    _put_sections(doc, d)
    _note(doc, "Hujjat tizim yordamida tuzilgan: o'z sharoitingizga moslab tekshirib oling.")
    return _save(doc, d["title"])


def _gen_sec_wrap(key):
    return lambda v: _gen_sec(key, v)


@_sec("dars", 6000)
def _p_dars(v):
    return ("O'qituvchi uchun DARS ISHLANMASI yoz. %s. Mavzu: %s. Dars davomiyligi 45 daqiqa.\n"
            "Bo'limlar: Mavzu va sinf; Maqsadlar (ta'limiy, tarbiyaviy, rivojlantiruvchi); Kutilayotgan natijalar; Dars turi va usuli; Jihozlar; "
            "DARS BOSQICHLARI (jadval: Bosqich | Vaqt | O'qituvchi faoliyati | O'quvchi faoliyati; kamida 6 qator: tashkiliy qism, "
            "o'tilganni takrorlash, yangi mavzu, mustahkamlash, baholash, uy vazifasi; jami 45 daqiqa); Yangi mavzu bayoni (qisqa mazmun); "
            "Mustahkamlash savollari yoki topshiriqlari; Uy vazifasi; Baholash mezoni." % (_sch_ctx(v), v["topic"]))


@_sec("nazorat", 7000, 0.3)
def _p_nazorat(v):
    return ("%s uchun NAZORAT ISHI tuz. Mavzu: %s. Variantlar soni: %s, har variantda %s ta topshiriq (sodda dan murakkabga).\n"
            "Har variant alohida bo'lim (A variant, B variant, ...): topshiriqlar 'li' ro'yxatida, tarkibi har variantda xilma-xil lekin teng qiyinlikda. "
            "Keyin 'O'qituvchi uchun javoblar' bo'limi (har variant javoblari, hisob-kitoblar to'g'ri bo'lsin, ikki marta tekshir) va "
            "'Baholash mezoni' bo'limi (jadval: Baho | To'g'ri bajarilgan topshiriqlar foizi)." % (_sch_ctx(v), v["topic"], v["vars"], v["n"]))


@_sec("ochiqdars", 6000)
def _p_ochiq(v):
    return ("Ochiq dars SSENARIYSI yoz. %s. Mavzu: %s. 45 daqiqa.\n"
            "Bo'limlar: Dars maqsadi va vazifalari; Zamonaviy usullar (kamida 3 ta faol usul/o'yin); Jihozlar; Dars bosqichlari (jadval: Vaqt | Bosqich | "
            "O'qituvchi so'zi/harakati | O'quvchilar faoliyati); Guruhda ishlash topshirig'i (aniq matn bilan); Qiziqarli o'yin yoki mantiqiy topshiriq; "
            "Savollar to'plami; Refleksiya (dars oxirida); Taqdimot (slayd) rejasi (har slayd nima bo'lishi); Baholash va uy vazifasi."
            % (_sch_ctx(v), v["topic"]))


@_sec("yigilish", 5000)
def _p_yigilish(v):
    return ("%s-sinf ota-onalar yig'ilishi uchun hujjat tayyorla. Mavzu: %s.\n"
            "Bo'limlar: Yig'ilish rejasi (kun tartibi); Kirish so'zi (sinf rahbari ota-onalarga murojaati, 1-2 abzats); Asosiy ma'ruza matni "
            "(4-6 abzats, hurmat va do'stona ohangda); Ota-onalarga tavsiyalar (6-8 band); Savol-javob uchun tayyor savollar; "
            "Qaror loyihasi (band-band); Bayonnoma namunasi (jadval: № | Ma'ruzachi | Ko'rilgan masala | Qaror)." % (v["sinf"], v["topic"]))


@_sec("sinfhujjat", 5000)
def _p_sinfhujjat(v):
    tur = {"tavsif": "O'QUVCHI TAVSIFNOMASI (xarakteristika): shaxsiy ma'lumot, o'qishdagi natijalar, qiziqishlar, xulq-atvor, oilaviy muhit, tavsiyalar; "
                     "rasmiy, ijobiy va xolis uslubda; berilgan ma'lumotdan tashqari uydirma faktlar yozma, yetishmagan joyni ____ bilan qoldir",
           "reja": "SINF RAHBARINING YILLIK ISH REJASI: maqsad, vazifalar, yo'nalishlar bo'yicha chorak-chorak tadbirlar jadvali (Tadbir | Muddat | Mas'ul | Izoh)",
           "hisobot": "SINF RAHBARINING CHORAKLIK HISOBOTI: sinf tavsifi, o'zlashtirish, davomat, o'tkazilgan tadbirlar, ota-onalar bilan ish, muammolar, rejalar",
           "otaona": "OTA-ONALAR BILAN ISH REJASI: maqsad, yig'ilishlar, individual ishlar, so'rovnomalar, ochiq eshiklar kuni jadvali (Tadbir | Muddat | Mas'ul)"
           }[v["tur"]]
    return "%s-sinf uchun %s.\nBerilgan ma'lumot: %s" % (v["sinf"], tur, v["topic"])


@_sec("attestatsiya", 6000)
def _p_attest(v):
    tur = {"tahlil": "ATTESTATSIYA UCHUN O'Z-O'ZINI TAHLIL (maqsad, tajriba, usullar, natijalar, muammolar, rejalar)",
           "hisobot": "O'QITUVCHI FAOLIYATI HISOBOTI (so'nggi o'quv yillari: o'quvchilar o'zlashtirishi, olimpiada va tanlovlar, seminarlar, jadval bilan)",
           "metodik": "METODIK TAHLIL (qo'llanilgan metodik yondashuvlar, innovatsion usullar, samaradorlik, xulosa)",
           "ochiq": "OCHIQ DARS TAHLILI (maqsadga erishish, usullar, o'quvchilar faolligi, kuchli va zaif tomonlar, tavsiyalar)",
           "portfolio": "O'QITUVCHI PORTFOLIOSINING TUZILMASI (bo'limlar, har bo'limga qanday hujjat qo'shilishi, to'ldirish namunasi, jadval bilan)"}[v["tur"]]
    return ("%s fani o'qituvchisi uchun %s.\nO'qituvchi tajribasi: %s\n"
            "Berilmagan aniq raqam va faktlarni uydirma; kerak joyda ____ qoldir." % (SCH_SUBJ.get(v["fan"], v["fan"]), tur, v["topic"]))


@_sec("otatushun", 4500)
def _p_otatushun(v):
    return ("Ota-onalar uchun qo'llanma: farzandiga uyda mavzuni oson tushuntirish. %s. Mavzu: %s.\n"
            "Bo'limlar: Mavzu nima haqida (ota-ona uchun 2-3 gap); Bolaga qadamma-qadam tushuntirish (5 qadam, tayyor jumlalar bilan); "
            "Uyda o'yin va mashqlar (3-4 ta); Tez-tez qilinadigan xatolar (va ularni qanday tuzatish); Tekshirish uchun 5 ta savol (javobi bilan, jadval); "
            "Qachon o'qituvchiga murojaat qilish kerak." % (_sch_ctx(v), v["topic"]))


@_sec("ingtekshir", 4000, 0.2)
def _p_ing(v):
    return ("%s-sinf o'quvchisi ingliz tilida matn yozgan. Tekshir.\nMatn:\n%s\n\n"
            "Bo'limlar: 'Sizning matningiz' (asl matn, o'zgartirmay, p); 'Tuzatilgan matn' (xatolari tuzatilgan, ma'nosi va uslubi saqlangan holda, p); "
            "'Xatolar tahlili' (jadval: Xato | To'g'ri variant | Qoida (o'zbekcha, 1 gap)); 'Baho va maslahat' (grammatika, lug'at, tuzilma bo'yicha "
            "qisqa baho va 3 ta maslahat; o'zbek tilida). Faqat haqiqiy xatolarni yoz, to'g'ri joyni 'xato' dema. "
            "Tushuntirishlar o'zbek tilida (lotin), matnning o'zi inglizcha." % (v["sinf"], v["topic"]))


@_sec("referat_m", 7000)
def _p_referat(v):
    pg = int(v["pages"])
    return ("Maktab o'quvchisi uchun REFERAT yoz. %s. Mavzu: %s. Hajm: taxminan %d so'z (%d bet).\n"
            "Bo'limlar: Reja (li); Kirish; 2-3 ta asosiy bo'lim (har biri mazmunli sarlavha bilan); Xulosa. Sinfga mos, sodda va ravon, haqiqiy faktlar. "
            "Adabiyotlar ro'yxati yozma (manba uydirma bo'lmasin)." % (_sch_ctx(v), v["topic"], pg * WPP, pg))


def doc_referat_m(d, v):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt
    doc = _new_doc()
    for t, sz, b in [("MAKTAB", 14, True), ("", 12, False), ("", 12, False), ("", 12, False), ("REFERAT", 30, True), ("", 12, False),
                     ("Fan: %s" % SCH_SUBJ.get(v.get("fan"), ""), 16, False), ("Mavzu: %s" % v.get("topic"), 16, True)]:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(t)
        r.font.size = Pt(sz)
        r.bold = b
    for _ in range(6):
        doc.add_paragraph()
    for t in ["Bajardi: ______ sinf o'quvchisi ________________________", "Tekshirdi: ________________________"]:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        p.add_run(t).font.size = Pt(14)
    doc.add_page_break()
    _title(doc, d["title"], 15)
    _put_sections(doc, d)
    return _save(doc, d["title"])


# ---- taqdimot (pptx)
def gen_taqdimot_m(v):
    n = int(v["n"])
    p = ("Maktab darsi uchun TAQDIMOT matni tuz. %s. Mavzu: %s. Jami %d ta slayd (birinchisi sarlavha, oxirgisi xulosa/savollar).\n"
         "Har slayd: 't' (qisqa sarlavha), 'b' (3-5 ta qisqa band, har biri 6-14 so'z, to'liq gap emas, tezis). Mazmun aniq faktlarga asoslangan, "
         "sinfga mos. %s%s"
         "JSON: {\"title\":\"\",\"slides\":[{\"t\":\"\",\"b\":[\"\"]}]}" % (_sch_ctx(v), v["topic"], n, LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, min(6500, 900 + n * 450), temperature=0.4)
    sl = [{"t": _str(x.get("t")), "b": [_str(i) for i in _list(x.get("b")) if _str(i)][:6]} for x in _list(d.get("slides")) if isinstance(x, dict)]
    if len(sl) < 4:
        raise ValueError("Taqdimot tuzilmadi")
    return {"title": _str(d.get("title"), v["topic"])[:120], "slides": sl[:n + 1]}


def doc_taqdimot_m(d, v):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    NAVY, BLUE, LIGHT = RGBColor(0x0A, 0x1F, 0x5E), RGBColor(0x17, 0x47, 0xD9), RGBColor(0xF2, 0xF6, 0xFF)

    def rect(sl, x, y, w, h, color):
        sh = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
        sh.fill.solid()
        sh.fill.fore_color.rgb = color
        sh.line.fill.background()
        return sh

    def text(sl, x, y, w, h, t, size, color, bold=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
        tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        p = tf.paragraphs[0]
        p.alignment = align
        r = p.add_run()
        r.text = t
        r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(size), bold, color, "Calibri"
        return tf

    s0 = prs.slides.add_slide(prs.slide_layouts[6])
    rect(s0, 0, 0, 13.333, 7.5, NAVY)
    rect(s0, 0.8, 3.55, 2.2, 0.08, RGBColor(0x00, 0xC2, 0xFF))
    text(s0, 0.8, 1.6, 11.7, 1.9, d["title"], 42, RGBColor(255, 255, 255), True, anchor=MSO_ANCHOR.BOTTOM)
    text(s0, 0.8, 3.85, 11.7, 0.6, "%s  •  %s" % (SCH_SUBJ.get(v.get("fan"), ""), "%s-sinf" % v.get("sinf")), 20, RGBColor(0xBF, 0xD0, 0xFF))
    text(s0, 0.8, 6.4, 11.7, 0.5, "Bajardi: ______________________", 16, RGBColor(0xBF, 0xD0, 0xFF))
    body = d["slides"][1:] if len(d["slides"]) > 1 else d["slides"]
    for i, sd in enumerate(body, 2):
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        rect(sl, 0, 0, 13.333, 7.5, LIGHT)
        rect(sl, 0, 0, 0.28, 7.5, BLUE)
        text(sl, 0.8, 0.45, 11.8, 1.1, sd["t"], 34, NAVY, True, anchor=MSO_ANCHOR.MIDDLE)
        rect(sl, 0.8, 1.55, 1.6, 0.06, BLUE)
        tb = sl.shapes.add_textbox(Inches(0.8), Inches(1.95), Inches(11.8), Inches(4.8))
        tf = tb.text_frame
        tf.word_wrap = True
        size = 26 if len(sd["b"]) <= 4 else 22
        for j, b in enumerate(sd["b"]):
            p = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
            p.space_after = Pt(14)
            r = p.add_run()
            r.text = "•  " + b
            r.font.size, r.font.color.rgb, r.font.name = Pt(size), RGBColor(0x1F, 0x29, 0x37), "Calibri"
        text(sl, 12.2, 6.85, 0.9, 0.4, str(i), 14, BLUE, True, PP_ALIGN.RIGHT)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


# ---- krossvord
def _cw_clean(w):
    return re.sub(r"[^A-Za-zА-Яа-яЁёЎўҚқҒғҲҳ]", "", re.sub(r"[‘’'ʻʼ`´]", "", w or "")).upper()


def _cw_build(words):
    """words: [(javob_tozalangan, savol)] -> (grid, joylangan [(so'z, savol, r, c, gorizontalmi, raqam)])"""
    words = sorted(words, key=lambda x: -len(x[0]))
    N = 41
    grid = [[None] * N for _ in range(N)]
    placed = []

    def can(w, r, c, horiz):
        dr, dc = (0, 1) if horiz else (1, 0)
        if r < 0 or c < 0 or r + dr * (len(w) - 1) >= N or c + dc * (len(w) - 1) >= N:
            return False
        pr, pc = r - dr, c - dc
        if 0 <= pr < N and 0 <= pc < N and grid[pr][pc]:
            return False
        er, ec = r + dr * len(w), c + dc * len(w)
        if er < N and ec < N and grid[er][ec]:
            return False
        cross = 0
        for i, ch in enumerate(w):
            rr, cc = r + dr * i, c + dc * i
            cur = grid[rr][cc]
            if cur:
                if cur != ch:
                    return False
                cross += 1
            else:
                for ar, ac in ((rr + dc, cc + dr), (rr - dc, cc - dr)):
                    if 0 <= ar < N and 0 <= ac < N and grid[ar][ac]:
                        return False
        return cross > 0 or not placed

    def put(w, q, r, c, horiz):
        dr, dc = (0, 1) if horiz else (1, 0)
        for i, ch in enumerate(w):
            grid[r + dr * i][c + dc * i] = ch
        placed.append([w, q, r, c, horiz])

    w0, q0 = words[0]
    put(w0, q0, N // 2, (N - len(w0)) // 2, True)
    for w, q in words[1:]:
        best = None
        for pw, _q, pr, pc, ph in placed:
            for i, ch in enumerate(w):
                for j, pch in enumerate(pw):
                    if ch != pch:
                        continue
                    horiz = not ph
                    r = pr + (j if ph else 0) - (0 if horiz else i) if False else None
                    if ph:      # joylangan gorizontal -> yangisi vertikal
                        r, c = pr - i, pc + j
                    else:       # joylangan vertikal -> yangisi gorizontal
                        r, c = pr + j, pc - i
                    if can(w, r, c, horiz):
                        score = sum(1 for k, x in enumerate(w) if grid[r + (0 if horiz else k)][c + (k if horiz else 0)])
                        if best is None or score > best[0]:
                            best = (score, r, c, horiz)
        if best:
            put(w, q, best[1], best[2], best[3])
    rs = [p[2] for p in placed] + [p[2] + (0 if p[4] else len(p[0]) - 1) for p in placed]
    cs = [p[3] for p in placed] + [p[3] + (len(p[0]) - 1 if p[4] else 0) for p in placed]
    r0, r1, c0, c1 = min(rs), max(rs), min(cs), max(cs)
    g = [[grid[r][c] for c in range(c0, c1 + 1)] for r in range(r0, r1 + 1)]
    out = [(w, q, r - r0, c - c0, h) for w, q, r, c, h in placed]
    # raqamlash: yuqoridan pastga, chapdan o'ngga
    starts = sorted({(r, c) for _w, _q, r, c, _h in out})
    num = {rc: i + 1 for i, rc in enumerate(starts)}
    return g, [(w, q, r, c, h, num[(r, c)]) for w, q, r, c, h in out]


def gen_krossvord(v):
    n = int(v["n"])
    p = ("KROSSVORD uchun %d ta so'z va ularga savol (ta'rif) tuz. %s. Mavzu: %s.\n"
         "Qoidalar: javob bitta so'z (bo'shliqsiz), 4-12 harf, mavzuga mos, aniq va bitta to'g'ri javobli; savol (ta'rif) qisqa va aniq, javobni o'zida "
         "ishlatmasin; so'zlar bir-biridan farqli va turli harflarga boy bo'lsin (kesishish uchun). %s%s"
         "JSON: {\"w\":[{\"a\":\"JAVOB\",\"q\":\"savol\"}]}" % (n + 6, _sch_ctx(v), v["topic"], LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, 2500, temperature=0.5)
    seen, words = set(), []
    for x in _list(d.get("w")):
        if not isinstance(x, dict):
            continue
        a, q = _cw_clean(_str(x.get("a"))), _str(x.get("q"))
        if 3 <= len(a) <= 14 and q and a not in seen:
            seen.add(a)
            words.append((a, q, _str(x.get("a"))))
    if len(words) < 6:
        raise ValueError("Krossvord uchun so'zlar yetarli emas")
    show = {a: o for a, q, o in words}
    best = None
    import random
    for _ in range(25):
        random.shuffle(words)
        g, pl = _cw_build([(a, q) for a, q, _o in words][:n + 6])
        if best is None or len(pl) > len(best[1]):
            best = (g, pl)
        if len(pl) >= n:
            break
    g, pl = best
    if len(pl) < max(5, int(n * 0.6)):
        raise ValueError("Krossvord tuzilmadi, qayta urinib ko'ring")
    pl = pl[:max(len(pl), 0)]
    return {"grid": g, "words": [(w, q, r, c, h, no, show.get(w, w)) for w, q, r, c, h, no in pl]}


def _shade(cell, hexcolor):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tcPr = cell._tc.get_or_add_tcPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:color"), "auto")
    sh.set(qn("w:fill"), hexcolor)
    tcPr.append(sh)


def _cw_table(doc, g, nums, show):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt
    R, C = len(g), len(g[0])
    cw = min(0.85, 16.0 / C)
    t = doc.add_table(rows=R, cols=C)
    t.autofit = False
    t.alignment = 1
    for r in range(R):
        tr = t.rows[r]._tr
        trPr = tr.get_or_add_trPr()
        h = OxmlElement("w:trHeight")
        h.set(qn("w:val"), str(int(cw * 567)))
        h.set(qn("w:hRule"), "exact")
        trPr.append(h)
        for c in range(C):
            cell = t.cell(r, c)
            cell.width = Cm(cw)
            p = cell.paragraphs[0]
            p.paragraph_format.line_spacing = 1.0
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            if g[r][c]:
                tcPr = cell._tc.get_or_add_tcPr()
                b = OxmlElement("w:tcBorders")
                for side in ("top", "left", "bottom", "right"):
                    e = OxmlElement("w:" + side)
                    e.set(qn("w:val"), "single")
                    e.set(qn("w:sz"), "8")
                    e.set(qn("w:color"), "000000")
                    b.append(e)
                tcPr.append(b)
                if (r, c) in nums:
                    rn = p.add_run(str(nums[(r, c)]))
                    rn.font.size = Pt(6.5)
                    rn.bold = True
                if show:
                    rl = p.add_run(g[r][c])
                    rl.font.size = Pt(11)
                    rl.bold = True
            else:
                pass
    return t


def doc_krossvord(d, v):
    from docx.shared import Pt
    doc = _new_doc()
    doc.styles["Normal"].font.size = Pt(12)
    doc.styles["Normal"].paragraph_format.line_spacing = 1.1
    g = d["grid"]
    nums = {(r, c): no for _w, _q, r, c, _h, no, _o in d["words"]}
    _title(doc, "Krossvord: %s" % v.get("topic"), 15)
    _note(doc, "%s. Ism-familiya: ____________________" % _sch_ctx(v))
    _cw_table(doc, g, nums, False)
    doc.add_paragraph()
    hz = sorted([x for x in d["words"] if x[4]], key=lambda x: x[5])
    vt = sorted([x for x in d["words"] if not x[4]], key=lambda x: x[5])
    _head(doc, "Gorizontal →")
    for w, q, r, c, h, no, o in hz:
        _para(doc, "%d. %s (%d harf)" % (no, q, len(w)), indent=False)
    _head(doc, "Vertikal ↓")
    for w, q, r, c, h, no, o in vt:
        _para(doc, "%d. %s (%d harf)" % (no, q, len(w)), indent=False)
    doc.add_page_break()
    _title(doc, "Javoblar", 14)
    _cw_table(doc, g, nums, True)
    doc.add_paragraph()
    _para(doc, "Gorizontal: " + "; ".join("%d — %s" % (no, o) for w, q, r, c, h, no, o in hz), indent=False)
    _para(doc, "Vertikal: " + "; ".join("%d — %s" % (no, o) for w, q, r, c, h, no, o in vt), indent=False)
    return _save(doc, "Krossvord")


def _to_pdf(blob, base="doc"):
    import shutil
    import subprocess
    import tempfile
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        raise ValueError("PDF yaratib bo'lmadi (LibreOffice topilmadi)")
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, base + ".docx")
        with open(src, "wb") as fh:
            fh.write(blob)
        subprocess.run([exe, "--headless", "--norestore", "-env:UserInstallation=file://%s/lo" % td, "--convert-to", "pdf", "--outdir", td, src],
                       check=True, timeout=150, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(os.path.join(td, base + ".pdf"), "rb") as fh:
            return fh.read()


# ------------------------------------------------------------------ aniq bet soni
WPP = 185          # bir betga o'rtacha so'z (14 pt, 1.5 oraliq)


def _count_pages(blob):
    import shutil
    import subprocess
    import tempfile
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "d.docx")
        with open(src, "wb") as fh:
            fh.write(blob)
        subprocess.run([exe, "--headless", "--norestore", "-env:UserInstallation=file://%s/lo" % td, "--convert-to", "pdf", "--outdir", td, src],
                       check=True, timeout=150, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raw = open(os.path.join(td, "d.pdf"), "rb").read()
    try:
        out = subprocess.run(["pdfinfo", os.path.join(td, "d.pdf")], capture_output=True, text=True).stdout
    except Exception:  # noqa: BLE001
        out = ""
    m = re.search(r"Pages:\s+(\d+)", out)
    if m:
        return int(m.group(1))
    return len(re.findall(rb"/Type\s*/Page[^s]", raw)) or None


def _holders(key, d):
    """Abzatslar ro'yxatlari (o'zgartiriladigan) va ularning sarlavhalari."""
    if key == "insho":
        return [d["p"]], [d.get("title", "")]
    return [s["p"] for s in d["sections"]], [s.get("h", "") for s in d["sections"]]


def _fit_pages(key, v, data, mk, target, extra_pages=0):
    """Hujjat aynan `target` bet (+ titul `extra_pages`) bo'lguncha matnni to'ldiradi yoki qisqartiradi."""
    want = target + extra_pages
    hold, heads = _holders(key, data)
    blob = mk(data, v)
    got = _count_pages(blob)
    if got is None:
        return blob
    for _ in range(6):
        if got == want:
            return blob
        words = sum(len(p.split()) for h in hold for p in h)
        wpp = max(120, words / max(1, got - extra_pages))
        if got < want:
            need = int((want - got) * wpp * 0.85) + 40
            outline = "\n".join("%d) %s: %s" % (i, heads[i], " | ".join(p[:60] for p in hold[i][:6])) for i in range(len(hold)))
            p = ("Quyidagi hujjatga qo'shimcha matn yoz: jami taxminan %d so'z, bo'limlar bo'yicha yangi abzatslar (mavjudlarini takrorlama, mazmunni chuqurlashtir, "
                 "misol va izohlar qo'sh). Bo'limlar (indeks) va mavjud abzatslar boshi:\n%s\n%s%s"
                 "JSON: {\"add\":[{\"i\":0,\"p\":[\"yangi abzats\"]}]} (i — bo'lim indeksi)." % (need, outline, LANG_TXT.get(v.get("lang", "uz"), LANG_TXT["uz"]), COMMON))
            try:
                d = _call(p, min(7000, 800 + need * 3), temperature=0.5)
            except Exception:  # noqa: BLE001
                log.warning("Bet to'ldirish xatosi", exc_info=True)
                return blob
            added = 0
            for x in _list(d.get("add")):
                try:
                    i = int(x.get("i"))
                except (TypeError, ValueError, AttributeError):
                    continue
                if 0 <= i < len(hold):
                    for t in _list(x.get("p")):
                        if _str(t):
                            hold[i].append(_str(t))
                            added += 1
            if not added:
                return blob
        else:
            cut = int((got - want) * wpp * 0.9)
            while cut > 0:
                cand = [h for h in hold if len(h) > 1]
                if not cand:
                    break
                h = max(cand, key=lambda x: sum(len(t.split()) for t in x))
                cut -= len(h.pop().split())
        blob = mk(data, v)
        got = _count_pages(blob)
        if got is None:
            return blob
    # oxirgi urinish: ortiqcha bo'lsa bittalab olib tashlaymiz
    for _ in range(12):
        if got <= want:
            break
        cand = [h for h in hold if len(h) > 1]
        if not cand:
            break
        max(cand, key=lambda x: sum(len(t.split()) for t in x)).pop()
        blob = mk(data, v)
        got = _count_pages(blob)
        if got is None:
            break
    return blob


# ------------------------------------------------------------------ 8-13 g'oyalar
@_sec("sorov", 4500)
def _p_sorov(v):
    kim = {"oquvchi": "o'quvchilar", "otaona": "ota-onalar", "oqituvchi": "o'qituvchilar"}[v["tur"]]
    return ("%s-sinf %s uchun SO'ROVNOMA (anketa) tuz. Mavzu: %s.\n"
            "Bo'limlar: Anketa (kirish matni, 10-12 ta savol: yopiq savollar variantlari bilan 'li' ro'yxatida, 2 ta ochiq savol; anonimlik haqida eslatma); "
            "Natijalarni qayd qilish jadvali (savol | variantlar bo'yicha javoblar soni, bo'sh katakli jadval); Natijani tahlil qilish yo'riqnomasi "
            "(foiz hisoblash, xulosa yozish, qaror qabul qilish); Xulosa yozish namunasi." % (v["sinf"], kim, v["topic"]))


@_sec("tarbiya", 4000)
def _p_tarbiya(v):
    mv = {"tel": "Bolaning telefon va ekran vaqtini boshqarish", "dars": "Bolada dars qilish odatini shakllantirish",
          "osmir": "O'smir bola bilan muloqot qilish", "stress": "Imtihon oldidan bolaning stressini kamaytirish",
          "kitob": "Bolada kitob o'qishga qiziqish uyg'otish"}.get(v["mavzu"], v["mavzu"])
    return ("Ota-onalar uchun qisqa amaliy qo'llanma: %s. Farzand %s-sinfda.\n"
            "Bo'limlar: Muammoning mohiyati (2-3 gap); Nima uchun bunday bo'ladi; 7-8 ta aniq amaliy maslahat ('qilish kerak' va 'qilmaslik kerak'); "
            "Uyda sinab ko'riladigan 3 ta mashq yoki qoida; Qachon mutaxassisga (psixolog, o'qituvchi) murojaat qilish kerak. "
            "Mehribon, hurmatli ohang, ilmiy asosli, soddalashtirilgan." % (mv, v["sinf"]))


@_sec("hujjat", 2500, 0.2)
def _p_hujjat(v):
    tur = {"ruxsat": "dars qoldirish uchun ruxsat so'rab maktab direktoriga ariza", "tushun": "dars qoldirgan o'quvchi uchun tushuntirish xati",
           "otish": "boshqa sinfga yoki maktabga o'tish uchun ariza", "rozilik": "o'quvchining maktab tadbiri yoki sayohatida qatnashishiga ota-ona rozilik xati",
           "malumot": "o'quv joyidan ma'lumotnoma berish haqida ariza"}.get(v["tur"], v["tur"])
    return ("O'zbekiston maktabi uchun rasmiy hujjat yoz: %s.\nBerilgan ma'lumot: %s\n"
            "Hujjat to'g'ri rasmiy shaklda: yuqori o'ng burchakda kimga va kimdan ('Maktab direktori ________ ga'), hujjat nomi o'rtada, matn, "
            "sana va imzo uchun joy. Berilmagan ism, sana, raqam va faktlarni uydirma: o'rniga ____ qoldir. Qisqa va aniq. "
            "Bo'limlar: bitta bo'lim, 'p' ro'yxatida hujjatning har bir qatori/abzatsi tartib bilan." % (v["tur"], v["topic"]))


def gen_sinftest(v):
    d = gen_mavzutest(dict(v, fmt="bot"))
    d["meta"] = {"fan": v.get("fan"), "sinf": v.get("sinf"), "topic": v.get("topic")}
    return d


def gen_hisobot(v):
    import maktab_db
    days = int(v.get("davr") or 7)
    rows = maktab_db.history(int(v.get("_uid") or 0), days)
    if not rows:
        raise ValueError("Bu davrda botda yechilgan test topilmadi. Avval «🧪 Mavzu testlari» da «Botda yechish» orqali test yeching.")
    by = {}
    for ts, fan, topic, ok, tot in rows:
        k = (fan, topic)
        a = by.setdefault(k, [0, 0, 0])
        a[0] += 1
        a[1] += ok
        a[2] += tot
    items = [(SCH_SUBJ.get(f, f) or "—", t, n, ok, tot, round(ok * 100 / max(1, tot))) for (f, t), (n, ok, tot) in by.items()]
    return {"days": days, "items": items, "n": len(rows), "ok": sum(r[3] for r in rows), "tot": sum(r[4] for r in rows)}


def doc_hisobot(d, v):
    from docx.shared import Pt
    doc = _new_doc()
    doc.styles["Normal"].font.size = Pt(12)
    pr = round(d["ok"] * 100 / max(1, d["tot"]))
    _title(doc, "Natijalar hisoboti (oxirgi %d kun)" % d["days"], 15)
    _para(doc, "Yechilgan testlar: %d. To'g'ri javoblar: %d / %d (%d%%)." % (d["n"], d["ok"], d["tot"], pr), indent=False)
    _head(doc, "Fan va mavzular bo'yicha")
    _table(doc, ["Fan", "Mavzu", "Testlar", "To'g'ri", "Foiz"],
           [[f, t, str(n), "%d / %d" % (ok, tot), "%d%%" % p] for f, t, n, ok, tot, p in sorted(d["items"], key=lambda x: -x[5])], size=10.5)
    strong = [x for x in d["items"] if x[5] >= 80]
    weak = [x for x in d["items"] if x[5] < 60]
    mid = [x for x in d["items"] if 60 <= x[5] < 80]
    doc.add_paragraph()
    if strong:
        _head(doc, "Kuchli tomonlari")
        _items(doc, ["%s: %s (%d%%)" % (x[0], x[1], x[5]) for x in strong], numbered=False)
    if mid:
        _head(doc, "Yaxshi, lekin mustahkamlash kerak")
        _items(doc, ["%s: %s (%d%%)" % (x[0], x[1], x[5]) for x in mid], numbered=False)
    if weak:
        _head(doc, "Takrorlash kerak")
        _items(doc, ["%s: %s (%d%%) — mavzuni darslikdan qayta o'qib, yana test yeching" % (x[0], x[1], x[5]) for x in weak], numbered=False)
    _head(doc, "Tavsiya")
    _para(doc, "Haftada kamida 3 marta 15–20 daqiqa test yechish natijani tezda oshiradi. Avval zaif mavzularni takrorlang, so'ng yangi mavzuga o'ting.",
          indent=False)
    return _save(doc, "Natijalar hisoboti")



KT_WEEKS = {"1": 8, "2": 8, "3": 10, "4": 8}
KT_TYPES = "Yangi bilim, Mustahkamlash, Takrorlash, Amaliy ish, Nazorat ishi, Test, Seminar, Ijodiy ish"


def gen_kalendar_m(v):
    soat = int(v["soat"])
    qs = list(KT_WEEKS) if v["davr"] == "all" else [v["davr"]]
    rows = []
    for q in qs:
        n = KT_WEEKS[q] * soat
        prev = "; ".join(r[1][:40] for r in rows[-6:])
        p = ("%s uchun KALENDAR-TEMATIK REJA tuz: %s-chorak, jami %d ta dars (har dars 1 soat). Haftada %d soat. %s\n"
             "Mavzular O'zbekiston umumta'lim maktablari dasturiga mos, mantiqiy ketma-ketlikda, har bo'lim oxirida takrorlash/nazorat ishi. "
             "Har dars: 'm' (mavzu nomi), 't' (dars turi: %s).%s\n%s%s"
             "JSON: {\"r\":[{\"m\":\"mavzu\",\"t\":\"dars turi\"}]} — aynan %d ta qator."
             % (_sch_ctx(v), q, n, soat, "Oldingi chorak oxiri: " + prev if prev else "", KT_TYPES, "", LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON, n))
        d = _call(p, min(7000, 800 + n * 60), temperature=0.3)
        got = [(_str(x.get("m")), _str(x.get("t"), "Yangi bilim")) for x in _list(d.get("r")) if isinstance(x, dict) and _str(x.get("m"))]
        if len(got) < int(n * 0.7):
            raise ValueError("Reja to'liq tuzilmadi (%d/%d)" % (len(got), n))
        got = (got + [("Takrorlash", "Takrorlash")] * n)[:n]
        for m, t in got:
            rows.append((q, m, t))
    return {"rows": rows}


def doc_kalendar_m(d, v):
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm, Pt
    doc = _new_doc()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = Cm(29.7), Cm(21.0)
    sec.left_margin = sec.right_margin = Cm(1.5)
    sec.top_margin = sec.bottom_margin = Cm(1.5)
    doc.styles["Normal"].font.size = Pt(11)
    _title(doc, "Kalendar-tematik reja", 15)
    _note(doc, "%s. Haftada %s soat. Tasdiqlayman: ____________   Sana: ____________" % (_sch_ctx(v), v["soat"]))
    by = {}
    for q, m, t in d["rows"]:
        by.setdefault(q, []).append((m, t))
    no = 0
    for q, items in by.items():
        _head(doc, "%s-chorak" % q)
        rows = []
        for m, t in items:
            no += 1
            rows.append([str(no), m, "1", t, "", ""])
        _table(doc, ["№", "Mavzu", "Soat", "Dars turi", "Sana", "Izoh"], rows, widths_cm=[1.2, 11.0, 1.5, 4.0, 3.0, 4.5], size=10)
        doc.add_paragraph()
    _note(doc, "Reja tizim yordamchi sifatida tuzilgan: amaldagi o'quv dasturi va soatlar taqsimotiga moslab tekshiring.")
    return _save(doc, "Kalendar tematik reja")


HUJJATR_TUR = {
    "ariza": "ARIZA (rasmiy ariza: kimga, kimdan, 'ARIZA' sarlavhasi, iltimos matni, ilova bo'lsa ro'yxati, sana va imzo)",
    "tushuntirish": "TUSHUNTIRISH XATI (kimga, kimdan, sarlavha, sodir bo'lgan voqea va sabablar, sana va imzo)",
    "malumotnoma": "MA'LUMOTNOMA (tashkilot nomi, 'MA'LUMOTNOMA', kimga berilgani, nima haqida tasdiqlanishi, qayerga taqdim etilishi, rahbar imzosi va muhr joyi)",
    "ishonchnoma": "ISHONCHNOMA (ishonch bildiruvchi va ishonchli shaxs ma'lumotlari, vakolatlar ro'yxati, amal qilish muddati, sana va imzo)",
    "tavsifnoma": "TAVSIFNOMA (shaxs ma'lumotlari, faoliyati, shaxsiy fazilatlari, tavsiya; rasmiy uslubda, imzo va sana)",
    "xat": "XIZMAT XATI (rekvizitlar, kimga, mavzu, murojaat matni, hurmat bilan, imzo)",
}


def gen_hujjat_r(v):
    p = ("Rasmiy hujjat yoz: %s. O'zbekiston davlat idoralari va tashkilotlari hujjat shakliga mos.\n"
         "Foydalanuvchi ma'lumoti: %s\n"
         "Berilmagan ma'lumotni (ism, sana, raqam, manzil) uydirma, o'rniga ________ qoldir. Qisqa va rasmiy uslub. %s%s"
         "JSON: {\"head\":[\"o'ng yuqori burchak satrlari: Kimga..., Kimdan...\"],\"title\":\"ARIZA\",\"body\":[\"abzats\"],"
         "\"extra\":[\"Ilova: ... kabi qo'shimcha satrlar\"],\"tail\":[\"Sana: ____\",\"Imzo: ____\"]}"
         % (HUJJATR_TUR[v["tur"]], v["topic"], LANG_TXT.get(v["lang"], LANG_TXT["uz"]), COMMON))
    d = _call(p, 2500, temperature=0.2)
    if not _list(d.get("body")):
        raise ValueError("Hujjat bo'sh chiqdi")
    L = lambda k: [_str(x) for x in _list(d.get(k)) if _str(x)]
    return {"head": L("head"), "title": _str(d.get("title"), SERVICES["hujjat_r"]["title"]).upper(), "body": L("body"), "extra": L("extra"), "tail": L("tail")}


def doc_hujjat_r(d, v):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt
    doc = _new_doc()
    doc.styles["Normal"].font.size = Pt(14)

    def line(t, align, bold=False, indent=False, after=6):
        p = doc.add_paragraph()
        p.alignment = align
        p.paragraph_format.space_after = Pt(after)
        p.paragraph_format.line_spacing = 1.15
        if indent:
            p.paragraph_format.first_line_indent = Cm(1.25)
        r = p.add_run(t)
        r.bold = bold
        return p
    for t in d["head"]:
        p = line(t, WD_ALIGN_PARAGRAPH.LEFT, after=0)
        p.paragraph_format.left_indent = Cm(8.5)
    doc.add_paragraph()
    line(d["title"], WD_ALIGN_PARAGRAPH.CENTER, True, after=12)
    for t in d["body"]:
        line(t, WD_ALIGN_PARAGRAPH.JUSTIFY, indent=True, after=6)
    for t in d["extra"]:
        line(t, WD_ALIGN_PARAGRAPH.LEFT, after=2)
    doc.add_paragraph()
    for t in d["tail"]:
        line(t, WD_ALIGN_PARAGRAPH.LEFT, after=2)
    return _save(doc, d["title"])


GEN = {"insho": (gen_insho, doc_insho), "asar": (gen_asar, doc_asar), "english": (gen_english, doc_english),
       "kalendar": (gen_kalendar, doc_kalendar), "maruza": (gen_maruza, doc_maruza), "dastur": (gen_dastur, doc_dastur),
       "amaliy": (gen_amaliy, doc_amaliy), "tezis": (gen_tezis, doc_tezis), "annot": (gen_annot, doc_annot), "unik": (gen_unik, doc_unik), "tarjima": (gen_tarjima, doc_tarjima),
       "dtm": (gen_dtm, doc_dtm), "dtmblok": (gen_blok, doc_dtm), "excel": (gen_excel, doc_excel), "chizma": (gen_chizma, doc_chizma), "sxema": (gen_sxema, doc_sxema), "kitob": (gen_kitob, doc_kitob),
       "uyvazifa": (gen_uyvazifa, doc_uyvazifa), "xulosa": (gen_xulosa, doc_xulosa), "olimp": (gen_olimp, doc_olimp)}
for _k in ("dars", "nazorat", "ochiqdars", "yigilish", "sinfhujjat", "attestatsiya", "otatushun", "ingtekshir"):
    GEN[_k] = (_gen_sec_wrap(_k), doc_sec)
for _k in ("sorov", "tarbiya", "hujjat"):
    GEN[_k] = (_gen_sec_wrap(_k), doc_sec)
GEN.update({"sinftest": (gen_sinftest, doc_mavzutest), "hisobot": (gen_hisobot, doc_hisobot)})
GEN.update({"didakt": (gen_didakt, doc_didakt), "javobvaraq": (gen_javobvaraq, doc_javobvaraq), "tekshir": (gen_tekshir, doc_tekshir), "jurnal": (gen_jurnal, doc_jurnal)})
GEN.update({"kalendar_m": (gen_kalendar_m, doc_kalendar_m), "hujjat_r": (gen_hujjat_r, doc_hujjat_r), "mavzutest": (gen_mavzutest, doc_mavzutest), "otatest": (gen_otatest, doc_otatest), "referat_m": (_gen_sec_wrap("referat_m"), doc_referat_m),
            "taqdimot_m": (gen_taqdimot_m, doc_taqdimot_m), "krossvord": (gen_krossvord, doc_krossvord),
            "geometriya": (lambda v: gen_uyvazifa(dict(v, fan="gm")), doc_uyvazifa)})


def build(key, v):
    """(docx bayt, fayl nomi). Barcha matn uz-lotin/ru/uzc/uzn tilida."""
    blob, name, _data = build_ex(key, v)
    return blob, name


def _dash(x):
    x = str(x or "").strip()
    return "" if x in ("-", "—", "–", ".") else x


def _split_rows(text, keys):
    out = []
    for ln in str(text or "").split("\n"):
        ln = ln.strip()
        if not ln or ln in ("-", "—", "–"):
            continue
        parts = [x.strip() for x in ln.split("|")]
        out.append({k: (parts[i] if i < len(parts) else "") for i, k in enumerate(keys)})
    return out


def gen_botdoc(key):
    real = key[2:]

    def gen(v):
        import doc_forms
        spec = _BOT_DOCS[real][3]
        d = {}
        for f, _pr, _mn, _mx, kind in spec:
            raw = v.get(f, "")
            if isinstance(kind, tuple):
                d[f] = raw
            elif kind == "s":
                d[f] = _dash(raw)
            elif kind == "aloqa":
                txt = _dash(raw)
                em = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", txt)
                d["email"] = em.group(0) if em else ""
                tel = txt.replace(em.group(0), "") if em else txt
                d["tel"] = tel.strip(" ,;")
            elif kind == "list":
                t = _dash(raw)
                d[f] = [x.strip() for x in re.split(r"[\n,;]", t) if x.strip()] if t else []
            elif kind.startswith("rows:"):
                d[f] = _split_rows(raw, kind[5:].split(","))
        if real == "ariza":
            t = d["tur"]
            parts = [x.strip() for x in str(v.get("tafsilot", "")).split("|")]
            g = lambda i: parts[i] if i < len(parts) else ""
            if t == "ishga":
                d["lavozim"], d["sabab"] = g(0), g(1)
            elif t == "tatil":
                d["dan"], d["gacha"], d["sabab"] = g(0), g(1), g(2)
            elif t == "ketish":
                d["dan"], d["sabab"] = g(0), g(1)
            elif t == "akademik":
                d["dan"], d["gacha"], d["sabab"] = g(0), g(1), g(2)
            elif t == "moddiy":
                d["sabab"] = str(v.get("tafsilot", "")).strip()
            else:
                d["matn"] = str(v.get("tafsilot", "")).strip()
        try:
            parsed = doc_forms.parse(real, json.dumps(d, ensure_ascii=False))
        except ValueError as exc:
            raise DocInputError(str(exc))
        return {"d": parsed}
    return gen


def mk_botdoc(key):
    real = key[2:]

    def mk(data, v):
        import doc_forms
        doc = doc_forms.BUILD[real](data["d"], None)
        return _save(doc, data["d"].get("_title", ""))
    return mk


for _k in BOT_DOC_KEYS:
    GEN[_k] = (gen_botdoc(_k), mk_botdoc(_k))
GEN["perevod"] = (lambda v: {}, lambda d, v: b"")


def build_ex(key, v):
    """(docx bayt, fayl nomi, tayyor ma'lumot)."""
    gen, mk = GEN[key]
    v = dict(v)
    v.setdefault("lang", "uz")
    if key == "geometriya":
        v["fan"] = "gm"
    data = gen(v)
    lang = v.get("lang", "uz")
    if key in ("english", "dtm", "dtmblok", "mavzutest", "otatest", "krossvord", "ingtekshir", "sinftest"):
        data = _walk(data, _norm)
    elif key in ("tarjima",):
        data = _walk(data, _norm)
    elif lang in ("uzc", "uzn"):
        try:
            import uzscript
            data = _walk(data, lambda s: uzscript.convert(_norm(s), lang))
        except Exception:  # noqa: BLE001
            log.warning("Skript o'tkazish xatosi", exc_info=True)
    else:
        data = _walk(data, _norm)
    if key == "sinftest" or (v.get("fmt") == "bot" and key in ("mavzutest", "otatest")):
        return None, None, data          # fayl kerak emas: test botning o'zida yechiladi
    if key in ("insho", "maruza", "referat_m"):
        try:
            blob = _fit_pages(key, v, data, mk, int(v.get("pages") or 3), 1 if key == "referat_m" else 0)
        except Exception:  # noqa: BLE001
            log.warning("Betni moslab bo'lmadi", exc_info=True)
            blob = mk(data, v)
    else:
        blob = mk(data, v)
    as_pdf = bool(SERVICES[key].get("pdf_ok") and v.get("fmt") == "pdf")
    if as_pdf:
        blob = _to_pdf(blob)
    base = v.get("topic") or SCH_SUBJ.get(v.get("fan") or "", v.get("fan")) or SERVICES[key]["title"]
    if key in BOT_DOC_KEYS and isinstance(data, dict):
        base = re.sub(r"^[^-]*-\s*", "", str(data["d"].get("_title") or "")) or base
    if key == "uyvazifa" and isinstance(data, dict):
        base = data.get("title") or base
    if key in ("unik", "tarjima"):
        base = "matn"
    if key == "chizma" and isinstance(data, dict):
        base = data.get("title") or "detal"
    if key in ("tekshir", "javobvaraq", "jurnal"):
        base = ("%s-sinf" % v["sinf"]) if v.get("sinf") else "tayyor"
    if key == "kitob":
        return blob, "Kompyuter_savodxonligi.pdf", data
    if key == "dtmblok":
        base = "%s_%s" % (SUBJ.get(v.get("fan1"), ""), SUBJ.get(v.get("fan2"), ""))
    name = re.sub(r"[^\w\-]+", "_", "%s_%s" % (SERVICES[key]["title"], base), flags=re.U)[:60].strip("_") or key
    if key == "tarjima" and v.get("_name"):
        stem = re.sub(r"[^\w\-]+", "_", re.sub(r"\.docx$", "", v["_name"], flags=re.I), flags=re.U)[:70].strip("_")
        name = "Tarjima_" + (stem or "hujjat")
    return blob, name + (".pdf" if as_pdf else ".xlsx" if key == "excel" else SERVICES[key].get("ext", ".docx")), data


# ------------------------------------------------------------------ suhbat
def _ikb(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in row] for row in rows])


def _steps(key):
    return SERVICES[key]["steps"]


def _prompt(st):
    step = _steps(st["svc"])[st["i"]]
    if step[0] == "t":
        return step[2] + "\n\nBekor qilish: /cancel", None
    if step[0] == "p":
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


_FNAMES = {"fio": "F.I.Sh.", "maqsad": "Maqsad", "aloqa": "Aloqa", "manzil": "Manzil", "tugilgan": "Tug'ilgan sana", "haqida": "O'zi haqida",
           "work": "Ish tajribasi", "edu": "Ta'lim", "skills": "Ko'nikmalar", "langs": "Tillar", "extra": "Qo'shimcha",
           "kimga_lavozim": "Kimga", "kimga_fio": "Rahbar", "kimdan_fio": "Kimdan", "kimdan_info": "Lavozimi/guruhi", "tel": "Telefon",
           "tafsilot": "Tafsilot", "sana": "Sana", "joy": "Joyi", "millat": "Millati", "ota": "Otasi", "ona": "Onasi", "oila": "Oila",
           "qoshimcha": "Qo'shimcha", "kimga": "Kimga", "nega": "Nima uchun", "tajriba": "Tajriba", "kuchli": "Kuchli tomonlari",
           "info": "Lavozimi/guruhi", "voqea": "Nima bo'ldi", "sabab": "Sababi", "chora": "Chora", "yil": "Tug'ilgan yili", "muddat": "Muddati",
           "sifat": "Sifatlari", "yutuq": "Yutuqlari", "imzo": "Imzo qo'yuvchi", "fio_info": "Qo'shimcha", "vakil": "Ishonchli shaxs",
           "vakil_info": "Ishonchli shaxs haqida", "vakolat": "Vakolat"}


def _summary(st):
    key, v = st["svc"], st["v"]
    s = SERVICES[key]
    lines = ["%s <b>%s</b>" % (s["label"].split(" ")[0], s["title"]), ""]
    names = {"topic": "Mavzu", "uslub": "Uslub", "to": "Tarjima tili", "fan": "Fan", "sinf": "Sinf", "pages": "Hajm (bet)", "soat": "Soat", "n": "Soni",
             "daraja": "Daraja", "fan1": "1-fan", "fan2": "2-fan", "level": "Qiyinlik", "vars": "Variantlar", "tur": "Hujjat turi", "fmt": "Fayl turi"}
    lv = {"oddiy": "oddiy", "dtm": "DTM darajasi", "qiyin": "qiyin", "maktab": "maktab", "tuman": "tuman/shahar", "respublika": "viloyat/respublika", "orta": "o'rta", "docx": "Word", "pdf": "PDF", "bot": "Botda yechish"}
    for k, val in v.items():
        if k.startswith("_"):
            continue
        if k == "lang":
            lines.append("Til: %s" % ({"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский"}.get(val) or LANGS.get(val, val)))
        elif k in ("fan", "fan1", "fan2") and val in SCH_SUBJ:
            lines.append("%s: %s" % (names[k], SCH_SUBJ[val]))
        elif k == "level":
            lines.append("%s: %s" % (names[k], lv.get(val, val)))
        elif k == "to":
            lines.append("Tarjima tili: %s" % {"uz": "🇺🇿 O'zbekcha (lotin)", "uzn": "🇺🇿 Yangi alifbo", "uzc": "🇺🇿 Ўзбекча (кирилл)",
                                               "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}.get(val, val))
        elif k == "uslub":
            lines.append("Uslub: %s" % {"oddiy": "oddiy", "ilmiy": "ilmiy", "sodda": "soddaroq"}.get(val, val))
        else:
            sv = lv.get(str(val), str(val)) if k == "fmt" else str(val)
            if len(sv) > 300:
                sv = sv[:300] + "… (jami %d belgi)" % len(sv)
            lines.append("%s: %s" % (names.get(k) or _FNAMES.get(k, k), html.escape(sv)))
    if key == "tekshir":
        lines.append("Rasmlar: %d ta" % len(v.get("_imgs") or []))
    if key == "tarjima":
        lines.append("Hajmi: taxminan %d varoq" % _tr_pages(v))
    return "\n".join(lines)


# ------------------------------------------------------------------ botda test yechish
QUIZ_TTL = 24 * 3600


def _quiz_store(context, uid, data):
    import time
    items = []
    for sec in data.get("sections", []):
        for q in sec.get("qs", []):
            items.append({"s": q["s"], "o": q["o"], "a": q["a"], "sec": sec.get("name") or "", "ball": sec.get("ball")})
    if not items:
        return 0
    store = context.application.bot_data.setdefault("xz_quiz", {})
    now = time.time()
    for k in [k for k, x in store.items() if now - x["ts"] > QUIZ_TTL]:
        store.pop(k, None)
    store[uid] = {"items": items, "i": 0, "ans": [], "ts": now, "mode": data.get("mode"), "meta": data.get("meta") or {}, "class": data.get("class")}
    return len(items)


def _quiz_text(qz, feedback=None):
    it = qz["items"][qz["i"]]
    head = "📝 <b>Savol %d / %d</b>" % (qz["i"] + 1, len(qz["items"]))
    if it["sec"]:
        head += "  •  <i>%s</i>" % html.escape(it["sec"])
    lines = [head, "", html.escape(it["s"]), ""]
    for j, o in enumerate(it["o"]):
        mark = ""
        if feedback is not None:
            if j == it["a"]:
                mark = " ✅"
            elif j == feedback:
                mark = " ❌"
        lines.append("<b>%s)</b> %s%s" % (LET[j], html.escape(o), mark))
    return "\n".join(lines)


def _quiz_result(qz):
    items, ans = qz["items"], qz["ans"]
    ok = sum(1 for it, a in zip(items, ans) if a == it["a"])
    total = len(items)
    lines = ["🏁 <b>Test tugadi</b>", "", "To'g'ri javoblar: <b>%d / %d</b> (%d%%)" % (ok, total, round(ok * 100 / max(1, total)))]
    if qz.get("mode") == "blok":
        ball = sum(it["ball"] or 0 for it, a in zip(items, ans) if a == it["a"])
        mx = sum(it["ball"] or 0 for it in items)
        lines.append("To'plangan ball: <b>%.1f / %.1f</b>" % (ball, mx))
    lines += ["", "<b>Javoblaringiz:</b>"]
    for i, (it, a) in enumerate(zip(items, ans), 1):
        lines.append("%d %s%s" % (i, LET[a] if a is not None else "—", "✅" if a == it["a"] else "❌"))
    return "\n".join(lines)


async def _quiz_cb(update, context, arg):
    q = update.callback_query
    uid = update.effective_user.id
    qz = (context.application.bot_data.get("xz_quiz") or {}).get(uid)
    if not qz:
        try:
            await q.message.reply_text("Test vaqti tugagan. Testni qaytadan buyurtma qiling.")
        except Exception:  # noqa: BLE001
            pass
        return
    if arg == "go":
        qz["i"], qz["ans"] = 0, []
    elif arg in ("A", "B", "C", "D"):
        if len(qz["ans"]) != qz["i"]:          # shu savolga javob berilgan (ikki marta bosish)
            return
        qz["ans"].append(LET.index(arg))
        kb = _ikb([[("Keyingisi ▶️" if qz["i"] + 1 < len(qz["items"]) else "🏁 Natijani ko'rish", "xz:q:next")]])
        await q.message.edit_text(_quiz_text(qz, LET.index(arg)), reply_markup=kb, parse_mode=ParseMode.HTML)
        return
    elif arg == "next":
        if len(qz["ans"]) != qz["i"] + 1:
            return
        qz["i"] += 1
    elif arg == "stop":
        while len(qz["ans"]) < len(qz["items"]):
            qz["ans"].append(None)
        qz["i"] = len(qz["items"])
    else:
        return
    if qz["i"] >= len(qz["items"]):
        res = _quiz_result(qz)
        (context.application.bot_data.get("xz_quiz") or {}).pop(uid, None)
        ok_n = sum(1 for it, a in zip(qz["items"], qz["ans"]) if a == it["a"])
        try:
            import maktab_db
            m = qz.get("meta") or {}
            maktab_db.rec_result(uid, m.get("fan") or "", m.get("topic") or (qz["items"][0]["sec"] if qz["items"] else ""), ok_n, len(qz["items"]))
            if qz.get("class"):
                nm = update.effective_user.full_name or update.effective_user.username or str(uid)
                maktab_db.class_add(qz["class"], uid, nm, ok_n, len(qz["items"]))
                res += "\n\n📨 Natijangiz o'qituvchiga yuborildi."
                ct = maktab_db.class_get(qz["class"])
                if ct:
                    try:
                        await context.bot.send_message(ct["owner"], "📊 <b>%s</b>: %d / %d (%s)" % (html.escape(nm), ok_n, len(qz["items"]), html.escape(ct["title"][:40])),
                                                       parse_mode=ParseMode.HTML)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            log.warning("Natija yozilmadi", exc_info=True)
        await q.message.edit_text(res, parse_mode=ParseMode.HTML)
        return
    kb = _ikb([[("A", "xz:q:A"), ("B", "xz:q:B"), ("C", "xz:q:C"), ("D", "xz:q:D")], [("⏹ Tugatish", "xz:q:stop")]])
    await q.message.edit_text(_quiz_text(qz), reply_markup=kb, parse_mode=ParseMode.HTML)


# ------------------------------------------------------------------ sinf testi (havola orqali)
async def _class_results(q, uid, code):
    import maktab_db
    ct = maktab_db.class_get(code)
    if not ct or ct["owner"] != uid:
        await q.message.reply_text("Bu test sizniki emas yoki topilmadi.")
        return
    rows = maktab_db.class_results(code)
    if not rows:
        await q.message.reply_text("Hali hech kim yechmagan. Havolani sinfga yuboring.")
        return
    tot = rows[0][2]
    lines = ["📊 <b>%s</b>" % html.escape(ct["title"]), "Yechganlar: %d" % len(rows), ""]
    for i, (nm, ok, t) in enumerate(rows, 1):
        lines.append("%d. %s — <b>%d / %d</b> (%d%%)" % (i, html.escape(nm), ok, t, round(ok * 100 / max(1, t))))
    avg = sum(r[1] for r in rows) / len(rows)
    lines += ["", "O'rtacha: <b>%.1f / %d</b>" % (avg, tot)]
    await q.message.reply_text("\n".join(lines)[:4000], parse_mode=ParseMode.HTML)


async def class_start(update, context, code, set_role=None):
    """t.me/bot?start=sinf_KOD — o'quvchi sinf testini boshlaydi."""
    import maktab_db
    msg = update.message
    uid = update.effective_user.id
    ct = maktab_db.class_get(code)
    if not ct:
        await msg.reply_text("❌ Test topilmadi yoki o'chirilgan. O'qituvchidan yangi havola so'rang.")
        return False
    if set_role:
        set_role()
    if maktab_db.class_done(code, uid) and uid != ct["owner"]:
        await msg.reply_text("Siz bu testni allaqachon yechgansiz. Natijangiz o'qituvchiga yuborilgan.")
        return True
    data = {"sections": [{"name": ct["topic"][:80], "ball": None, "qs": ct["qs"]}], "mode": "mashq",
            "meta": {"fan": ct["fan"], "sinf": ct["sinf"], "topic": ct["topic"]}, "class": code if uid != ct["owner"] else None}
    n = _quiz_store(context, uid, data)
    await msg.reply_text(
        "📝 <b>%s</b>\n%d ta savol. Har savolga A/B/C/D tugmasi bilan javob bering. Natija o'qituvchiga yuboriladi.\nBoshlash 👇" % (html.escape(ct["title"]), n),
        reply_markup=_ikb([[("▶️ Testni boshlash", "xz:q:go")]]), parse_mode=ParseMode.HTML)
    return True


# ------------------------------------------------------------------ blok test: javoblarni botda tekshirish
BLK_TTL = 14 * 24 * 3600


def _blk_db():
    import sqlite3
    import config
    os.makedirs(config.DATA_DIR, exist_ok=True)
    con = sqlite3.connect(os.path.join(config.DATA_DIR, "blok_kalit.db"), timeout=20)
    con.execute("CREATE TABLE IF NOT EXISTS k(uid INTEGER PRIMARY KEY, ts REAL, data TEXT, done INTEGER DEFAULT 0)")
    return con


def _blk_save(uid, data):
    import time
    secs = [{"name": sc["name"], "ball": sc.get("ball") or 0, "key": "".join(LET[q["a"]] for q in sc["qs"])} for sc in data["sections"]]
    con = _blk_db()
    try:
        con.execute("DELETE FROM k WHERE ts<?", (time.time() - BLK_TTL,))
        con.execute("INSERT OR REPLACE INTO k(uid,ts,data,done) VALUES(?,?,?,0)", (uid, time.time(), json.dumps(secs, ensure_ascii=False)))
        con.commit()
    finally:
        con.close()
    return sum(len(x["key"]) for x in secs)


def _blk_load(uid):
    con = _blk_db()
    try:
        r = con.execute("SELECT data,done FROM k WHERE uid=?", (uid,)).fetchone()
    finally:
        con.close()
    return (json.loads(r[0]), bool(r[1])) if r else (None, False)


def _blk_done(uid):
    con = _blk_db()
    try:
        con.execute("UPDATE k SET done=1 WHERE uid=?", (uid,))
        con.commit()
    finally:
        con.close()


_CYR = str.maketrans({"А": "A", "В": "B", "С": "C", "Д": "D", "а": "a", "в": "b", "с": "c", "д": "d", "Ѕ": "S"})


def _parse_answers(text, total):
    """(javoblar ro'yxati [harf yoki None], xato matni). '1A 2B' yoki 'ABCD...' ('-' = o'tkazib yuborilgan)."""
    t = (text or "").translate(_CYR)
    pairs = re.findall(r"(\d{1,3})\s*[-.):=]*\s*([ABCDabcd\-\*])", t)
    ans = [None] * total
    if len(pairs) >= max(3, total // 2):
        for n, ch in pairs:
            n = int(n)
            if 1 <= n <= total:
                ans[n - 1] = ch.upper() if ch.upper() in "ABCD" else None
        return ans, None
    letters = re.sub(r"[^ABCDabcd\-\*]", "", t).upper()
    if len(letters) != total:
        return None, "%d ta javob topildi, kerak: %d ta." % (len(letters), total)
    return [c if c in "ABCD" else None for c in letters], None


def _blk_result(secs, ans):
    lines = ["🏁 <b>Blok test natijasi</b>", ""]
    pos, ok_all, ball_all, mx = 0, 0, 0.0, 0.0
    for sc in secs:
        n = len(sc["key"])
        ok = sum(1 for i in range(n) if ans[pos + i] == sc["key"][i])
        pos += n
        ok_all += ok
        ball_all += ok * sc["ball"]
        mx += n * sc["ball"]
        lines.append("%s: <b>%d / %d</b>" % (html.escape(sc["name"]), ok, n))
    lines += ["", "To'g'ri javoblar: <b>%d / %d</b>" % (ok_all, pos),
              "Ball: <b>%.1f / %.1f</b>" % (ball_all, mx), "",
              "<i>To'g'ri javoblar ko'rsatilmaydi. Zaif fanlaringizni qayta takrorlab, yangi blok test buyurtma qiling.</i>"]
    return "\n".join(lines)


async def _blk_answer(msg, context, uid):
    secs, done = _blk_load(uid)
    if not secs:
        context.user_data.pop("xz_ans", None)
        await msg.reply_text("Tekshiriladigan test topilmadi. Blok testni qaytadan buyurtma qiling.")
        return
    if done:
        context.user_data.pop("xz_ans", None)
        await msg.reply_text("Bu test allaqachon tekshirilgan. Yangi blok test buyurtma qiling.")
        return
    total = sum(len(x["key"]) for x in secs)
    ans, err = _parse_answers(msg.text or "", total)
    if err:
        await msg.reply_text("❌ %s\nJavoblarni <code>ABCDDBA...</code> (ketma-ket, %d ta harf) yoki <code>1A 2B 3C</code> ko'rinishida yozing. "
                             "Bilmagan savolga <code>-</code> qo'ying." % (err, total), parse_mode=ParseMode.HTML)
        return
    _blk_done(uid)
    context.user_data.pop("xz_ans", None)
    flat = "".join(x["key"] for x in secs)
    await msg.reply_text(_blk_result(secs, ans), parse_mode=ParseMode.HTML)


async def _read_doc(msg):
    """Word (.docx) yoki .txt fayldan matn o'qish (Tarjima uchun). (matn, varoq soni, asl fayl baytlari, fayl nomi)"""
    d = msg.document
    name = (d.file_name or "").lower()
    if d.file_size and d.file_size > 20 * 1024 * 1024:
        raise ValueError("Fayl juda katta (20 MB gacha).")
    if not name.endswith((".docx", ".txt")):
        raise ValueError("Faqat Word (.docx) yoki .txt fayl qabul qilinadi.")
    f = await d.get_file()
    raw = bytes(await f.download_as_bytearray())
    text = _extract_text(raw, name)
    if len(text.strip()) < 10:
        raise ValueError("Fayldan matn o'qib bo'lmadi.")
    pages = _docx_pages(raw) if name.endswith(".docx") else None
    est = -(-len(text) // CHARS_PER_PAGE)
    if len(text) > MAX_TR_CHARS or (pages or 0) > MAX_TR_PAGES:
        raise ValueError("Hujjat juda katta (taxminan %d varoq). 100 varoqgacha qismlarga bo'lib yuboring." % max(pages or 0, est))
    # Word bo'lmagan dasturlar sahifa sonini noto'g'ri yozishi mumkin: matn hajmidan ham hisoblab, kattasini olamiz
    pages = max(pages or 0, -(-len(text) // 2500))
    return text.strip(), pages, (raw if name.endswith(".docx") else None), (d.file_name or "")


def _docx_pages(raw):
    """Word faylining docProps/app.xml dagi sahifalar soni (bo'lmasa None)."""
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            xml = z.read("docProps/app.xml").decode("utf-8", "ignore")
        m = re.search(r"<Pages>(\d+)</Pages>", xml)
        return int(m.group(1)) if m and int(m.group(1)) > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _extract_text(raw, name):
    if name.endswith(".txt"):
        for enc in ("utf-8-sig", "cp1251"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "ignore")
    import docx
    doc = docx.Document(io.BytesIO(raw))
    lines = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            lines.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(x for x in lines if x.strip())


class Flow:
    def __init__(self, H):
        self.H = H

    def _price(self, st):
        return int(SERVICES[st["svc"]]["price"](st["v"]))

    async def start(self, update, context, key):
        s = SERVICES[key]
        if key == "perevod":
            context.user_data["pv"] = {"to": None}
            await update.effective_message.reply_text(
                "🌐 <b>Perevodchik</b> (bepul)\n\nQaysi tilga tarjima qilamiz? Manba tili o'zi aniqlanadi.",
                reply_markup=_ikb([[("🇺🇿 O'zbekcha (lotin)", "xz:pv:uz"), ("🇺🇿 Ўзбекча (кирилл)", "xz:pv:uzc")],
                                   [("🇷🇺 Русский", "xz:pv:ru"), ("🇬🇧 English", "xz:pv:en")]]),
                parse_mode=ParseMode.HTML)
            return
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
            context.user_data.pop("pv", None)
            await self.start(update, context, BY_LABEL[text])
            raise ApplicationHandlerStop
        pv = context.user_data.get("pv")
        if pv and pv.get("to") and msg and msg.text:
            if text.startswith("/") or text in self.H["labels"]():
                context.user_data.pop("pv", None)
                if text.split()[0].split("@")[0] == "/cancel":
                    await msg.reply_text("Perevodchik yopildi.", reply_markup=self.H["bottom_menu"]())
                    raise ApplicationHandlerStop
            else:
                await self._translate(msg, context, pv, text, update.effective_user.id)
                raise ApplicationHandlerStop
        if context.user_data.get("xz_ans") and msg and msg.text:
            if text.startswith("/") or text in self.H["labels"]():
                context.user_data.pop("xz_ans", None)
            else:
                await _blk_answer(msg, context, update.effective_user.id)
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
        if msg.document and step[0] == "t" and st["svc"] == "tarjima":
            try:
                text, pg, raw, fname = await _read_doc(msg)
                st["v"]["_pg"] = pg
                st["v"]["_raw"] = raw
                st["v"]["_name"] = fname
            except ValueError as exc:
                await msg.reply_text("❌ %s" % exc)
                raise ApplicationHandlerStop
        got_img = False
        if st["svc"] in ("chizma", "uyvazifa", "geometriya") and step[0] == "t" and msg and (
                msg.photo or (msg.document and (msg.document.mime_type or "").startswith("image/"))):
            try:
                if msg.photo:
                    f_ = await msg.photo[-1].get_file()
                else:
                    if msg.document.file_size and msg.document.file_size > 15 * 1024 * 1024:
                        raise ValueError("Rasm juda katta (15 MB gacha).")
                    f_ = await msg.document.get_file()
                st["v"]["_img"] = bytes(await f_.download_as_bytearray())
                got_img = True
            except Exception as exc:  # noqa: BLE001
                log.warning("Chizma rasmi olinmadi", exc_info=True)
                await msg.reply_text("❌ Rasmni olib bo'lmadi. %s" % (str(exc)[:80] if isinstance(exc, ValueError) else "Qayta yuboring."))
                raise ApplicationHandlerStop
            cap = (msg.caption or "").strip()
            default = ("Rasmdagi topshiriq bo'yicha uchinchi ko'rinishni chizing" if st["svc"] == "chizma"
                       else "Rasmdagi masalani yeching" if st["svc"] == "geometriya" else "Rasmdagi topshiriqni yeching")
            text = (cap + ". " + default) if cap and len(cap) < step[3] else (cap or default)
        elif st["svc"] in ("chizma", "uyvazifa", "geometriya"):
            st["v"].pop("_img", None)
        if step[0] == "p":
            imgs = st["v"].setdefault("_imgs", [])
            is_img = msg.photo or (msg.document and (msg.document.mime_type or "").startswith("image/"))
            if not is_img:
                await msg.reply_text("Rasm yuboring (foto yoki rasm fayli). Tugatgan bo'lsangiz «Tayyor» tugmasini bosing.")
                raise ApplicationHandlerStop
            if len(imgs) >= 30:
                await msg.reply_text("Eng ko'pi bilan 30 ta rasm. «Tayyor» tugmasini bosing.")
                raise ApplicationHandlerStop
            try:
                if msg.photo:
                    f_ = await msg.photo[-1].get_file()
                else:
                    if msg.document.file_size and msg.document.file_size > 15 * 1024 * 1024:
                        raise ValueError("Rasm juda katta (15 MB gacha).")
                    f_ = await msg.document.get_file()
                imgs.append(bytes(await f_.download_as_bytearray()))
            except Exception as exc:  # noqa: BLE001
                log.warning("Varaq rasmi olinmadi", exc_info=True)
                await msg.reply_text("❌ Rasmni olib bo'lmadi. %s" % (str(exc)[:80] if isinstance(exc, ValueError) else "Qayta yuboring."))
                raise ApplicationHandlerStop
            await msg.reply_text("📷 %d ta rasm qabul qilindi. Yana yuborishingiz yoki tugatishingiz mumkin." % len(imgs),
                                 reply_markup=_ikb([[("✅ Tayyor — tekshirish", "xz:pd")], [("❌ Bekor qilish", "xz:x")]]))
            raise ApplicationHandlerStop
        if step[0] != "t":
            await msg.reply_text("Yuqoridagi tugmalardan tanlang yoki /cancel bosing.")
            raise ApplicationHandlerStop
        if len(text) < step[3]:
            await msg.reply_text("Biroz to'liqroq yozing.")
            raise ApplicationHandlerStop
        if not msg.document:
            for k_ in ("_pg", "_raw", "_name"):
                st["v"].pop(k_, None)
        st["v"][step[1]] = text[:step[4]]
        await self._next(msg, st, context)
        raise ApplicationHandlerStop

    async def _translate(self, msg, context, pv, text, uid):
        import time
        hist = [t for t in pv.get("hits", []) if time.time() - t < 3600]
        if len(hist) >= 30:
            await msg.reply_text("Soatiga 30 ta tarjima mumkin. Birozdan keyin urinib ko'ring.")
            return
        wait = await msg.reply_text("⏳ Tarjima qilinmoqda...")
        try:
            out = await asyncio.wait_for(asyncio.to_thread(quick_translate, text, pv["to"]), timeout=120)
        except ValueError as exc:
            await wait.edit_text("❗️ %s" % exc)
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("Perevodchik xatosi", exc_info=True)
            try:
                import aikey
                why = aikey.friendly(exc)
            except Exception:  # noqa: BLE001
                why = "Qayta urinib ko'ring."
            await wait.edit_text("❌ Tarjima bo'lmadi. %s" % why)
            return
        hist.append(time.time())
        pv["hits"] = hist
        await wait.edit_text(out[:4000] + "\n\n— Yana matn yuboring yoki boshqa tugmani bosing. Tilni o'zgartirish: «%s»" % PEREV_LABEL)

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
        if act[1] == "pv":
            to = act[2] if len(act) > 2 else ""
            if to not in ("uz", "uzc", "ru", "en"):
                raise ApplicationHandlerStop
            context.user_data["pv"] = {"to": to}
            await q.message.edit_text("✅ Tarjima tili: <b>%s</b>\n\nEndi tarjima qilinadigan matnni yuboring (3 500 belgigacha). "
                                      "Chiqish: /cancel" % {"uz": "O'zbekcha (lotin)", "uzc": "Ўзбекча (кирилл)", "ru": "Русский", "en": "English"}[to],
                                      parse_mode=ParseMode.HTML)
            raise ApplicationHandlerStop
        if act[1] == "q":
            await _quiz_cb(update, context, act[2] if len(act) > 2 else "")
            raise ApplicationHandlerStop
        if act[1] == "r":
            await _class_results(q, update.effective_user.id, act[2] if len(act) > 2 else "")
            raise ApplicationHandlerStop
        if act[1] == "b":
            secs, done = _blk_load(update.effective_user.id)
            if not secs or done:
                await q.message.reply_text("Tekshiriladigan test yo'q yoki allaqachon tekshirilgan.")
            else:
                total = sum(len(x["key"]) for x in secs)
                context.user_data["xz_ans"] = True
                await q.message.reply_text(
                    "✍️ Javoblaringizni bitta xabarda yuboring (<b>%d ta</b>).\n"
                    "Namuna: <code>ABCDDBAC...</code> yoki <code>1A 2B 3C ...</code>\nBilmagan savolga <code>-</code> qo'ying. "
                    "Faqat bir marta tekshiriladi." % total, parse_mode=ParseMode.HTML)
            raise ApplicationHandlerStop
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
        elif act[1] == "pd":
            if st.get("stage") == "confirm" or st["i"] >= len(_steps(st["svc"])) or _steps(st["svc"])[st["i"]][0] != "p":
                raise ApplicationHandlerStop
            if not st["v"].get("_imgs"):
                await q.message.reply_text("Hali rasm yuborilmadi.")
                raise ApplicationHandlerStop
            await self._next(q.message, st, context)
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
        st["v"]["_uid"] = uid
        if key == "dtmblok":
            st["v"]["_nokey"] = True
        await q.message.edit_text("⏳ Tayyorlanmoqda... %s. Natija shu yerga keladi." % SERVICES[key].get("wait", "1–3 daqiqa"))
        try:
            blob, fname, data = await asyncio.wait_for(asyncio.to_thread(build_ex, key, st["v"]), timeout=SERVICES[key].get("timeout", 600))
        except Exception as exc:  # noqa: BLE001
            log.exception("Xizmat xatosi: %s", key)
            if charged:
                try:
                    pay.add_balance(uid, price, "xizmat:refund")
                except Exception:  # noqa: BLE001
                    log.warning("Qaytarib bo'lmadi", exc_info=True)
            context.user_data.pop("xz", None)
            try:
                import aikey
                _why = str(exc) if isinstance(exc, DocInputError) else aikey.friendly(exc)
            except Exception:  # noqa: BLE001
                _why = "Qayta urinib ko'ring."
            await q.message.reply_text("❌ Tayyorlab bo'lmadi%s.\n%s"
                                       % (", pul balansga qaytarildi" if charged else "", _why))
            return
        if blob is None and key == "sinftest":
            import maktab_db
            v = st["v"]
            qs = [{"s": it["s"], "o": it["o"], "a": it["a"]} for sec in data["sections"] for it in sec["qs"]]
            title = "%s, %s-sinf: %s" % (SCH_SUBJ.get(v.get("fan"), ""), v.get("sinf"), str(v.get("topic"))[:60])
            code = maktab_db.class_new(uid, title, v.get("fan"), v.get("sinf"), v.get("topic"), qs)
            link = "https://t.me/%s?start=sinf_%s" % (context.bot.username, code)
            await context.bot.send_message(
                update.effective_chat.id,
                "✅ <b>Sinf testi tayyor</b> (%d ta savol)\n%s\n\nO'quvchilarga shu havolani yuboring:\n%s\n\n"
                "O'quvchi havolani ochib, botda testni yechadi. Har o'quvchi tugatganda natijasi sizga keladi. "
                "Umumiy natijani pastdagi tugma bilan ko'rasiz." % (len(qs), html.escape(title), link),
                reply_markup=_ikb([[("📊 Natijalar", "xz:r:%s" % code)]]), parse_mode=ParseMode.HTML)
            context.user_data.pop("xz", None)
            return
        if blob is None:                 # botda yechiladigan test
            n = _quiz_store(context, uid, data)
            if not n:
                await q.message.reply_text("❌ Test tuzilmadi. Qayta urinib ko'ring.")
                context.user_data.pop("xz", None)
                return
            await context.bot.send_message(
                update.effective_chat.id,
                "✅ Test tayyor: <b>%d ta savol</b>. Har savolga A/B/C/D tugmasi bilan javob bering; to'g'ri javob va natija oxirida ko'rsatiladi.\n"
                "Pastdagi tugmani bosing 👇" % n,
                reply_markup=_ikb([[("▶️ Testni boshlash", "xz:q:go")]]), parse_mode=ParseMode.HTML)
            log_fn = self.H.get("log_work")
            if log_fn:
                try:
                    log_fn(uid, key, str(st["v"].get("topic") or ""), "bot-test")
                except Exception:  # noqa: BLE001
                    pass
            context.user_data.pop("xz", None)
            return
        await context.bot.send_document(
            update.effective_chat.id, InputFile(io.BytesIO(blob), filename=fname),
            caption=SERVICES[key].get("caption") or ("✅ %s tayyor.%s" % (SERVICES[key]["title"], " Word'da ochib tahrirlashingiz mumkin." if fname.endswith(".docx") else "")),
            reply_markup=self.H["bottom_menu"]())
        if SERVICES[key].get("also_pdf") and fname.endswith(".docx"):
            try:
                _pdf = await asyncio.to_thread(_to_pdf, blob)
                await context.bot.send_document(update.effective_chat.id, InputFile(io.BytesIO(_pdf), filename=fname[:-5] + ".pdf"),
                                                caption="📄 PDF (chop etish uchun)")
            except Exception:  # noqa: BLE001
                log.warning("Hujjat PDF'ga o'tmadi", exc_info=True)
        if isinstance(data, dict) and data.get("_preview"):
            try:
                await context.bot.send_photo(update.effective_chat.id, InputFile(io.BytesIO(data["_preview"]), filename="korinish.png"))
            except Exception:  # noqa: BLE001
                log.warning("Oldindan ko'rinish yuborilmadi", exc_info=True)
        if key == "dtmblok":
            try:
                n = _blk_save(uid, data)
                await context.bot.send_message(
                    update.effective_chat.id,
                    "✍️ Testni yechib bo'lgach, <b>%d ta javobni</b> shu yerga yuboring. Tizim tekshirib, ball va fan bo'yicha natijani aytadi "
                    "(to'g'ri javoblar ko'rsatilmaydi)." % n,
                    reply_markup=_ikb([[("✍️ Javoblarni yuborish", "xz:b:go")]]), parse_mode=ParseMode.HTML)
            except Exception:  # noqa: BLE001
                log.warning("Blok kaliti saqlanmadi", exc_info=True)
        if key in ("dtm", "mavzutest", "otatest"):
            try:
                n = _quiz_store(context, uid, data)
                if n:
                    await context.bot.send_message(
                        update.effective_chat.id,
                        "📲 Testni shu yerning o'zida ham yechishingiz mumkin (%d ta savol, bepul). Natijangiz va xatolaringiz ko'rsatiladi." % n,
                        reply_markup=_ikb([[("▶️ Botda yechish", "xz:q:go")]]))
            except Exception:  # noqa: BLE001
                log.warning("Quiz tayyorlanmadi", exc_info=True)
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


# ------------------------------------------------------------------ SAYT uchun (veb-forma)
# Saytdagi buyurtma formasi shu SERVICES ro'yxatidan avtomatik quriladi: botga yangi xizmat qo'shilsa,
# saytda ham o'zi paydo bo'ladi (sayt kodini o'zgartirish shart emas).
_EMO = re.compile("[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]+")


def _plain_txt(s):
    s = re.sub(r"<[^>]+>", "", str(s or ""))
    s = _EMO.sub("", s)
    return re.sub(r"[ \t]+", " ", s).strip()


SITE_HIDDEN = {"amaliy", "tezis", "referat_m"}     # saytda ko'rsatilmaydi va buyurtma qilinmaydi


def site_schema():
    out = []
    flow = Flow({})
    for key, s in SERVICES.items():
        if s.get("botonly") or key in SITE_HIDDEN:
            continue
        fields = []
        for step in s["steps"]:
            if step[0] == "t":
                fields.append({"name": step[1], "type": "text", "label": _plain_txt(step[2].split("\n")[0]).rstrip(":."),
                               "hint": _plain_txt(" ".join(step[2].split("\n")[1:]))[:160], "min": step[3], "max": step[4],
                               "long": step[4] > 300 or key in ("tarjima", "unik", "annot")})
            elif step[0] == "c":
                fields.append({"name": step[1], "type": "choice", "label": _plain_txt(step[2]).rstrip(":"),
                               "options": [{"t": _plain_txt(t), "v": val} for t, val in step[3] if val != "bot"]})
            else:
                fields.append({"name": "lang", "type": "choice", "label": "Hujjat tili",
                               "options": [{"t": _plain_txt(LANGS[k]), "v": k} for k in ("uz", "ru", "uzc", "uzn")]})
        try:
            lo = int(min(s["price"](dict(v)) for v in flow._variants(key)))
        except Exception:  # noqa: BLE001
            lo = 0
        out.append({"key": key, "title": s["title"], "about": s["about"], "group": s.get("group", ""),
                    "also": list(s.get("also") or ()), "fields": fields, "from_price": lo, "wait": s.get("wait") or "1–5 daqiqa",
                    "file": key == "tarjima", "custom": s.get("custom", "")})
    return out


def site_clean(key, raw, file_bytes=None, file_name=""):
    """Sayt formasini tekshiradi. (v, narx) qaytaradi; xato bo'lsa ValueError."""
    if key not in SERVICES or key in SITE_HIDDEN:
        raise ValueError("Bunday xizmat yo'q")
    v = {}
    for step in SERVICES[key]["steps"]:
        if step[0] == "t":
            val = str(raw.get(step[1]) or "").strip()
            if key == "tarjima" and file_bytes:
                nm = (file_name or "").lower()
                if not nm.endswith((".docx", ".txt")):
                    raise ValueError("Faqat Word (.docx) yoki .txt fayl qabul qilinadi.")
                if len(file_bytes) > 15 * 1024 * 1024:
                    raise ValueError("Fayl juda katta (15 MB gacha).")
                val = _extract_text(file_bytes, nm).strip()
                if len(val) < 10:
                    raise ValueError("Fayldan matn o'qib bo'lmadi.")
                pages = _docx_pages(file_bytes) if nm.endswith(".docx") else None
                est = -(-len(val) // CHARS_PER_PAGE)
                if len(val) > MAX_TR_CHARS or (pages or 0) > MAX_TR_PAGES:
                    raise ValueError("Hujjat juda katta (taxminan %d varoq). 100 varoqgacha qismlarga bo'lib yuboring."
                                     % max(pages or 0, est))
                v["_pg"] = max(pages or 0, -(-len(val) // 2500))
                v["_name"] = file_name or "hujjat.docx"
                if nm.endswith(".docx"):
                    v["_raw"] = file_bytes
            if len(val) < step[3]:
                raise ValueError("«%s» juda qisqa (kamida %d belgi)." % (_plain_txt(step[2].split("\n")[0]).rstrip(":."), step[3]))
            v[step[1]] = val[:step[4]]
        elif step[0] == "c":
            val = str(raw.get(step[1]) or "")
            if val not in [o[1] for o in step[3]]:
                raise ValueError("«%s» ni tanlang." % _plain_txt(step[2]).rstrip(":"))
            v[step[1]] = val
        else:
            val = str(raw.get("lang") or "uz")
            v["lang"] = val if val in LANGS else "uz"
    if key in DOC_FORM_KEYS:
        import doc_forms
        d_ = doc_forms.parse(key, v.get("topic", ""))
        v["jtitle"] = d_["_title"][:120]
        if file_bytes and key == "rezyume":
            if len(file_bytes) > 5 * 1024 * 1024:
                raise ValueError("Rasm 5 MB dan oshmasin.")
            if not (file_bytes[:3] == b"\xff\xd8\xff" or file_bytes[:8] == b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Rasm JPG yoki PNG bo'lsin.")
            v["_photo"] = file_bytes
    if key == "obyektivka":
        m_ = re.search(r"(?im)^\s*F\.?I\.?SH\.?\s*:\s*(.+)$", v.get("topic", ""))
        fio = (m_.group(1).strip() if m_ else "")[:120]
        if len(fio) < 5:
            raise ValueError("F.I.Sh. ni to'liq yozing.")
        v["jtitle"] = fio
        if file_bytes:
            if len(file_bytes) > 5 * 1024 * 1024:
                raise ValueError("Rasm 5 MB dan oshmasin.")
            if not (file_bytes[:3] == b"\xff\xd8\xff" or file_bytes[:8] == b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Rasm JPG yoki PNG bo'lsin.")
            v["_photo"] = file_bytes
    return v, int(SERVICES[key]["price"](v))


def site_build(key, v):
    """(baytlar, fayl nomi) — saytdagi ish uchun."""
    if key in DOC_FORM_KEYS:
        import doc_forms
        d_ = doc_forms.parse(key, v.get("topic") or "")
        blob, name = doc_forms.build(key, d_, v.get("_photo"))
        try:
            v["_pdf"] = _to_pdf(blob)
            v["_pdfname"] = name[:-5] + ".pdf"
        except Exception:  # noqa: BLE001
            log.warning("Shakl hujjati PDF'ga o'tmadi", exc_info=True)
        return blob, name
    if key == "obyektivka":
        import obyektivka
        data = obyektivka.parse(v.get("topic") or "")
        docx_b, pdf_b = obyektivka.build_all(data, v.get("_photo"))
        safe = re.sub(r"[^A-Za-z0-9_'-]+", "_", data.get("fio") or "")[:40].strip("_") or "obyektivka"
        v["_pdf"] = pdf_b
        v["_pdfname"] = "Obyektivka_%s.pdf" % safe
        return docx_b, "Obyektivka_%s.docx" % safe
    if v.get("fmt") == "bot":
        v = dict(v, fmt="pdf")           # saytda botda yechish yo'q
    blob, name, _d = build_ex(key, v)
    return blob, name


def site_timeout(key):
    return int(SERVICES[key].get("timeout") or 600)
