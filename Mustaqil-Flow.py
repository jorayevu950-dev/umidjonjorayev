"""
mustaqil_flow.py - Mustaqil ish tayyorlash: ketma-ket so'rovlar oqimi.
TARTIB (rasmlardagidek):
  1. [Mustaqil ish tayyorlash] tugmasi bosiladi
  2. Til so'raladi: O'zbek / Yangi o'zbek alifbosi / Rus / Ingliz / Qozog / Nemis / Xitoy
  3. Fan nomi so'raladi (+ Fansiz davom etish)
  4. Mavzu(lar) so'raladi: bitta yoki ro'yxat, ko'pi bilan 20 ta, har biri yangi qatorda
  5. Rasm so'raladi: Rasmsiz / 1-6 ta rasm
  6. Bet so'raladi: 10 / 15 / 20 / 25 / 30
  7. Hammasi yasalib, bitta ZIP qaytadi.

ULASH:
  from mustaqil_flow import register_mustaqil_flow
  register_mustaqil_flow(dp, generate_fn=sening_AI_funksiyang)
  generate_fn(topic, lang, subject, pages, image_count) -> (title, body_text)
  body_text - oddiy matn, sarlavhalar alohida qatorda, formulalar alohida qatorda.

QARAMLIK: aiogram 3.x, python-docx, requests, mustaqil_format.py
"""
import asyncio
import re
import zipfile
from io import BytesIO
from pathlib import Path

import requests
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from docx import Document
from docx.shared import Cm, Pt

from mustaqil_format import FONT, SIZE, _set_font, _set_para, build_docx

router = Router()
TMP = Path("mustaqil_out")
TMP.mkdir(exist_ok=True)

LANGS = [
    ("uz", "🇺🇿 O'zbek"),
    ("uz_new", "🇺🇿 Yangi o'zbek alifbosi (O' G' Sh Ch)"),
    ("ru", "🇷🇺 Rus"),
    ("en", "🇬🇧 Ingliz"),
    ("kz", "🇰🇿 Qozog'"),
    ("de", "🇩🇪 Nemis"),
    ("zh", "🇨🇳 Xitoy"),
]
LANG_NAME = dict(LANGS)
MAX_TOPICS = 20
MAX_IMAGES = 6


class MustaqilStates(StatesGroup):
    lang = State()
    subject = State()
    topics = State()
    images = State()
    pages = State()


def _cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="mq:cancel")]
    ])


def _lang_kb():
    b = InlineKeyboardBuilder()
    for code, label in LANGS:
        b.button(text=label, callback_data=f"mq:lang:{code}")
    b.button(text="❌ Bekor qilish", callback_data="mq:cancel")
    b.adjust(2, 2, 2, 1)
    return b.as_markup()


def _subject_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏭️ Fansiz davom etish", callback_data="mq:subject:skip")],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="mq:cancel")],
    ])


def _images_kb():
    b = InlineKeyboardBuilder()
    b.button(text="🚫 Rasmsiz", callback_data="mq:img:0")
    for n in range(1, MAX_IMAGES + 1):
        b.button(text=f"🖼️ {n} ta rasm", callback_data=f"mq:img:{n}")
    b.button(text="❌ Bekor qilish", callback_data="mq:cancel")
    b.adjust(1, 3, 3, 1)
    return b.as_markup()


def _pages_kb():
    b = InlineKeyboardBuilder()
    for p in (10, 15, 20, 25, 30):
        b.button(text=f"📄 {p} bet", callback_data=f"mq:pages:{p}")
    b.button(text="❌ Bekor qilish", callback_data="mq:cancel")
    b.adjust(3, 2, 1)
    return b.as_markup()


def _safe_filename(title, topic, i):
    base = re.sub(r"[^\w\- ]", "", title or topic)[:50].strip().replace(" ", "_") or "ish"
    return f"{i:02d}_{base}.docx"


