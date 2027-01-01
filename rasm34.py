# -*- coding: utf-8 -*-
import asyncio
import base64
import io
import json
import logging
import os
import urllib.request

from PIL import Image, ImageDraw
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.ext import CallbackQueryHandler, MessageHandler, filters

log = logging.getLogger(__name__)
LABEL = "🔵 🖼 Rasm 3x4"

SHEET_W, SHEET_H = 1795, 1205  # ~15x10 sm (300 DPI)
CELL_W, CELL_H = 354, 472      # ~3x4 sm

_SESSIONS = {}  # user_id -> dict

PROMPTS = {
    "m": (
        "Convert this portrait into an official 3x4 passport/ID photo. "
        "Keep the person's face, hair, eyes, expression, and identity 100% identical. "
        "Replace the background with a clean solid pure white (#FFFFFF) background. "
        "Replace the clothing with a crisp white dress shirt and a neat black formal suit jacket, "
        "naturally blended at the neck and shoulders with realistic studio lighting. "
        "No text, no watermarks, centered head and shoulders."
    ),
    "f": (
        "Convert this portrait into an official 3x4 passport/ID photo. "
        "Keep the person's face, hair, eyes, expression, and identity 100% identical. "
        "Replace the background with a clean solid pure white (#FFFFFF) background. "
        "Replace the clothing with a crisp white blouse/top and a neat black formal blazer/suit jacket, "
        "naturally blended at the neck, collar, and wavy hair edges with realistic studio lighting. "
        "No text, no watermarks, centered head and shoulders."
    ),
}


def _gender_kb():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👨 Erkak", callback_data="r34:g:m"),
            InlineKeyboardButton("👩 Ayol", callback_data="r34:g:f"),
        ]
    ])


def _count_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(str(i), callback_data=f"r34:n:{i}") for i in range(1, 5)],
        [InlineKeyboardButton(str(i), callback_data=f"r34:n:{i}") for i in range(5, 9)],
    ])


def _gemini_key():
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    return ""


def _openai_key():
    return (os.environ.get("OPENAI_API_KEY") or "").strip()


