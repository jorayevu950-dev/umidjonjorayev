# -*- coding: utf-8 -*-
"""🖼 Fayldan rasmlar: Word / PowerPoint / Excel / PDF (va eski .doc/.ppt/.xls, OpenDocument) ichidagi rasmlarni ajratib beradi."""
import asyncio
import hashlib
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from xml.etree import ElementTree as ET

log = logging.getLogger("extract")
LABEL = "🖼 Fayldan rasmlar"
IMG_EXT = {"png", "jpg", "jpeg", "gif", "bmp", "tif", "tiff", "webp"}
VEC_EXT = {"emf", "wmf"}
MAX_IN = 20 * 1024 * 1024            # Telegram bot yuklab ola oladigan chegara
MAX_UNZIP = 400 * 1024 * 1024
MIN_SIDE = 32                        # shundan kichik (belgi, chiziq) rasmlar tashlab yuboriladi
OLD = {"doc": "docx", "ppt": "pptx", "xls": "xlsx", "rtf": "docx"}

R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"


def _natural(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def _size_ok(data):
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        return min(im.size) >= MIN_SIDE
    except Exception:  # noqa: BLE001
        return len(data) > 2000


def _lo_convert(data, name, target_ext, timeout=90):
    """LibreOffice orqali formatni o'zgartirish (eski .doc -> .docx, .emf -> .png)."""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return None
    d = tempfile.mkdtemp(prefix="ex_")
    try:
        src = os.path.join(d, "in_" + re.sub(r"[^A-Za-z0-9._-]", "_", name)[-40:])
        with open(src, "wb") as f:
            f.write(data)
        subprocess.run([exe, "--headless", "-env:UserInstallation=file://" + os.path.join(d, "prof"), "--convert-to", target_ext,
                        "--outdir", d, src], capture_output=True, timeout=timeout)
        out = os.path.splitext(src)[0] + "." + target_ext
        if os.path.exists(out):
            with open(out, "rb") as f:
                return f.read()
    except Exception:  # noqa: BLE001
        log.warning("LibreOffice konvertatsiya xatosi", exc_info=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return None


# ------------------------------------------------------------------ Office (zip) fayllari
def _rels(z, path):
    """{rId: target_abs} — bog'lanishlar fayli."""
    try:
        root = ET.fromstring(z.read(path))
    except Exception:  # noqa: BLE001
        return {}
    base = os.path.dirname(os.path.dirname(path))
    out = {}
    for r in root.iter(REL):
        t = r.get("Target") or ""
        if r.get("TargetMode") == "External":
            continue
        t = t.lstrip("/") if t.startswith("/") else os.path.normpath(os.path.join(base, t)).replace("\\", "/")
        out[r.get("Id")] = t
    return out


def _office(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    if sum(i.file_size for i in z.infolist()) > MAX_UNZIP or len(names) > 20000:
        raise ValueError("Fayl juda katta")
    media = [n for n in names if re.search(r"(^|/)(media|Pictures)/[^/]+$", n)]
    order = []                                      # (yorliq, ichki yo'l)
    seen = set()
    if "word/document.xml" in names:
        rels = _rels(z, "word/_rels/document.xml.rels")
        xml = z.read("word/document.xml").decode("utf8", "ignore")
        for rid in re.findall(r'r:(?:embed|link|id)="([^"]+)"', xml):
            p = rels.get(rid)
            if p in media and p not in seen:
                seen.add(p)
                order.append(("", p))
    elif any(n.startswith("ppt/slides/slide") for n in names):
        slides = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=_natural)
        for sl in slides:
            num = int(re.search(r"(\d+)\.xml$", sl).group(1))
            rels = _rels(z, "ppt/slides/_rels/%s.rels" % os.path.basename(sl))
            xml = z.read(sl).decode("utf8", "ignore")
            k = 0
            for rid in re.findall(r'r:(?:embed|link)="([^"]+)"', xml):
                p = rels.get(rid)
                if p in media and p not in seen:
                    seen.add(p)
                    k += 1
                    order.append(("slayd%02d_%d" % (num, k), p))
    for p in sorted((m for m in media if m not in seen), key=_natural):
        order.append(("", p))
    out = []
    for label, p in order:
        ext = p.rsplit(".", 1)[-1].lower()
        out.append((label, ext, z.read(p)))
    return out


# ------------------------------------------------------------------ PDF
def _pdf_fitz(data):
    import fitz  # PyMuPDF
    doc = fitz.open(stream=data, filetype="pdf")
    out, seen = [], set()
    for pno in range(len(doc)):
        k = 0
        for img in doc[pno].get_images(full=True):
            xref = img[0]
            if xref in seen:
                continue
            seen.add(xref)
            try:
                info = doc.extract_image(xref)
                ext, blob = (info.get("ext") or "png").lower(), info["image"]
                if ext not in IMG_EXT:
                    raise ValueError(ext)
            except Exception:  # noqa: BLE001
                try:
                    pix = fitz.Pixmap(doc, xref)
                    if pix.n - pix.alpha > 3:
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    ext, blob = "png", pix.tobytes("png")
                except Exception:  # noqa: BLE001
                    continue
            k += 1
            out.append(("bet%02d_%d" % (pno + 1, k), ext, blob))
    return out


def _pdf_poppler(data):
    exe = shutil.which("pdfimages")
    if not exe:
        return None
    d = tempfile.mkdtemp(prefix="exp_")
    try:
        src = os.path.join(d, "in.pdf")
        with open(src, "wb") as f:
            f.write(data)
        subprocess.run([exe, "-all", src, os.path.join(d, "img")], capture_output=True, timeout=120)
        out = []
        for fn in sorted(os.listdir(d), key=_natural):
            if fn.startswith("img-"):
                with open(os.path.join(d, fn), "rb") as f:
                    out.append(("", fn.rsplit(".", 1)[-1].lower(), f.read()))
        return out
    except Exception:  # noqa: BLE001
        return None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _pdf_jpeg_scan(data):
    """Oxirgi chora: PDF ichidagi JPEG (DCTDecode) oqimlarini to'g'ridan-to'g'ri kesib oladi."""
    out = []
    for m in re.finditer(rb"/DCTDecode.*?stream\r?\n", data, re.S):
        start = m.end()
        end = data.find(b"endstream", start)
        blob = data[start:end].rstrip(b"\r\n")
        if blob[:2] == b"\xff\xd8":
            out.append(("", "jpg", blob))
    return out


def _pdf(data):
    for fn in (_pdf_fitz, _pdf_poppler):
        try:
            res = fn(data)
            if res is not None:
                return res
        except ImportError:
            continue
        except Exception:  # noqa: BLE001
            log.warning("PDF rasm ajratish xatosi (%s)", fn.__name__, exc_info=True)
    return _pdf_jpeg_scan(data)


# ------------------------------------------------------------------ asosiy
def extract(data, filename):
    """-> (rasmlar [(nom, kengaytma, bayt)], izoh). Rasmlar tartiblangan, takrorlar va mayda belgilar olib tashlangan."""
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    note = ""
    if ext in OLD:
        conv = _lo_convert(data, filename, OLD[ext])
        if not conv:
            raise ValueError("Eski format (.%s) ochilmadi. Faylni .%s qilib saqlab yuboring." % (ext, OLD[ext]))
        data, ext = conv, OLD[ext]
    if ext == "pdf" or data[:5] == b"%PDF-":
        raw = _pdf(data)
    elif ext in ("docx", "docm", "pptx", "pptm", "xlsx", "xlsm", "odt", "odp", "ods") or data[:2] == b"PK":
        raw = _office(data)
    elif ext in IMG_EXT:
        raise ValueError("Bu o'zi rasm. Word, PowerPoint, Excel yoki PDF fayl yuboring.")
    else:
        raise ValueError("Bu format qo'llab-quvvatlanmaydi. Word (.docx), PowerPoint (.pptx), Excel (.xlsx) yoki PDF yuboring.")
    out, seen, skipped = [], set(), 0
    for label, e, blob in raw:
        if e in VEC_EXT:                                # EMF/WMF -> PNG
            png = _lo_convert(blob, "v." + e, "png", 40) if len(out) < 40 else None
            if not png:
                skipped += 1
                continue
            e, blob = "png", png
        if e not in IMG_EXT:
            continue
        h = hashlib.sha1(blob).hexdigest()
        if h in seen or not _size_ok(blob):
            continue
        seen.add(h)
        out.append((label, "jpg" if e == "jpeg" else e, blob))
    if skipped:
        note = "%d ta vektor rasm (EMF/WMF) o'zgartirilmadi." % skipped
    named = []
    for i, (label, e, blob) in enumerate(out, 1):
        named.append(((label or "rasm%02d" % i) + "." + e, blob))
    # bir xil nomlar bo'lsa (masalan, slayd ichida) raqam qo'shamiz
    cnt = {}
    final = []
    for nm, blob in named:
        cnt[nm] = cnt.get(nm, 0) + 1
        final.append((nm if cnt[nm] == 1 else nm.replace(".", "_%d." % cnt[nm]), blob))
    return final, note


def make_pdf(images):
    """Har bir rasm A4 betga sig'diriladi (yo'nalishi rasmga qarab tanlanadi)."""
    from PIL import Image
    pages = []
    for _nm, blob in images:
        try:
            im = Image.open(io.BytesIO(blob))
            im.load()
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            pw, ph = (1754, 1240) if im.width > im.height else (1240, 1754)
            m = 60
            k = min((pw - 2 * m) / im.width, (ph - 2 * m) / im.height)
            nw, nh = max(1, int(im.width * k)), max(1, int(im.height * k))
            im = im.resize((nw, nh), Image.LANCZOS)
            page = Image.new("RGB", (pw, ph), (255, 255, 255))
            page.paste(im, ((pw - nw) // 2, (ph - nh) // 2))
            pages.append(page)
        except Exception:  # noqa: BLE001
            log.warning("PDF uchun rasm o'qilmadi: %s", _nm, exc_info=True)
    if not pages:
        raise ValueError("rasm yo'q")
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=150.0)
    return out.getvalue()


def make_zip(images):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        for nm, blob in images:
            z.writestr(nm, blob)
    return b.getvalue()


def preview_jpeg(blob):
    """Telegram albom uchun: kichraytirilgan JPEG (aks holda 'photo' sifatida qabul qilinmasligi mumkin)."""
    from PIL import Image
    im = Image.open(io.BytesIO(blob))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    im.thumbnail((2000, 2000))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=88)
    b.seek(0)
    return b


# ------------------------------------------------------------------ bot
def install(app, helpers):
    from telegram import InputFile, InputMediaPhoto
    from telegram.ext import ApplicationHandlerStop, MessageHandler, filters
    labels = helpers.get("labels", ())

    async def on_msg(update, context):
        msg = update.effective_message
        if not msg:
            return
        text = (msg.text or "").strip()
        if text == LABEL:
            context.user_data["ex"] = True
            await msg.reply_text(
                "🖼 <b>Fayldan rasmlar</b>\n\nWord (.docx), PowerPoint (.pptx), Excel (.xlsx) yoki PDF faylni yuboring — "
                "ichidagi barcha rasmlarni asl sifatida ajratib beraman.\n\nBir nechta faylni ketma-ket yuborsangiz bo'ladi. "
                "Chiqish uchun menyudan boshqa bo'limni tanlang.", parse_mode="HTML")
            raise ApplicationHandlerStop
        if not context.user_data.get("ex"):
            return
        if text.startswith("/") or (text and (text in labels or "Admin panel" in text or "Hisob-kitob" in text or "Foydalanuvchilarim" in text or "Yangilik yuborish" in text or "Hisobot" in text or "Asosiy menyu" in text)):
            context.user_data.pop("ex", None)
            return
        doc = msg.document
        if not doc:
            if msg.photo:
                await msg.reply_text("Bu rasm. Rasmlari olinadigan Word, PowerPoint, Excel yoki PDF faylni yuboring.")
                raise ApplicationHandlerStop
            return
        if (doc.file_size or 0) > MAX_IN:
            await msg.reply_text("Fayl 20 MB dan oshmasin (Telegram chegarasi).")
            raise ApplicationHandlerStop
        status = await msg.reply_text("⏳ Rasmlar qidirilyapti...")
        try:
            f = await context.bot.get_file(doc.file_id)
            data = bytes(await f.download_as_bytearray())
            name = doc.file_name or "fayl"
            images, note = await asyncio.wait_for(asyncio.to_thread(extract, data, name), timeout=240)
        except ValueError as exc:
            await status.edit_text("❗ " + str(exc))
            raise ApplicationHandlerStop
        except Exception:  # noqa: BLE001
            log.warning("Rasm ajratish xatosi", exc_info=True)
            await status.edit_text("❌ Faylni o'qib bo'lmadi. Buzilmagan fayl yuboring.")
            raise ApplicationHandlerStop
        if not images:
            await status.edit_text("Bu faylda rasm topilmadi" + (". " + note if note else "."))
            raise ApplicationHandlerStop
        await status.edit_text("✅ %d ta rasm topildi, yuboryapman..." % len(images))
        base = re.sub(r"[^\w.-]+", "_", os.path.splitext(name)[0])[:40] or "fayl"
        sent = False
        try:
            pdf = await asyncio.to_thread(make_pdf, images)
            await msg.reply_document(io.BytesIO(pdf), filename="%s_rasmlar.pdf" % base,
                                     caption="📄 %d ta rasm PDF shaklida%s" % (len(images), ("\n" + note) if note else ""))
            sent = True
        except Exception:  # noqa: BLE001
            log.warning("PDF yuborishda xato", exc_info=True)
        try:
            zdata = make_zip(images)
            await msg.reply_document(io.BytesIO(zdata), filename="%s_rasmlar.zip" % base,
                                     caption="🗜 Asl sifatdagi rasmlar (ZIP)")
            sent = True
        except Exception:  # noqa: BLE001
            log.warning("ZIP yuborishda xato", exc_info=True)
        if sent:
            try:
                await status.delete()
            except Exception:  # noqa: BLE001
                pass
        else:
            await status.edit_text("❌ Yuborib bo'lmadi. Qayta urinib ko'ring.")
        raise ApplicationHandlerStop

    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, on_msg), group=-6)
