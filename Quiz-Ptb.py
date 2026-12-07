# -*- coding: utf-8 -*-
"""
quiz_ptb.py - Savol va test tuzish (python-telegram-bot v20).

Oqim:
  Asosiy menyu -> [Savol va test] -> Fan (ixtiyoriy, o'tkazib yuborish mumkin)
  -> Mavzu (majburiy) -> yonma-yon 2 knopka: [Test tuzish] [Savol tuzish]
  -> Word (.docx) fayl yuboriladi. JAVOBLAR har bir faylning OXIRIDA.

Sozlash (fayl boshidagi o'zgaruvchilar):
  TEST_COUNT - bitta testda nechta savol (standart 10)
  OPEN_COUNT - bitta savol to'plamida nechta ochiq savol (standart 5)

BEPUL: balans tekshirilmaydi (pullik qilish kerak bo'lsa - ayt, qo'shib beraman).

ULASH (bot.py):
  1) main_menu() rows ro'yxatiga qo'sh:
       [InlineKeyboardButton("📝 Savol va test", callback_data="quiz:start")],
  2) fayl oxiridagi add_handler lar yoniga qo'sh:
       from quiz_ptb import quiz_conv
       app.add_handler(quiz_conv)
  (quiz_conv ni conv dan KEYIN ro'yxatdan o'tkaz - shunda asosiy suhbat o'z holatlarini
   birinchi ko'radi, quiz esa faqat o'z knopkalariga javob beradi.)
"""
import asyncio
import logging
import re
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

import ai_engine

log = logging.getLogger("quiz")

Q_FAN, Q_TOPIC, Q_CHOOSE = range(300, 303)
TEST_COUNT = 10
OPEN_COUNT = 5


def _cancel_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ Bekor qilish", callback_data="quiz:cancel")]])


def _again_kb():
    """Fayl yuborilgandan keyingi knopkalar (mavzu/fan saqlanib turadi)."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 Yana test tuzish", callback_data="quiz:make:test"),
         InlineKeyboardButton("❓ Yana savol tuzish", callback_data="quiz:make:open")],
        [InlineKeyboardButton("🔄 Boshqa mavzu", callback_data="quiz:start")],
    ])


async def quiz_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Entry: /quiz yoki [Savol va test] knopkasi. Fan so'raladi (ixtiyoriy)."""
    q = update.callback_query
    if q:
        await q.answer()
    context.user_data.pop("quiz_fan", None)
    context.user_data.pop("quiz_topic", None)
    text = (
        "📝 <b>Savol va test tuzish</b>\n\n"
        "1️⃣ Qaysi <b>fan</b>dan?\n\n"
        "Masalan: <i>Matematika, Tarix, Biologiya...</i>\n\n"
        "Fan shart emas — bilmasang yoki kerak bo'lmasa, "
        "«⏭️ O'tkazib yuborish» ni bos."
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("⏭️ O'tkazib yuborish", callback_data="quiz:skipfan")],
        [InlineKeyboardButton("❌ Bekor qilish", callback_data="quiz:cancel")],
    ])
    if q:
        await q.edit_message_text(text, reply_markup=kb, parse_mode="HTML")
    else:
        await update.message.reply_text(text, reply_markup=kb, parse_mode="HTML")
    return Q_FAN


async def quiz_fan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Fan matni qabul qilinadi (yoki skip) -> mavzu so'raladi."""
    if update.callback_query:
        await update.callback_query.answer()
        context.user_data["quiz_fan"] = ""
    else:
        context.user_data["quiz_fan"] = (update.message.text or "").strip()
    text = (
        "2️⃣ Qaysi <b>mavzu</b>dan savol/test tuzaylik?\n\n"
        "Masalan: <i>Kvadrat tenglamalar, Fotosintez, Amir Temur davlati...</i>\n\n"
        "⚠️ Mavzu yozish <b>majburiy</b>."
    )
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=_cancel_kb(), parse_mode="HTML")
    else:
        await update.message.reply_text(text, reply_markup=_cancel_kb(), parse_mode="HTML")
    return Q_TOPIC


