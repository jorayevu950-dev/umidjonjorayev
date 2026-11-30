"""
mustaqil_ptb.py - PULLIK versiya (python-telegram-bot v20)

NARX (1 ta ish / 1 ta slayd uchun, betga qarab):
  10-11 bet -> 3 000 so'm
  12-17 bet -> 4 000 so'm
  18-24 bet -> 5 000 so'm
  25-30 bet -> 6 000 so'm
  Bir nechta mavzu bo'lsa: jami = narx x mavzular soni.

TO'LOV OQIMI:
  1. /balans yoki [Balans to'ldirish] -> karta ko'rinadi
  2. Foydalanuvchi pul tashlab, SUMMA + CHEK RASMI yuboradi
  3. Chek adminga boradi: ✅ Tasdiqlash / ❌ Rad etish tugmalari bilan
  4. Admin tasdiqlasa -> balansga qo'shiladi, foydalanuvchiga xabar boradi
  5. Mustaqil ish yasaganda balans tekshiriladi, yetmasa yasalmaydi,
     yetsa balansdan ayirilib ZIP beriladi.

ULASH (bot.py ga):
  Tepaga:
      from mustaqil_ptb import mustaqil_conv, topup_conv, pay_admin_handler, balans_handler
  main() da, app = ... dan KEYIN, boshqa handlerlardan OLDIN:
      app.add_handler(mustaqil_conv)
      app.add_handler(topup_conv)
      app.add_handler(pay_admin_handler)
      app.add_handler(balans_handler)

RAILWAY VARIABLES (karta raqamini chatga emas, shu yerga yozing):
  PAY_CARD = 8600 1234 5678 9012   (o'z kartangiz)
  PAY_CARD_OWNER = ISMI FAMILIYASI
  ADMIN_ID = 8645825807 (o'zgartirish shart emas)

Balanslar balances.json faylida saqlanadi (Railway da restartda ham turadi,
agar Volume ulangan bo'lsa - bo'lmasa ham hozircha shu yetadi).
"""
import json
import os
import re
import zipfile
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes, ConversationHandler, MessageHandler, filters

from mustaqil_format import build_docx

MQ_LANG, MQ_SUBJECT, MQ_TOPICS, MQ_IMAGES, MQ_PAGES = range(100, 105)
TOPUP_AMOUNT, TOPUP_PHOTO = range(200, 202)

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

# ---- TO'LOV SOZLAMALARI ----
ADMIN_ID = int(os.getenv("ADMIN_ID", "8645825807"))
PAY_CARD = os.getenv("PAY_CARD", "KARTA_RAQAMINI_RAILWAY_VARIABLES_GA_YOZING")
PAY_CARD_OWNER = os.getenv("PAY_CARD_OWNER", "EGA_ISMI")
_BALANCE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "balances.json")
_PENDING = {}  # (user_id, amount) -> admin message info, xotirada turadi

def price_for_pages(pages: int) -> int:
    if pages <= 11:
        return 3000
    if pages <= 17:
        return 4000
    if pages <= 24:
        return 5000
    return 6000

