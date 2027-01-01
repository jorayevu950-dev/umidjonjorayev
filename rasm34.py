# -*- coding: utf-8 -*-
"""Rasm 3x4 xizmati: jins -> kostyum -> rasm -> soni (1-8) -> tayyor list.
Narx: 1 ta 2000 so'm, har keyingisi +500, eng ko'pi 5000 (7 va 8 ta ham 5000).
Rasm tahriri Gemini image modeli orqali (GEMINI_API_KEY yoki GOOGLE_API_KEY).
Kalit bo'lmasa foydalanuvchidan pul yechilmaydi.
"""
import asyncio
import base64
import io
import logging
import os

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.constants import ParseMode
from telegram.ext import (CallbackQueryHandler, CommandHandler,
                          ConversationHandler, MessageHandler, filters)

log = logging.getLogger(__name__)
LABEL = "🔵 🖼 Rasm 3x4"
PRICES = {1: 2000, 2: 2500, 3: 3000, 4: 3500, 5: 4000, 6: 4500, 7: 5000, 8: 5000}
LAYOUT = {1: (1, 1), 2: (2, 1), 3: (3, 1), 4: (2, 2),
          5: (3, 2), 6: (3, 2), 7: (4, 2), 8: (4, 2)}
SUITS = {
    "erkak": [("qora", "⚫ Qora kostyum + oq ko'ylak", "a formal black suit jacket and a white collared dress shirt"),
              ("kok", "🔵 To'q ko'k kostyum + oq ko'ylak", "a formal dark navy blue suit jacket and a white collared dress shirt"),
              ("kulrang", "⚪ Kulrang kostyum + oq ko'ylak", "a formal grey suit jacket and a white collared dress shirt")],
    "ayol": [("qora", "⚫ Qora kostyum + oq kofta", "a formal black women's blazer and a white blouse"),
             ("kok", "🔵 To'q ko'k kostyum + oq kofta", "a formal dark navy blue women's blazer and a white blouse"),
             ("kulrang", "⚪ Kulrang kostyum + oq kofta", "a formal grey women's blazer and a white blouse")],
}
GENDER, SUIT, PHOTO, COUNT, CONFIRM = range(5)
D = {}  # deps: bottom_menu, payments, is_free, labels


def _fmt(n):
    try:
        return D["payments"].fmt(n)
    except Exception:
        return f"{n:,}".replace(",", " ")


def _api_key():
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_AI_API_KEY"):
        if os.environ.get(name):
            return os.environ[name]
    try:
        import config
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_AI_API_KEY"):
            if getattr(config, name, ""):
                return getattr(config, name)
    except Exception:
        pass
    return ""


async def start34(update, context):
    context.user_data.pop("r34", None)
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("👨 Erkak", callback_data="r34:g:erkak"),
        InlineKeyboardButton("👩 Ayol", callback_data="r34:g:ayol"),
    ], [InlineKeyboardButton("❌ Bekor qilish", callback_data="r34:cancel")]])
    await update.message.reply_text(
        "🖼 <b>Rasm 3x4</b>\n\nOrqa fon avtomatik oq qilinadi, kostyum kiydiriladi.\n"
        "Narx: 1 ta <b>2 000</b> so'mdan, 8 tagacha <b>5 000</b> so'm.\n\n"
        "Avval tanlang: erkakmi yoki ayolmi?",
        reply_markup=kb, parse_mode=ParseMode.HTML)
    return GENDER


async def gender_cb(update, context):
    q = update.callback_query
    await q.answer()
    gender = q.data.rsplit(":", 1)[1]
    context.user_data["r34"] = {"gender": gender}
    rows = [[InlineKeyboardButton(lbl, callback_data=f"r34:s:{code}")]
            for code, lbl, _ in SUITS[gender]]
    rows.append([InlineKeyboardButton("❌ Bekor qilish", callback_data="r34:cancel")])
    await q.message.reply_text("👔 Kostyumni tanlang:", reply_markup=InlineKeyboardMarkup(rows))
    return SUIT


async def suit_cb(update, context):
    q = update.callback_query
    await q.answer()
    code = q.data.rsplit(":", 1)[1]
    st = context.user_data.setdefault("r34", {})
    st["suit"] = code
    lbl = next(x[1] for x in SUITS[st["gender"]] if x[0] == code)
    await q.message.reply_text(
        f"✅ Tanlandi: {lbl}\n\n📸 Endi rasmingizni yuboring.\n"
        "Yuzingiz aniq ko'rinsin, kameraga qarab turing. "
        "Fayl qilib yuborsangiz sifati yanada yaxshi bo'ladi.\n\nBekor qilish: /cancel")
    return PHOTO


