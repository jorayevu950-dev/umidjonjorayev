# -*- coding: utf-8 -*-
"""Rasm -> tahrirlanadigan Word (+PDF), joylashuvi rasmdagidek: matn bloklari, chiziqlar, ramkalar, rasmlar o'z joyida."""
import asyncio
import base64
import html
import io
import json
import logging
import os
import re
import shutil
import tempfile
import time
from xml.sax.saxutils import escape

import ai_engine
import config
import visionread
from docx import Document
from docx.oxml import parse_xml
from docx.shared import Mm
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("imgdoc")
LABEL = "🖼 Rasmdan matn"
EMU_MM = 36000

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"')

SYSTEM = "Sen hujjat rasmini tahlil qilib, uni Word'da aynan shunday qayta tiklash uchun JSON tuzuvchi yordamchisan. Faqat JSON qaytar."
PROMPT = """Rasmdagi sahifani Word'da tahrirlanadigan qilib QAYTA TIKLASH uchun joylashuvini JSON qilib ber.
Koordinatalar rasm kengligi va balandligining 0..1000 qismida (x chapdan, y yuqoridan).
Format:
{"landscape": true|false,
 "elements": [
  {"t":"text","x":..,"y":..,"w":..,"h":..,"text":"1-qator\\n2-qator","size":<bitta qator balandligi, y birligida>,"bold":false,"italic":false,"underline":false,"align":"left|center|right","font":"serif|sans","color":"#000000"},
  {"t":"line","x1":..,"y1":..,"x2":..,"y2":..,"lw":<qalinlik, 1..10>,"color":"#000000"},
  {"t":"rect","x":..,"y":..,"w":..,"h":..,"lw":<qalinlik>,"color":"#000080"},
  {"t":"image","x":..,"y":..,"w":..,"h":..}
 ]}
Qoidalar:
- Matnni HARFMA-HARF aniq ko'chir (til: o'zbek/rus/ingliz, apostroflar va maxsus harflar bilan), hech narsani qo'shma, tarjima qilma.
- Bir abzas/blokdagi qatorlar bitta "text" elementida, qator oxiri "\\n" bilan. Alohida joylashgan matnlar alohida element.
- text elementining x,y,w,h — matn egallagan aniq to'rtburchak. align — blok ichidagi tekislash.
- Bo'sh to'ldiriladigan chiziqlar (______) va tagiga chizilgan chiziqlar — "line" elementi (matnga ______ yozma). Matn tagiga chizilgan chiziq (underline) bo'lsa "underline":true.
- Ramka/hoshiya — "rect"; burchaklardagi belgilar va boshqa chiziqlar — "line".
- Rasm, logotip, shtamp, fotosurat bo'lsa — "image" (uning ichidagi matnni alohida yozma).
- Jadval bo'lsa: har bir katak matnini "text", katak chegaralarini "line" elementlari qilib ber.
- Rang: matn va chiziq rangi (#RRGGBB). Oq fon uchun element yozma.
- Faqat JSON, izohsiz."""

_FD = "/usr/share/fonts/truetype/"
FONTS = {("serif", False): [_FD + "liberation/LiberationSerif-Regular.ttf", _FD + "dejavu/DejaVuSerif.ttf"],
         ("serif", True): [_FD + "liberation/LiberationSerif-Bold.ttf", _FD + "dejavu/DejaVuSerif-Bold.ttf"],
         ("sans", False): [_FD + "liberation/LiberationSans-Regular.ttf", _FD + "dejavu/DejaVuSans.ttf"],
         ("sans", True): [_FD + "liberation/LiberationSans-Bold.ttf", _FD + "dejavu/DejaVuSans-Bold.ttf"]}


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _color(c, default="000000"):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(c or "").strip())
    return m.group(1).upper() if m else default


def _parse(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.M).strip()
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except ValueError:
        return None


