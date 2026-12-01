"""
mustaqil_ptb.py - PULLIK versiya (python-telegram-bot v20)
NARX (1 ta ish / 1 ta slayd): 10-11 bet -> 3000, 12-17 -> 4000, 18-24 -> 5000, 25-30 -> 6000
Jami = narx x mavzular soni.
TO'LOV: /balans yoki [Balans to'ldirish] -> karta -> summa + chek rasmi -> adminga ✅/❌ -> tasdiqlansa balansga qo'shiladi.
Mustaqil ishda balans tekshiriladi, yetmasa yasalmaydi, yetsa ayirilib ZIP beriladi.
ULASH (bot.py):
  from mustaqil_ptb import mustaqil_conv, topup_conv, pay_admin_handler, balans_handler
  app.add_handler(mustaqil_conv); app.add_handler(topup_conv); app.add_handler(pay_admin_handler); app.add_handler(balans_handler)
RAILWAY VARIABLES: PAY_CARD, PAY_CARD_OWNER, ADMIN_ID=8645825807
Balans balances.json da saqlanadi.
"""
import contextlib
import json
import os
import re
import threading
import zipfile
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes, ConversationHandler, MessageHandler, filters

from mustaqil_format import build_docx

MQ_LANG, MQ_SUBJECT, MQ_TOPICS, MQ_IMAGES, MQ_PAGES = range(100, 105)
TOPUP_AMOUNT, TOPUP_PHOTO = range(200, 202)

LANGS = [
    ("uz", "🇺🇿 O'zbek"),
    ("uz_new", "🇺🇿 Yangi o'zbek alifbosi (O' Ğ Ş Ç)"),
    ("ru", "🇷🇺 Rus"),
    ("en", "🇬🇧 Ingliz"),
    ("kz", "🇰🇿 Qozog'"),
    ("de", "🇩🇪 Nemis"),
    ("zh", "🇨🇳 Xitoy"),
]
LANG_NAME = dict(LANGS)
_GENERATOR = None
ADMIN_ID = int(os.getenv("ADMIN_ID", "8645825807"))
PAY_CARD = os.getenv("PAY_CARD", "KARTA_RAQAMINI_RAILWAY_VARIABLES_GA_YOZING")
PAY_CARD_OWNER = os.getenv("PAY_CARD_OWNER", "EGA_ISMI")
_BALANCE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "balances.json")
# --- Balans: DATABASE_URL bo'lsa Postgres'da, bo'lmasa eski balances.json'da ---
_DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
_USE_PG = bool(_DATABASE_URL)
try:
    import psycopg2 as _pg
    import psycopg2.extras as _pg_extras
except Exception:
    _pg = None
    if _USE_PG:
        raise RuntimeError("DATABASE_URL bor, lekin psycopg2 o'rnatilmagan: requirements.txt ga psycopg2-binary qo'shing")
_PG_LOCK = threading.Lock()


@contextlib.contextmanager
def _pg_conn():
    con = _pg.connect(_DATABASE_URL)
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _init_pg():
    """Postgres'da balances jadvalini yaratadi (bo'lmasa). Bot ishga tushganda bir marta chaqiriladi."""
    if not _USE_PG:
        return
    try:
        with _PG_LOCK, _pg_conn() as con:
            cur = con.cursor()
            cur.execute("CREATE TABLE IF NOT EXISTS balances (user_id BIGINT PRIMARY KEY, balance BIGINT NOT NULL DEFAULT 0)")
    except Exception:
        pass  # Postgres hali tayyor bo'lmasa, keyingi chaqiruvda qayta uriniladi


_init_pg()
def price_for_pages(pages: int) -> int:
    if pages <= 11: return 3000
    if pages <= 17: return 4000
    if pages <= 24: return 5000
    return 6000
def _load_balances():
    try:
        with open(_BALANCE_FILE, "r", encoding="utf-8") as f: return {str(k): int(v) for k, v in json.load(f).items()}
    except Exception: return {}
def _save_balances(data):
    try:
        with open(_BALANCE_FILE, "w", encoding="utf-8") as f: json.dump({str(k): int(v) for k, v in data.items()}, f, ensure_ascii=False)
    except Exception: pass
def get_balance(uid) -> int:
    if _USE_PG:
        try:
            with _PG_LOCK, _pg_conn() as con:
                cur = con.cursor(cursor_factory=_pg_extras.RealDictCursor)
                cur.execute("SELECT balance FROM balances WHERE user_id=%s", (int(uid),))
                row = cur.fetchone()
            return int(row["balance"]) if row else 0
        except Exception:
            _init_pg()
            return 0
    return _load_balances().get(str(uid), 0)