def _load_balances():
    try:
        with open(_BALANCE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return {str(k): int(v) for k, v in data.items()}
    except Exception:
        return {}

def _save_balances(data):
    try:
        with open(_BALANCE_FILE, "w", encoding="utf-8") as f:
            json.dump({str(k): int(v) for k, v in data.items()}, f, ensure_ascii=False)
    except Exception:
        pass

def get_balance(user_id) -> int:
    return _load_balances().get(str(user_id), 0)

def add_balance(user_id, amount: int) -> int:
    data = _load_balances()
    data[str(user_id)] = data.get(str(user_id), 0) + int(amount)
    _save_balances(data)
    return data[str(user_id)]

def deduct_balance(user_id, amount: int) -> bool:
    data = _load_balances()
    bal = data.get(str(user_id), 0)
    if bal < amount:
        return False
    data[str(user_id)] = bal - int(amount)
    _save_balances(data)
    return True

def _fmt(n: int) -> str:
    return f"{int(n):,}".replace(",", " ")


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
    user_id = update.effective_user.id
    unit = price_for_pages(pages)
    total = unit * max(1, len(topics))
    bal = get_balance(user_id)
    if bal < total:
        await q.edit_message_text(
            f"💰 Balans yetarli emas.\n\n"
            f"📄 Bet: {pages} bet\n"
            f"📝 Mavzu: {len(topics)} ta\n"
            f"💵 Narx: {_fmt(unit)} x {len(topics)} = {_fmt(total)} so'm\n"
            f"💳 Balansingiz: {_fmt(bal)} so'm\n"
            f"❗ Yetishmayapti: {_fmt(total - bal)} so'm\n\n"
            f"Avval balansni to'ldiring, keyin qaytadan urinib ko'ring.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💰 Balans to'ldirish", callback_data="mq:topup")],
                [InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")],
            ]),
        )
        return ConversationHandler.END
    # Balansdan ayirish - yasashdan oldin
    deduct_balance(user_id, total)
    await q.edit_message_text(
        f"⏳ Tayyorlanyapti...\n\n"
        f"🌐 Til: {LANG_NAME.get(lang, lang)}\n📖 Fan: {subject or '—'}\n📝 Mavzu: {len(topics)} ta\n🖼️ Rasm: {image_count} ta\n📄 Bet: {pages}\n"
        f"💵 To'lov: {_fmt(total)} so'm balansdan yechildi. Qolgan balans: {_fmt(get_balance(user_id))} so'm\n\n"
        f"Bitta ZIP da yuboraman, biroz kuting."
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
        caption=f"✅ Tayyor: {len(topics)} ta ish, {pages} betdan.\n💵 To'landi: {_fmt(total)} so'm.",
    )
    context.user_data.clear()
    return ConversationHandler.END

# ---- BALANS / TO'LDIRISH ----
async def balans_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    text = (
        f"💰 Balansingiz: {_fmt(get_balance(uid))} so'm\n\n"
        f"To'ldirish uchun [💰 Balans to'ldirish] ni bosing."
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 Balans to'ldirish", callback_data="mq:topup")],
    ])
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, reply_markup=kb)
    else:
        await update.message.reply_text(text, reply_markup=kb)

async def topup_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q:
        await q.answer()
    text = (
        "💰 Balans to'ldirish\n\n"
        f"💳 Karta: `{PAY_CARD}`\n"
        f"👤 Ega: {PAY_CARD_OWNER}\n\n"
        "1️⃣ Shu kartaga pul tashlang\n"
        "2️⃣ To'lagan summangizni raqamda yozing (masalan: 10000)\n"
        "3️⃣ Keyin chek rasmini yuboring\n\n"
        "✍️ Summani yozing:"
    )
    if q:
        await q.edit_message_text(text, parse_mode="Markdown", reply_markup=_cancel_kb())
    else:
        await update.message.reply_text(text, parse_mode="Markdown", reply_markup=_cancel_kb())
    return TOPUP_AMOUNT

async def topup_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = (update.message.text or "").replace(" ", "").replace(",", "").replace("so'm", "").replace("sum", "")
    try:
        amount = int(raw)
    except Exception:
        await update.message.reply_text("❗ Faqat raqam yozing. Masalan: 10000", reply_markup=_cancel_kb())
        return TOPUP_AMOUNT
    if amount <= 0:
        await update.message.reply_text("❗ Summa 0 dan katta bo'lishi kerak.", reply_markup=_cancel_kb())
        return TOPUP_AMOUNT
    context.user_data["topup_amount"] = amount
    await update.message.reply_text(
        f"✅ Summa: {_fmt(amount)} so'm\n\nEndi chek rasmini yuboring (screenshot / foto).",
        reply_markup=_cancel_kb(),
    )
    return TOPUP_PHOTO

