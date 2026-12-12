# -*- coding: utf-8 -*-
"""PDF shriftini o'zgartirish: PDF -> yangi PDF (Word'ga o'tkazmasdan).
Shrift: Times New Roman (metrikasi bir xil Liberation Serif), 14 pt, qator oralig'i 1.5, abzas (birinchi qator) 1 sm.
Matn PyMuPDF (fitz) orqali olinadi; u bo'lmasa pypdf. Rasmlar joyida saqlanadi."""
import asyncio
import glob
import html
import io
import logging
import os
import re
import shutil

log = logging.getLogger("pdffont")

LABEL = "🔠 PDF shrift"
FONT_SIZE = float(os.environ.get("PDFSHRIFT_RAZMER", "14"))
LINE_SP = float(os.environ.get("PDFSHRIFT_INTERVAL", "1.5"))
INDENT_CM = float(os.environ.get("PDFSHRIFT_ABZAS", "1"))
MAX_IN = 20 * 1024 * 1024
_HERE = os.path.dirname(os.path.abspath(__file__))
_FONTS = {}


def _find(name):
    cands = [os.path.join(_HERE, "fonts", name), os.path.join("fonts", name)]
    cands += glob.glob("/usr/share/fonts/**/" + name, recursive=True)
    cands += glob.glob("/usr/local/share/fonts/**/" + name, recursive=True)
    for p in cands:
        if os.path.exists(p):
            return p
    return None


def _fonts():
    """Times New Roman'ga teng shriftni ro'yxatdan o'tkazadi. Qaytaradi: asosiy shrift nomi."""
    if _FONTS.get("name"):
        return _FONTS["name"]
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    files = {"TNR": "LiberationSerif-Regular.ttf", "TNR-B": "LiberationSerif-Bold.ttf",
             "TNR-I": "LiberationSerif-Italic.ttf", "TNR-BI": "LiberationSerif-BoldItalic.ttf"}
    ok = True
    for nm, fn in files.items():
        p = _find(fn)
        if not p:
            ok = False
            break
        pdfmetrics.registerFont(TTFont(nm, p))
    if ok:
        pdfmetrics.registerFontFamily("TNR", normal="TNR", bold="TNR-B", italic="TNR-I", boldItalic="TNR-BI")
        _FONTS["name"] = "TNR"
    else:
        p = _find("DejaVuSans.ttf")
        if p:
            pdfmetrics.registerFont(TTFont("TNR", p))
            pdfmetrics.registerFontFamily("TNR", normal="TNR", bold="TNR", italic="TNR", boldItalic="TNR")
            _FONTS["name"] = "TNR"
        else:
            _FONTS["name"] = "Times-Roman"
    return _FONTS["name"]


# ---------------------------------------------------------------- matnni olish
def _runs_to_markup(runs):
    """runs: [(text, bold, italic)] -> reportlab markup."""
    out = []
    for text, b, i in runs:
        if not text:
            continue
        t = html.escape(text, quote=False)
        if b:
            t = "<b>%s</b>" % t
        if i:
            t = "<i>%s</i>" % t
        out.append(t)
    return "".join(out)


def _join(runs, add):
    """Qatorlarni birlashtirish: defis bilan bo'lingan so'zni yopishtiradi."""
    if runs and add:
        lt, lb, li = runs[-1]
        if lt.endswith("-") and len(lt) > 1 and lt[-2].isalpha() and add[0][0][:1].islower():
            runs[-1] = (lt[:-1], lb, li)
        elif not lt.endswith(" "):
            runs[-1] = (lt + " ", lb, li)
    runs.extend(add)


