"""
mustaqil_ptb.py - PULLIK versiya (payments.py ga ulangan) (python-telegram-bot v20)
NARX (1 ta ish / 1 ta slayd): 10-11 bet -> 3000, 12-17 -> 4000, 18-24 -> 5000, 25-30 -> 6000
Jami = narx x mavzular soni.
TO'LOV: /balans yoki [Balans to'ldirish] -> karta -> summa + chek rasmi -> adminga ✅/❌ -> tasdiqlansa balansga qo'shiladi.
Mustaqil ishda balans tekshiriladi, yetmasa yasalmaydi, yetsa ayirilib ZIP beriladi.
ULASH (bot.py):
  from mustaqil_ptb import mustaqil_conv, topup_conv, pay_admin_handler, balans_handler
  app.add_handler(mustaqil_conv); app.add_handler(topup_conv); app.add_handler(pay_admin_handler); app.add_handler(balans_handler)
RAILWAY VARIABLES: PAY_CARD, PAY_CARD_OWNER, ADMIN_ID=8645825807
Balans payments.py (payments.db, SQLite) da saqlanadi. JSON ishlatilmaydi.
"""
import asyncio
import json
import os
import tempfile
import re
import zipfile
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes, ConversationHandler, MessageHandler, filters

from mustaqil_format import build_docx
import payments as pay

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
MAX_TOPICS = 15          # bir martada ko'pi bilan nechta mavzu
MAX_PARALLEL = 5         # bir vaqtda nechta ish yoziladi
_BUSY_USERS = set()      # bir foydalanuvchi bir vaqtda bitta buyurtma (ikki marta yechilmasin)
ADMIN_ID = int(os.getenv("ADMIN_ID", "8645825807"))
PAY_CARD = os.getenv("PAY_CARD", "KARTA_RAQAMINI_RAILWAY_VARIABLES_GA_YOZING")
PAY_CARD_OWNER = os.getenv("PAY_CARD_OWNER", "EGA_ISMI")
ADMIN_CARD, ADMIN_CARD_OWNER = pay.card_info()
def price_for_pages(pages: int) -> int: return pay.price_for(pages)
def get_balance(uid) -> int: return pay.get_balance(uid)
def add_balance(uid, amount: int, reason="topup") -> int: return pay.add_balance(uid, amount, reason)
def deduct_balance(uid, amount: int) -> bool: return pay.charge(uid, amount, "mustaqil ish")
def _fmt(n: int) -> str: return pay.fmt(n)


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
    return out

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
        "📝 Mavzu(lar)ni yuboring\n\nBitta mavzu yoki ro'yxat (ko'pi bilan 15 ta), har biri yangi qatorda:\n1. Birinchi mavzu\n2. Ikkinchi mavzu",
        reply_markup=_cancel_kb(),
    )
    return MQ_TOPICS

async def mq_subject_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["mq_subject"] = (update.message.text or "").strip()
    await update.message.reply_text(
        "📝 Mavzu(lar)ni yuboring\n\nBitta mavzu yoki ro'yxat (ko'pi bilan 15 ta), har biri yangi qatorda:\n1. Birinchi mavzu\n2. Ikkinchi mavzu",
        reply_markup=_cancel_kb(),
    )
    return MQ_TOPICS

async def mq_topics(update: Update, context: ContextTypes.DEFAULT_TYPE):
    topics = parse_topics(update.message.text)
    if not topics:
        await update.message.reply_text("Mavzu topilmadi. Qaytadan yuboring:", reply_markup=_cancel_kb())
        return MQ_TOPICS
    extra = max(0, len(topics) - MAX_TOPICS)
    topics = topics[:MAX_TOPICS]
    context.user_data["mq_topics"] = topics
    note = f"⚠️ Bir martada {MAX_TOPICS} tagacha mavzu: oxirgi {extra} ta mavzu qabul qilinmadi.\n\n" if extra else ""
    await update.message.reply_text(f"{note}📚 {len(topics)} ta mavzu qabul qilindi.")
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

def _make_one(i, topic, lang, subject, pages, image_count, uid):
    """Bitta ishni yozadi va .docx yo'lini qaytaradi (alohida oqimda ishlaydi)."""
    if _GENERATOR:
        title, body = _GENERATOR(topic, lang, subject, pages, image_count)
    else:
        title = topic
        body = ("KIRISH\n" f"Ushbu ish {topic} mavzusiga bag'ishlangan. Til: {LANG_NAME.get(lang, lang)}. "
                f"Fan: {subject or 'korsatilmagan'}. Hajm: {pages} bet.\n"
                f"Asosiy qism\n{topic} haqida asosiy matn. Bu bog'lanish I = U/R formulasi orqali yoziladi.\n"
                "XULOSA\nXulosa matni.")
    fd, tmp = tempfile.mkstemp(prefix=f"mq_{uid}_{i}_", suffix=".docx")
    os.close(fd)
    build_docx(title, body, tmp)
    base = re.sub(r"[^\w\- ]", "", title)[:40].strip().replace(" ", "_") or "ish"
    return tmp, f"{i:02d}_{base}.docx"