def add_balance(uid, amount: int) -> int:
    amount = int(amount)
    if _USE_PG:
        with _PG_LOCK, _pg_conn() as con:
            cur = con.cursor(cursor_factory=_pg_extras.RealDictCursor)
            cur.execute(
                "INSERT INTO balances(user_id, balance) VALUES(%s, %s) "
                "ON CONFLICT(user_id) DO UPDATE SET balance = balances.balance + excluded.balance",
                (int(uid), amount),
            )
            cur.execute("SELECT balance FROM balances WHERE user_id=%s", (int(uid),))
            row = cur.fetchone()
        return int(row["balance"])
    d=_load_balances(); d[str(uid)]=d.get(str(uid),0)+amount; _save_balances(d); return d[str(uid)]

def deduct_balance(uid, amount: int) -> bool:
    amount = int(amount)
    if _USE_PG:
        with _PG_LOCK, _pg_conn() as con:
            cur = con.cursor()
            cur.execute(
                "UPDATE balances SET balance = balance - %s WHERE user_id=%s AND balance >= %s",
                (amount, int(uid), amount),
            )
            return cur.rowcount == 1
    d=_load_balances(); bal=d.get(str(uid),0)
    if bal < amount: return False
    d[str(uid)]=bal-amount; _save_balances(d); return True
def _fmt(n: int) -> str: return f"{int(n):,}".replace(",", " ")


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
    # Skrinshotdagi tartib: O'zbek va Yangi alifbo alohida qatorda,
    # Rus|Ingliz, Qozog'|Nemis yonma-yon, Xitoy alohida, Bekor qilish alohida.
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🇺🇿 O'zbek", callback_data="mq:lang:uz")],
        [InlineKeyboardButton("🇺🇿 Yangi o'zbek alifbosi (O' Ğ Ş Ç)", callback_data="mq:lang:uz_new")],
        [InlineKeyboardButton("🇷🇺 Rus", callback_data="mq:lang:ru"),
         InlineKeyboardButton("🇬🇧 Ingliz", callback_data="mq:lang:en")],
        [InlineKeyboardButton("🇰🇿 Qozog'", callback_data="mq:lang:kz"),
         InlineKeyboardButton("🇩🇪 Nemis", callback_data="mq:lang:de")],
        [InlineKeyboardButton("🇨🇳 Xitoy", callback_data="mq:lang:zh")],
        [InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")],
    ])

async def mq_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    q = update.callback_query
    if q:
        await q.answer()
        await q.edit_message_text("🎓 Mustaqil ish tayyorlaymiz.")
        await q.message.reply_text("🌐 Ish qaysi tilda yozilsin?", reply_markup=_lang_kb())
    else:
        await update.message.reply_text("🎓 Mustaqil ish tayyorlaymiz.")
        await update.message.reply_text("🌐 Ish qaysi tilda yozilsin?", reply_markup=_lang_kb())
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
    q = update.callback_query; await q.answer()
    pages = int(q.data.split(":")[-1]); d = context.user_data
    lang, subject = d.get("mq_lang", "uz"), d.get("mq_subject", "")
    topics, image_count = d.get("mq_topics", []), d.get("mq_images", 0)
    user_id = update.effective_user.id; unit = price_for_pages(pages); total = unit * max(1, len(topics)); bal = get_balance(user_id)
    if bal < total:
        await q.edit_message_text(f"💰 Balans yetarli emas.\n\n📄 Bet: {pages} bet\n📝 Mavzu: {len(topics)} ta\n💵 Narx: {_fmt(unit)} x {len(topics)} = {_fmt(total)} so'm\n💳 Balansingiz: {_fmt(bal)} so'm\n❗ Yetishmayapti: {_fmt(total-bal)} so'm\n\nAvval balansni to'ldiring.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💰 Balans to'ldirish", callback_data="mq:topup")],[InlineKeyboardButton("❌ Bekor qilish", callback_data="mq:cancel")]]))
        return ConversationHandler.END
    await q.edit_message_text(f"⏳ Tayyorlanyapti...\n\n🌐 Til: {LANG_NAME.get(lang, lang)}\n📖 Fan: {subject or '—'}\n📝 Mavzu: {len(topics)} ta\n🖼️ Rasm: {image_count} ta\n📄 Bet: {pages}\n💵 To'lov: {_fmt(total)} so'm (ZIP tayyor bo'lgach yechiladi)\n\nBitta ZIP da yuboraman.")
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i, topic in enumerate(topics, 1):
            if _GENERATOR: title, body = _GENERATOR(topic, lang, subject, pages, image_count)
            else:
                title = topic; body = ("KIRISH\n" f"Ushbu ish {topic} mavzusiga bag'ishlangan. Til: {LANG_NAME.get(lang, lang)}. " f"Fan: {subject or 'korsatilmagan'}. Hajm: {pages} bet.\n" f"Asosiy qism\n{topic} haqida asosiy matn. Bu bog'lanish I = U/R formulasi orqali yoziladi.\n" "XULOSA\nXulosa matni.")
            tmp = f"/tmp/mq_{update.effective_user.id}_{i}.docx"; build_docx(title, body, tmp)
            base = re.sub(r"[^\w\- ]", "", title)[:40].strip().replace(" ", "_") or "ish"; z.write(tmp, arcname=f"{i:02d}_{base}.docx")
    buf.seek(0)
    if not deduct_balance(user_id, total):
        await q.edit_message_text('❌ Balans yetarli emas. Qaytadan urinib ko\'ring.')
        return ConversationHandler.END
    await q.message.reply_document(document=InputFile(buf, filename="mustaqil_ishlar.zip"), caption=f"✅ Tayyor: {len(topics)} ta ish, {pages} betdan.\n💵 To'landi: {_fmt(total)} so'm.")
    context.user_data.clear(); return ConversationHandler.END