def _extract_fitz(data):
    """Qaytaradi: items = [("p", markup, kind) | ("img", bytes, w, h)] ; kind: 'body' | 'center'"""
    import fitz  # PyMuPDF
    doc = fitz.open(stream=data, filetype="pdf")
    items = []
    chars = 0
    try:
        for page in doc:
            W, H = page.rect.width, page.rect.height
            d = page.get_text("dict", sort=True)
            for blk in d.get("blocks", []):
                x0, y0, x1, y1 = blk["bbox"]
                if blk.get("type") == 1:
                    img = blk.get("image")
                    if img and (x1 - x0) > 20 and (y1 - y0) > 20:
                        items.append(("img", img, x1 - x0, y1 - y0))
                    continue
                lines = blk.get("lines", [])
                if not lines:
                    continue
                plain = " ".join("".join(s["text"] for s in ln["spans"]) for ln in lines).strip()
                if not plain:
                    continue
                if re.fullmatch(r"[\s\-–—]*\d{1,4}[\s\-–—]*", plain) and (y1 > H * 0.92 or y0 < H * 0.07):
                    continue          # bet raqami
                chars += len(plain)
                bx0 = min(ln["bbox"][0] for ln in lines)
                bw = max(ln["bbox"][2] for ln in lines) - bx0
                paras, cur, prev_w, geo, cg = [], [], 0.0, [], None
                for ln in lines:
                    spans = [s for s in ln["spans"] if s["text"]]
                    if not spans:
                        continue
                    runs = []
                    for s in spans:
                        fl = s.get("flags", 0)
                        bold = bool(fl & 16) or "bold" in s.get("font", "").lower()
                        ital = bool(fl & 2) or "italic" in s.get("font", "").lower() or "oblique" in s.get("font", "").lower()
                        runs.append((s["text"], bold, ital))
                    lx0, lx1 = ln["bbox"][0], ln["bbox"][2]
                    new_par = False
                    if cur:
                        size = spans[0].get("size", 12)
                        if lx0 > bx0 + size * 0.8:            # qizil chiziq
                            new_par = True
                        elif prev_w and prev_w < bw * 0.72:   # oldingi qator qisqa tugagan
                            new_par = True
                    if new_par:
                        paras.append(cur)
                        geo.append(cg)
                        cur, cg = [], None
                    _join(cur, runs)
                    cg = [lx0, lx1, 1] if cg is None else [min(cg[0], lx0), max(cg[1], lx1), cg[2] + 1]
                    prev_w = lx1 - lx0
                if cur:
                    paras.append(cur)
                    geo.append(cg)
                for pr, g in zip(paras, geo):
                    mk = _runs_to_markup(pr).strip()
                    if not mk:
                        continue
                    centered = bool(g) and g[2] <= 2 and abs((g[0] + g[1]) / 2 - W / 2) < W * 0.05 and (g[1] - g[0]) < W * 0.7
                    items.append(("p", mk, "center" if centered else "body"))
    finally:
        doc.close()
    return items, chars


def _extract_pypdf(data):
    from pypdf import PdfReader
    rd = PdfReader(io.BytesIO(data))
    items, chars = [], 0
    for pg in rd.pages:
        txt = pg.extract_text() or ""
        for para in re.split(r"\n\s*\n", txt):
            ln = [x.strip() for x in para.split("\n") if x.strip()]
            if not ln:
                continue
            s = ""
            for x in ln:
                if s.endswith("-") and x[:1].islower():
                    s = s[:-1] + x
                else:
                    s = (s + " " + x).strip()
            chars += len(s)
            items.append(("p", html.escape(s, quote=False), "body"))
    return items, chars