def _edit_with_gemini(raw_bytes: bytes, gender: str) -> bytes:
    key = _gemini_key()
    if not key:
        raise RuntimeError("GEMINI_API_KEY topilmadi")

    im = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    im.thumbnail((1200, 1600))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    model = (os.environ.get("RASM34_GEMINI_MODEL") or "gemini-2.5-flash-image").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    payload = {
        "contents": [{
            "parts": [
                {"text": PROMPTS[gender]},
                {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
            ]
        }],
        "generationConfig": {"responseModalities": ["IMAGE"]},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"])
    raise RuntimeError("Gemini rasm qaytarmadi")


def _edit_with_openai(raw_bytes: bytes, gender: str) -> bytes:
    key = _openai_key()
    if not key:
        raise RuntimeError("OPENAI_API_KEY topilmadi")

    boundary = "----Rasm34Boundary7MA4YWxkTrZu0gW"
    model = (os.environ.get("RASM34_OPENAI_MODEL") or "gpt-image-1").strip()

    parts = []

    def add_field(name, val):
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{val}\r\n'.encode("utf-8")
        )

    add_field("model", model)
    add_field("prompt", PROMPTS[gender])
    add_field("size", "1024x1536")
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="photo.jpg"\r\n'
        f'Content-Type: image/jpeg\r\n\r\n'.encode("utf-8")
        + raw_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        "https://api.openai.com/v1/images/edits",
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    b64 = (data.get("data") or [{}])[0].get("b64_json")
    if not b64:
        raise RuntimeError("OpenAI rasm qaytarmadi")
    return base64.b64decode(b64)


def make_id_portrait(raw_bytes: bytes, gender: str) -> Image.Image:
    errors = []
    if _gemini_key():
        try:
            out = _edit_with_gemini(raw_bytes, gender)
            return Image.open(io.BytesIO(out)).convert("RGB").resize((CELL_W, CELL_H), Image.LANCZOS)
        except Exception as exc:
            errors.append(f"Gemini: {exc}")
    if _openai_key():
        try:
            out = _edit_with_openai(raw_bytes, gender)
            return Image.open(io.BytesIO(out)).convert("RGB").resize((CELL_W, CELL_H), Image.LANCZOS)
        except Exception as exc:
            errors.append(f"OpenAI: {exc}")
    raise RuntimeError(
        " | ".join(errors)
        or "Rasm tahrirlash kaliti (GEMINI_API_KEY yoki OPENAI_API_KEY) sozlanmagan"
    )


def build_sheet(cell_rgb: Image.Image, count: int) -> bytes:
    count = max(1, min(8, int(count)))
    sheet = Image.new("RGB", (SHEET_W, SHEET_H), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)

    cols = 4
    gap_x = (SHEET_W - cols * CELL_W) // (cols + 1)
    gap_y = (SHEET_H - 2 * CELL_H) // 3

    cell = cell_rgb.resize((CELL_W, CELL_H), Image.LANCZOS)
    for idx in range(count):
        r, c = divmod(idx, cols)
        x = gap_x + c * (CELL_W + gap_x)
        y = gap_y + r * (CELL_H + gap_y)
        sheet.paste(cell, (x, y))
        draw.rectangle([x - 2, y - 2, x + CELL_W + 1, y + CELL_H + 1], outline=(0, 0, 0), width=2)

    buf = io.BytesIO()
    sheet.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


async def _on_menu_btn(update, context):
    uid = update.effective_user.id
    _SESSIONS[uid] = {"step": "photo"}
    await update.message.reply_text(
        "🖼 <b>Rasm (3×4)</b>\n\nRasmni yuboring (orqa fon oq qilinadi va rasmiy kostyumga o‘tkaziladi).",
        parse_mode="HTML",
    )


async def _on_photo(update, context):
    uid = update.effective_user.id
    sess = _SESSIONS.get(uid)
    if not sess or sess.get("step") != "photo":
        return
    msg = update.message
    if msg.photo:
        tg_file = await context.bot.get_file(msg.photo[-1].file_id)
    elif msg.document and (msg.document.mime_type or "").startswith("image/"):
        tg_file = await context.bot.get_file(msg.document.file_id)
    else:
        return

    sess["raw"] = bytes(await tg_file.download_as_bytearray())
    sess["step"] = "gender"
    await msg.reply_text("Jinsni tanlang:", reply_markup=_gender_kb())


async def _on_cb(update, context):
    q = update.callback_query
    uid = update.effective_user.id
    sess = _SESSIONS.get(uid)
    if not sess:
        await q.answer("Avval «Rasm» tugmasini bosing.", show_alert=True)
        return
    await q.answer()
    parts = q.data.split(":")
    kind = parts[1] if len(parts) > 1 else ""

    if kind == "g":
        gender = parts[2]
        sess["gender"] = gender
        await q.message.edit_text("⏳ Rasm 3×4 formatga keltirilmoqda (fon oq + kostyum)...")
        try:
            cell = await asyncio.to_thread(make_id_portrait, sess["raw"], gender)
        except Exception as exc:
            log.warning("rasm34 AI edit xatosi", exc_info=True)
            await q.message.edit_text(f"❌ Xatolik: {str(exc)[:220]}")
            _SESSIONS.pop(uid, None)
            return

        sess["cell"] = cell
        sess["step"] = "count"
        prev = io.BytesIO()
        cell.save(prev, format="JPEG", quality=95)
        prev.seek(0)
        await q.message.delete()
        await context.bot.send_photo(
            chat_id=q.message.chat_id,
            photo=InputFile(prev, filename="preview_3x4.jpg"),
            caption="✅ Tayyor ko‘rinish. Nechta nusxa kerak? (1–8)",
            reply_markup=_count_kb(),
        )
        return

    if kind == "n":
        count = int(parts[2])
        cell = sess.get("cell")
        if not cell:
            await q.answer("Rasm topilmadi, qaytadan boshlang.", show_alert=True)
            return
        sheet_bytes = await asyncio.to_thread(build_sheet, cell, count)
        await context.bot.send_document(
            chat_id=q.message.chat_id,
            document=InputFile(io.BytesIO(sheet_bytes), filename=f"rasm_3x4_{count}ta.jpg"),
            caption=f"✅ {count} ta 3×4 rasm (10×15 sm).",
        )
        _SESSIONS.pop(uid, None)


def install(application, deps=None):
    application.add_handler(
        MessageHandler(filters.Regex(r"^(🔵 🖼 Rasm 3x4|🖼 Rasm|Rasm)$"), _on_menu_btn),
        group=-5,
    )
    application.add_handler(
        MessageHandler((filters.PHOTO | filters.Document.IMAGE) & ~filters.COMMAND, _on_photo),
        group=-2,
    )
    application.add_handler(
        CallbackQueryHandler(_on_cb, pattern=r"^r34:"),
        group=-2,
    )
