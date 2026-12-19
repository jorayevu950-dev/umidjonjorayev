# -*- coding: utf-8 -*-
"""PDF vositalari: birlashtirish, ajratish, siqish, PDF -> Word, Word -> PDF."""
import asyncio
import html
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

log = logging.getLogger("pdftools")

LABEL = "📄 PDF vositalari"
MAX_IN = 20 * 1024 * 1024
MAX_FILES = 15

MODES = {
    "merge": "🔗 PDF larni birlashtirish",
    "split": "✂️ PDF dan betlarni ajratish",
    "compress": "🗜 Fayl hajmini kamaytirish",
    "topdf": "📝➡️📄 Word → PDF",
    "toword": "📄➡️📝 PDF → Word",
}


# ------------------------------------------------------------------ amallar
def _open_reader(data):
    from pypdf import PdfReader
    return PdfReader(io.BytesIO(data))


def page_count(data):
    try:
        return len(_open_reader(data).pages)
    except ImportError:
        import fitz
        d = fitz.open(stream=data, filetype="pdf")
        try:
            return d.page_count
        finally:
            d.close()


def merge(files):
    """[bytes] -> bytes"""
    try:
        from pypdf import PdfWriter
        w = PdfWriter()
        for f in files:
            w.append(io.BytesIO(f))
        out = io.BytesIO()
        w.write(out)
        return out.getvalue()
    except ImportError:
        import fitz
        out = fitz.open()
        for f in files:
            src = fitz.open(stream=f, filetype="pdf")
            out.insert_pdf(src)
            src.close()
        b = out.tobytes(garbage=3, deflate=True)
        out.close()
        return b


def parse_ranges(text, n):
    """'1-3, 5, 8-' -> [0,1,2,4,7,...] (0 dan boshlanadigan indekslar)."""
    idx = []
    for part in re.split(r"[,\s;]+", text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:\s*[-–—]\s*(\d*))?", part)
        if not m:
            raise ValueError("«%s» tushunarsiz. Masalan: 1-3, 5, 8-10" % part)
        a = int(m.group(1))
        b = a if m.group(2) is None else (int(m.group(2)) if m.group(2) else n)
        if a < 1 or b < a or b > n:
            raise ValueError("Betlar 1 dan %d gacha bo'lsin (yozilgan: %s)." % (n, part))
        idx.extend(range(a - 1, b))
    if not idx:
        raise ValueError("Bet raqamlarini yozing. Masalan: 1-3, 5")
    return idx


def extract_pages(data, idx):
    try:
        from pypdf import PdfReader, PdfWriter
        rd = PdfReader(io.BytesIO(data))
        w = PdfWriter()
        for i in idx:
            w.add_page(rd.pages[i])
        out = io.BytesIO()
        w.write(out)
        return out.getvalue()
    except ImportError:
        import fitz
        src = fitz.open(stream=data, filetype="pdf")
        src.select(list(idx))
        b = src.tobytes(garbage=3, deflate=True)
        src.close()
        return b


def split_all(data):
    """Har bir bet alohida PDF -> ZIP baytlari."""
    n = page_count(data)
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(n):
            z.writestr("bet_%03d.pdf" % (i + 1), extract_pages(data, [i]))
    return mem.getvalue(), n


LEVELS = {  # daraja: (pdf: dpi_threshold, dpi_target, sifat), (rasm: eng katta tomon px, sifat)
    1: {"dpi": (200, 150, 80), "side": 2400, "q": 85},
    2: {"dpi": (150, 110, 60), "side": 1800, "q": 72},
    3: {"dpi": (110, 80, 40), "side": 1200, "q": 55},
}
COMPRESS_EXT = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".docx", ".pptx", ".xlsx")


