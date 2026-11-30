"""
mustaqil_ptb.py - Telegram bot (python-telegram-bot v20) uchun Mustaqil ish ketma-ketligi.
SEN TASHLAGAN KETMA-KETLIK - HAMMASI BOR:
  1. [Mustaqil ish tayyorlash] bosiladi
  2. Til: O'zbek / Yangi o'zbek alifbosi / Rus / Ingliz / Qozog' / Nemis / Xitoy
  3. Fan nomi (+ Fansiz davom etish)
  4. Mavzu(lar): ko'pi bilan 20 ta, har biri yangi qatorda
  5. Rasm: Rasmsiz / 1-6 ta
  6. Bet: 10 / 15 / 20 / 25 / 30
  7. Bitta ZIP qaytadi.

ULASH (bot.py ga, 2 qator):
  bot.py ning tepasiga:
      from mustaqil_ptb import mustaqil_conv
  main() da, app = ... dan KEYIN, boshqa handlerlardan OLDIN:
      app.add_handler(mustaqil_conv)
  (Oldin qo'yish shart - bo'lmasa eski MENU handler ushlab qoladi.)

  ESKI mustaqil_flow.py (aiogram) ni O'CHIR - u bu botga to'g'ri kelmaydi.

AI NI ULASH:
  Agar workflow.py da mustaqil yasaydigan funksiyang bo'lsa, uni shu yerga ulay:
      from mustaqil_ptb import set_mustaqil_generator
      set_mustaqil_generator(sening_funksiyang)
  Funksiya: fn(topic, lang, subject, pages, image_count) -> (title, body_text)
  Hozircha test matni qaytadi, flow ni tekshirib ko'rish uchun yetadi.
"""
import re
import zipfile
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes, ConversationHandler, MessageHandler, filters

from mustaqil_format import build_docx

MQ_LANG, MQ_SUBJECT, MQ_TOPICS, MQ_IMAGES, MQ_PAGES = range(100, 105)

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
_GENERATOR = None

def set_mustaqil_generator(fn):
    global _GENERATOR
    _GENERATOR = fn

def parse_topics(text):
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^(\d+[.)\-]|\-|\•|\*)\s*", "", line)
        if line:
            out.append(line)
    return out[:20]

def _cancel_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")]])

def _lang_kb():
    rows, row = [], []
    for code, label in LANGS:
        row.append(InlineKeyboardButton(label, callback_data=f"mq:lang:{code}"))
        if len(row) == 2:
            rows.append(row); row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")])
    return InlineKeyboardMarkup(rows)

async def mq_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    q = update.callback_query
    text = "🎓 Mustaqil ish tayyorlaymiz.\n\n🌐 Ish qaysi tilda yozilsin?"
    if q:
        await q.answer()
        await q.edit_message_text(text, reply_markup=_lang_kb())
    else:
        await update.message.reply_text(text, reply_markup=_lang_kb())
    return MQ_LANG

async def mq_lang(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    context.user_data["mq_lang"] = q.data.split(":")[-1]
    await q.edit_message_text(
        "📖 Fan nomini yozing\n\n"
        "Fan ko'rsatilsa, matn va adabiyotlar aynan shu fanga moslab yoziladi — "
        "natija ancha aniqroq bo'ladi.\n"
        "<i>Masalan: Fizika, Elektrotexnika, Iqtisodiyot nazariyasi</i>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("⏭️ Fansiz davom etish", callback_data="mq:subject:skip")],
            [InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")],
        ]),
    )
    return MQ_SUBJECT

async def mq_subject_skip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    context.user_data["mq_subject"] = ""
    await q.edit_message_text(
        "📝 Mavzu(lar)ni yuboring\n\nBitta mavzu yoki ro'yxat (ko'pi bilan 20 ta), har biri yangi qatorda:\n1. Birinchi mavzu\n2. Ikkinchi mavzu",
        reply_markup=_cancel_kb(),
    )
    return MQ_TOPICS

async def mq_subject_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["mq_subject"] = (update.message.text or "").strip()
    await update.message.reply_text(
        "📝 Mavzu(lar)ni yuboring\n\nBitta mavzu yoki ro'yxat (ko'pi bilan 20 ta), har biri yangi qatorda:\n1. Birinchi mavzu\n2. Ikkinchi mavzu",
        reply_markup=_cancel_kb(),
    )
    return MQ_TOPICS