def read_layout(raw):
    content = [{"type": "text", "text": PROMPT},
               {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(visionread._jpeg(raw)).decode("ascii")}}]
    models = ai_engine._models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""), [config.ANTHROPIC_MODEL])
    for model in models:
        for _ in range(2):
            try:
                out = ai_engine._anthropic_raw(model, content, 6000, SYSTEM, 120)
            except Exception as exc:  # noqa: BLE001
                log.warning("Maket o'qish xatosi (%s): %s", model, str(exc)[:200])
                continue
            js = _parse(out)
            if js and isinstance(js.get("elements"), list) and js["elements"]:
                return js
    return None


# ------------------------------------------------------------------ Word elementlari
class _Ids:
    n = 100


def _anchor(x_mm, y_mm, w_mm, h_mm, inner, name):
    _Ids.n += 1
    return ('<w:r %s><w:drawing><wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="%d" '
            'behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
            '<wp:positionH relativeFrom="page"><wp:posOffset>%d</wp:posOffset></wp:positionH>'
            '<wp:positionV relativeFrom="page"><wp:posOffset>%d</wp:posOffset></wp:positionV>'
            '<wp:extent cx="%d" cy="%d"/><wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
            '<wp:docPr id="%d" name="%s"/><wp:cNvGraphicFramePr/>%s</wp:anchor></w:drawing></w:r>'
            % (NS, 251650000 + _Ids.n, int(x_mm * EMU_MM), int(y_mm * EMU_MM), max(1, int(w_mm * EMU_MM)),
               max(1, int(h_mm * EMU_MM)), _Ids.n, name, inner))


def _shape(w_mm, h_mm, geom, ln_xml, txbx="", flip=""):
    cx, cy = max(1, int(w_mm * EMU_MM)), max(1, int(h_mm * EMU_MM))
    body = ('<wps:txbx><w:txbxContent>%s</w:txbxContent></wps:txbx>' % txbx) if txbx else ""
    bodypr = ('<wps:bodyPr lIns="0" tIns="0" rIns="0" bIns="0" wrap="none" anchor="t"><a:noAutofit/></wps:bodyPr>'
              if txbx else '<wps:bodyPr/>')
    return ('<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
            '<wps:wsp><wps:cNvSpPr%s/><wps:spPr><a:xfrm%s><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            '<a:prstGeom prst="%s"><a:avLst/></a:prstGeom><a:noFill/>%s</wps:spPr>%s%s</wps:wsp>'
            '</a:graphicData></a:graphic>' % (' txBox="1"' if txbx else "", flip, cx, cy, geom, ln_xml, body, bodypr))


def _ln(color, lw_mm):
    return ('<a:ln w="%d"><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:ln>' % (max(3000, int(lw_mm * EMU_MM)), color))


def _font_path(kind, bold):
    for p in FONTS.get((kind, bool(bold)), []) + FONTS[("serif", False)]:
        if os.path.exists(p):
            return p
    return None


def _text_w_mm(text, pt, kind, bold):
    """Matn kengligini (mm) PIL bilan o'lchaydi."""
    fp = _font_path(kind, bold)
    if not fp:
        return len(text) * pt * 0.5 * 0.3528
    f = ImageFont.truetype(fp, 100)
    return f.getlength(text) / 100.0 * pt * 0.3528


def _paras(text, pt, align, bold, italic, underline, color, font):
    face = "Times New Roman" if font == "serif" else "Arial"
    jc = {"center": "center", "right": "right"}.get(align, "left")
    out = []
    for line in str(text).split("\n"):
        rpr = ('<w:rFonts w:ascii="%s" w:hAnsi="%s" w:cs="%s"/>%s%s%s<w:color w:val="%s"/><w:sz w:val="%d"/><w:szCs w:val="%d"/>'
               % (face, face, face, "<w:b/>" if bold else "", "<w:i/>" if italic else "",
                  '<w:u w:val="single"/>' if underline else "", color, int(round(pt * 2)), int(round(pt * 2))))
        out.append('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="%d" w:lineRule="exact"/><w:jc w:val="%s"/></w:pPr>'
                   '<w:r><w:rPr>%s</w:rPr><w:t xml:space="preserve">%s</w:t></w:r></w:p>'
                   % (int(pt * 1.18 * 20), jc, rpr, escape(line)))
    return "".join(out)


