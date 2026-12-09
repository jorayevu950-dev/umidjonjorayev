# -*- coding: utf-8 -*-
"""Kurs ishi / kurs loyihasi: topshiriq + namuna asosida hisob-kitob hujjati (docx) va AutoCAD chizmalari (DXF + PDF).

Bot oqimi (bitta handler, group -3, user_data["ks"] holati bilan):
  tur -> chizma (bor/yo'q) -> [format A1..A4, varaqlar soni] -> topshiriq -> namuna (majburiy) -> mavzu -> narx -> tayyor.
"""
import asyncio
import html
import io
import logging
import os
import re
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


def price(st):
    p = PRICE_BASE.get(st.get("kind"), PRICE_BASE["ish"])
    if st.get("draw"):
        p += PRICE_SHEET.get(st.get("fmt", "A3"), 20000) * int(st.get("sheets") or 1)
    return p


# ----------------------------------------------------------------------------- AI
def _norm(s):
    return str(s or "").replace("\\\\", "@").replace("\\", "@")


_RULES = """Formulalar LaTeX'da, lekin teskari chiziq (\\) o'rniga "@" yoz (@frac{{a}}{{b}}, @sum, @alpha, @cdot, @sqrt{{x}}).
Matn ichidagi qisqa formulalar $...$ ichida. Sonlarni aniq hisobla, o'lchov birligini yoz. Matn o'zbek tilida (lotin)."""


def _ctx(task, sample, topic):
    return ("FAN: %s\nMAVZU: %s\nSOHA TURI: %s\nTOPSHIRIQ (zadaniya):\n%s\n\nNAMUNA (tuzilish va uslub shu namunadagidek bo'lsin):\n%s"
            % (_FAN[0], topic, _AREA_TXT.get(_AREA[0], ""), task[:5000] if task else "(topshiriq berilmagan: mavzu va fan bo'yicha o'zing mos boshlang'ich ma'lumotlarni tanla)",
               sample[:4000]))


_FAN = [""]
_AREA = ["calc"]
_AREA_TXT = {"calc": "hisob-kitobli (amaliy fan): formulalar va raqamli hisob bo'ladi",
             "it": "dasturlash (IT): amaliy qism kod yozish va ishga tushirish natijalari; chizma yo'q",
             "theory": "nazariy / gumanitar (masalan huquq): hisob-kitob va chizma yo'q, tahlil va asoslash"}


def plan(task, sample, topic, kind):
    import ai_engine
    what = "kurs loyihasi" if kind == "loyiha" else "kurs ishi"
    p = ("Sen oliy o'quv yurti o'qituvchisisan. Talabaga %s uchun reja tuz.\n%s\n\n"
         "NAMUNADAGI bo'lim tartibini saqla. Topshiriqdagi BARCHA boshlang'ich ma'lumotlarni (sonlar, o'lchamlar, materiallar) 'params'ga yoz.\n"
         "JSON: {\"title\":\"ish nomi\",\"params\":\"topshiriqdagi boshlang'ich ma'lumotlar, qisqa\",\n"
         " \"chapters\":[{\"title\":\"Kirish\",\"kind\":\"text\",\"points\":[\"...\"]},{\"title\":\"1-bob ...\",\"kind\":\"text\",\"points\":[...]},"
         "{\"title\":\"2-bob. Hisob qismi\",\"kind\":\"calc\",\"points\":[\"hisoblanadigan kattaliklar...\"]},{\"title\":\"Xulosa\",\"kind\":\"text\",\"points\":[]}],\n"
         " \"literature\":[\"manba 1\",\"... (8-10 ta real, mavjud darslik/standart)\"]}\n"
         "Bo'limlar 4-7 ta. SOHA TURI 'hisob-kitobli' bo'lsa 'calc' bo'lim albatta bo'lsin; 'dasturlash' bo'lsa amaliy bo'lim kind='code' (dastur tuzilishi, kod bo'laklari, natijalar); "
         "'nazariy' bo'lsa hammasi kind='text' (huquqiy/nazariy tahlil)."
         % (what, _ctx(task, sample, topic)))
    d = ai_engine._json_call(p, max_tokens=3000, temperature=0.3)
    if not isinstance(d, dict) or not d.get("chapters"):
        raise ValueError("Reja tuzilmadi")
    return d