async def photo_in(update, context):
    msg = update.message
    if msg.photo:
        f = await msg.photo[-1].get_file()
    elif msg.document and (msg.document.mime_type or "").startswith("image/"):
        f = await msg.document.get_file()
    else:
        await msg.reply_text("Rasm yuboring (foto yoki rasm fayli).")
        return PHOTO
    buf = io.BytesIO()
    await f.download_to_memory(buf)
    context.user_data.setdefault("r34", {})["img"] = buf.getvalue()
    rows = []
    for r in (range(1, 5), range(5, 9)):
        rows.append([InlineKeyboardButton(f"{n} ta · {_fmt(PRICES[n])}",
                                          callback_data=f"r34:n:{n}") for n in r])
    rows.append([InlineKeyboardButton("❌ Bekor qilish", callback_data="r34:cancel")])
    await msg.reply_text("✅ Rasm qabul qilindi.\n\nNechta kerak? Tanlang 👇",
                         reply_markup=InlineKeyboardMarkup(rows))
    return COUNT


async def count_cb(update, context):
    q = update.callback_query
    await q.answer()
    n = int(q.data.rsplit(":", 1)[1])
    st = context.user_data.setdefault("r34", {})
    st["n"] = n
    price = PRICES[n]
    uid = update.effective_user.id
    free = D["is_free"](uid)
    bal = D["payments"].get_balance(uid)
    suit_lbl = next(x[1] for x in SUITS[st["gender"]] if x[0] == st["suit"])
    text = (f"🖼 <b>{n} ta 3x4 foto</b>\n{suit_lbl}\n"
            f"💰 Narx: <b>{_fmt(price)} so'm</b>\n💳 Balans: {_fmt(bal)} so'm")
    if free:
        text += "\n<i>Siz uchun bepul.</i>"
        kb = [[InlineKeyboardButton("✅ Tayyorlash", callback_data="r34:go")]]
    elif bal >= price:
        kb = [[InlineKeyboardButton(f"✅ Tasdiqlash ({_fmt(price)} so'm)", callback_data="r34:go")]]
    else:
        text += "\n\n❗ Balans yetmaydi. Avval hisobni to'ldiring."
        kb = [[InlineKeyboardButton("💳 Balansni to'ldirish", callback_data="pay:topup")],
              [InlineKeyboardButton("🔄 Qayta tekshirish", callback_data=f"r34:n:{n}")]]
    kb.append([InlineKeyboardButton("❌ Bekor qilish", callback_data="r34:cancel")])
    await q.message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb),
                               parse_mode=ParseMode.HTML)
    return CONFIRM


def _edit_image(img_bytes, gender, suit_en):
    """Gemini image modeli: oq fon + kostyum. Tayyor rasm baytlari qaytadi."""
    import httpx
    key = _api_key()
    if not key:
        raise RuntimeError("no_key")
    prompt = (
        "Transform this photo into a professional ID passport photo. "
        "Keep the exact same person, same face, same identity, same age; "
        "do not change facial features. Replace the background with a clean "
        f"pure white studio background. Dress the person in {suit_en}. "
        "Neatly tidy the hair, keep the same hairstyle and hair color. "
        "Even studio lighting, no shadows on the face, sharp focus. "
        "Head and shoulders portrait, facing the camera directly, neutral "
        "expression, vertical 3:4 composition. Photorealistic, high resolution.")
    model = os.environ.get("RASM34_MODEL", "gemini-2.5-flash-image")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent")
    payload = {"contents": [{"parts": [
        {"text": prompt},
        {"inline_data": {"mime_type": "image/jpeg",
                         "data": base64.b64encode(img_bytes).decode()}},
    ]}]}
    r = httpx.post(url, json=payload, headers={"x-goog-api-key": key}, timeout=180)
    r.raise_for_status()
    for cand in r.json().get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            data = (part.get("inlineData") or part.get("inline_data") or {}).get("data")
            if data:
                return base64.b64decode(data)
    raise RuntimeError("no_image")