def parse_topics(text):
    """Mavzularni ajratadi: '1. Mavzu' / '1) Mavzu' / '- Mavzu' / oddiy qator."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^(\d+[.)\-]|\-|\•|\*)\s*", "", line)
        if line:
            out.append(line)
    return out[:MAX_TOPICS]


# ---------- Rasm: Wikipedia / Wikimedia Commons (ochiq manba) ----------
def fetch_images(topic, count):
    """Wikimedia Commons dan rasm topib yuklaydi. Topilmasa bo'sh qaytadi."""
    if not count:
        return []
    try:
        r = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={"action": "query", "format": "json", "generator": "search",
                    "gsrsearch": f"filetype:bitmap {topic}", "gsrnamespace": 6,
                    "gsrlimit": max(count * 2, 6), "prop": "imageinfo",
                    "iiprop": "url|size", "iiurlwidth": 900},
            timeout=15,
        ).json()
        urls = []
        for page in (r.get("query", {}).get("pages", {}) or {}).values():
            ii = (page.get("imageinfo") or [{}])[0]
            if ii.get("thumburl") or ii.get("url"):
                urls.append(ii.get("thumburl") or ii.get("url"))
        imgs = []
        for u in urls[:count]:
            try:
                resp = requests.get(u, timeout=20)
                if resp.status_code == 200 and len(resp.content) > 5000:
                    imgs.append(resp.content)
            except Exception:
                continue
        return imgs
    except Exception:
        return []


def insert_images(docx_path, topic, images):
    """Rasmlarni asosiy qismga qo'yadi: XULOSA dan oldin, ostiga '1-rasm. Mavzu' yoziladi."""
    if not images:
        return
    doc = Document(docx_path)
    target = None
    for p in doc.paragraphs:
        if p.text.strip().upper().rstrip(":") == "XULOSA":
            target = p._p
            break
    for i, data in enumerate(images, 1):
        p = doc.add_paragraph()
        if target is not None:
            target.addprevious(p._p)
        _set_para(p, align=1, before=6, after=2, line_spacing=1.0)
        try:
            p.add_run().add_picture(BytesIO(data), width=Cm(13))
        except Exception:
            continue
        cap = doc.add_paragraph()
        if target is not None:
            target.addprevious(cap._p)
        _set_para(cap, align=1, before=2, after=6, line_spacing=1.0)
        r = cap.add_run(f"{i}-rasm. {topic}")
        _set_font(r, italic=True)
    doc.save(docx_path)


def register_mustaqil_flow(dp, generate_fn):
    """dp - aiogram Dispatcher. generate_fn(topic, lang, subject, pages, image_count) -> (title, body)."""
    dp.include_router(router)
    router._generate_fn = generate_fn
    return router


# ---------- 1. Boshlash ----------
# MUHIM: eski botdagi tugma callback_data si ko'pincha "mq:start" emas,
# balki "mustaqil_ish" / "mustaqil" bo'ladi. Shuning uchun HAMMASINI ushlaymiz.
# Agar eski handler hali ham main faylda tursa, u buni bosib ketadi -
# pastdagi "ESKI HANDLERNI O'CHIRISH" bo'limiga qara.
@router.callback_query(F.data.in_({"mq:start", "mustaqil_ish", "mustaqil", "essay", "mustaqil_ish_tayyorlash"}))
@router.message(Command("mustaqil"))
@router.message(F.text.in_({"Mustaqil ish", "Mustaqil ish tayyorlash", "🎓 Mustaqil ish tayyorlash"}))
async def start_mustaqil(event, state: FSMContext):
    await state.clear()
    await state.set_state(MustaqilStates.lang)
    text = "🎓 Mustaqil ish tayyorlaymiz.\n\n🌐 Ish qaysi tilda yozilsin?"
    if isinstance(event, CallbackQuery):
        await event.message.edit_text(text, reply_markup=_lang_kb())
        await event.answer()
    else:
        await event.answer(text, reply_markup=_lang_kb())


# ---------- 2. Til ----------
@router.callback_query(MustaqilStates.lang, F.data.startswith("mq:lang:"))
async def choose_lang(cb: CallbackQuery, state: FSMContext):
    lang = cb.data.split(":")[-1]
    await state.update_data(lang=lang)
    await state.set_state(MustaqilStates.subject)
    await cb.message.edit_text(
        "📖 Fan nomini yozing\n\n"
        "Fan ko'rsatilsa, matn va adabiyotlar aynan shu fanga moslab yoziladi — "
        "natija ancha aniqroq bo'ladi.\n"
        "<i>Masalan: Fizika, Elektrotexnika, Iqtisodiyot nazariyasi, Oliy matematika</i>",
        reply_markup=_subject_kb(),
        parse_mode="HTML",
    )
    await cb.answer()