def chapter(pl, ch, task, kind):
    import ai_engine
    calc = str(ch.get("kind")) == "calc"
    code = str(ch.get("kind")) == "code"
    p = ("Kurs %s: «%s». Bo'lim: «%s».\nBoshlang'ich ma'lumotlar: %s\nBo'lim rejasi: %s\n\n"
         "%s\nHAJM: %s\n"
         "JSON: {\"blocks\":[{\"type\":\"p\",\"text\":\"abzats ($..$ formulalar bilan)\"},"
         "{\"type\":\"h\",\"text\":\"kichik sarlavha\"},"
         "{\"type\":\"calc\",\"text\":\"hisob qadami tavsifi\",\"eqs\":[\"sof LaTeX tenglama\",\"...\"]},"
         "{\"type\":\"code\",\"text\":\"to'liq ishlaydigan kod (qatorlar \\n bilan)\",\"lang\":\"python|html|css|js\"}]}\n"
         "%s"
         % ("loyihasi" if kind == "loyiha" else "ishi", pl.get("title"), ch.get("title"), str(pl.get("params"))[:1500],
            "; ".join(str(x) for x in (ch.get("points") or []))[:800], _RULES,
            "kamida 12-18 ta 'calc' qadam: formula -> son qo'yish -> natija -> tekshiruv; barcha natijalar bir-biriga mos" if calc
            else ("5-8 ta 'p' abzats va 4-6 ta 'code' blok (ishlaydigan kod, har bir blokdan oldin tushuntirish, oxirida ishga tushirish natijasi tavsifi)" if code
                  else "6-10 ta mazmunli abzats (har biri 4-6 gap)"),
            "Topshiriq:\n" + task[:2500]))
    d = ai_engine._json_call(p, max_tokens=6000, temperature=0.3)
    blocks = []
    for b in (d.get("blocks") or [])[:60]:
        if isinstance(b, dict):
            txt = str(b.get("text") or "") if b.get("type") == "code" else _norm(b.get("text"))
            blocks.append({"type": str(b.get("type") or "p"), "text": txt, "lang": str(b.get("lang") or ""),
                           "eqs": [_norm(e) for e in (b.get("eqs") or [])][:8]})
    return blocks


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
         "Chizmadagi o'lchamlar hisob natijalari bilan mos bo'lsin.\n\n"
         "Boshlang'ich ma'lumotlar: %s\nTopshiriq:\n%s\nNamuna:\n%s\n\n"
         "JSON: {\"sheets\":[{\"title\":\"varaq nomi\",\"subtitle\":\"ish nomi\",\"scale\":\"1:10\",\"entities\":[...]}]}"
         % (n, fmt, w, h, str(pl.get("params"))[:1500], task[:2500], sample[:1500]))
    d = ai_engine._json_call(p, max_tokens=9000, temperature=0.2)
    return [s for s in (d.get("sheets") or []) if isinstance(s, dict)][:n]


