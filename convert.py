# -*- coding: utf-8 -*-
"""Fayl konvertor: Word / PowerPoint / Excel / WPS (.wps .dps .et) / PDF fayllarini boshqa formatga o'tkazadi (LibreOffice)."""
import asyncio
import html
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.constants import ParseMode
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

log = logging.getLogger("convert")
LABEL = "🔄 Fayl konvertor"


def _env(name, default):
    raw = "".join(ch for ch in str(os.environ.get(name) or "") if ch.isdigit())
    return int(raw) if raw else default


PRICE = _env("CONVERT_PRICE", 0)
MAX_BYTES = 20 * 1024 * 1024
_SEM = threading.Semaphore(2)

TEXT = {"doc", "docx", "wps", "rtf", "odt", "txt", "dot", "dotx", "wpt"}
SLIDE = {"ppt", "pptx", "dps", "odp", "pps", "ppsx", "dpt"}
SHEET = {"xls", "xlsx", "et", "ods", "csv", "xlt", "ett"}
ALL = TEXT | SLIDE | SHEET | {"pdf"}
WPS = {"wps", "dps", "et", "wpt", "dpt", "ett"}
AUTO = {"wps", "dps", "et"}            # shu kengaytmalar kelsa, konvertor o'zi ochiladi
# tur -> (tugma, qabul qilinadigan kengaytmalar, avtomatik natija formati yoki None = so'raladi)
TYPES = {
    "w2p": ("📝 Word → PDF", TEXT, "pdf"),
    "p2w": ("📄 PDF → Word", {"pdf"}, "docx"),
    "s2p": ("📊 PowerPoint → PDF", SLIDE, "pdf"),
    "x2p": ("📈 Excel → PDF", SHEET, "pdf"),
    "wps": ("🧩 WPS fayl → Word / PowerPoint", WPS, None),
}


def soffice_bin():
    return shutil.which("soffice") or shutil.which("libreoffice")


def targets(ext):
    if ext in TEXT:
        return [("pdf", "📄 PDF"), ("docx", "📝 Word (.docx)")]
    if ext in SLIDE:
        return [("pdf", "📄 PDF"), ("pptx", "📊 PowerPoint (.pptx)")]
    if ext in SHEET:
        return [("pdf", "📄 PDF"), ("xlsx", "📈 Excel (.xlsx)")]
    if ext == "pdf":
        return [("docx", "📝 Word (matn, sifati cheklangan)")]
    return []


def run_convert(src, ext, fmt, workdir):
    """src -> workdir ichida natija fayl yo'li."""
    exe = soffice_bin()
    if not exe:
        raise RuntimeError("LibreOffice o'rnatilmagan")
    prof = os.path.join(workdir, "profile")
    cmd = [exe, "--headless", "--norestore", "--nolockcheck", "-env:UserInstallation=file://" + prof]
    if ext == "pdf":
        cmd += ["--infilter=writer_pdf_import"]
    filt = {"docx": "docx:MS Word 2007 XML", "pptx": "pptx:Impress MS PowerPoint 2007 XML",
            "xlsx": "xlsx:Calc MS Excel 2007 XML", "pdf": "pdf"}[fmt]
    out = os.path.join(workdir, "out")
    os.makedirs(out, exist_ok=True)
    cmd += ["--convert-to", filt, "--outdir", out, src]
    with _SEM:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=150)
    files = [f for f in os.listdir(out) if f.lower().endswith("." + fmt)]
    if not files:
        raise RuntimeError("Konvertatsiya bo'lmadi: " + (p.stderr or p.stdout or "")[:200])
    return os.path.join(out, files[0])


def _menu_kb():
    rows = [[InlineKeyboardButton(v[0], callback_data="cv:t:" + k)] for k, v in TYPES.items()]
    rows.append([InlineKeyboardButton("❌ Yopish", callback_data="cv:no")])
    return InlineKeyboardMarkup(rows)


def _pick_kb(ext):
    rows = [[InlineKeyboardButton(t, callback_data="cv:f:" + f)] for f, t in wps_targets(ext)]
    rows.append([InlineKeyboardButton("❌ Bekor", callback_data="cv:no")])
    return InlineKeyboardMarkup(rows)