def build_docx(layout, raw_img):
    im = Image.open(io.BytesIO(raw_img)).convert("RGB")
    iw, ih = im.size
    land = layout.get("landscape")
    if land is None:
        land = iw >= ih
    pw, ph = (297.0, 210.0) if land else (210.0, 297.0)
    k = min(pw / iw, ph / ih)                      # rasm -> mm (bir xil masshtab)
    wmm, hmm = iw * k, ih * k
    ox, oy = (pw - wmm) / 2, (ph - hmm) / 2
    mm_per_px = k

    def X(v):
        return ox + _num(v) / 1000.0 * wmm

    def Y(v):
        return oy + _num(v) / 1000.0 * hmm

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(pw), Mm(ph)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Mm(5)
    sec.header_distance = sec.footer_distance = Mm(0)
    host = doc.paragraphs[0] if doc.paragraphs else doc.add_paragraph()
    p = host._p
    pf = host.paragraph_format
    pf.space_before = pf.space_after = 0
    n_text = 0
    for el in layout.get("elements", [])[:400]:
        if not isinstance(el, dict):
            continue
        t = el.get("t")
        try:
            if t == "text" and str(el.get("text") or "").strip():
                x, y, w, h = X(el.get("x")), Y(el.get("y")), _num(el.get("w")) / 1000 * wmm, _num(el.get("h")) / 1000 * hmm
                lines = str(el["text"]).split("\n")
                size_mm = _num(el.get("size")) / 1000 * hmm
                if size_mm <= 0:
                    size_mm = h / max(1, len(lines))
                pt = max(6.0, min(72.0, size_mm / 0.3528 / 1.18))
                kind = "sans" if el.get("font") == "sans" else "serif"
                bold = bool(el.get("bold"))
                widest = max(_text_w_mm(ln, pt, kind, bold) for ln in lines)
                if w > 0 and widest > w * 1.04:
                    pt = max(6.0, pt * (w * 1.04) / widest)
                    widest = max(_text_w_mm(ln, pt, kind, bold) for ln in lines)
                box_w = max(w, widest) * 1.06 + 1
                box_h = len(lines) * pt * 1.18 * 0.3528 + 1
                al = el.get("align") if el.get("align") in ("left", "center", "right") else "left"
                if al == "center":
                    x = x + w / 2 - box_w / 2
                elif al == "right":
                    x = x + w - box_w
                xml = _anchor(x, y, box_w, box_h, _shape(box_w, box_h, "rect", "<a:ln><a:noFill/></a:ln>",
                                                          _paras(el["text"], pt, al, bold, bool(el.get("italic")),
                                                                 bool(el.get("underline")), _color(el.get("color")), kind)),
                              "Matn")
                p.append(parse_xml(xml))
                n_text += 1
            elif t == "line":
                x1, y1, x2, y2 = X(el.get("x1")), Y(el.get("y1")), X(el.get("x2")), Y(el.get("y2"))
                lw = max(0.15, min(3.0, _num(el.get("lw"), 1.5) * mm_per_px))
                flip = ' flipV="1"' if (x2 - x1) * (y2 - y1) < 0 else ""
                xml = _anchor(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1),
                              _shape(abs(x2 - x1), abs(y2 - y1), "line", _ln(_color(el.get("color")), lw), flip=flip), "Chiziq")
                p.append(parse_xml(xml))
            elif t == "rect":
                x, y, w, h = X(el.get("x")), Y(el.get("y")), _num(el.get("w")) / 1000 * wmm, _num(el.get("h")) / 1000 * hmm
                lw = max(0.15, min(3.0, _num(el.get("lw"), 1.5) * mm_per_px))
                p.append(parse_xml(_anchor(x, y, w, h, _shape(w, h, "rect", _ln(_color(el.get("color")), lw)), "Ramka")))
            elif t == "image":
                x0, y0 = int(_num(el.get("x")) / 1000 * iw), int(_num(el.get("y")) / 1000 * ih)
                x1c, y1c = min(iw, x0 + int(_num(el.get("w")) / 1000 * iw)), min(ih, y0 + int(_num(el.get("h")) / 1000 * ih))
                if x1c - x0 < 8 or y1c - y0 < 8:
                    continue
                buf = io.BytesIO()
                im.crop((x0, y0, x1c, y1c)).save(buf, "PNG")
                buf.seek(0)
                rid, _img = doc.part.get_or_add_image(buf)
                wm, hm = (x1c - x0) * mm_per_px, (y1c - y0) * mm_per_px
                inner = ('<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
                         '<pic:nvPicPr><pic:cNvPr id="0" name="Rasm"/><pic:cNvPicPr/></pic:nvPicPr>'
                         '<pic:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                         '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
                         '</pic:pic></a:graphicData></a:graphic>' % (rid, int(wm * EMU_MM), int(hm * EMU_MM)))
                p.append(parse_xml(_anchor(ox + x0 * mm_per_px, oy + y0 * mm_per_px, wm, hm, inner, "Rasm")))
        except Exception:  # noqa: BLE001
            log.warning("Element qo'shilmadi: %s", str(el)[:120], exc_info=True)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue(), n_text