async def quiz_topic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Mavzu qabul qilinadi (bo'sh bo'lmasligi kerak) -> 2 ta knopka yonma-yon."""
    topic = (update.message.text or "").strip()
    if not topic:
        await update.message.reply_text(
            "❗ Mavzu bo'sh bo'lmasligi kerak. Qaysi mavzudan tuzaylik?",
            reply_markup=_cancel_kb(),
        )
        return Q_TOPIC
    context.user_data["quiz_topic"] = topic
    fan = context.user_data.get("quiz_fan") or ""
    fan_line = f"\n📖 Fan: {fan}" if fan else ""
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 Test tuzish", callback_data="quiz:make:test"),
         InlineKeyboardButton("❓ Savol tuzish", callback_data="quiz:make:open")],
        [InlineKeyboardButton("❌ Bekor qilish", callback_data="quiz:cancel")],
    ])
    await update.message.reply_text(
        f"✅ Tayyor.{fan_line}\n📝 Mavzu: {topic}\n\n"
        "Nima tuzaylik? Birini tanla:",
        reply_markup=kb,
    )
    return Q_CHOOSE


def _prompt(kind, fan, topic):
    fan_part = f"Fan: {fan}.\n" if fan else ""
    if kind == "test":
        task = (
            f"Quyidagi mavzudan {TEST_COUNT} ta test savoli tuz.\n"
            f"Har bir savolning aniq 4 ta javob varianti bo'lsin (A, B, C, D), "
            "faqat bittasi to'g'ri. Variantlar qisqa va aniq bo'lsin.\n"
            "Savollar mavzuni har tomonlama qamrasin: oson, o'rta va qiyin savollar aralash bo'lsin."
        )
        schema = (
            '{"questions": ['
            '{"q": "savol matni", "options": ["variant A", "variant B", "variant C", "variant D"], '
            '"answer": 0}]}'
            "\nanswer - to'g'ri variantning indeksi (0=A, 1=B, 2=C, 3=D)."
        )
    else:
        task = (
            f"Quyidagi mavzudan {OPEN_COUNT} ta ochiq (yozma) savol tuz.\n"
            "Savollar yodlashdan ko'ra tushunish va fikrlashga qaratilgan bo'lsin. "
            "Har bir savolga to'liq, o'quvchiga tushunarli javob yoz."
        )
        schema = (
            '{"questions": ['
            '{"q": "savol matni", "answer": "to\'liq javob"}]}'
        )
    return (
        "Sen o'qituvchisan. O'quvchilar uchun savol/test tuzasan.\n"
        f"{fan_part}Mavzu: {topic}.\n\n"
        f"{task}\n\n"
        "MUHIM:\n"
        "- Savollar ham, javoblar ham foydalanuvchi yozgan mavzu tilida bo'lsin "
        "(mavzu o'zbekcha bo'lsa - o'zbekcha, ruscha bo'lsa - ruscha, inglizcha bo'lsa - inglizcha).\n"
        "- Faqat yaroqli JSON qaytar, boshqa hech narsa yozma.\n\n"
        f"JSON shakli:\n{schema}"
    )


def _build_docx(kind, fan, topic, questions):
    """Word fayl: savollar oldinda, JAVOBLAR - faqat fayl oxirida."""
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    for p in doc.paragraphs:
        p.style.font.size = Pt(12)
    title = "TEST" if kind == "test" else "SAVOLLAR"
    h = doc.add_heading(f"{title}: {topic}", level=1)
    if fan:
        doc.add_paragraph(f"Fan: {fan}")
    doc.add_paragraph("")

    letters = ["A", "B", "C", "D"]
    for i, item in enumerate(questions, 1):
        q = str(item.get("q") or "").strip()
        if not q:
            continue
        doc.add_paragraph(f"{i}. {q}")
        if kind == "test":
            for j, opt in enumerate((item.get("options") or [])[:4]):
                doc.add_paragraph(f"    {letters[j]}) {opt}")
        doc.add_paragraph("")

    # ---- JAVOBLAR: faqat fayl oxirida ----
    doc.add_page_break()
    doc.add_heading("JAVOBLAR", level=1)
    if kind == "test":
        for i, item in enumerate(questions, 1):
            ans = item.get("answer")
            try:
                ans = int(ans)
            except (TypeError, ValueError):
                ans = 0
            ans = max(0, min(3, ans))
            doc.add_paragraph(f"{i}. {letters[ans]}")
    else:
        for i, item in enumerate(questions, 1):
            doc.add_paragraph(f"{i}. {str(item.get('answer') or '').strip()}")
            doc.add_paragraph("")
    buf = BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf


async def quiz_make(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Test yoki savol generatsiya qilinadi va fayl yuboriladi."""
    q = update.callback_query
    await q.answer()
    kind = q.data.split(":")[-1]  # test | open
    fan = context.user_data.get("quiz_fan") or ""
    topic = context.user_data.get("quiz_topic") or ""
    if not topic:
        await q.edit_message_text("❗ Avval mavzuni yozing.", reply_markup=_cancel_kb())
        return Q_TOPIC
    await q.edit_message_text(
        "⏳ Tayyorlanyapti...\n\n"
        f"📝 Mavzu: {topic}\n"
        "Savollar tuzilmoqda, biroz kuting.",
        reply_markup=_cancel_kb(),
    )
    try:
        # _json_call sinxron funksiya - bloklamaslik uchun to_thread da chaqiramiz
        data = await asyncio.to_thread(
            lambda: ai_engine._json_call(
                _prompt(kind, fan, topic),
                max_tokens=6000,
                temperature=0.7,
            )
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("Quiz AI xato: %s", exc)
        await q.edit_message_text(
            "❌ Savollarni tuzib bo'lmadi, tizim band.\nBirozdan keyin qayta urinib ko'ring.",
            reply_markup=_again_kb(),
        )
        return Q_CHOOSE
    questions = (data or {}).get("questions") or []
    questions = [it for it in questions if isinstance(it, dict) and str(it.get("q") or "").strip()]
    if not questions:
        await q.edit_message_text(
            "❌ Savollar tuzilmadi. Qaytadan urinib ko'ring.",
            reply_markup=_again_kb(),
        )
        return Q_CHOOSE
    try:
        buf = _build_docx(kind, fan, topic, questions)
    except Exception as exc:  # noqa: BLE001
        log.warning("Quiz docx xato: %s", exc)
        await q.edit_message_text("❌ Faylni tayyorlab bo'lmadi. Qaytadan urinib ko'ring.", reply_markup=_again_kb())
        return Q_CHOOSE
    fname = re.sub(r"[^\w\- ]", "", topic)[:40].strip().replace(" ", "_") or "savollar"
    fname = f"{'test' if kind == 'test' else 'savollar'}_{fname}.docx"
    kind_name = "Test" if kind == "test" else "Savollar"
    await q.message.reply_document(
        document=InputFile(buf, filename=fname),
        caption=(
            f"✅ {kind_name} tayyor!\n\n"
            f"📝 Mavzu: {topic}\n"
            f"🔢 Savollar: {len(questions)} ta\n\n"
            "📌 Javoblar faylning oxirida — avval o'zing yechib ko'r, keyin tekshir."
        ),
        reply_markup=_again_kb(),
    )
    await q.edit_message_text(
        f"✅ {kind_name} yuborildi.\n\nYana tuzish mumkin 👇",
        reply_markup=_again_kb(),
    )
    return Q_CHOOSE


async def quiz_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q:
        await q.answer()
        await q.edit_message_text("❌ Bekor qilindi.\n\nAsosiy menyudan yana boshlashing mumkin.")
    context.user_data.pop("quiz_fan", None)
    context.user_data.pop("quiz_topic", None)
    return ConversationHandler.END


quiz_conv = ConversationHandler(
    entry_points=[
        CallbackQueryHandler(quiz_start, pattern=r"^quiz:start$"),
        CommandHandler("quiz", quiz_start),
    ],
    states={
        Q_FAN: [
            CallbackQueryHandler(quiz_fan, pattern=r"^quiz:skipfan$"),
            CallbackQueryHandler(quiz_cancel, pattern=r"^quiz:cancel$"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, quiz_fan),
        ],
        Q_TOPIC: [
            CallbackQueryHandler(quiz_cancel, pattern=r"^quiz:cancel$"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, quiz_topic),
        ],
        Q_CHOOSE: [
            CallbackQueryHandler(quiz_make, pattern=r"^quiz:make:(test|open)$"),
            CallbackQueryHandler(quiz_start, pattern=r"^quiz:start$"),
            CallbackQueryHandler(quiz_cancel, pattern=r"^quiz:cancel$"),
        ],
    },
    fallbacks=[CallbackQueryHandler(quiz_cancel, pattern=r"^quiz:cancel$")],
    allow_reentry=True,
)