# ----------------------------------------------------------------------------- docx
def build_docx(pl, chapters, author=""):
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt
    import nazmex
    doc = docx.Document()
    for s in doc.sections:
        s.left_margin, s.right_margin, s.top_margin, s.bottom_margin = Mm(30), Mm(15), Mm(20), Mm(20)
    nm = doc.styles["Normal"]
    nm.font.name, nm.font.size = "Times New Roman", Pt(14)
    nm.paragraph_format.line_spacing = 1.5
    nm.paragraph_format.first_line_indent = Mm(12.5)
    nm.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    for name in ("Heading 1", "Heading 2", "Body Text"):
        st = doc.styles[name]
        st.font.name, st.font.color.rgb = "Times New Roman", None
    for name, size in (("Heading 1", 16), ("Heading 2", 14)):
        st = doc.styles[name]
        st.font.size, st.font.bold = Pt(size), True
        st.paragraph_format.first_line_indent = 0
        st.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER if name == "Heading 1" else WD_ALIGN_PARAGRAPH.LEFT
    # titul sahifasi: faqat mavzu, qolganini talaba to'ldiradi
    for _ in range(8):
        doc.add_paragraph("")
    t = doc.add_paragraph()
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    t.paragraph_format.first_line_indent = 0
    r = t.add_run(str(pl.get("title") or "")[:200])
    r.bold, r.font.size = True, Pt(18)
    doc.add_page_break()
    for ch, blocks in chapters:
        doc.add_paragraph(ch.get("title") or "", style="Heading 1")
        for b in blocks:
            typ = b.get("type")
            if typ == "h":
                doc.add_paragraph(b.get("text") or "", style="Heading 2")
            elif typ == "code":
                for line_ in [b.get("text") or ""]:
                    p = doc.add_paragraph()
                    p.paragraph_format.first_line_indent = 0
                    p.paragraph_format.line_spacing = 1.0
                    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    r = p.add_run(line_)
                    r.font.name, r.font.size = "Courier New", Pt(10)
            elif typ == "calc":
                p = doc.add_paragraph()
                nazmex._add_text_with_math(p, b.get("text") or "")
                for eq in b.get("eqs") or []:
                    q = nazmex._display(doc, eq)
                    q.paragraph_format.first_line_indent = 0
            else:
                p = doc.add_paragraph()
                nazmex._add_text_with_math(p, b.get("text") or "")
        doc.add_page_break()
    doc.add_paragraph("Foydalanilgan adabiyotlar", style="Heading 1")
    for i, s in enumerate(pl.get("literature") or [], 1):
        p = doc.add_paragraph("%d. %s" % (i, s))
        p.paragraph_format.first_line_indent = 0
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def generate(task, sample, topic, st, progress=None):
    """Qaytaradi: {"docx": bytes, "dxf": [(nom, bytes)], "pdf": bytes|None, "warn": [..]}"""
    def say(s):
        if progress:
            try:
                progress(s)
            except Exception:  # noqa: BLE001
                pass
    kind = st.get("kind", "ish")
    _FAN[0] = st.get("fan", "")
    _AREA[0] = st.get("area", "calc")
    say("Reja tuzilmoqda...")
    pl = plan(task, sample, topic, kind)
    chs = list(pl["chapters"])[:8]
    say("Bo'limlar yozilmoqda (%d ta)..." % len(chs))
    results = [None] * len(chs)
    warn = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(chapter, pl, ch, task, kind) for ch in chs]
        for i, f in enumerate(futs):
            try:
                results[i] = f.result(timeout=240)
            except Exception as exc:  # noqa: BLE001
                log.warning("Bo'lim xatosi: %s", exc)
                results[i] = []
                warn.append("«%s» bo'limi yozilmadi" % chs[i].get("title"))
    if not any(results):
        raise ValueError("Matn yozilmadi")
    docx_bytes = build_docx(pl, list(zip(chs, results)))
    dxf, pdf = [], None
    files = []
    if st.get("area") == "it":
        say("Dastur fayllari yozilmoqda...")
        try:
            files = project_files(pl, task, sample)
        except Exception as exc:  # noqa: BLE001
            log.warning("Kod fayllari xatosi: %s", exc)
            warn.append("dastur fayllari yozilmadi")
    if st.get("draw"):
        say("Chizmalar chizilmoqda...")
        fmt = st.get("fmt", "A3")
        n = int(st.get("sheets") or 1)
        probe = dwg.Sheet(fmt)
        w, h = int(probe.ax1 - probe.ax0), int(probe.ay1 - probe.ay0)
        try:
            specs = drawings(pl, task, sample, fmt, n, w, h)
        except Exception as exc:  # noqa: BLE001
            log.warning("Chizma xatosi: %s", exc)
            specs = []
            warn.append("chizmalar chizilmadi")
        sheets = []
        for i, sp in enumerate(specs, 1):
            sp["number"] = str(i)
            sheets.append(dwg.from_spec(sp, fmt))
        for i, sh in enumerate(sheets, 1):
            dxf.append(("kurs_chizma_%d_%s.dxf" % (i, fmt), sh.to_dxf()))
        if sheets:
            pdf = dwg.sheets_to_pdf(sheets)
    return {"docx": docx_bytes, "dxf": dxf, "pdf": pdf, "warn": warn, "files": files}


# ----------------------------------------------------------------------------- bot oqimi
def _kb(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in row] for row in rows])


def _money(n):
    return "{:,}".format(int(n)).replace(",", " ")