def plain_docx(text):
    doc = Document()
    for ln in str(text).split("\n"):
        doc.add_paragraph(ln)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def to_pdf(docx_bytes):
    import convert
    tmp = tempfile.mkdtemp(prefix="imgdoc_")
    try:
        src = os.path.join(tmp, "input.docx")
        with open(src, "wb") as fh:
            fh.write(docx_bytes)
        with open(convert.run_convert(src, "docx", "pdf", tmp), "rb") as fh:
            return fh.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def process(raw):
    """(docx_bytes, pdf_bytes|None, rejim) - rejim: 'maket' yoki 'matn'."""
    lay = read_layout(raw)
    if lay:
        data, n = build_docx(lay, raw)
        mode = "maket"
    else:
        text = visionread.read_text(raw)
        if len(text) < 3:
            raise ValueError("Rasmdan hech narsa o'qilmadi")
        data, mode = plain_docx(text), "matn"
    try:
        pdf = to_pdf(data)
    except Exception:  # noqa: BLE001
        log.warning("PDF qilib bo'lmadi", exc_info=True)
        pdf = None
    return data, pdf, mode


# ------------------------------------------------------------------ bot
def install(app, helpers):
    from telegram import InputFile
    from telegram.constants import ParseMode
    from telegram.ext import ApplicationHandlerStop, MessageHandler, filters
    H = helpers
    PRICE = int("".join(ch for ch in os.environ.get("IMGDOC_PRICE", "") if ch.isdigit()) or 0)
    LIMIT = int("".join(ch for ch in os.environ.get("IMGDOC_DAILY", "") if ch.isdigit()) or 15)
    used = {}

    def quota_ok(uid):
        day = time.strftime("%Y-%m-%d")
        d = used.setdefault(uid, [day, 0])
        if d[0] != day:
            d[:] = [day, 0]
        return d[1] < LIMIT

    async def on_msg(update, context):
        msg = update.effective_message
        if not msg:
            return
        text = (msg.text or "").strip()
        if text == LABEL:
            context.user_data["imgdoc"] = True
            pr = ("💰 Narx: %s so'm" % PRICE) if PRICE else "🆓 Bepul"
            await msg.reply_text(
                "🖼 <b>Rasmdan Word</b>\n\nHujjat, titul varag'i, blank, konspekt yoki jadval rasmini yuboring. "
                "Bot uni <b>rasmdagi ko'rinishda tahrirlanadigan Word</b> qilib beradi (PDF ham beriladi): matn, chiziqlar, "
                "ramka va rasmlar o'z joyida.\n\n💡 Aniq natija uchun rasmni <b>fayl</b> qilib yuboring (siqilmasin), "
                "yorug' joyda, to'g'ri tushiring.\n" + pr + "\nBekor qilish: /cancel", parse_mode=ParseMode.HTML)
            raise ApplicationHandlerStop
        if not context.user_data.get("imgdoc"):
            return
        if text.startswith("/") or text in H.get("labels", ()):
            context.user_data.pop("imgdoc", None)
            return
        raw = None
        if getattr(msg, "photo", None):
            f = await context.bot.get_file(msg.photo[-1].file_id)
            raw = bytes(await f.download_as_bytearray())
        elif getattr(msg, "document", None) and (msg.document.mime_type or "").startswith("image/"):
            if (msg.document.file_size or 0) > 15 * 1024 * 1024:
                await msg.reply_text("Rasm 15 MB dan oshmasin.")
                raise ApplicationHandlerStop
            f = await context.bot.get_file(msg.document.file_id)
            raw = bytes(await f.download_as_bytearray())
        else:
            await msg.reply_text("Rasm yuboring (foto yoki rasm fayli).")
            raise ApplicationHandlerStop
        uid = update.effective_user.id
        if not H["is_free"](uid) and not quota_ok(uid):
            await msg.reply_text("Bugungi chegara (%d ta rasm) tugadi. Ertaga urinib ko'ring." % LIMIT)
            raise ApplicationHandlerStop
        charged = False
        if PRICE and not H["is_free"](uid):
            pay = H["payments"]
            if pay.get_balance(uid) < PRICE or not pay.take_balance(uid, PRICE, reason="imgdoc"):
                await msg.reply_text("❗ Balans yetmaydi. «💳 Balans va to'lov» orqali to'ldiring.")
                raise ApplicationHandlerStop
            charged = True
        status = await msg.reply_text("⏳ Rasm tahlil qilinmoqda, 20–60 soniya...")
        try:
            docx_b, pdf_b, mode = await asyncio.wait_for(asyncio.to_thread(process, raw), timeout=240)
        except Exception as exc:  # noqa: BLE001
            log.warning("Rasmdan Word xatosi", exc_info=True)
            if charged:
                try:
                    H["payments"].add_balance(uid, PRICE, "imgdoc:refund")
                except Exception:  # noqa: BLE001
                    pass
            await status.edit_text("❌ Tayyorlab bo'lmadi" + (", pul qaytarildi" if charged else "") +
                                   ". Rasmni aniqroq, yorug'roq va to'g'ri tushirib qayta yuboring.\n" + html.escape(str(exc)[:100]))
            raise ApplicationHandlerStop
        d = used.setdefault(uid, [time.strftime("%Y-%m-%d"), 0])
        d[1] += 1
        chat = msg.chat_id
        await context.bot.send_document(chat, InputFile(io.BytesIO(docx_b), filename="rasm_word.docx"),
                                        caption="✅ Word (tahrirlash mumkin)" +
                                                ("" if mode == "maket" else "\nℹ️ Joylashuvni aniqlab bo'lmadi, faqat matn berildi."))
        if pdf_b:
            await context.bot.send_document(chat, InputFile(io.BytesIO(pdf_b), filename="rasm_pdf.pdf"), caption="📄 PDF")
        await status.delete()
        await msg.reply_text("Yana rasm yuborishingiz mumkin. Chiqish uchun pastdagi menyudan tanlang.")
        raise ApplicationHandlerStop

    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, on_msg), group=-10)