def compress(data, level=2):
    """PDF -> (yangi_bayt). Hajm kamaymasa, asl fayl qaytadi."""
    lv = LEVELS.get(level, LEVELS[2])["dpi"]
    best = data
    try:
        import fitz
        doc = fitz.open(stream=data, filetype="pdf")
        try:
            if hasattr(doc, "rewrite_images"):
                try:
                    doc.rewrite_images(dpi_threshold=lv[0], dpi_target=lv[1], quality=lv[2])
                except Exception:  # noqa: BLE001
                    log.warning("rewrite_images ishlamadi", exc_info=True)
            cand = doc.tobytes(garbage=4, deflate=True, clean=True)
        finally:
            doc.close()
        if len(cand) < len(best):
            best = cand
    except ImportError:
        try:
            from pypdf import PdfReader, PdfWriter
            rd = PdfReader(io.BytesIO(data))
            w = PdfWriter()
            for p in rd.pages:
                w.add_page(p)
            for p in w.pages:
                try:
                    p.compress_content_streams()
                except Exception:  # noqa: BLE001
                    pass
                for img in p.images:
                    try:
                        img.replace(img.image, quality=lv[2])
                    except Exception:  # noqa: BLE001
                        pass
            out = io.BytesIO()
            w.write(out)
            if len(out.getvalue()) < len(best):
                best = out.getvalue()
        except Exception:  # noqa: BLE001
            log.warning("pypdf siqish xatosi", exc_info=True)
    return best


def compress_image_bytes(data, ext, level=2):
    """Rasmni kichraytiradi (format o'zgarmaydi). Kichraymasa, asl bayt qaytadi."""
    from PIL import Image
    cfg = LEVELS.get(level, LEVELS[2])
    im = Image.open(io.BytesIO(data))
    im.load()
    ext = ext.lower().lstrip(".")
    side = cfg["side"]
    if max(im.size) > side:
        k = side / float(max(im.size))
        im = im.resize((max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k))), Image.LANCZOS)
    out = io.BytesIO()
    if ext in ("jpg", "jpeg"):
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        im.save(out, "JPEG", quality=cfg["q"], optimize=True, progressive=True)
    elif ext == "png":
        if level == 3 and im.mode in ("RGB", "RGBA"):
            try:
                im = im.quantize(256, method=Image.FASTOCTREE if im.mode == "RGBA" else Image.MEDIANCUT)
            except Exception:  # noqa: BLE001
                pass
        im.save(out, "PNG", optimize=True)
    elif ext == "webp":
        im.save(out, "WEBP", quality=cfg["q"], method=6)
    else:
        return data
    res = out.getvalue()
    return res if len(res) < len(data) else data


def compress_office(data, level=2):
    """docx / pptx / xlsx ichidagi rasmlarni siqadi. Boshqa qismlar o'zgarmaydi."""
    import zipfile
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zout:
        for info in zin.infolist():
            raw = zin.read(info.filename)
            low = info.filename.lower()
            if "/media/" in low and low.rsplit(".", 1)[-1] in ("jpg", "jpeg", "png", "webp") and len(raw) > 30000:
                try:
                    raw = compress_image_bytes(raw, low.rsplit(".", 1)[-1], level)
                except Exception:  # noqa: BLE001
                    log.warning("Ofis rasmini siqib bo'lmadi: %s", info.filename, exc_info=True)
            zout.writestr(info, raw, compress_type=zipfile.ZIP_DEFLATED)
    res = out.getvalue()
    return res if len(res) < len(data) else data