class Flow:
    """H — bot.py'dan beriladigan yordamchilar (circular import bo'lmasligi uchun)."""

    def __init__(self, H):
        self.H = H

    async def start(self, update, context):
        context.user_data["ks"] = {"stage": "kind"}
        await update.message.reply_text(
            "🎓 <b>Kurs ishi / kurs loyihasi</b>\n\nQaysi turini tayyorlaymiz?\n\n"
            "• <b>Kurs ishi</b> — %s so'mdan\n• <b>Kurs loyihasi</b> — %s so'mdan\n"
            "Chizma bo'lsa varaq narxi qo'shiladi.\n\nBekor qilish: /cancel"
            % (_money(PRICE_BASE["ish"]), _money(PRICE_BASE["loyiha"])),
            reply_markup=_kb([[("📘 Kurs ishi", "ks:kind:ish"), ("📐 Kurs loyihasi", "ks:kind:loyiha")]]),
            parse_mode=ParseMode.HTML)

    async def on_cb(self, update, context):
        q = update.callback_query
        st = context.user_data.get("ks")
        await self.H["safe_answer"](q)
        if not st:
            await q.message.edit_text("Seans tugagan. Pastdagi «Kurs ishi / loyiha» tugmasini qayta bosing.")
            raise ApplicationHandlerStop
        parts = q.data.split(":")
        act = parts[1]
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
                await self._ask_sample(q.message, st, edit=True)
        elif act == "fmt":
            st["fmt"] = parts[2]
            st["stage"] = "sheets"
            await q.message.edit_text("Nechta chizma varag'i kerak?",
                                      reply_markup=_kb([[(str(i), "ks:sh:%d" % i) for i in (1, 2, 3, 4)]]))
        elif act == "sh":
            st["sheets"] = int(parts[2])
            await self._ask_sample(q.message, st, edit=True)
        elif act == "pay":
            await self._pay(update, context, st)
        elif act == "cancel":
            context.user_data.pop("ks", None)
            await q.message.edit_text("❌ Bekor qilindi.")
        raise ApplicationHandlerStop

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
            await self._ask_sample(msg, st, edit=True)

    async def _ask_sample(self, msg, st, edit=False):
        st["stage"] = "sample"
        text = ("📎 <b>Namunani</b> yuboring (majburiy): shu fandagi tayyor kurs ishi/loyihasi "
                "(rasm, PDF, Word yoki matn). Bo'lim tartibi va uslub shundan olinadi.\n\nBekor qilish: /cancel")
        if edit:
            await msg.edit_text(text, parse_mode=ParseMode.HTML)
        else:
            await msg.reply_text(text, parse_mode=ParseMode.HTML)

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
                await msg.reply_text("Namuna juda qisqa yoki o'qilmadi. To'liqroq yuboring (kamida 20 belgi).")
            else:
                st["sample"] = t.strip()[:6000]
                await self._confirm(msg, context, st)
        else:
            return
        raise ApplicationHandlerStop

    async def _confirm(self, msg, context, st):
        st["stage"] = "confirm"
        p = price(st)
        st["price"] = p
        uid = msg.chat.id
        bal = self.H["payments"].get_balance(uid)
        lines = ["🎓 <b>%s</b>" % ("Kurs loyihasi" if st["kind"] == "loyiha" else "Kurs ishi"),
                 "Chizma: %s" % ("%d varaq, %s" % (st.get("sheets", 1), st.get("fmt")) if st.get("draw") else "yo'q"),
                 "Fan: %s" % html.escape(st.get("fan", "")),
                 "Mavzu: %s" % html.escape(st.get("topic", "")),
                 "Turi: %s" % {"calc": "hisob-kitobli", "it": "dasturlash", "theory": "nazariy"}.get(st.get("area"), ""),
                 "Topshiriq: %s" % ("bor" if st.get("task") else "yo'q"),
                 "", "💰 Narx: <b>%s so'm</b>  (balans: %s)" % (_money(p), _money(bal)),
                 "⏱ Tayyorlash 3–8 daqiqa. Natija: Word fayl%s." % (" + AutoCAD DXF + PDF ko'rinishi" if st.get("draw") else (" + dastur fayllari (zip)" if st.get("area") == "it" else ""))]
        ok = self.H["is_free"](uid) or bal >= p
        rows = [[("✅ Tasdiqlash", "ks:pay")] if ok else [("💳 Balans yetmaydi — to'ldiring", "ks:cancel")],
                [("❌ Bekor qilish", "ks:cancel")]]
        await msg.reply_text("\n".join(lines), reply_markup=_kb(rows), parse_mode=ParseMode.HTML)

    async def _pay(self, update, context, st):
        q = update.callback_query
        uid = update.effective_user.id
        pay = self.H["payments"]
        p = int(st.get("price") or price(st))
        charged = False
        if not self.H["is_free"](uid) and p > 0:
            if pay.get_balance(uid) < p or not pay.take_balance(uid, p, reason="kurs"):
                await q.answer("Balans yetmaydi.", show_alert=True)
                return
            charged = True
        if st.get("busy"):
            return
        st["busy"] = True
        await q.message.edit_text("⏳ Tayyorlanmoqda... Bu 3–8 daqiqa oladi. Kutib turing, natija shu yerga keladi.")
        loop = asyncio.get_running_loop()
        try:
            res = await asyncio.wait_for(asyncio.to_thread(
                generate, st.get("task", ""), st.get("sample", ""), st.get("topic", ""), st), timeout=900)
        except Exception as exc:  # noqa: BLE001
            log.exception("Kurs ishi xatosi")
            if charged:
                try:
                    pay.add_balance(uid, p, "kurs:refund")
                except Exception:  # noqa: BLE001
                    log.warning("Qaytarib bo'lmadi", exc_info=True)
            context.user_data.pop("ks", None)
            await q.message.reply_text("❌ Tayyorlab bo'lmadi, pul balansga qaytarildi. Qayta urinib ko'ring.\n" + str(exc)[:120])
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
        note = "Tekshirib chiqing: raqamlar va chizma o'lchamlarini o'qituvchi talabiga moslang."
        if res["warn"]:
            note += "\n⚠️ " + "; ".join(res["warn"])
        await context.bot.send_message(chat, note, reply_markup=self.H["bottom_menu"]())
        context.user_data.pop("ks", None)


def install(app, helpers):
    f = Flow(helpers)
    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, f.on_msg), group=-3)
    app.add_handler(CallbackQueryHandler(f.on_cb, pattern="^ks:"), group=-3)
    return f