# ---------------------------------------------------------------- yig'ish
def rebuild(data):
    """PDF baytlari -> (yangi PDF baytlari, izoh). Xato bo'lsa ValueError."""
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer

    items = None
    note = ""
    try:
        items, chars = _extract_fitz(data)
    except ImportError:
        items = None
    except Exception:  # noqa: BLE001
        log.warning("fitz bilan o'qib bo'lmadi", exc_info=True)
        items = None
    if items is None:
        try:
            items, chars = _extract_pypdf(data)
            note = "Rasmlar ko'chirilmadi (faqat matn)."
        except ImportError:
            raise ValueError("PDF o'qish kutubxonasi o'rnatilmagan (pdf2docx / PyMuPDF).")
        except Exception as exc:  # noqa: BLE001
            raise ValueError("PDF ni o'qib bo'lmadi: %s" % exc)
    if chars < 20:
        raise ValueError("Bu PDF da matn topilmadi (skaner qilingan rasm bo'lishi mumkin). Avval «🖼 Rasmdan matn» dan foydalaning.")

    F = _fonts()
    lead = FONT_SIZE * 1.15 * LINE_SP          # Word'dagi «1.5 interval» (TNR 14 uchun ~24 pt)
    body = ParagraphStyle("b", fontName=F, fontSize=FONT_SIZE, leading=lead, alignment=TA_JUSTIFY,
                          firstLineIndent=INDENT_CM * cm, spaceBefore=0, spaceAfter=0, allowWidows=1, allowOrphans=1)
    center = ParagraphStyle("c", parent=body, alignment=TA_CENTER, firstLineIndent=0)
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=3 * cm, rightMargin=1.5 * cm, topMargin=2 * cm, bottomMargin=2 * cm,
                            title="PDF", author="")
    fw, fh = A4[0] - 4.5 * cm, A4[1] - 4 * cm
    story = []
    for it in items:
        if it[0] == "p":
            try:
                story.append(Paragraph(it[1], center if it[2] == "center" else body))
            except Exception:  # noqa: BLE001
                plain = re.sub(r"</?[bi]>", "", it[1])
                story.append(Paragraph(plain.replace("<", "&lt;"), body))
        else:
            try:
                from PIL import Image
                im = Image.open(io.BytesIO(it[1]))
                im.load()
                if im.mode not in ("RGB", "L"):
                    bg = Image.new("RGB", im.size, "white")
                    rgba = im.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[-1])
                    im = bg
                b = io.BytesIO()
                im.save(b, "JPEG", quality=90)
                b.seek(0)
                w, h = it[2], it[3]
                k = min(1.0, fw / w, fh * 0.9 / h)
                story.append(Spacer(1, 4))
                story.append(RLImage(b, width=w * k, height=h * k))
                story.append(Spacer(1, 4))
            except Exception:  # noqa: BLE001
                log.warning("Rasm qo'yib bo'lmadi", exc_info=True)
    if not story:
        raise ValueError("PDF da matn topilmadi.")
    doc.build(story)
    return out.getvalue(), note