async def mq_topics(update: Update, context: ContextTypes.DEFAULT_TYPE):
    topics = parse_topics(update.message.text)
    if not topics:
        await update.message.reply_text("Mavzu topilmadi. Qaytadan yuboring:", reply_markup=_cancel_kb())
        return MQ_TOPICS
    context.user_data["mq_topics"] = topics
    rows = [[InlineKeyboardButton("🚫 Rasmsiz", callback_data="mq:img:0")]]
    row = []
    for n in range(1, 7):
        row.append(InlineKeyboardButton(f"🖼️ {n} ta", callback_data=f"mq:img:{n}"))
        if len(row) == 3:
            rows.append(row); row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")])
    await update.message.reply_text(
        "🖼️ Ishga rasm qo'shilsinmi?\n\nMavzuga mos rasmlar ochiq manbalardan (Wikipedia, Wikimedia) topilib, asosiy qismga qo'yiladi. Har birining ostiga «1-rasm. ...» yoziladi.\n\n💰 Narx o'zgarmaydi.",
        reply_markup=InlineKeyboardMarkup(rows),
    )
    return MQ_IMAGES

async def mq_images(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    context.user_data["mq_images"] = int(q.data.split(":")[-1])
    rows = [
        [InlineKeyboardButton("📄 10 bet", callback_data="mq:pages:10"),
         InlineKeyboardButton("📄 15 bet", callback_data="mq:pages:15"),
         InlineKeyboardButton("📄 20 bet", callback_data="mq:pages:20")],
        [InlineKeyboardButton("📄 25 bet", callback_data="mq:pages:25"),
         InlineKeyboardButton("📄 30 bet", callback_data="mq:pages:30")],
        [InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")],
    ]
    await q.edit_message_text("📄 Necha betlik bo'lsin?\n\n10 betdan 30 betgacha:", reply_markup=InlineKeyboardMarkup(rows))
    return MQ_PAGES

async def mq_pages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    pages = int(q.data.split(":")[-1])
    d = context.user_data
    lang, subject = d.get("mq_lang", "uz"), d.get("mq_subject", "")
    topics, image_count = d.get("mq_topics", []), d.get("mq_images", 0)
    await q.edit_message_text(
        f"⏳ Tayyorlanyapti...\n\n🌐 Til: {LANG_NAME.get(lang, lang)}\n📖 Fan: {subject or '—'}\n📝 Mavzu: {len(topics)} ta\n🖼️ Rasm: {image_count} ta\n📄 Bet: {pages}\n\nBitta ZIP da yuboraman, biroz kuting."
    )
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i, topic in enumerate(topics, 1):
            if _GENERATOR:
                title, body = _GENERATOR(topic, lang, subject, pages, image_count)
            else:
                title = topic
                body = (
                    "KIRISH\n"
                    f"Ushbu ish {topic} mavzusiga bag'ishlangan. Til: {LANG_NAME.get(lang, lang)}. "
                    f"Fan: {subject or 'korsatilmagan'}. Hajm: {pages} bet.\n"
                    f"Asosiy qism\n{topic} haqida asosiy matn. Bu bog'lanish I = U/R formulasi orqali yoziladi.\n"
                    "XULOSA\nXulosa matni."
                )
            tmp = f"/tmp/mq_{update.effective_user.id}_{i}.docx"
            build_docx(title, body, tmp)
            base = re.sub(r"[^\w\- ]", "", title)[:40].strip().replace(" ", "_") or "ish"
            z.write(tmp, arcname=f"{i:02d}_{base}.docx")
    buf.seek(0)
    await q.message.reply_document(
        document=InputFile(buf, filename="mustaqil_ishlar.zip"),
        caption=f"✅ Tayyor: {len(topics)} ta ish, {pages} betdan.\nBitta ZIP da.",
    )
    context.user_data.clear()
    return ConversationHandler.END

async def mq_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text("❌ Bekor qilindi.")
    else:
        await update.message.reply_text("❌ Bekor qilindi.")
    return ConversationHandler.END

mustaqil_conv = ConversationHandler(
    entry_points=[
        CallbackQueryHandler(mq_start, pattern=r"^(mq:start|mustaqil|mustaqil_ish|mustaqil_ish_tayyorlash)$"),
        CommandHandler("mustaqil", mq_start),
    ],
    states={
        MQ_LANG: [CallbackQueryHandler(mq_lang, pattern=r"^mq:lang:")],
        MQ_SUBJECT: [
            CallbackQueryHandler(mq_subject_skip, pattern=r"^mq:subject:skip$"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, mq_subject_msg),
        ],
        MQ_TOPICS: [MessageHandler(filters.TEXT & ~filters.COMMAND, mq_topics)],
        MQ_IMAGES: [CallbackQueryHandler(mq_images, pattern=r"^mq:img:")],
        MQ_PAGES: [CallbackQueryHandler(mq_pages, pattern=r"^mq:pages:")],
    },
    fallbacks=[
        CallbackQueryHandler(mq_cancel, pattern=r"^mq:cancel$"),
        CommandHandler("cancel", mq_cancel),
    ],
    allow_reentry=True,
)