def compress_any(data, name, level=2):
    """Fayl turiga qarab siqadi -> (bayt, chiqish kengaytmasi)."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".pdf":
        return compress(data, level), ".pdf"
    if ext in (".jpg", ".jpeg", ".png", ".webp"):
        return compress_image_bytes(data, ext, level), ext
    if ext in (".docx", ".pptx", ".xlsx"):
        return compress_office(data, level), ext
    raise ValueError("Bu fayl turi qo'llab-quvvatlanmaydi")


def pdf_to_word(data):
    from pdf2docx import Converter
    d = tempfile.mkdtemp(prefix="pt_")
    try:
        src, dst = os.path.join(d, "in.pdf"), os.path.join(d, "out.docx")
        with open(src, "wb") as fh:
            fh.write(data)
        cv = Converter(src)
        try:
            cv.convert(dst)
        finally:
            cv.close()
        with open(dst, "rb") as fh:
            return fh.read()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def soffice_path():
    return shutil.which("soffice") or shutil.which("libreoffice")


def word_to_pdf(data, ext="docx"):
    exe = soffice_path()
    if not exe:
        raise RuntimeError("Word → PDF uchun serverda LibreOffice yo'q.")
    d = tempfile.mkdtemp(prefix="pt_")
    try:
        src = os.path.join(d, "in." + ext)
        with open(src, "wb") as fh:
            fh.write(data)
        subprocess.run([exe, "--headless", "--convert-to", "pdf", "--outdir", d, src], capture_output=True, timeout=170)
        p = os.path.join(d, "in.pdf")
        if not os.path.exists(p):
            raise RuntimeError("Word faylni PDF ga o'tkazib bo'lmadi.")
        with open(p, "rb") as fh:
            return fh.read()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _level_kb():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🟢 Yengil (sifat yuqori)", callback_data="pt:lv:1")],
        [InlineKeyboardButton("🟡 O'rtacha (tavsiya)", callback_data="pt:lv:2")],
        [InlineKeyboardButton("🔴 Kuchli (eng kichik hajm)", callback_data="pt:lv:3")],
        [InlineKeyboardButton("⬅️ Boshqa vosita", callback_data="pt:back")]])


def _kb(mode=None, nfiles=0):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    if mode is None:
        rows = [[InlineKeyboardButton(t, callback_data="pt:m:" + k)] for k, t in MODES.items()]
        return InlineKeyboardMarkup(rows)
    rows = []
    if mode == "merge" and nfiles >= 2:
        rows.append([InlineKeyboardButton("✅ Birlashtirish (%d ta fayl)" % nfiles, callback_data="pt:go")])
    rows.append([InlineKeyboardButton("⬅️ Boshqa vosita", callback_data="pt:back")])
    return InlineKeyboardMarkup(rows)


HINTS = {
    "merge": "PDF fayllarni ketma-ket yuboring (2 tadan %d tagacha). Hammasini yuborib bo'lgach, «Birlashtirish» tugmasini bosing. Tartib yuborilgan tartibda bo'ladi." % MAX_FILES,
    "split": "PDF faylni yuboring. Keyin qaysi betlar kerakligini so'rayman (masalan: 1-3, 5). Hammasini alohida-alohida olish uchun «hammasi» deb yozasiz.",
    "compress": "Faylni yuboring, hajmini kamaytirib beraman. Qabul qilinadi: PDF, rasm (JPG, PNG, WEBP), Word (.docx), PowerPoint (.pptx), Excel (.xlsx). Keyin siqish darajasini tanlaysiz.",
    "topdf": "Word (.docx) faylni yuboring, PDF qilib beraman.",
    "toword": "PDF faylni yuboring, tahrirlanadigan Word (.docx) qilib beraman. Matnli PDF yaxshi o'tadi, skaner qilingan PDF o'tmaydi.",
}


# ------------------------------------------------------------------ bot
def install(app, helpers):
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters
    labels = set(helpers.get("labels", ()))

    def _st(context):
        return context.user_data.setdefault("pt", {"mode": None, "files": [], "wait_split": None})

    async def on_label(update, context):
        msg = update.effective_message
        if not msg or (msg.text or "").strip() != LABEL:
            return
        context.user_data["pt"] = {"mode": None, "files": [], "wait_split": None}
        await msg.reply_text("📄 <b>PDF vositalari</b>\n\nKerakli vositani tanlang:", parse_mode="HTML", reply_markup=_kb())
        raise ApplicationHandlerStop

    async def on_cb(update, context):
        q = update.callback_query
        if not q or not (q.data or "").startswith("pt:"):
            return
        await q.answer()
        st = _st(context)
        d = q.data
        if d == "pt:back":
            context.user_data["pt"] = {"mode": None, "files": [], "wait_split": None}
            await q.message.edit_text("📄 <b>PDF vositalari</b>\n\nKerakli vositani tanlang:", parse_mode="HTML", reply_markup=_kb())
        elif d.startswith("pt:m:"):
            mode = d.split(":")[2]
            if mode not in MODES:
                raise ApplicationHandlerStop
            if mode == "topdf" and not soffice_path():
                await q.message.reply_text("ℹ️ Word → PDF hozircha serverda mavjud emas. Boshqa vositani tanlang.")
                raise ApplicationHandlerStop
            context.user_data["pt"] = {"mode": mode, "files": [], "wait_split": None}
            await q.message.edit_text("<b>%s</b>\n\n%s" % (MODES[mode], HINTS[mode]), parse_mode="HTML", reply_markup=_kb(mode))
        elif d.startswith("pt:lv:") and st.get("mode") == "compress":
            comp = st.get("comp")
            if not comp:
                await q.message.reply_text("Avval faylni yuboring.")
                raise ApplicationHandlerStop
            data, name = comp
            lvl = int(d.split(":")[2])
            note = await q.message.reply_text("⏳ Siqilyapti...")
            try:
                res, ext = await asyncio.wait_for(asyncio.to_thread(compress_any, data, name, lvl), timeout=240)
                a_, b_ = len(data), len(res)
                base = re.sub(r"[^\w.-]+", "_", os.path.splitext(name)[0])[:40] or "fayl"
                def _sz(n):
                    return ("%.1f MB" % (n / 1048576)) if n >= 1048576 else ("%d KB" % max(1, n // 1024))
                if b_ < a_:
                    cap = "✅ Hajmi kamaytirildi: %s → %s (−%d%%)" % (_sz(a_), _sz(b_), round((a_ - b_) * 100 / a_))
                else:
                    cap = "ℹ️ Bu fayl allaqachon yengil, sezilarli kamaytirib bo'lmadi. Kuchliroq darajani sinab ko'ring."
                await q.message.reply_document(io.BytesIO(res), filename=base + "_kichik" + ext, caption=cap)
                await note.delete()
                st["comp"] = None
            except ValueError as exc:
                await note.edit_text("❗ " + str(exc))
            except Exception:  # noqa: BLE001
                log.warning("siqish xatosi", exc_info=True)
                await note.edit_text("❌ Faylni siqib bo'lmadi. Buzilmagan fayl yuboring.")
        elif d == "pt:go" and st.get("mode") == "merge":
            if len(st["files"]) < 2:
                await q.message.reply_text("Kamida 2 ta PDF yuboring.")
                raise ApplicationHandlerStop
            note = await q.message.reply_text("⏳ Birlashtirilyapti...")
            try:
                res = await asyncio.wait_for(asyncio.to_thread(merge, [b for _n, b in st["files"]]), timeout=180)
                await q.message.reply_document(io.BytesIO(res), filename="birlashtirilgan.pdf", caption="✅ %d ta PDF birlashtirildi" % len(st["files"]))
                await note.delete()
                st["files"] = []
            except Exception:  # noqa: BLE001
                log.warning("merge xatosi", exc_info=True)
                await note.edit_text("❌ Birlashtirib bo'lmadi. Fayllar buzilmaganini tekshiring.")
        raise ApplicationHandlerStop

    async def on_msg(update, context):
        msg = update.effective_message
        if not msg:
            return
        st = context.user_data.get("pt")
        text = (msg.text or "").strip()
        if not st or not st.get("mode"):
            return
        if text.startswith("/") or (text and (text in labels or "Admin panel" in text)):
            context.user_data.pop("pt", None)
            return
        mode = st["mode"]
        # betlar diapazoni javobi
        if st.get("wait_split") is not None and text:
            data, name = st["wait_split"]
            n = page_count(data)
            try:
                if text.lower() in ("hammasi", "hamma", "all", "barchasi"):
                    z, cnt = await asyncio.to_thread(split_all, data)
                    await msg.reply_document(io.BytesIO(z), filename=name + "_betlar.zip", caption="✅ %d bet alohida PDF qilindi (ZIP)" % cnt)
                else:
                    idx = parse_ranges(text, n)
                    res = await asyncio.to_thread(extract_pages, data, idx)
                    await msg.reply_document(io.BytesIO(res), filename=name + "_ajratilgan.pdf", caption="✅ %d bet ajratildi" % len(idx))
                st["wait_split"] = None
            except ValueError as exc:
                await msg.reply_text("❗ " + str(exc))
            except Exception:  # noqa: BLE001
                log.warning("split xatosi", exc_info=True)
                await msg.reply_text("❌ Ajratib bo'lmadi.")
            raise ApplicationHandlerStop
        doc = msg.document
        if not doc:
            if text or msg.photo:
                await msg.reply_text("Fayl yuboring. " + HINTS[mode])
                raise ApplicationHandlerStop
            return
        name = doc.file_name or "fayl"
        low = name.lower()
        if mode == "topdf":
            if not (low.endswith(".docx") or low.endswith(".doc")):
                await msg.reply_text("Word (.docx) fayl yuboring.")
                raise ApplicationHandlerStop
        elif mode == "compress":
            if not low.endswith(COMPRESS_EXT):
                await msg.reply_text("Qabul qilinadigan turlar: PDF, JPG, PNG, WEBP, DOCX, PPTX, XLSX.")
                raise ApplicationHandlerStop
        elif not (low.endswith(".pdf") or doc.mime_type == "application/pdf"):
            await msg.reply_text("PDF fayl yuboring.")
            raise ApplicationHandlerStop
        if (doc.file_size or 0) > MAX_IN:
            await msg.reply_text("Fayl 20 MB dan oshmasin (Telegram chegarasi).")
            raise ApplicationHandlerStop
        base = re.sub(r"[^\w.-]+", "_", os.path.splitext(name)[0])[:40] or "fayl"
        status = await msg.reply_text("⏳ Qabul qilindi...")
        try:
            f = await context.bot.get_file(doc.file_id)
            data = bytes(await f.download_as_bytearray())
            if mode == "merge":
                if len(st["files"]) >= MAX_FILES:
                    await status.edit_text("Eng ko'pi bilan %d ta fayl." % MAX_FILES)
                    raise ApplicationHandlerStop
                await asyncio.to_thread(page_count, data)        # buzilmaganini tekshirish
                st["files"].append((name, data))
                await status.edit_text("✅ %d-fayl qo'shildi: %s" % (len(st["files"]), name),
                                       reply_markup=_kb("merge", len(st["files"])))
            elif mode == "split":
                n = await asyncio.to_thread(page_count, data)
                st["wait_split"] = (data, base)
                await status.edit_text("📄 Faylda <b>%d</b> bet bor.\nQaysi betlar kerak? Masalan: <code>1-3, 5</code>\nHammasini alohida olish: <code>hammasi</code>" % n,
                                       parse_mode="HTML")
            elif mode == "compress":
                st["comp"] = (data, name)
                await status.edit_text("📦 Fayl qabul qilindi: <b>%s</b> (%s).\nSiqish darajasini tanlang:" % (
                    html.escape(name[:60]), ("%.1f MB" % (len(data) / 1048576)) if len(data) >= 1048576 else ("%d KB" % max(1, len(data) // 1024))),
                    parse_mode="HTML", reply_markup=_level_kb())
            elif mode == "toword":
                res = await asyncio.wait_for(asyncio.to_thread(pdf_to_word, data), timeout=240)
                await msg.reply_document(io.BytesIO(res), filename=base + ".docx", caption="✅ Word fayl tayyor. Murakkab jadval va rasmlarni tekshirib oling.")
                await status.delete()
            elif mode == "topdf":
                res = await asyncio.wait_for(asyncio.to_thread(word_to_pdf, data, "doc" if low.endswith(".doc") else "docx"), timeout=200)
                await msg.reply_document(io.BytesIO(res), filename=base + ".pdf", caption="✅ PDF tayyor")
                await status.delete()
        except ApplicationHandlerStop:
            raise
        except ImportError:
            await status.edit_text("❌ Bu vosita uchun kerakli kutubxona serverda o'rnatilmagan (pypdf / pdf2docx).")
        except Exception as exc:  # noqa: BLE001
            log.warning("PDF vositasi xatosi (%s)", mode, exc_info=True)
            await status.edit_text("❌ Faylni qayta ishlab bo'lmadi. Buzilmagan fayl yuboring." if not isinstance(exc, RuntimeError) else "❌ " + str(exc))
        raise ApplicationHandlerStop

    app.add_handler(MessageHandler(filters.TEXT & filters.Regex("^" + re.escape(LABEL) + "$"), on_label), group=-21)
    app.add_handler(CallbackQueryHandler(on_cb, pattern="^pt:"), group=-22)
    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, on_msg), group=-23)