async def balans_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id; txt = f"💰 Balansingiz: {_fmt(get_balance(uid))} so'm\n\nTo'ldirish uchun [💰 Balans to'ldirish] ni bosing."
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("💰 Balans to'ldirish", callback_data="mq:topup")]])
    if update.callback_query: await update.callback_query.answer(); await update.callback_query.edit_message_text(txt, reply_markup=kb)
    else: await update.message.reply_text(txt, reply_markup=kb)

async def topup_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q: await q.answer()
    txt = ("💰 Balans to'ldirish\n\n" f"💳 Karta: `{PAY_CARD}`\n" f"👤 Ega: {PAY_CARD_OWNER}\n\n" "1️⃣ Shu kartaga pul tashlang\n" "2️⃣ To'lagan summangizni yozing (masalan: 10000)\n" "3️⃣ Keyin chek rasmini yuboring\n\n✍️ Summani yozing:")
    if q: await q.edit_message_text(txt, parse_mode="Markdown", reply_markup=_cancel_kb())
    else: await update.message.reply_text(txt, parse_mode="Markdown", reply_markup=_cancel_kb())
    return TOPUP_AMOUNT

async def topup_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = (update.message.text or "").replace(" ", "").replace(",", "").replace("so'm", "").replace("sum", "")
    try: amount = int(raw)
    except Exception: await update.message.reply_text("❗ Faqat raqam yozing. Masalan: 10000", reply_markup=_cancel_kb()); return TOPUP_AMOUNT
    if amount <= 0: await update.message.reply_text("❗ Summa 0 dan katta bo'lishi kerak.", reply_markup=_cancel_kb()); return TOPUP_AMOUNT
    context.user_data["topup_amount"] = amount
    await update.message.reply_text(f"✅ Summa: {_fmt(amount)} so'm\n\nEndi chek rasmini yuboring.", reply_markup=_cancel_kb()); return TOPUP_PHOTO

async def topup_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.photo: await update.message.reply_text("❗ Iltimos, chekni RASM qilib yuboring.", reply_markup=_cancel_kb()); return TOPUP_PHOTO
    amount = context.user_data.get("topup_amount", 0); user = update.effective_user; photo_id = update.message.photo[-1].file_id
    try:
        await context.bot.send_photo(chat_id=ADMIN_ID, photo=photo_id, caption=("🧾 Yangi to'lov cheki\n\n" f"👤 Foydalanuvchi: {user.full_name} (@{user.username or '-'})\n" f"🆔 ID: {user.id}\n" f"💰 Summa: {_fmt(amount)} so'm\n\nTasdiqlasangiz pul balansga qo'shiladi."), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Tasdiqlash", callback_data=f"pay:approve:{user.id}:{amount}"), InlineKeyboardButton("❌ Rad etish", callback_data=f"pay:reject:{user.id}:{amount}")]]))
    except Exception as ex: await update.message.reply_text(f"❗ Adminga yuborishda xato: {ex}"); return ConversationHandler.END
    await update.message.reply_text(f"✅ Chek adminga yuborildi.\n💰 Summa: {_fmt(amount)} so'm\n⏳ Admin tasdiqlashi kutilmoqda.")
    context.user_data.clear(); return ConversationHandler.END

async def pay_admin_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    if update.effective_user.id != ADMIN_ID: await q.answer("Faqat admin tasdiqlay oladi.", show_alert=True); return
    _, action, uid, amount = q.data.split(":"); uid, amount = int(uid), int(amount)
    if action == "approve":
        new_bal = add_balance(uid, amount); await q.edit_message_caption(caption=(q.message.caption or "") + f"\n\n✅ TASDIQLANDI. Yangi balans: {_fmt(new_bal)} so'm")
        try: await context.bot.send_message(chat_id=uid, text=f"✅ To'lovingiz tasdiqlandi!\n💰 Balansingizga {_fmt(amount)} so'm qo'shildi.\n💳 Jami: {_fmt(new_bal)} so'm")
        except Exception: pass
    else:
        await q.edit_message_caption(caption=(q.message.caption or "") + "\n\n❌ RAD ETILDI.")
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
        # Inline tugma (callback) — ichida "mustaqil" bo'lgan har qanday tugma:
        # mq:start, kind:mustaqil, menu:mustaqil, mustaqil_ish, ...
        CallbackQueryHandler(mq_start, pattern=r"mustaqil"),
        # Klaviatura tugmasi (oddiy matn): "🎓 Mustaqil ish", "Mustaqil ish", ...
        MessageHandler(filters.Regex(r"(?i)mustaqil"), mq_start),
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