def wps_targets(ext):
    if ext in ("wps", "wpt"):
        return [("docx", "📝 Word (.docx)"), ("pdf", "📄 PDF")]
    if ext in ("dps", "dpt"):
        return [("pptx", "📊 PowerPoint (.pptx)"), ("pdf", "📄 PDF")]
    return [("xlsx", "📈 Excel (.xlsx)"), ("pdf", "📄 PDF")]


def pdf_to_docx(src, workdir):
    """Dizaynni saqlaydigan pdf2docx bo'lsa shuni ishlatadi, bo'lmasa LibreOffice."""
    try:
        from pdf2docx import Converter
    except Exception:  # noqa: BLE001
        return None
    out = os.path.join(workdir, "out")
    os.makedirs(out, exist_ok=True)
    dst = os.path.join(out, "natija.docx")
    cv = Converter(src)
    try:
        cv.convert(dst)
    finally:
        cv.close()
    return dst if os.path.exists(dst) else None


def install(app, helpers):
    H = helpers

    async def start(update, context):
        old = (context.user_data.get("cv") or {}).get("dir")
        if old:
            shutil.rmtree(old, ignore_errors=True)
        context.user_data["cv"] = {"stage": "type"}
        pr = ("💰 Narx: <b>%s so'm</b>" % "{:,}".format(PRICE).replace(",", " ")) if PRICE else "🆓 Bepul"
        adm = ""
        aid = H.get("admin_id")
        if aid and int(update.effective_user.id) == int(aid() or 0):
            adm = "\n🛠 Admin: LibreOffice " + ("✅ o'rnatilgan" if soffice_bin() else "❌ topilmadi (RAILPACK_DEPLOY_APT_PACKAGES)")
        await update.effective_message.reply_text(
            "🔄 <b>Fayl konvertor</b>\n\nNimani o'zgartiramiz? Fayl dizayni saqlanishiga harakat qilinadi.\n" + pr + adm,
            reply_markup=_menu_kb(), parse_mode=ParseMode.HTML)

    async def run_job(context, chat_id, st, fmt, uid, status_msg):
        charged = False
        if PRICE and not H["is_free"](uid):
            pay = H["payments"]
            if pay.get_balance(uid) < PRICE or not pay.take_balance(uid, PRICE, reason="convert"):
                await status_msg.edit_text("❗ Balans yetmaydi. «💳 Balans va to'lov» orqali to'ldiring va faylni qayta yuboring.")
                return
            charged = True
        await status_msg.edit_text("⏳ O'tkazilmoqda, 10–60 soniya...")
        try:
            out = None
            if st["ext"] == "pdf" and fmt == "docx":
                out = await asyncio.to_thread(pdf_to_docx, st["src"], st["dir"])
            if not out:
                out = await asyncio.to_thread(run_convert, st["src"], st["ext"], fmt, st["dir"])
            with open(out, "rb") as fh:
                data = fh.read()
            name = re.sub(r"[^\w .-]+", "", st["name"]).strip() or "fayl"
            await context.bot.send_document(chat_id=chat_id, document=InputFile(io.BytesIO(data), filename="%s.%s" % (name, fmt)),
                                            caption="✅ Tayyor")
            await status_msg.delete()
        except Exception as exc:  # noqa: BLE001
            log.warning("Konvertatsiya xatosi", exc_info=True)
            if charged:
                try:
                    H["payments"].add_balance(uid, PRICE, "convert:refund")
                except Exception:  # noqa: BLE001
                    log.warning("Qaytarib bo'lmadi", exc_info=True)
            await status_msg.edit_text("❌ O'tkazib bo'lmadi" + (", pul qaytarildi" if charged else "") +
                                       ". Fayl buzilgan bo'lishi mumkin. WPS'da «Boshqacha saqlash → .docx/.pptx» qilib qayta yuboring.\n" +
                                       html.escape(str(exc)[:100]))
        finally:
            shutil.rmtree(st.get("dir") or "", ignore_errors=True)

    async def on_msg(update, context):
        msg = update.effective_message
        if not msg:
            return
        text = (msg.text or "").strip()
        if text == LABEL:
            await start(update, context)
            raise ApplicationHandlerStop
        doc = getattr(msg, "document", None)
        st = context.user_data.get("cv")
        ext = os.path.splitext(doc.file_name or "")[1].lower().lstrip(".") if doc else ""
        if doc and (ext in AUTO or (st and st.get("stage") == "file")):
            typ = (st or {}).get("type") if (st and st.get("stage") == "file") else "wps"
            if ext not in TYPES[typ][1]:
                ok = ", ".join("." + e for e in sorted(TYPES[typ][1]))
                await msg.reply_text("Bu bo'limga %s fayl yuboring." % ok)
                raise ApplicationHandlerStop
            if (doc.file_size or 0) > MAX_BYTES:
                await msg.reply_text("Fayl 20 MB dan oshmasin.")
                raise ApplicationHandlerStop
            if not soffice_bin():
                await msg.reply_text("Konvertor hozircha ishlamayapti (xizmat sozlanmagan). Keyinroq urinib ko'ring.")
                raise ApplicationHandlerStop
            tmp = tempfile.mkdtemp(prefix="cv_")
            src = os.path.join(tmp, "input." + ext)
            f = await context.bot.get_file(doc.file_id)
            await f.download_to_drive(src)
            new = {"stage": "pick", "dir": tmp, "src": src, "ext": ext, "type": typ,
                   "name": os.path.splitext(doc.file_name or "fayl")[0][:60]}
            if st and st.get("dir") and st["dir"] != tmp:
                shutil.rmtree(st["dir"], ignore_errors=True)
            auto = TYPES[typ][2]
            if auto:
                context.user_data.pop("cv", None)
                status = await msg.reply_text("⏳ Qabul qilindi...")
                await run_job(context, msg.chat_id, new, auto, update.effective_user.id, status)
            else:
                context.user_data["cv"] = new
                await msg.reply_text("✅ WPS fayl qabul qilindi: <b>%s</b>\nQaysi formatga o'tkazamiz?" % html.escape(doc.file_name or ""),
                                     reply_markup=_pick_kb(ext), parse_mode=ParseMode.HTML)
            raise ApplicationHandlerStop
        if not st:
            return
        if text.startswith("/"):
            context.user_data.pop("cv", None)
            return
        if text in H.get("labels", ()):
            context.user_data.pop("cv", None)
            return
        if st.get("stage") == "file":
            if re.search(r"https?://", text):
                await msg.reply_text("🔗 Havoladan faylni yuklab bo'lmaydi. WPS'da «Ulashish → Fayl sifatida yuborish» "
                                     "orqali faylni o'zini yuboring.")
            else:
                await msg.reply_text("Faylni yuboring.")
            raise ApplicationHandlerStop

    async def on_cb(update, context):
        q = update.callback_query
        await H["safe_answer"](q)
        st = context.user_data.get("cv")
        parts = q.data.split(":")
        act = parts[1]
        if act == "no" or not st:
            if st and st.get("dir"):
                shutil.rmtree(st["dir"], ignore_errors=True)
            context.user_data.pop("cv", None)
            await q.message.edit_text("❌ Yopildi." if act == "no" else "Seans tugagan. «🔄 Fayl konvertor» ni qayta oching.")
            raise ApplicationHandlerStop
        if act == "t" and parts[2] in TYPES:
            typ = parts[2]
            st.update(stage="file", type=typ)
            exts = ", ".join("." + e for e in sorted(TYPES[typ][1]))
            extra = ("\n\n💡 WPS'dagi faylni «Ulashish → Fayl sifatida yuborish» orqali yuboring (havola emas)." if typ == "wps" else "")
            await q.message.edit_text("%s\n\nFaylni yuboring (%s). 20 MB gacha.%s" % (TYPES[typ][0], exts, extra))
        elif act == "f" and st.get("stage") == "pick" and parts[2] in [f for f, _ in wps_targets(st["ext"])]:
            context.user_data.pop("cv", None)
            await run_job(context, q.message.chat_id, st, parts[2], update.effective_user.id, q.message)
        raise ApplicationHandlerStop

    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, on_msg), group=-9)
    app.add_handler(CallbackQueryHandler(on_cb, pattern="^cv:"), group=-8)