async def mq_pages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    pages = int(q.data.split(":")[-1]); d = context.user_data
    lang, subject = d.get("mq_lang", "uz"), d.get("mq_subject", "")
    topics, image_count = d.get("mq_topics", [])[:MAX_TOPICS], d.get("mq_images", 0)
    user_id = update.effective_user.id; unit = price_for_pages(pages); total = unit * max(1, len(topics)); bal = get_balance(user_id)
    if bal < total:
        await q.edit_message_text(f"💰 Balans yetarli emas.\n\n📄 Bet: {pages} bet\n📝 Mavzu: {len(topics)} ta\n💵 Narx: {_fmt(unit)} x {len(topics)} = {_fmt(total)} so'm\n💳 Balansingiz: {_fmt(bal)} so'm\n❗ Yetishmayapti: {_fmt(total-bal)} so'm\n\nAvval balansni to'ldiring.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💰 Balans to'ldirish", callback_data="mq:topup")],[InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")]]))
        return ConversationHandler.END
    if user_id in _BUSY_USERS:
        await q.edit_message_text("⏳ Oldingi buyurtmangiz hali tayyorlanmoqda. Tugashini kuting.")
        return ConversationHandler.END
    _BUSY_USERS.add(user_id)
    tmp_files = []
    try:
        await q.edit_message_text(f"⏳ Tayyorlanyapti...\n\n🌐 Til: {LANG_NAME.get(lang, lang)}\n📖 Fan: {subject or '—'}\n📝 Mavzu: {len(topics)} ta\n🖼️ Rasm: {image_count} ta\n📄 Bet: {pages}\n💵 To'lov: {_fmt(total)} so'm (faqat tayyor bo'lgan ishlar uchun, ZIP tayyor bo'lgach yechiladi)\n\nHammasi bitta ZIP da yuboriladi.")
        sem = asyncio.Semaphore(MAX_PARALLEL)

        async def run(i, topic):
            async with sem:
                try:
                    return await asyncio.to_thread(_make_one, i, topic, lang, subject, pages, image_count, user_id)
                except Exception as ex:
                    return ex

        results = await asyncio.gather(*(run(i, t) for i, t in enumerate(topics, 1)))
        buf = BytesIO(); ok_count = 0; failed = []
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for i, (topic, res) in enumerate(zip(topics, results), 1):
                if isinstance(res, Exception):
                    failed.append(i); continue
                tmp, arc = res; tmp_files.append(tmp); z.write(tmp, arcname=arc); ok_count += 1
        if ok_count == 0:
            await q.message.reply_text("❌ Ishlarni tayyorlab bo'lmadi. Balansingizdan pul yechilmadi. Birozdan keyin qayta urinib ko'ring.")
            return ConversationHandler.END
        charge = unit * ok_count
        if not deduct_balance(user_id, charge):
            await q.message.reply_text("❌ Balans yetarli emas. Qaytadan urinib ko'ring.")
            return ConversationHandler.END
        buf.seek(0)
        cap = f"✅ Tayyor: {ok_count} ta ish, {pages} betdan.\n💵 To'landi: {_fmt(charge)} so'm."
        if failed:
            cap += "\n⚠️ Bajarilmagan mavzular (pul yechilmadi): " + ", ".join(f"{n}-mavzu" for n in failed) + ". Ularni qayta yuboring."
        await q.message.reply_document(document=InputFile(buf, filename="mustaqil_ishlar.zip"), caption=cap, read_timeout=120, write_timeout=300)
        context.user_data.clear(); return ConversationHandler.END
    finally:
        _BUSY_USERS.discard(user_id)
        for t in tmp_files:
            try: os.remove(t)
            except OSError: pass

async def balans_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id; txt = f"💰 Balansingiz: {_fmt(get_balance(uid))} so'm\n\nTo'ldirish uchun [💰 Balans to'ldirish] ni bosing."
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("💰 Balans to'ldirish", callback_data="mq:topup")]])
    if update.callback_query: await update.callback_query.answer(); await update.callback_query.edit_message_text(txt, reply_markup=kb)
    else: await update.message.reply_text(txt, reply_markup=kb)

async def topup_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q: await q.answer()
    card, owner = pay.card_info()
    txt = ("💰 Balans to'ldirish\n\n" f"💳 Karta: `{card or 'karta sozlanmagan'}`\n" f"👤 Ega: {owner or '-'}\n\n" "1️⃣ Shu kartaga pul tashlang\n" "2️⃣ To'lagan summangizni yozing (masalan: 10000)\n" "3️⃣ Keyin chek rasmini yuboring\n\n✍️ Summani yozing:")
    if q: await q.edit_message_text(txt, parse_mode="Markdown", reply_markup=_cancel_kb())
    else: await update.message.reply_text(txt, parse_mode="Markdown", reply_markup=_cancel_kb())
    return TOPUP_AMOUNT