def _make_sheet(img_bytes, n):
    """Portretni 3:4 ga kesadi (yuz cho'zilmaydi), 3x4 sm (354x472 px, 300 DPI) qilib,
    n ta nusxani 10x15 sm (1795x1205 px) listga teradi. Kesish uchun yupqa chiziq bilan."""
    from PIL import Image, ImageDraw
    cw, ch = 354, 472
    sw, sh = 1795, 1205
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = img.size
    target = 3 / 4
    if w / h > target:  # keng: yonlaridan kesamiz
        nw = int(h * target)
        x = (w - nw) // 2
        img = img.crop((x, 0, x + nw, h))
    else:  # baland: tepadan ko'proq qoldirib kesamiz (bosh kesilmasin)
        nh = int(w / target)
        y = max(0, int((h - nh) * 0.25))
        img = img.crop((0, y, w, y + nh))
    img = img.resize((cw, ch), Image.LANCZOS)
    cols, rows = 4, 2
    gap_x = (sw - cols * cw) // (cols + 1)
    gap_y = (sh - rows * ch) // (rows + 1)
    sheet = Image.new("RGB", (sw, sh), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for i in range(max(1, min(8, n))):
        r, c = divmod(i, cols)
        x = gap_x + c * (cw + gap_x)
        y = gap_y + r * (ch + gap_y)
        sheet.paste(img, (x, y))
        draw.rectangle([x - 1, y - 1, x + cw, y + ch], outline=(0, 0, 0), width=1)
    out = io.BytesIO()
    sheet.save(out, "JPEG", quality=95, dpi=(300, 300))
    return out.getvalue()


async def go_cb(update, context):
    q = update.callback_query
    await q.answer()
    st = context.user_data.get("r34") or {}
    if not st.get("img"):
        await q.message.reply_text("Rasm topilmadi, qaytadan boshlang: Qo'shimcha xizmatlar → Rasm 3x4")
        return ConversationHandler.END
    uid = update.effective_user.id
    n, price = st["n"], PRICES[st["n"]]
    free = D["is_free"](uid)
    if not _api_key():
        await q.message.reply_text(
            "⚠️ Rasm xizmati hali sozlanmagan (image API kaliti yo'q). "
            "Pul yechilmadi. Admin bilan bog'laning.")
        return ConversationHandler.END
    if not free and not D["payments"].take_balance(uid, price, reason="rasm34"):
        await q.message.reply_text("❗ Balans yetmaydi. Hisobni to'ldirib qayta urining.")
        return ConversationHandler.END
    status = await q.message.reply_text("⏳ Tayyorlayapman: fon oq qilinmoqda, kostyum kiydirilmoqda...")
    try:
        suit_en = next(x[2] for x in SUITS[st["gender"]] if x[0] == st["suit"])
        edited = await asyncio.to_thread(_edit_image, st["img"], st["gender"], suit_en)
        sheet = await asyncio.to_thread(_make_sheet, edited, n)
    except Exception:
        log.exception("rasm34 xato")
        if not free:
            try:
                D["payments"].add_balance(uid, price, "rasm34:qaytarish")
            except Exception:
                log.exception("rasm34 pul qaytarilmadi uid=%s", uid)
        await status.edit_text(
            "❌ Xatolik bo'ldi, pulingiz balansga qaytarildi.\n"
            "Yuz aniq ko'ringan boshqa rasm bilan qayta urining.")
        context.user_data.pop("r34", None)
        return ConversationHandler.END
    await status.delete()
    await q.message.reply_document(
        InputFile(io.BytesIO(sheet), filename=f"3x4_{n}ta.jpg"),
        caption=(f"✅ Tayyor! {n} ta 3x4 sm foto bitta listda (10x15 sm).\n"
                 "Chop etish uchun fayl sifatida yubordim (300 DPI): uni 10x15 sm fotoqog'ozga 100% o'lchamda chiqaring."),
        reply_markup=D["bottom_menu"]())
    context.user_data.pop("r34", None)
    return ConversationHandler.END


async def cancel_cb(update, context):
    q = update.callback_query
    await q.answer()
    context.user_data.pop("r34", None)
    await q.message.reply_text("Bekor qilindi.", reply_markup=D["bottom_menu"]())
    return ConversationHandler.END


async def cancel_cmd(update, context):
    context.user_data.pop("r34", None)
    await update.message.reply_text("Bekor qilindi.", reply_markup=D["bottom_menu"]())
    return ConversationHandler.END


def install(application, deps):
    D.update(deps)
    conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Text([LABEL]), start34)],
        states={
            GENDER: [CallbackQueryHandler(gender_cb, pattern=r"^r34:g:")],
            SUIT: [CallbackQueryHandler(suit_cb, pattern=r"^r34:s:")],
            PHOTO: [MessageHandler(filters.PHOTO | filters.Document.IMAGE, photo_in)],
            COUNT: [CallbackQueryHandler(count_cb, pattern=r"^r34:n:")],
            CONFIRM: [CallbackQueryHandler(count_cb, pattern=r"^r34:n:"),
                      CallbackQueryHandler(go_cb, pattern=r"^r34:go$")],
        },
        fallbacks=[CallbackQueryHandler(cancel_cb, pattern=r"^r34:cancel$"),
                   CommandHandler("cancel", cancel_cmd),
                   MessageHandler(filters.Text(list(D.get("labels") or [])), cancel_cmd)],
        allow_reentry=True,
        name="rasm34",
    )
    application.add_handler(conv, group=-1)  # asosiy suhbatdan oldin ishlashi shart
    log.info("rasm34 ulandi (kalit bor: %s)", bool(_api_key()))