async def topup_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.photo:
        await update.message.reply_text("❗ Iltimos, chekni RASM qilib yuboring.", reply_markup=_cancel_kb())
        return TOPUP_PHOTO
    amount = context.user_data.get("topup_amount", 0)
    user = update.effective_user
    photo_id = update.message.photo[-1].file_id
    # Adminga yuborish
    try:
        await context.bot.send_photo(
            chat_id=ADMIN_ID,
            photo=photo_id,
            caption=(
                "🧾 Yangi to'lov cheki\n\n"
                f"👤 Foydalanuvchi: {user.full_name} (@{user.username or '-'})\n"
                f"🆔 ID: {user.id}\n"
                f"💰 Summa: {_fmt(amount)} so'm\n\n"
                "Tasdiqlasangiz pul balansga qo'shiladi."
            ),
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ Tasdiqlash", callback_data=f"pay:approve:{user.id}:{amount}"),
                InlineKeyboardButton("❌ Rad etish", callback_data=f"pay:reject:{user.id}:{amount}"),
            ]]),
        )
    except Exception as e:
        await update.message.reply_text(f"❗ Adminga yuborishda xato: {e}")
        return ConversationHandler.END
    await update.message.reply_text(
        f"✅ Chek adminga yuborildi.\n💰 Summa: {_fmt(amount)} so'm\n⏳ Admin tasdiqlashi kutilmoqda. Tasdiqlangach balansingizga qo'shiladi."
    )
    context.user_data.clear()
    return ConversationHandler.END

async def pay_admin_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if update.effective_user.id != ADMIN_ID:
        await q.answer("Faqat admin tasdiqlay oladi.", show_alert=True)
        return
    _, action, uid, amount = q.data.split(":")
    uid, amount = int(uid), int(amount)
    if action == "approve":
        new_bal = add_balance(uid, amount)
        await q.edit_message_caption(
            caption=(q.message.caption or "") + f"\n\n✅ TASDIQLANDI. Yangi balans: {_fmt(new_bal)} so'm"
        )
        try:
            await context.bot.send_message(chat_id=uid, text=f"✅ To'lovingiz tasdiqlandi!\n💰 Balansingizga {_fmt(amount)} so'm qo'shildi.\n💳 Jami balans: {_fmt(new_bal)} so'm")
        except Exception:
            pass
    else:
        await q.edit_message_caption(caption=(q.message.caption or "") + "\n\n❌ RAD ETILDI.")
        try:
            await context.bot.send_message(chat_id=uid, text=f"❌ To'lovingiz rad etildi.\n💰 Summa: {_fmt(amount)} so'm\nAdmin bilan bog'laning.")
        except Exception:
            pass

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
        CallbackQueryHandler(mq_start, pattern=r"^(mq:start|mustaqil|mustaqil_ish|mustaqil_ish_tayyorlash|kind:mustaqil)$"),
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

# Top-up suhbat (summa -> chek rasmi)
topup_conv = ConversationHandler(
    entry_points=[
        CallbackQueryHandler(topup_start, pattern=r"^mq:topup$"),
        CommandHandler("topup", topup_start),
        CommandHandler("balans", topup_start),
    ],
    states={
        TOPUP_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, topup_amount)],
        TOPUP_PHOTO: [MessageHandler(filters.PHOTO, topup_photo)],
    },
    fallbacks=[
        CallbackQueryHandler(mq_cancel, pattern=r"^mq:cancel$"),
        CommandHandler("cancel", mq_cancel),
    ],
    allow_reentry=True,
)
# Admin tasdiqlash tugmalari (ConversationHandler emas - oddiy handler)
pay_admin_handler = CallbackQueryHandler(pay_admin_handler, pattern=r"^pay:(approve|reject):")
# /balans komandasi
balans_handler = CommandHandler("balans", balans_handler)