@router.callback_query(MustaqilStates.subject, F.data == "mq:subject:skip")
async def skip_subject(cb: CallbackQuery, state: FSMContext):
    await state.update_data(subject="")
    await state.set_state(MustaqilStates.topics)
    await cb.message.edit_text(
        "📝 Mavzu(lar)ni yuboring\n\n"
        "Bitta mavzu yoki ro'yxat (ko'pi bilan 20 ta), har biri yangi qatorda:\n"
        "1. Birinchi mavzu\n"
        "2. Ikkinchi mavzu",
        reply_markup=_cancel_kb(),
    )
    await cb.answer()


@router.message(MustaqilStates.subject, F.text)
async def write_subject(msg: Message, state: FSMContext):
    await state.update_data(subject=msg.text.strip())
    await state.set_state(MustaqilStates.topics)
    await msg.answer(
        "📝 Mavzu(lar)ni yuboring\n\n"
        "Bitta mavzu yoki ro'yxat (ko'pi bilan 20 ta), har biri yangi qatorda:\n"
        "1. Birinchi mavzu\n"
        "2. Ikkinchi mavzu",
        reply_markup=_cancel_kb(),
    )


# ---------- 3. Mavzular ----------
@router.message(MustaqilStates.topics, F.text)
async def write_topics(msg: Message, state: FSMContext):
    topics = parse_topics(msg.text)
    if not topics:
        return await msg.answer("Mavzu topilmadi. Qaytadan yuboring:", reply_markup=_cancel_kb())
    await state.update_data(topics=topics)
    await state.set_state(MustaqilStates.images)
    await msg.answer(
        "🖼️ Ishga rasm qo'shilsinmi?\n\n"
        "Mavzuga mos rasmlar ochiq manbalardan (Wikipedia, Wikimedia) topilib, "
        "asosiy qismga qo'yiladi. Har birining ostiga mavzudan kelib chiqqan "
        "nom yoziladi: «1-rasm. ...»\n\n"
        "💰 Narx o'zgarmaydi.",
        reply_markup=_images_kb(),
    )


# ---------- 4. Rasm ----------
@router.callback_query(MustaqilStates.images, F.data.startswith("mq:img:"))
async def choose_images(cb: CallbackQuery, state: FSMContext):
    n = int(cb.data.split(":")[-1])
    await state.update_data(image_count=n)
    await state.set_state(MustaqilStates.pages)
    await cb.message.edit_text(
        "📄 Necha betlik bo'lsin?\n\n10 betdan 30 betgacha:",
        reply_markup=_pages_kb(),
    )
    await cb.answer()


# ---------- 5. Bet + Yasash ----------
@router.callback_query(MustaqilStates.pages, F.data.startswith("mq:pages:"))
async def choose_pages(cb: CallbackQuery, state: FSMContext):
    pages = int(cb.data.split(":")[-1])
    data = await state.get_data()
    lang, subject = data.get("lang", "uz"), data.get("subject", "")
    topics, image_count = data.get("topics", []), data.get("image_count", 0)
    await state.clear()
    await cb.message.edit_text(
        f"⏳ Tayyorlanyapti...\n\n"
        f"🌐 Til: {LANG_NAME.get(lang, lang)}\n"
        f"📖 Fan: {subject or '—'}\n"
        f"📝 Mavzu: {len(topics)} ta\n"
        f"🖼️ Rasm: {image_count} ta\n"
        f"📄 Bet: {pages}\n\n"
        f"Bitta ZIP da yuboraman, biroz kuting."
    )
    await cb.answer()
    generate_fn = getattr(router, "_generate_fn", None)
    folder = TMP / f"user_{cb.from_user.id}"
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.glob("*.docx"):
        f.unlink()
    files = []
    for i, topic in enumerate(topics, 1):
        res = generate_fn(topic, lang, subject, pages, image_count)
        if asyncio.iscoroutine(res):
            res = await res
        title, body = res
        out = folder / _safe_filename(title, topic, i)
        build_docx(title or topic, body, str(out))
        if image_count:
            imgs = await asyncio.to_thread(fetch_images, topic, image_count)
            insert_images(str(out), topic, imgs)
        files.append(out)
    zip_path = TMP / f"mustaqil_ishlar_{cb.from_user.id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, arcname=f.name)
    await cb.message.answer_document(
        FSInputFile(zip_path),
        caption=f"✅ Tayyor: {len(files)} ta ish, {pages} betdan.\nBitta ZIP da.",
    )


# ---------- Bekor ----------
@router.message(Command("cancel"))
async def cancel_cmd(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("❌ Bekor qilindi.")


@router.callback_query(F.data == "mq:cancel")
async def cancel_mq(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text("❌ Bekor qilindi.")
    await cb.answer()