# ---------------------------------------------------------------- Word (.docx)
def rebuild_docx(data):
    """Word faylda: Times New Roman, 14, interval 1.5, abzas 1 sm (haqiqiy shrift nomi bilan)."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    doc = Document(io.BytesIO(data))

    def set_rfonts(rpr):
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rpr.insert(0, rf)
        for k in list(rf.attrib):
            if k.split("}")[-1] in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
                del rf.attrib[k]
        for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            rf.set(qn(a), "Times New Roman")

    def set_size(rpr):
        for tag in ("w:sz", "w:szCs"):
            el = rpr.find(qn(tag))
            if el is None:
                el = OxmlElement(tag)
                rpr.append(el)
            el.set(qn("w:val"), str(int(FONT_SIZE * 2)))

    def fix_paragraph(p, indent=True):
        for r in p._p.iter(qn("w:r")):
            rpr = r.find(qn("w:rPr"))
            if rpr is None:
                rpr = OxmlElement("w:rPr")
                r.insert(0, rpr)
            set_rfonts(rpr)
            set_size(rpr)
        ppr = p._p.get_or_add_pPr()
        mark = ppr.find(qn("w:rPr"))
        if mark is not None:
            set_rfonts(mark)
            set_size(mark)
        pf = p.paragraph_format
        pf.line_spacing = LINE_SP
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        text = p.text.strip()
        numbered = ppr.find(qn("w:numPr")) is not None
        if indent and text and not numbered and p.alignment not in (WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.RIGHT):
            pf.left_indent = Cm(0)
            pf.first_line_indent = Cm(INDENT_CM)
        elif p.alignment == WD_ALIGN_PARAGRAPH.CENTER:
            pf.first_line_indent = Cm(0)

    # uslublar
    for st in doc.styles:
        try:
            rpr = st.element.get_or_add_rPr()
        except Exception:  # noqa: BLE001
            continue
        set_rfonts(rpr)
        set_size(rpr)

    def walk(container, in_table=False):
        for p in container.paragraphs:
            fix_paragraph(p, indent=not in_table)
        for t in container.tables:
            for row in t.rows:
                for cell in row.cells:
                    walk(cell, True)

    walk(doc)
    for sec in doc.sections:
        for part in (sec.header, sec.footer):
            try:
                for p in part.paragraphs:
                    fix_paragraph(p, indent=False)
            except Exception:  # noqa: BLE001
                pass
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def docx_to_pdf(data):
    """LibreOffice bo'lsa PDF ham beradi, bo'lmasa None."""
    import subprocess
    import tempfile
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return None
    d = tempfile.mkdtemp(prefix="pf_")
    try:
        src = os.path.join(d, "in.docx")
        with open(src, "wb") as fh:
            fh.write(data)
        subprocess.run([exe, "--headless", "--convert-to", "pdf", "--outdir", d, src], capture_output=True, timeout=150)
        pp = os.path.join(d, "in.pdf")
        if os.path.exists(pp):
            with open(pp, "rb") as fh:
                return fh.read()
    except Exception:  # noqa: BLE001
        log.warning("docx->pdf bo'lmadi", exc_info=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return None


# ---------------------------------------------------------------- bot
def install(app, helpers):
    from telegram.ext import ApplicationHandlerStop, MessageHandler, filters
    labels = set(helpers.get("labels", ()))

    async def on_msg(update, context):
        msg = update.effective_message
        if not msg:
            return
        text = (msg.text or "").strip()
        if text == LABEL:
            context.user_data["pf"] = True
            await msg.reply_text(
                "🔠 <b>PDF shriftini o'zgartirish</b>\n\nPDF yoki Word (.docx) faylni yuboring — men uni quyidagi ko'rinishda qayta tayyorlab beraman:\n"
                "• Shrift: <b>Times New Roman</b>\n• Razmer: <b>%g</b>\n• Interval: <b>%g</b>\n• Abzas: <b>%g sm</b>\n\n"
                "Bir nechta faylni ketma-ket yuborsangiz bo'ladi. Chiqish uchun menyudan boshqa bo'limni tanlang."
                % (FONT_SIZE, LINE_SP, INDENT_CM), parse_mode="HTML")
            raise ApplicationHandlerStop
        if not context.user_data.get("pf"):
            return
        if text.startswith("/") or (text and (text in labels or "Admin panel" in text or "Yangilik yuborish" in text)):
            context.user_data.pop("pf", None)
            return
        doc = msg.document
        if not doc:
            if text or msg.photo:
                await msg.reply_text("PDF yoki Word faylni yuboring (fayl sifatida).")
                raise ApplicationHandlerStop
            return
        name = doc.file_name or "fayl.pdf"
        is_docx = name.lower().endswith(".docx")
        if not (is_docx or name.lower().endswith(".pdf") or doc.mime_type == "application/pdf"):
            await msg.reply_text("PDF yoki Word (.docx) fayl yuboring.")
            raise ApplicationHandlerStop
        if (doc.file_size or 0) > MAX_IN:
            await msg.reply_text("Fayl 20 MB dan oshmasin (Telegram chegarasi).")
            raise ApplicationHandlerStop
        status = await msg.reply_text("⏳ Shrift o'zgartirilyapti...")
        try:
            f = await context.bot.get_file(doc.file_id)
            data = bytes(await f.download_as_bytearray())
            if is_docx:
                res = await asyncio.wait_for(asyncio.to_thread(rebuild_docx, data), timeout=240)
                note = ""
                pdf2 = await asyncio.wait_for(asyncio.to_thread(docx_to_pdf, res), timeout=200)
            else:
                res, note = await asyncio.wait_for(asyncio.to_thread(rebuild, data), timeout=240)
                pdf2 = None
        except ValueError as exc:
            await status.edit_text("❗ " + str(exc))
            raise ApplicationHandlerStop
        except Exception:  # noqa: BLE001
            log.warning("PDF shrift xatosi", exc_info=True)
            await status.edit_text("❌ Faylni qayta ishlab bo'lmadi. Buzilmagan PDF yuboring.")
            raise ApplicationHandlerStop
        base = re.sub(r"[^\w.-]+", "_", os.path.splitext(name)[0])[:40] or "fayl"
        try:
            ext = "docx" if is_docx else "pdf"
            await msg.reply_document(io.BytesIO(res), filename="%s_TNR%g.%s" % (base, FONT_SIZE, ext),
                                     caption="✅ Tayyor: Times New Roman, %g, interval %g, abzas %g sm%s"
                                             % (FONT_SIZE, LINE_SP, INDENT_CM, ("\n" + note) if note else ""))
            if pdf2:
                await msg.reply_document(io.BytesIO(pdf2), filename="%s_TNR%g.pdf" % (base, FONT_SIZE), caption="📄 PDF varianti")
            await status.delete()
        except Exception:  # noqa: BLE001
            log.warning("PDF yuborishda xato", exc_info=True)
            await status.edit_text("❌ Yuborib bo'lmadi. Qayta urinib ko'ring.")
        raise ApplicationHandlerStop

    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, on_msg), group=-20)