async def topup_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = (update.message.text or "").replace(" ", "").replace(",", "").replace("so'm", "").replace("sum", "")
    try: amount = int(raw)
    except Exception: await update.message.reply_text("❗ Faqat raqam yozing. Masalan: 10000", reply_markup=_cancel_kb()); return TOPUP_AMOUNT
    if amount < pay.TOPUP_MIN: await update.message.reply_text(f"❗ Eng kam to'ldirish: {_fmt(pay.TOPUP_MIN)} so'm.", reply_markup=_cancel_kb()); return TOPUP_AMOUNT
    if amount > pay.TOPUP_MAX: await update.message.reply_text(f"❗ Eng ko'p to'ldirish: {_fmt(pay.TOPUP_MAX)} so'm.", reply_markup=_cancel_kb()); return TOPUP_AMOUNT
    context.user_data["topup_amount"] = amount
    await update.message.reply_text(f"✅ Summa: {_fmt(amount)} so'm\n\nEndi chek rasmini yuboring.", reply_markup=_cancel_kb()); return TOPUP_PHOTO

async def topup_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.photo: await update.message.reply_text("❗ Iltimos, chekni RASM qilib yuboring.", reply_markup=_cancel_kb()); return TOPUP_PHOTO
    amount = context.user_data.get("topup_amount", 0); user = update.effective_user; photo_id = update.message.photo[-1].file_id
    topup_id = pay.create_topup(user.id, amount, photo_id, "photo")
    try:
        await context.bot.send_photo(chat_id=ADMIN_ID, photo=photo_id, caption=("🧾 Yangi to'lov cheki\n\n" f"👤 Foydalanuvchi: {user.full_name} (@{user.username or '-'})\n" f"🆔 ID: {user.id}\n" f"💰 Summa: {_fmt(amount)} so'm\n" f"🧾 So'rov: #{topup_id}\n\nTasdiqlasangiz pul balansga qo'shiladi."), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Tasdiqlash", callback_data=f"pay:approve:{topup_id}"), InlineKeyboardButton("❌ Rad etish", callback_data=f"pay:reject:{topup_id}")]]))
    except Exception as ex: await update.message.reply_text(f"❗ Adminga yuborishda xato: {ex}"); return ConversationHandler.END
    await update.message.reply_text(f"✅ Chek adminga yuborildi.\n💰 Summa: {_fmt(amount)} so'm\n⏳ Admin tasdiqlashi kutilmoqda.")
    context.user_data.clear(); return ConversationHandler.END

async def pay_admin_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    if update.effective_user.id != ADMIN_ID: await q.answer("Faqat admin tasdiqlay oladi.", show_alert=True); return
    _, action, topup_id = q.data.split(":"); topup_id = int(topup_id)
    topup = pay.get_topup(topup_id)
    if not topup: await q.answer("So'rov topilmadi.", show_alert=True); return
    if topup["status"] != "pending":
        await q.answer("Bu so'rov allaqachon ko'rib chiqilgan.", show_alert=True); return
    uid, amount = int(topup["user_id"]), int(topup["amount"])
    if action == "approve":
        if not pay.set_topup_status(topup_id, "approved"): await q.answer("Allaqachon ko'rib chiqilgan.", show_alert=True); return
        new_bal = pay.add_balance(uid, amount, f"topup #{topup_id}"); await q.edit_message_caption(caption=(q.message.caption or "") + f"\n\n✅ TASDIQLANDI. Yangi balans: {_fmt(new_bal)} so'm")
        try: await context.bot.send_message(chat_id=uid, text=f"✅ To'lovingiz tasdiqlandi!\n💰 Balansingizga {_fmt(amount)} so'm qo'shildi.\n💳 Jami: {_fmt(new_bal)} so'm")
        except Exception: pass
    else:
        pay.set_topup_status(topup_id, "rejected"); await q.edit_message_caption(caption=(q.message.caption or "") + "\n\n❌ RAD ETILDI.")
        try: await context.bot.send_message(chat_id=uid, text=f"❌ To'lovingiz rad etildi.\n💰 Summa: {_fmt(amount)} so'm")
        except Exception: pass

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

topup_conv = ConversationHandler(entry_points=[CallbackQueryHandler(topup_start, pattern=r"^mq:topup$"), CommandHandler("topup", topup_start)], states={TOPUP_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, topup_amount)], TOPUP_PHOTO: [MessageHandler(filters.PHOTO, topup_photo)]}, fallbacks=[CallbackQueryHandler(mq_cancel, pattern=r"^mq:cancel$"), CommandHandler("cancel", mq_cancel)], allow_reentry=True)
pay_admin_handler = CallbackQueryHandler(pay_admin_handler, pattern=r"^pay:(approve|reject):")
balans_handler = CommandHandler("balans", balans_handler)
