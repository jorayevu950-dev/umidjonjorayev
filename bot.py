# -*- coding: utf-8 -*-
"""
Talaba Yordamchisi - Telegram bot (2-versiya).

Yangi imkoniyatlar:
  * AI orqali aniq, mavzuga oid matn (Gemini / OpenAI-mos)
  * Rejani bot o'zi tuzadi va tasdiqlashga beradi
  * Mavzuga mos rasmlarni topib, izoh bilan joylaydi
  * AI kaliti bo'lmasa - oflayn shablon rejimida ishlaydi

Ishga tushirish:  python bot.py
"""

import asyncio
import contextvars
import datetime
import html
import random
import io
import json
import logging
import os
import re
import socket
import time
import zipfile

from telegram import (
    Document,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    InputMediaPhoto,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

import ai_engine
import batch
import config
import i18n
import obyektivka
import tools
import workflow
from ai_engine import (
    ai_available,
    ai_plan,
    last_error,
    provider_name,
    status_info,
    test_connection,
)
from content_engine import CHAPTERS_DEFAULT
from make_docx import create_document
from make_pptx import create_presentation
from storage import Storage

import make_pptx
import pagefit
import payments
import informatika
import visionread
import titul
import uzscript
from telegram.request import HTTPXRequest
import beams
import nazmex
import slide_images
import slide_photos
import sync
import persistence

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[
        logging.StreamHandler(),
    ],
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger(__name__)
KANAL_URL = os.environ.get("KANAL_URL", "https://t.me/MaximusXkanal")
KANAL_ID = os.environ.get("KANAL_ID", "@MaximusXkanal")
KANAL_MAJBURIY = os.environ.get("KANAL_MAJBURIY", "1") != "0"
SUB_TEXT = ("📢 <b>Botdan foydalanish uchun rasmiy kanalimizga obuna bo'ling.</b>\n\n"
            "Kanalda yangiliklar, aksiyalar va foydali maslahatlar e'lon qilinadi.\n"
            "Obuna bo'lgach, «✅ Obuna bo'ldim» tugmasini bosing.")
_SUB_CACHE = {}
_SUB_WARNED = {"x": False}


def _sub_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("📢 Kanalga o'tish", url=KANAL_URL)],
                                 [InlineKeyboardButton("✅ Obuna bo'ldim", callback_data="sub:check")]])


async def _is_subscribed(bot, uid):
    """Kanalga obuna bo'lganmi. Tekshirib bo'lmasa (bot kanalda admin emas va hokazo) - ruxsat beriladi."""
    if not KANAL_MAJBURIY:
        return True
    now = time.time()
    t = _SUB_CACHE.get(uid)
    if t and now - t < 600:
        return True
    try:
        m = await bot.get_chat_member(KANAL_ID, uid)
        ok = m.status in ("member", "administrator", "creator") or (m.status == "restricted" and getattr(m, "is_member", False))
    except Exception as exc:  # noqa: BLE001
        txt = str(exc).lower()
        if "user not found" in txt or "participant_id_invalid" in txt:
            return False
        if not _SUB_WARNED["x"]:
            _SUB_WARNED["x"] = True
            log.warning("Kanal obunasini tekshirib bo'lmadi (bot kanalda admin bo'lishi kerak): %s", exc)
        return True
    if ok:
        _SUB_CACHE[uid] = now
    return ok


async def sub_gate(update, context):
    """Obuna bo'lmagan foydalanuvchini botdan foydalanishdan oldin to'xtatadi."""
    from telegram.ext import ApplicationHandlerStop
    u = update.effective_user
    chat = update.effective_chat
    if not u or not chat or chat.type != "private" or u.id == _admin_id():
        return
    q = update.callback_query
    if q is not None and q.data == "sub:check":
        _SUB_CACHE.pop(u.id, None)
        if await _is_subscribed(context.bot, u.id):
            await _safe_answer(q)
            try:
                await q.message.delete()
            except Exception:  # noqa: BLE001
                pass
            context.user_data.clear()
            await context.bot.send_message(chat.id, HELLO, reply_markup=bottom_menu(), parse_mode=ParseMode.HTML)
        else:
            await q.answer("Hali obuna bo'lmagansiz. Kanalga o'tib obuna bo'ling.", show_alert=True)
        raise ApplicationHandlerStop
    if update.message is None and q is None:
        return
    if update.message is not None and (update.message.text or "").startswith("/start") and "login_" in (update.message.text or ""):
        return                                   # saytga kirish havolasi
    if await _is_subscribed(context.bot, u.id):
        return
    if q is not None:
        await q.answer("Avval kanalga obuna bo'ling", show_alert=True)
        try:
            await context.bot.send_message(chat.id, SUB_TEXT, reply_markup=_sub_kb(), parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            pass
    elif not (update.message.text or "").startswith("/start"):
        await update.message.reply_text(SUB_TEXT, reply_markup=_sub_kb(), parse_mode=ParseMode.HTML)
        raise ApplicationHandlerStop
    if q is not None:
        raise ApplicationHandlerStop


def _patch_core_props():
    """Uzun mavzu: Word/PowerPoint fayl xususiyatlarida 255 belgi chegarasi bor - shunda xato bermasdan qisqartiramiz."""
    for modname in ("docx.oxml.coreprops", "pptx.oxml.coreprops"):
        try:
            mod = __import__(modname, fromlist=["CT_CoreProperties"])
            cls = mod.CT_CoreProperties
            orig = cls._set_element_text

            def _safe(self, prop_name, value, _orig=orig):
                value = str(value)
                if len(value) > 255:
                    value = value[:252].rstrip() + "..."
                return _orig(self, prop_name, value)

            cls._set_element_text = _safe
        except Exception:  # noqa: BLE001
            log.warning("core props patch: %s", modname, exc_info=True)


_patch_core_props()

# Kunlik limit va bir martada qabul qilinadigan mavzular soni (config.py / Railway'dagi eski qiymatni bosib o'tadi)
config.DAILY_LIMIT = 15
config.BATCH_MAX = int(os.environ.get('BATCH_MAX') or 20)

storage = Storage(config.DB_PATH)

_LOCK_SOCKET = None

VERSION = "v9.11-site-bridge"
MENU, TOPIC, FAN, SIZE, TITUL, INFO, PLAN, R_PHOTO, R_BG, R_DRESS, R_REF, FEEDBACK, \
    BOOK_ASK, BOOK_TEXT, SOLVE_SUB, SOLVE_FAN, SOLVE_TOPIC, SOLVE_SAMPLE, SOLVE_PHOTO, SOLVE_PAY, OCR_PHOTO, PDF_PHOTO, ZIP_FILES, OBY_ASK, OBY_WORK, OBY_REL, OBY_PHOTO, WLANG, TPL = range(29)


_STATE_NAMES = ("MENU", "TOPIC", "FAN", "SIZE", "TITUL", "INFO", "PLAN", "R_PHOTO", "R_BG", "R_DRESS",
                "R_REF", "FEEDBACK", "BOOK_ASK", "BOOK_TEXT", "SOLVE_SUB", "SOLVE_FAN", "SOLVE_TOPIC", "SOLVE_SAMPLE", "SOLVE_PHOTO", "SOLVE_PAY", "OCR_PHOTO",
                "PDF_PHOTO", "ZIP_FILES", "OBY_ASK", "OBY_WORK", "OBY_REL", "OBY_PHOTO", "WLANG", "TPL")
_STATE_SIG = ",".join("%s=%d" % (n, globals()[n]) for n in _STATE_NAMES)


def _admin_id():
    try:
        return int(os.environ.get("ADMIN_ID") or getattr(config, "ADMIN_ID", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _is_free(uid):
    """Admin va 'cheksiz' ro'yxatdagi ID: to'lov ham, kunlik limit ham yo'q."""
    try:
        uid = int(uid or 0)
    except (TypeError, ValueError):
        return False
    return bool(uid) and (uid == _admin_id() or payments.is_free(uid))


def _claim_admin(user):
    return False  # Only the owner's explicit Railway ADMIN_ID grants admin rights.


async def _notify_admin(context, text):
    """Xabarni faqat administratorning shaxsiy chatiga yuboradi."""
    aid = _admin_id()
    if not aid:
        return
    try:
        await context.bot.send_message(
            chat_id=aid, text=text[:4000], parse_mode=ParseMode.HTML
        )
    except Exception:  # noqa: BLE001
        log.exception("Admin xabari yuborilmadi")


def _stats_text():
    s = storage.stats()
    lines = [
        "📊 <b>Bot statistikasi</b>",
        "",
        f"👥 Jami foydalanuvchilar: <b>{s['users']}</b>",
        f"🆕 Bugun qo'shilgan: <b>{s['new_today']}</b>",
        f"🔥 Bugun faol: <b>{s['active_today']}</b>",
        f"🕑 Oxirgi 24 soatda faol: <b>{s['active_24h']}</b>",
        f"📅 Oxirgi 7 kunda faol: <b>{s['active_week']}</b>",
        "",
        f"📄 Jami yaratilgan ishlar: <b>{s['works']}</b>",
        f"📆 Bugun yaratilgan: <b>{s['works_today']}</b>",
        f"🗓 7 kunda yaratilgan: <b>{s['works_week']}</b>",
    ]
    kinds = s.get("kinds") or []
    if kinds:
        lines += ["", "<b>Turlar bo'yicha:</b>"]
        for r in kinds[:6]:
            lines.append(f"• {KIND_TITLES.get(r['kind'], r['kind'])}: {r['c']}")
    top = s.get("top_users") or []
    if top:
        lines += ["", "<b>Eng faol foydalanuvchilar:</b>"]
        for r in top:
            name = r["full_name"] or (("@" + r["username"]) if r["username"] else "-")
            lines.append(f"• {name} — {r['works']} ish")
    lines += ["", f"🔌 Xizmat: {provider_name()}"]
    return "\n".join(lines)


def _feedback_intro():
    return (
        "✍️ <b>Talab va takliflar</b>" + "\n" + "\n"
        + "Bot haqidagi fikringizni yozib yuboring — xatolik, g'oya yoki minnatdorchilik."
        + "\n"
        + "Xabar to'g'ridan-to'g'ri administratorning shaxsiy chatiga boradi, "
        + "boshqa foydalanuvchilar uni ko'rmaydi." + "\n" + "\n"
        + "Bekor qilish uchun /cancel"
    )


KIND_TITLES = {
    "prezentatsiya": "Prezentatsiya",
    "referat": "Referat",
    "mustaqil": "Mustaqil ish",
    "amaliy": "Amaliy hisobot",
    "tezis": "Tezis",
    "maqola": "Ilmiy maqola",
}

# Pastdagi doimiy tugmalar (matn -> amal)
# Pullik xizmatlar 🔵 bilan belgilangan (Telegram tugma rangini o'zgartirib bo'lmaydi,
# shuning uchun pullik ekanligi 🔵 belgisi bilan ko'rsatiladi).
BUNDLE_PCT = 20        # mustaqil ish olganga shu mavzuga slayd — chegirma (%)
BUNDLE_HOURS = 24

BOTTOM_LABELS = {
    "💳 Balans va to'lov": "paymenu",
    "🔵 📊 Prezentatsiya": "prezentatsiya",
    "🔵 📝 Mustaqil ish": "mustaqil",
    "🔵 🧮 Misol yechish": "solve",
    "🔵 🎓 Kurs ishi / loyiha": "kurs",
    "📦 Buyurtmalarim": "orders",
    "🧰 Qo'shimcha xizmatlar": "extra",
    "🌐 Sayt": "site",
    "🎁 Do'st taklif qilish": "referal",
    "✍️ Talab va takliflar": "feedback",
    # Qo'shimcha xizmatlar ichidagi tugmalar. Asosiy pastki menyuda ko'rinmaydi
    # (bottom_menu ularni o'tkazib yuboradi), lekin _BTN_FILTER ularni taniydi,
    # shuning uchun "Qo'shimcha xizmatlar" menyusidan bosilganda ishlaydi:
    "🧠 Tayyor testlar": "testbank",
    "📝 Savol va test": "quiz",
    "✍️ Qo'l konspekti": "konspekt",
    "📄 Fayl vositalari": "filetools",
    "⬅️ Qo'shimcha xizmatlar": "extra",
    "🖼 Rasmdan matn": "ocr",
    "🖼 Rasmdan PDF": "topdf",
    "🖼 Fayldan rasmlar": "extract",
    "🔠 PDF shrift": "pdffont",
    "📄 PDF vositalari": "pdftools",
    "🗜 Arxiv (ZIP)": "zip",
    "🔄 Fayl konvertor": "convert",
    "📋 Obyektivka": "obyektivka",
    "📁 Mening ishlarim": "my",
    "📱 Ilova (Android)": "app",
    "🌐 Til / Язык / Language": "lang",
    "ℹ️ Yordam": "help",
    "🎬 Video qo'llanma": "guide",
    "⬅️ Orqaga": "back",
}
import xizmat  # noqa: E402  (maktab va o'qituvchi xizmatlari)
import roles  # noqa: E402
ROLE_LABEL = "🔄 Rolni almashtirish"
BOTTOM_LABELS.update({xizmat.MAKTAB_LABEL: "maktab", xizmat.OQ_LABEL: "oqituvchi", ROLE_LABEL: "role", xizmat.HUJ_LABEL: "hujjat"})
BOTTOM_LABELS.update({_s["label"]: "xizmat" for _s in xizmat.SERVICES.values()})


# Qo'shimcha xizmatlar menyusidagi tugmalar - asosiy pastki menyuda ko'rinmaydi.
EXTRA_LABELS = (
    "🔵 🎓 Kurs ishi / loyiha",
    "🔵 🧮 Misol yechish",
    "📝 Savol va test",
    "✍️ Qo'l konspekti",
    "🧠 Tayyor testlar",
    "📄 Fayl vositalari",
    "📦 Buyurtmalarim",
    "🌐 Til / Язык / Language",
    "ℹ️ Yordam",
    "📱 Ilova (Android)",
    "⬅️ Qo'shimcha xizmatlar",
    "🖼 Rasmdan matn",
    "🖼 Rasmdan PDF",
    "🖼 Fayldan rasmlar",
    "🔠 PDF shrift",
    "📄 PDF vositalari",
    "🗜 Arxiv (ZIP)",
    "🔄 Fayl konvertor",
    "⬅️ Orqaga",
)

# «📄 Fayl vositalari» ichidagi tugmalar (Qo'shimcha xizmatlar menyusida alohida ko'rinmaydi)
FILE_LABELS = (
    "🖼 Rasmdan matn",
    "🖼 Rasmdan PDF",
    "🖼 Fayldan rasmlar",
    "🔠 PDF shrift",
    "📄 PDF vositalari",
    "🗜 Arxiv (ZIP)",
    "🔄 Fayl konvertor",
)
_BACK_EXTRA = "⬅️ Qo'shimcha xizmatlar"

ADMIN_PANEL_LABEL = "🛠 Admin panel"
_PAY_LABEL = "💳 Balans va to'lov"
_CUR_UID = contextvars.ContextVar("cur_uid", default=0)


def _viewer_is_admin():
    try:
        uid = int(_CUR_UID.get() or 0)
    except (TypeError, ValueError):
        return False
    return bool(uid) and uid == _admin_id()


def _cur_role():
    try:
        if _viewer_is_admin():          # admin uchun rol yo'q: hamma bo'lim ochiq
            return None
        return roles.get(int(_CUR_UID.get() or 0))
    except Exception:  # noqa: BLE001
        return None


def bottom_menu(role=None):
    """Pastda doimiy turadigan tugmalar (rolga qarab). Admin uchun balans/to'lov o'rnida 🛠 Admin panel."""
    if _viewer_is_admin():
        role = None
    role = role or _cur_role()
    admin_all = role is None and _viewer_is_admin()        # admin rol tanlamagan bo'lsa — hamma bo'lim ko'rinadi
    role = role or "talaba"
    pay = ADMIN_PANEL_LABEL if _viewer_is_admin() else _PAY_LABEL
    tests = xizmat.SERVICES["mavzutest"]["label"]
    rows = [[KeyboardButton("🎁 Do'st taklif qilish"), KeyboardButton(pay)]]
    if admin_all:
        rows.append([KeyboardButton("🔵 📊 Prezentatsiya"), KeyboardButton("🔵 📝 Mustaqil ish")])
        rows.append([KeyboardButton(xizmat.MAKTAB_LABEL), KeyboardButton(xizmat.OQ_LABEL)])
    elif role == "maktab":
        rows.append([KeyboardButton(tests), KeyboardButton(xizmat.MAKTAB_LABEL)])
    elif role == "oqituvchi":
        rows.append([KeyboardButton(tests), KeyboardButton(xizmat.OQ_LABEL)])
    else:
        rows.append([KeyboardButton("🔵 📊 Prezentatsiya"), KeyboardButton("🔵 📝 Mustaqil ish")])
    rows += [
        [KeyboardButton(xizmat.HUJ_LABEL), KeyboardButton(xizmat.PEREV_LABEL)],
        [KeyboardButton("🧰 Qo'shimcha xizmatlar"), KeyboardButton("🎬 Video qo'llanma")],
        [KeyboardButton("⏰ Eslatma"), KeyboardButton("🌐 Sayt")],
        [KeyboardButton("✍️ Talab va takliflar"), KeyboardButton("🔐 Kod parol")],
        [KeyboardButton("🎮 Bonuslar")],
    ]
    return ReplyKeyboardMarkup(
        rows, resize_keyboard=True, is_persistent=True, input_field_placeholder="Mavzuni yozing..."
    )


def _role_extra_filter(labels, role):
    """Qo'shimcha xizmatlar ro'yxatini rolga qarab saralaydi (talabaga hammasi)."""
    S = xizmat.SERVICES
    lab = lambda *ks: {S[k]["label"] for k in ks if k in S}
    if role == "maktab":
        bad = {"🔵 🎓 Kurs ishi / loyiha"} | lab("unik", "chizma", "sxema")
        return [x for x in labels if x not in bad]
    if role == "oqituvchi":
        bad = {"🔵 🎓 Kurs ishi / loyiha", "🔵 🧮 Misol yechish", "✍️ Qo'l konspekti"} | lab("chizma", "sxema")
        return [x for x in labels if x not in bad]
    return labels


def extra_menu(role=None):
    """🧰 Qo'shimcha xizmatlar pastki menyusi."""
    role = role or _cur_role()
    _apk = os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "optimus.apk"))
    labels = [lbl for lbl in EXTRA_LABELS if lbl in BOTTOM_LABELS and lbl not in FILE_LABELS and lbl != _BACK_EXTRA
              and lbl != "⬅️ Orqaga" and (_apk or lbl != "📱 Ilova (Android)")] + ["⬅️ Orqaga"]
    # xizmat.py dagi «qoshimcha» guruhi (Tarjima, Matnni qayta yozish ...) — «Savol va test» dan keyin
    extra_svc = [x for x in xizmat.EXTRA_SVC_LABELS if x not in labels]
    pos = labels.index("📝 Savol va test") + 1 if "📝 Savol va test" in labels else len(labels)
    labels = labels[:pos] + extra_svc + labels[pos:]
    # mantiqiy tartib: o'qish ishlari -> testlar -> matn va fayl xizmatlari -> hisob va sozlamalar
    _S = xizmat.SERVICES
    _lb = lambda k: _S[k]["label"] if k in _S else None
    order = ["🔵 🎓 Kurs ishi / loyiha", "🔵 🧮 Misol yechish", "📝 Savol va test", "🧠 Tayyor testlar", "✍️ Qo'l konspekti",
             _lb("tarjima"), _lb("unik"), _lb("excel"), _lb("chizma"), _lb("sxema"), _lb("kitob"), "📄 Fayl vositalari",
             "📦 Buyurtmalarim", "🌐 Til / Язык / Language", "ℹ️ Yordam", "📱 Ilova (Android)", "⬅️ Orqaga"]
    order = [x for x in order if x and x in labels]
    labels = order + [x for x in labels if x not in order]
    if "⬅️ Orqaga" in labels:
        labels = [x for x in labels if x != "⬅️ Orqaga"] + ["⬅️ Orqaga"]
    labels = _role_extra_filter(labels, role)
    rows = []
    for i in range(0, len(labels), 2):
        rows.append([KeyboardButton(lbl) for lbl in labels[i:i + 2]])
    return ReplyKeyboardMarkup(
        rows, resize_keyboard=True, is_persistent=True, input_field_placeholder="Xizmatni tanlang..."
    )


def files_menu():
    """📄 Fayl vositalari pastki menyusi."""
    labels = list(FILE_LABELS) + [_BACK_EXTRA]
    rows = []
    for i in range(0, len(labels), 2):
        rows.append([KeyboardButton(lbl) for lbl in labels[i:i + 2]])
    return ReplyKeyboardMarkup(
        rows, resize_keyboard=True, is_persistent=True, input_field_placeholder="Vositani tanlang..."
    )


SITE_URL = config.SITE_URL.rstrip("/")
SITE_IS_LOCAL = ("127.0.0.1" in SITE_URL) or ("localhost" in SITE_URL)


# Yangi sayt manzili (Netlify). config.py dagi SITE_URL ham shu manzilga
# o'zgartirilishi kerak.
NEW_SITE_URL = (os.environ.get("SITE_PUBLIC_URL") or "https://maximusx.uz").rstrip("/")


def site_text():
    return (
        "🌐 <b>MaximusX sayti</b>\n\n"
        "Xizmatlar, narxlar va buyurtma berish tartibi — hammasini saytda ko'rishingiz mumkin:\n"
        f"{NEW_SITE_URL}"
    )


def site_keyboard():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🌐 Saytni ochish", url=NEW_SITE_URL)]]
    )


async def site_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        site_text(), reply_markup=site_keyboard(), parse_mode=ParseMode.HTML
    )


KIND_HINTS = {
    "prezentatsiya": "Masalan: <i>Sun'iy intellekt va uning ta'limdagi o'rni</i>",
    "referat": "Masalan: <i>Yoshlar bandligini ta'minlashning iqtisodiy mexanizmlari</i>",
    "mustaqil": "Masalan: <i>Kichik biznesni rivojlantirish yo'llari</i>",
    "amaliy": "Masalan: <i>Korxonada buxgalteriya hisobini yuritish amaliyoti</i>",
    "tezis": "Masalan: <i>Raqamli iqtisodiyotda elektron to'lov tizimlari</i>",
    "maqola": "Masalan: <i>Ta'limda sun'iy intellekt texnologiyalarini qo'llash istiqbollari</i>",
}

HELLO = (
    "<b>Assalomu alaykum!</b> 👋\n\n"
    "Men o'quvchi, talaba va o'qituvchilar uchun hujjatlar tayyorlayman:\n\n"
    "🔵 <b>Prezentatsiya</b> — tayyor .pptx slaydlar (har slaydda rasm) — pullik\n"
    "🔵 <b>Mustaqil ish</b> — titul varaq va mundarija bilan .docx — pullik\n"
    "🎒 <b>Maktab o'quvchilari</b> — insho, asar tahlili, ingliz tili matni, misol yechish\n"
    "👩‍🏫 <b>O'qituvchilar</b> — kalendar-tematik reja, ma'ruza, fan dasturi, amaliy topshiriqlar, tezis, annotatsiya\n"
    "📑 <b>Hujjatlar</b> — obyektivka, rezyume, ariza, tarjimai hol, motivatsion xat va boshqalar (Word + PDF)\n"
    "🌐 <b>Perevodchik</b> — matnni zumda tarjima qilish (bepul)\n"
    "💳 <b>Balans va to'lov</b> — balansni ko'rish va hisobni to'ldirish\n"
    "🎁 <b>Do'st taklif qilish</b> — do'stingiz hisobini to'ldirsa, bonus olasiz\n"
    "🧰 <b>Qo'shimcha xizmatlar</b> — kurs ishi, misol yechish, buyurtmalarim, testlar, fayl vositalari va boshqalar\n\n"
    "Pastdagi tugmalardan birini bosib boshlang.\n"
    "\U0001f310 Hujjat tilini o'zgartirish: \"Til / Язык / Language\" tugmasi.\n\n"
    "Mavzuni yozasiz — men rejani tuzaman, matnni yozaman va "
    "mavzuga mos rasmlarni joylayman.\n\n"
    "Nimadan boshlaymiz?"
)


def main_menu(user_id=None):
    """Asosiy menyu (inline). Statistika tugmasi faqat admin uchun ko'rinadi."""
    rows = [
        [InlineKeyboardButton("💳 Balans va to'lov", callback_data="pay:balance")],
        [InlineKeyboardButton("🔵 📊 Prezentatsiya", callback_data="kind:prezentatsiya")],
        [InlineKeyboardButton("🔵 📝 Mustaqil ish", callback_data="kind:mustaqil")],
        [InlineKeyboardButton("📝 Savol va test", callback_data="quiz:start")],
        [InlineKeyboardButton("🧰 Qo'shimcha xizmatlar", callback_data="extra_menu")],
        [InlineKeyboardButton("🌐 Til / Язык / Language", callback_data="lang_menu")],
        [InlineKeyboardButton("✍️ Talab va takliflar", callback_data="feedback")],
    ]
    if user_id and int(user_id) == _admin_id():
        rows.append([InlineKeyboardButton("📊 Statistika (admin)", callback_data="stats")])
        rows.append([InlineKeyboardButton("📄 Hisobot (PDF)", callback_data="rep:menu")])
    return InlineKeyboardMarkup(rows)


async def _menusync_reply(msg, uid, note):
    """Menyu o'zgarganda: roli tanlanmagan bo'lsa rol so'raladi, bo'lmasa yangi menyu yuboriladi."""
    r = roles.get(uid)
    if uid == _admin_id():
        _CUR_UID.set(uid)
        await msg.reply_text(note, reply_markup=bottom_menu(), parse_mode=ParseMode.HTML)
    elif not r:
        await msg.reply_text(roles.ASK_TEXT, reply_markup=_role_kb(), parse_mode=ParseMode.HTML)
    else:
        await msg.reply_text(note, reply_markup=bottom_menu(r), parse_mode=ParseMode.HTML)


def _role_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton(v[0], callback_data="role:" + k)] for k, v in roles.ROLES.items()])


ROLE_HELLO = {
    "talaba": "🎓 <b>Talaba</b> sifatida kirdingiz.\n\n🔵 <b>Prezentatsiya</b>, 🔵 <b>Mustaqil ish</b>, kurs ishi, misol yechish, tarjima, "
              "chizma, sxema, Excel va boshqa xizmatlar «🧰 Qo'shimcha xizmatlar» bo'limida.\n\nMavzuni yozib boshlang 👇",
    "maktab": "🎒 <b>Maktab o'quvchisi</b> sifatida kirdingiz.\n\n🧪 <b>Mavzu testlari</b> (sinf, fan, mavzu → PDF/Word), uy vazifasi yordamchisi, "
              "mavzu xulosasi, insho, referat, taqdimot, krossvord, olimpiada savollari, shuningdek ota-onalar uchun xizmatlar «🎒 Maktab xizmatlari» bo'limida.\n\nTanlang 👇",
    "oqituvchi": "👩‍🏫 <b>O'qituvchi</b> sifatida kirdingiz.\n\n🧪 <b>Mavzu testlari</b>, dars ishlanmasi, nazorat ishi, ochiq dars, "
                 "ota-onalar yig'ilishi, sinf rahbari hujjatlari, attestatsiya, kalendar-tematik reja va boshqalar «👩‍🏫 O'qituvchi xizmatlari» bo'limida.\n\nTanlang 👇",
}


async def role_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await _safe_answer(q)
    role = (q.data or "").split(":", 1)[-1]
    uid = update.effective_user.id
    if uid == _admin_id() or roles.get(uid):      # admin uchun rol yo'q; boshqalar bir marta tanlaydi
        return
    if not roles.set_role(uid, role):
        return
    _CUR_UID.set(uid)
    context.user_data.pop("xz", None)
    try:
        await q.message.edit_text("✅ Tanlandi: <b>%s</b>" % roles.ROLES[role][1], parse_mode=ParseMode.HTML)
    except Exception:  # noqa: BLE001
        pass
    await q.message.reply_text(ROLE_HELLO[role], reply_markup=bottom_menu(role), parse_mode=ParseMode.HTML)


async def rol_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin: /rol USER_ID [talaba|maktab|oqituvchi] — foydalanuvchi rolini ko'rish yoki o'zgartirish."""
    if update.effective_user.id != _admin_id():
        return
    a = context.args or []
    names = ", ".join(roles.ROLES)
    if not a or not a[0].lstrip("-").isdigit():
        c = roles.counts()
        await update.message.reply_text("Ishlatish: /rol USER_ID [%s]\nHozir: %s" % (names, ", ".join("%s — %d" % (k, v) for k, v in c.items()) or "hali yo'q"))
        return
    uid = int(a[0])
    if len(a) == 1:
        await update.message.reply_text("%d: %s" % (uid, roles.get(uid) or "tanlanmagan"))
        return
    if roles.set_role(uid, a[1].lower()):
        await update.message.reply_text("✅ %d roli: %s" % (uid, a[1].lower()))
    else:
        await update.message.reply_text("Noto'g'ri rol. Mumkin: %s" % names)


# ---------------------------------------------------------------------------
# 1. Boshlash
# ---------------------------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    is_new = storage.add_user(user.id, user.username, user.full_name)
    storage.touch(user.id)
    claimed = _claim_admin(user)

    # Saytga kirish: t.me/bot?start=login_123456 — bot orqali tasdiqlash.
    _args = context.args or []
    if _args and _args[0].startswith("login_"):
        _code = _args[0][len("login_"):]
        _ok = sync.sync_login(_code, user.id, user.username, user.full_name)
        if _ok:
            await update.message.reply_text(
                "✅ <b>Saytga kirish tasdiqlandi!</b>\n\n"
                "Kodingiz: <code>" + _code + "</code>\n\n"
                "Saytga qaytishingiz mumkin — sahifa o'zi ochiladi.",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("🌐 Saytga qaytish", url=NEW_SITE_URL)]]
                ),
            )
        else:
            await update.message.reply_text(
                "❌ Kod topilmadi yoki eskirgan.\n\nSaytda yangi kod olib, qayta urinib ko'ring.",
            )
        return MENU

    from_channel = bool(_args and _args[0] == "kanal")
    if is_new and _args and _args[0].startswith("ref_"):
        try:
            import referral
            referral.register(int(_args[0][4:]), user.id)
        except Exception:  # noqa: BLE001
            log.warning("Referal yozilmadi", exc_info=True)
    context.user_data.clear()
    if user.id != _admin_id() and not await _is_subscribed(context.bot, user.id):
        await update.message.reply_text(SUB_TEXT, reply_markup=_sub_kb(), parse_mode=ParseMode.HTML)
        if is_new:
            await _notify_admin(
                context,
                "🆕 <b>Yangi foydalanuvchi</b>\n" + (user.full_name or "-") + " " + (("@" + user.username) if user.username else "username yo'q") + "\n"
                + "ID: <code>" + str(user.id) + "</code>\n" + ("📢 Kanaldan keldi\n" if from_channel else "")
                + "Jami foydalanuvchilar: <b>" + str(storage.stats()["users"]) + "</b>",
            )
        return MENU
    _CUR_UID.set(user.id)
    if _args and _args[0].startswith("sinf_"):
        _had = roles.get(user.id)
        _ok = await xizmat.class_start(update, context, _args[0][5:], None if _had else (lambda: roles.set_role(user.id, "maktab")))
        if _ok:
            return MENU
    if user.id == _admin_id():
        await update.message.reply_text(HELLO, reply_markup=bottom_menu(), parse_mode=ParseMode.HTML)
    elif not roles.get(user.id):
        await update.message.reply_text(roles.ASK_TEXT, reply_markup=_role_kb(), parse_mode=ParseMode.HTML)
    else:
        _r = roles.get(user.id)
        await update.message.reply_text(ROLE_HELLO[_r], reply_markup=bottom_menu(_r), parse_mode=ParseMode.HTML)
    if is_new and from_channel:
        try:
            with open(os.path.join("/app/data" if os.path.isdir("/app/data") else ".", "kanaldan_kelganlar.txt"), "a", encoding="utf-8") as fh:
                fh.write("%s\t%s\t%s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), user.id, user.username or ""))
        except Exception:  # noqa: BLE001
            pass

    if user.id == _admin_id():
        await update.message.reply_text("Admin: /tolovlar, /tasdiq USER_ID, /rad USER_ID, /balans USER_ID, /buyurtmalar, /hisobot (kun/kecha/hafta/oy/yil), /rol USER_ID [talaba|maktab|oqituvchi]. O‘zingiz uchun ishlar bepul.")
    if claimed:
        await update.message.reply_text(
            "🔐 Siz <b>administrator</b> etib belgilandingiz.\n\n"
            "Statistika va takliflar faqat shu chatga keladi — boshqa "
            "foydalanuvchilar ko'rmaydi.\n"
            "Statistikani ko'rish: /stats",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu(user.id),
        )
    elif is_new:
        st = storage.stats()
        uname = ("@" + user.username) if user.username else "username yo'q"
        await _notify_admin(
            context,
            "🆕 <b>Yangi foydalanuvchi</b>\n"
            + (user.full_name or "-") + " " + uname + "\n"
            + "ID: <code>" + str(user.id) + "</code>\n"
            + ("📢 Kanaldan keldi\n" if from_channel else "")
            + "Jami foydalanuvchilar: <b>" + str(st["users"]) + "</b>",
        )
    return MENU


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)

    if query.data == "help":
        mode = "🤖 Tizim: <b>faol</b>" if ai_available() else "📦 oflayn rejim"
        await query.message.reply_text(
            "<b>Qanday ishlaydi?</b>\n\n"
            "1️⃣ Ish turini tanlaysiz\n"
            "2️⃣ Mavzuni yozasiz\n"
            "3️⃣ Fan nomini yozasiz\n"
            "4️⃣ Bet/slayd sonini o'zingiz yozasiz (5-30)\n"
            "5️⃣ Bot rejani taklif qiladi — tasdiqlaysiz (yoki o'zgartirasiz)\n\n"
            "Natijada rasmlar bilan tayyor <b>.pptx</b> yoki <b>.docx</b> fayl keladi.\n\n"
            f"{mode}\n"
            "Slayd va mustaqil ish — pullik. Narxlar: /narxlar. Balans: /balans.\n"
            "Bekor qilish uchun /cancel",
            reply_markup=main_menu(),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if query.data == "lang_menu":
        uid = update.effective_user.id
        await query.message.reply_text(
            _lang_text(storage.get_lang(uid)),
            reply_markup=_lang_keyboard(storage.get_lang(uid)),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if query.data == "feedback":
        await query.message.reply_text(
            _feedback_intro(),
            reply_markup=bottom_menu(),
            parse_mode=ParseMode.HTML,
        )
        return FEEDBACK

    if query.data == "stats":
        aid = _admin_id()
        if update.effective_user.id != aid:
            await query.message.reply_text("Bu bolim faqat administrator uchun.")
            return MENU
        await query.message.reply_text(
            _stats_text(), parse_mode=ParseMode.HTML, reply_markup=main_menu(update.effective_user.id)
        )
        return MENU

    if query.data == "my":
        text, kb = _my_works_view(update.effective_user.id, context.user_data)
        await query.message.reply_text(text, reply_markup=kb or main_menu(), parse_mode=ParseMode.HTML)
        return MENU

    if query.data == "extra_menu":
        await query.message.reply_text(
            "🧰 <b>Qo'shimcha xizmatlar</b>\n\nKerakli xizmatni tanlang:",
            reply_markup=extra_menu(),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    return MENU


# ---------------------------------------------------------------------------
# 2. Ish turi -> mavzu
# ---------------------------------------------------------------------------
async def choose_kind(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)

    kind = query.data.split(":", 1)[1]
    _bundle = kind.endswith(":b")
    kind = kind.split(":", 1)[0]
    context.user_data.clear()
    context.user_data["kind"] = kind
    if _bundle and kind == "prezentatsiya":
        _b = (context.application.bot_data.get("bundle") or {}).get(query.from_user.id)
        if _b and time.time() - _b[1] < BUNDLE_HOURS * 3600:
            context.user_data["bundle"] = True
            context.application.bot_data["bundle"].pop(query.from_user.id, None)   # bir marta ishlaydi
            try:
                await query.message.reply_text("🎁 <b>%d%% chegirma</b> qo'llanadi. Mavzuni o'sha-o'sha yozing: <code>%s</code>"
                                               % (BUNDLE_PCT, html.escape(_b[0])), parse_mode=ParseMode.HTML)
            except Exception:  # noqa: BLE001
                pass

    if await _ask_work_lang(query.message, kind):
        return WLANG

    await query.message.reply_text(
        _kind_prompt(kind), parse_mode=ParseMode.HTML
    )
    return TOPIC


# Ish tili (har bir ish uchun alohida so'raladi)
_WORK_LANGS = [
    ("uz", "\U0001f1fa\U0001f1ff O'zbek"),
    ("uzc", "\U0001f1fa\U0001f1ff Ўзбекча (кирилл)"),
    ("uzn", "\U0001f1fa\U0001f1ff Yangi o'zbek alifbosi (Ö Ğ Ş Ç)"),
    ("ru", "\U0001f1f7\U0001f1fa Rus"),
    ("en", "\U0001f1ec\U0001f1e7 Ingliz"),
    ("kk", "\U0001f1f0\U0001f1ff Qozoq"),
    ("de", "\U0001f1e9\U0001f1ea Nemis"),
    ("zh", "\U0001f1e8\U0001f1f3 Xitoy"),
]


async def _ask_work_lang(message, kind):
    """Ish tilini so'raydi. So'ralgan bo'lsa True (WLANG bosqichiga o'tiladi)."""
    if kind not in KIND_TITLES or len(_available_work_langs()) < 2:
        return False
    await message.reply_text(
        "\U0001f393 <b>%s</b> tayyorlaymiz.\n\n\U0001f310 <b>Ish qaysi tilda yozilsin?</b>"
        % html.escape(str(KIND_TITLES.get(kind, kind))),
        reply_markup=_work_lang_keyboard(),
        parse_mode=ParseMode.HTML,
    )
    return True


def _work_lang_supported(code):
    """Faqat i18n.py qo'llaydigan tillar ko'rsatiladi (aks holda ish jimgina o'zbekcha chiqib qoladi)."""
    return code in ("uzc", "uzn") or code in getattr(i18n, "LANGS", ())


def _available_work_langs():
    return [(c, n) for c, n in _WORK_LANGS if _work_lang_supported(c)]


def _work_lang_keyboard():
    rows, pair = [], []
    for code, name in _available_work_langs():
        btn = InlineKeyboardButton(name, callback_data="wl:" + code)
        if code in ("uz", "uzc", "uzn"):
            rows.append([btn])
        else:
            pair.append(btn)
            if len(pair) == 2:
                rows.append(pair)
                pair = []
    if pair:
        rows.append(pair)
    rows.append([InlineKeyboardButton("\u274c Bekor qilish", callback_data="wl:cancel")])
    return InlineKeyboardMarkup(rows)


async def work_lang(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    code = query.data.split(":", 1)[1]
    if code == "cancel":
        context.user_data.clear()
        try:
            await query.message.edit_text("Bekor qilindi. Pastdagi tugmalardan birini tanlang.")
        except Exception:  # noqa: BLE001
            pass
        return MENU
    kind = context.user_data.get("kind")
    if not kind or not _work_lang_supported(code):
        await query.message.reply_text("Qaytadan boshlang: /start")
        return MENU
    context.user_data["work_lang"] = code
    name = dict(_WORK_LANGS).get(code, code)
    try:
        await query.message.edit_text("\U0001f310 Til: <b>%s</b>" % html.escape(name), parse_mode=ParseMode.HTML)
    except Exception:  # noqa: BLE001
        pass
    await query.message.reply_text(_kind_prompt(kind), parse_mode=ParseMode.HTML)
    return TOPIC


async def work_lang_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Tilni yuqoridagi tugmalardan tanlang yoki /cancel bosing.")
    return WLANG


def _kind_prompt(kind):
    multi = (
        "\n\n\U0001f4da <b>Bir nechta mavzu bo'lsa</b> - har birini yangi qatorga yozib, "
        f"hammasini BITTA xabarda yuboring (ko'pi bilan {getattr(config, 'BATCH_MAX', 20)} ta). "
        "5 tadan ko'p bo'lsa natijani ZIP yoki alohida-alohida yuborishni o'zingiz tanlaysiz."
    )
    return (
        f"<b>{KIND_TITLES.get(kind, kind)}</b> tanlandi.\n\n"
        f"Endi ish mavzusini yozing.\n{KIND_HINTS.get(kind, '')}{multi}\n\n"
        "Bekor qilish uchun /cancel"
    )


_BTN_FILTER = filters.Text(list(BOTTOM_LABELS.keys()))
_PHOTO_FILTER = filters.PHOTO | filters.Document.IMAGE


async def save_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Taklif/shikoyatni administratorning shaxsiy chatiga yuboradi."""
    text = (update.message.text or "").strip()
    if len(text) < 3:
        await update.message.reply_text("Iltimos, fikringizni to'liqroq yozing.")
        return FEEDBACK

    admin_id = _admin_id()
    if not admin_id:
        await update.message.reply_text(
            "✅ Fikringiz qabul qilindi, rahmat!\n"
            "<i>Eslatma: administrator ID si sozlanmagan (keys.txt dagi ADMIN_ID), "
            "shuning uchun xabar saqlanib qoldi, lekin yuborilmadi.</i>",
            reply_markup=bottom_menu(),
            parse_mode=ParseMode.HTML,
        )
        log.warning("ADMIN_ID sozlanmagan, feedback yuborilmadi: %s", text[:120])
        return MENU

    user = update.effective_user
    who = "@" + user.username if user.username else "(username yo'q)"
    body = (
        "💬 <b>Yangi talab / taklif</b>\n"
        "Kimdan: <b>" + (user.full_name or "-") + "</b> " + who + "\n"
        "ID: <code>" + str(user.id) + "</code>\n"
        "Sana: " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M") + "\n\n"
        + text
    )
    try:
        await context.bot.send_message(chat_id=admin_id, text=body[:4000], parse_mode=ParseMode.HTML)
        reply = "✅ Fikringiz administratorga yuborildi. Rahmat!"
    except Exception:  # noqa: BLE001
        log.exception("Feedback yuborilmadi")
        reply = "Fikringiz saqlandi, lekin yuborishda xatolik bo'ldi. Keyinroq urinib ko'ring."

    await update.message.reply_text(reply, reply_markup=bottom_menu())
    return MENU


def _lang_keyboard(current="uz"):
    rows = []
    for code in i18n.LANGS:
        mark = "✅ " if code == current else ""
        rows.append(
            [
                InlineKeyboardButton(
                    mark + i18n.LANG_FLAGS[code] + " " + i18n.LANG_NAMES[code],
                    callback_data="lang:" + code,
                )
            ]
        )
    return InlineKeyboardMarkup(rows)


def _lang_text(current="uz"):
    return (
        "\U0001f310 <b>Til / Язык / Language</b>\n\n"
        "Hujjat va slaydlar qaysi tilda tayyorlanadi?\n"
        "На каком языке готовить документы?\n"
        "In which language should documents be prepared?\n\n"
        "Hozirgi til: <b>" + i18n.LANG_NAMES.get(i18n.norm(current), "O'zbekcha") + "</b>"
    )


async def lang_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    lang = i18n.norm(query.data.split(":", 1)[1])
    storage.set_lang(update.effective_user.id, lang)
    await query.message.edit_text(
        _lang_text(lang), reply_markup=_lang_keyboard(lang), parse_mode=ParseMode.HTML
    )
    thanks = {
        "uz": "Tayyor! Endi hujjatlar o'zbek tilida tayyorlanadi.",
        "ru": "Готово! Документы будут готовиться на русском языке.",
        "en": "Done! Documents will be prepared in English.",
    }
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text=i18n.LANG_FLAGS[lang] + " " + thanks[lang],
    )


async def menu_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pastdagi doimiy tugmalar bosilganda ishlaydi."""
    text = (update.message.text or "").strip()
    action = BOTTOM_LABELS.get(text)
    if not action:
        return MENU

    if action == "paymenu" and _viewer_is_admin():
        await update.message.reply_text("Admin uchun balans va to'lov yo'q: hamma xizmat bepul.", reply_markup=bottom_menu())
        return MENU

    if action == "paymenu":
        # Balans + Hisobni to'ldirish bitta menyuda: balans ko'rinadi, to'ldirish
        # inline tugmalar bilan shu yerda ochiladi (botga xabar yuborish shart emas).
        uid = update.effective_user.id
        await update.message.reply_text(
            _balance_text(uid),
            reply_markup=_pay_kb(),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if action in ("maktab", "oqituvchi"):
        await update.message.reply_text(
            xizmat.menu_text(action),
            reply_markup={"maktab": xizmat.maktab_menu, "oqituvchi": xizmat.oqituvchi_menu}[action](),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if action == "guide":
        await _send_guide(update.message)
        return MENU

    if action == "hujjat":
        await update.message.reply_text(xizmat.hujjat_text(), reply_markup=xizmat.hujjat_menu(), parse_mode=ParseMode.HTML)
        return MENU

    if action == "role":
        # Eski klaviaturadagi tugma bosilsa: admin uchun rol yo'q, yangi menyu yuboriladi.
        if update.effective_user.id == _admin_id():
            _CUR_UID.set(update.effective_user.id)
            await update.message.reply_text("Admin uchun rol kerak emas: hamma bo'lim ochiq.", reply_markup=bottom_menu())
        else:
            await update.message.reply_text("Rolni faqat administrator o'zgartira oladi.")
        return MENU

    if action == "xizmat":
        return MENU

    if action == "extra":
        await update.message.reply_text(
            "🧰 <b>Qo'shimcha xizmatlar</b>\n\nKerakli xizmatni tanlang:",
            reply_markup=extra_menu(),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if action == "filetools":
        await update.message.reply_text(
            "📄 <b>Fayl vositalari</b>\n\nKerakli vositani tanlang:",
            reply_markup=files_menu(),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if action == "back":
        await update.message.reply_text(
            "Asosiy menyu 👇",
            reply_markup=bottom_menu(),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if action == "quiz":
        # Pastki knopka asosiy suhbat (conv) ichida ishlaydi, quiz esa alohida
        # suhbat (quiz_ptb.py). Inline "Boshlash" tugmasi quiz suhbatining
        # kirish nuqtasini (quiz:start) chaqiradi.
        await update.message.reply_text(
            "📝 <b>Savol va test tuzish</b>\n\n"
            "Tartib: fan (ixtiyoriy) → mavzu → Test yoki Savol ni tanlaysan.\n"
            "Javoblar faylning oxirida bo'ladi.\n\n"
            "Boshlash uchun pastdagi tugmani bos:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("▶️ Boshlash", callback_data="quiz:start")],
            ]),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if action == "solve":
        await update.message.reply_text(
            "🧮 <b>Misol / masala yechish</b>\n\n"
            "Tartib: fan → mavzu → masala rasmi → narx → javob (faqat PDF).\n"
            "💻 <b>Informatika</b> (Python, C++, Excel, Word, MATLAB, Mathcad va boshqalar) — "
            + _money(informatika.PRICE) + " so'm: dastur → mavzu → masala → javob.\n\n"
            "Fanni tanlang:",
            reply_markup=_subject_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return SOLVE_SUB

    if action == "ocr":
        await update.message.reply_text(
            "🖼 <b>Rasmdan matn</b>\n\n"
            "Matn yozilgan rasmni (skan, kitob sahifasi, konspekt) yuboring — "
            "bot matnni ajratib, Word (.docx) fayl qilib beradi — ko'rinishi rasmdagidek bo'ladi.\n\nBekor qilish: /cancel",
            parse_mode=ParseMode.HTML,
        )
        return OCR_PHOTO

    if action == "topdf":
        context.user_data["pdf_imgs"] = []
        await update.message.reply_text(
            "🖼 <b>Rasmdan PDF</b>\n\n"
            "Rasmlarni yuboring (bir nechta bo'lsa — ketma-ket). "
            "Tugagach pastdagi «PDF yaratish» tugmasini bosing.",
            reply_markup=_pdf_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return PDF_PHOTO

    if action == "obyektivka":
        return await oby_start(update, context)

    if action == "zip":
        context.user_data["zip_files"] = []
        await update.message.reply_text(
            "🗜 <b>Arxiv (ZIP)</b>\n\n"
            "Fayllarni yuboring — bot ularni bitta ZIP qilib beradi. "
            "Yoki tayyor ZIP faylni yuboring — ichidagilarni ochib beradi.",
            reply_markup=_zip_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return ZIP_FILES

    if action == "lang":
        uid = update.effective_user.id
        await update.message.reply_text(
            _lang_text(storage.get_lang(uid)),
            reply_markup=_lang_keyboard(storage.get_lang(uid)),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if action == "feedback":
        await update.message.reply_text(
            _feedback_intro(),
            reply_markup=bottom_menu(),
            parse_mode=ParseMode.HTML,
        )
        return FEEDBACK

    if action == "help":
        mode = "🤖 Tizim: <b>faol</b>" if ai_available() else "📦 oflayn rejim"
        await update.message.reply_text(
            "<b>Qanday ishlaydi?</b>\n\n"
            "1️⃣ Pastdagi tugmadan ish turini tanlaysiz\n"
            "2️⃣ Mavzuni yozasiz\n"
            "3️⃣ Fan nomini yozasiz\n"
            "4️⃣ Bet/slayd sonini o'zingiz yozasiz (5-30)\n"
            "5️⃣ Titul varaq kerakmi — tanlaysiz\n"
            "6️⃣ Rejani tasdiqlaysiz\n\n"
            "Natijada rasmlar bilan tayyor <b>.docx</b> yoki <b>.pptx</b> fayl keladi.\n\n"
            f"{mode}\n"
            f"Kuniga limit: <b>{config.DAILY_LIMIT} ta</b> ish.\n"
            "Bekor qilish uchun /cancel",
            reply_markup=bottom_menu(),
            parse_mode=ParseMode.HTML,
        )
        return MENU

    if action == "site":
        await update.message.reply_text(
            site_text(), parse_mode=ParseMode.HTML
        )
        return MENU

    if action == "my":
        text_out, kb = _my_works_view(update.effective_user.id, context.user_data)
        await update.message.reply_text(
            text_out, reply_markup=kb or bottom_menu(), parse_mode=ParseMode.HTML
        )
        return MENU

    if action in ("konspekt", "orders", "convert", "testbank", "extract", "pdffont", "pdftools", "referal"):
        return MENU                      # alohida modullar (konspekt.py / myfiles.py) qayta ishlaydi

    context.user_data.clear()
    context.user_data["kind"] = action
    if await _ask_work_lang(update.message, action):
        return WLANG
    await update.message.reply_text(
        _kind_prompt(action), reply_markup=bottom_menu(), parse_mode=ParseMode.HTML
    )
    return TOPIC


async def get_topic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    topic = (update.message.text or "").strip()
    kind0 = context.user_data.get("kind", "referat")
    context.user_data.pop("topics", None)

    # Ko'p qatorli xabar = bir nechta mavzu (faqat hujjatlar uchun)
    if "\n" in topic:
        is_admin = _is_free(update.effective_user.id)
        limit = int(getattr(config, "BATCH_MAX_ADMIN", 30) if is_admin else getattr(config, "BATCH_MAX", 20))
        topics, skipped, extra = batch.parse_topics(topic, limit=limit)
        if len(topics) >= 2:
            context.user_data.pop("batch_mode", None)
            context.user_data["topics"] = topics
            context.user_data["topic"] = topics[0]
            context.user_data["source"] = ""
            lines = "\n".join(f"{i}. {html.escape(t, quote=False)}" for i, t in enumerate(topics, start=1))
            notes = ""
            if extra:
                notes += f"\n\u26a0\ufe0f Bir vaqtda {limit} tagacha mavzu: {extra} ta mavzu qabul qilinmadi."
            if skipped:
                notes += f"\n\u2139\ufe0f {skipped} ta qator (juda qisqa yoki takror) o'tkazib yuborildi."
            await update.message.reply_text(
                f"\U0001f4da <b>{len(topics)} ta mavzu qabul qilindi:</b>\n{lines}{notes}\n\n"
                "Hammasi uchun bir xil sozlamalar (fan, hajm, titul) qo'llanadi."
                + (" Slaydlarning dizayni har xil bo'lib turadi." if kind0 == "prezentatsiya" else "")
                + (" Natijani qanday yuborishni keyin so'rayman." if len(topics) > 5 else " Har bir ish alohida fayl bo'lib keladi."),
                parse_mode=ParseMode.HTML,
            )
            await _ask_fan(update.message)
            return FAN
        if len(topics) == 1:
            topic = topics[0]

    if len(topic) < 5:
        await update.message.reply_text(
            "Mavzu juda qisqa. Iltimos, mavzuni to'liqroq yozing (kamida 5 belgi)."
        )
        return TOPIC

    context.user_data["topic"] = topic
    kind = context.user_data.get("kind", "referat")

    if kind in ("referat", "mustaqil", "prezentatsiya"):
        await update.message.reply_text(
            "Mavzu qabul qilindi ✅\n\n"
            "<b>Manba (kitob, maqola, konspekt) bormi?</b>\n\n"
            "📚 Bo'lsa — matnini yoki .docx/.txt faylini yuborasiz, "
            "bot asosiy mazmunni shundan oladi.\n"
            "➡️ Bo'lmasa — manbasiz davom etamiz.",
            reply_markup=_book_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return BOOK_ASK

    await _ask_fan(update.message)
    return FAN


async def get_fan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if text and not text.startswith("/"):
        context.user_data["fan"] = text[:120]
        await update.message.reply_text(
            "Fan: <b>" + context.user_data["fan"] + "</b> ✅", parse_mode=ParseMode.HTML
        )
    return await _ask_pages(update.message, context)


async def skip_fan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("fan", None)
    return await _ask_pages(update.message, context)


async def _ask_pages(message, context):
    unit = "slayd" if context.user_data.get("kind") == "prezentatsiya" else "bet"
    minimum = 10 if context.user_data.get("kind") in payments.PAID_KINDS else 5
    await message.reply_text("Nechta %s kerak? %d–30 oralig‘ida raqam yozing." % (unit, minimum))
    if minimum == 10:
        await message.reply_text(payments.prices_html(), parse_mode=ParseMode.HTML)
    return SIZE


# ---------------------------------------------------------------------------
# 3. Ma'lumotlarni o'qish
# ---------------------------------------------------------------------------
LABELS = {
    "fish": [
        "f.i.sh", "f.i.o", "f i sh", "fish", "fio", "ism familiya",
        "ism-familiya", "bajaruvchi", "talaba", "muallif",
    ],
    "guruh": ["guruh", "guruh raqami", "guruh nomi"],
    "fan": ["fan", "fan nomi"],
    "oqituvchi": ["oqituvchi", "o'qituvchi", "tekshiruvchi", "rahbar", "murabbiy"],
    "muassasa": ["muassasa", "otm", "universitet", "institut", "kollej", "texnikum"],
    "shahar": ["shahar", "shahar nomi"],
    "yil": ["yil"],
    "taklif": ["taklif", "taklif va tavsiyalar", "tavsiya", "shikoyat"],
}


def _norm_key(text):
    text = text.lower().replace("‘", "'").replace("’", "'")
    text = re.sub(r"[^a-zа-я' ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_info(text):
    info = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            key, value = line.split(":", 1)
        elif "-" in line and line.count("-") == 1:
            key, value = line.split("-", 1)
        else:
            continue
        key_n = _norm_key(key)
        value = value.strip()
        if not value:
            continue
        for field, variants in LABELS.items():
            if any(_norm_key(v) in key_n or v in key_n for v in variants):
                info[field] = value
                break
    return info


def _photo_dir():
    path = os.path.join(config.DATA_DIR, "photos")
    os.makedirs(path, exist_ok=True)
    return path


def _photo_path(user_id):
    return os.path.join(_photo_dir(), f"{user_id}.jpg")


def _save_photo(user_id, raw):
    """Rasmni 3:4 nisbatga keltirib saqlaydi (titul varaq uchun)."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = img.size
        target = 3 / 4  # eni / bo'yi
        if w / h > target:
            new_w = int(h * target)
            left = (w - new_w) // 2
            img = img.crop((left, 0, left + new_w, h))
        else:
            new_h = int(w / target)
            top = (h - new_h) // 2
            img = img.crop((0, top, w, top + new_h))
        img = img.resize((600, 800), Image.LANCZOS)
        path = _photo_path(user_id)
        img.save(path, "JPEG", quality=92, optimize=True)
        return path
    except Exception:  # noqa: BLE001
        log.exception("Rasmni saqlashda xatolik")
        return None


def _titul_keyboard():
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ Titul varaq bilan", callback_data="titul:ha")],
            [InlineKeyboardButton("⬜ Titul varaqsiz (faqat matn)", callback_data="titul:yoq")],
        ]
    )


async def get_pages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Foydalanuvchi o'zi yozgan bet/slayd sonini qabul qiladi (5-30)."""
    text = (update.message.text or "").strip()
    m = re.search("[0-9]+", text)
    if not m:
        await update.message.reply_text("Faqat raqam yozing, masalan: 12")
        return SIZE
    size = int(m.group())
    minimum = 10 if context.user_data.get("kind") in payments.PAID_KINDS else 5
    if not (minimum <= size <= 30):
        await update.message.reply_text("Hajm %d dan 30 gacha bo‘lishi kerak. Qayta yozing:" % minimum)
        return SIZE
    context.user_data["size"] = size
    if context.user_data.get("kind") in payments.PAID_KINDS:
        count = len(context.user_data.get("topics") or []) or 1
        await update.message.reply_text("💵 Buyurtma: %d ta ish × %s so‘m = %s so‘m."
            % (count, _money(_unit_price(context)), _money(_unit_price(context) * count)))
    if context.user_data.get("kind") == "prezentatsiya":
        await _ask_template(update.message, context)
        return TPL
    await _ask_titul(update.message, size, context)
    return TITUL


def _tt_active(context):
    return bool(context) and context.user_data.get("kind") in ("mustaqil", "prezentatsiya")


def _tt_menu_markup(context):
    kind = context.user_data.get("kind")
    lang = context.user_data.get("work_lang") or "uz"
    if lang in ("uzc", "uzn"):
        lang = "uz"
    rows = [[InlineKeyboardButton("📄 " + label, callback_data="tt:t:" + key)]
            for key, label in titul.available(lang, kind == "prezentatsiya")]
    rows.append([InlineKeyboardButton("⏭ O'tkazib yuborish (titulsiz)", callback_data="tt:skip")])
    return InlineKeyboardMarkup(rows)


async def _ask_titul(message, size, context=None):
    if _tt_active(context):
        lang = context.user_data.get("work_lang") or "uz"
        names = {"uz": "o'zbekcha", "uzc": "kirill", "uzn": "yangi alifbo", "ru": "ruscha", "en": "inglizcha"}
        await message.reply_text(
            "Hajm: <b>" + str(size) + "</b> ✅\n\n<b>Titul varaq kerakmi?</b>\n"
            "Ishingiz tiliga mos (" + names.get(lang, "o'zbekcha") + ") titul shablonini tanlang. "
            "Kerak bo'lmasa — <b>o'tkazib yuborish</b> tugmasini bosing.",
            reply_markup=_tt_menu_markup(context),
            parse_mode=ParseMode.HTML,
        )
        return
    await message.reply_text(
        "Hajm: <b>" + str(size) + "</b> ✅\n\n<b>Titul varaq kerakmi?</b>\n"
        "Titul varaq — muassasa, F.I.Sh va guruh yoziladigan birinchi sahifa.\n"
        "Kerak bo'lmasa — to'g'ridan-to'g'ri matn boshlanadi.",
        reply_markup=_titul_keyboard(),
        parse_mode=ParseMode.HTML,
    )


# ---------------------------------------------------------------------------
# Slayd dizaynini (shablonni) oldindan ko'rib tanlash
# ---------------------------------------------------------------------------
_PREVIEW_DIR = os.path.join(getattr(config, "BASE_DIR", os.path.dirname(os.path.abspath(__file__))), "previews")


def _template_keyboard():
    rows, pair = [], []
    for idx, (key, th) in enumerate(make_pptx.THEMES.items(), start=1):
        pair.append(InlineKeyboardButton("%s %d. %s" % (th["emoji"], idx, th["name"]),
                                         callback_data="tpl:" + key))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    return InlineKeyboardMarkup(rows)


async def _ask_template(message, context):
    """Dizayn namunalarini albom qilib yuboradi va tanlash tugmalarini chiqaradi."""
    media = []
    for idx, (key, th) in enumerate(make_pptx.THEMES.items(), start=1):
        path = os.path.join(_PREVIEW_DIR, key + ".jpg")
        if os.path.exists(path):
            media.append((path, "%s %d. %s" % (th["emoji"], idx, th["name"])))
    if media:
        try:
            for start in range(0, len(media), 10):
                chunk = media[start:start + 10]
                files = [open(p, "rb") for p, _ in chunk]
                try:
                    await message.reply_media_group(
                        media=[InputMediaPhoto(f, caption=cap) for f, (_, cap) in zip(files, chunk)]
                    )
                finally:
                    for f in files:
                        f.close()
        except Exception:  # noqa: BLE001
            log.warning("Dizayn namunalarini yuborib bo'lmadi")
    await message.reply_text(
        "\U0001f3a8 <b>Slayd dizaynini tanlang</b>\n"
        "Yuqoridagi namunalarni ko'rib, o'zingizga yoqqanini bosing.",
        reply_markup=_template_keyboard(),
        parse_mode=ParseMode.HTML,
    )


async def tpl_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    key = query.data.split(":", 1)[1]
    if key not in make_pptx.THEMES:
        key = make_pptx.DEFAULT_THEME
    if not context.user_data.get("kind"):
        await query.message.reply_text("Qaytadan boshlang: /start")
        return MENU
    context.user_data["theme"] = key
    th = make_pptx.THEMES[key]
    try:
        await query.message.edit_text("\U0001f3a8 Dizayn: <b>%s</b> ✅" % html.escape(th["name"]),
                                      parse_mode=ParseMode.HTML)
    except Exception:  # noqa: BLE001
        pass
    await _ask_titul(query.message, context.user_data.get("size") or 10, context)
    return TITUL


async def tpl_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Dizaynni yuqoridagi tugmalardan tanlang yoki /cancel bosing.")
    return TPL


async def titul_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    choice = query.data.split(":", 1)[1]
    fan = context.user_data.get("fan", "")

    if choice == "ha":
        await query.message.edit_text(
            "<b>Titul varaq uchun ma'lumotlarni yuboring.</b>\n"
            "Har biri yangi qatorda (keraksizini tashlab ketsangiz ham bo'ladi):\n\n"
            "<code>F.I.Sh: Karimov Ali\n"
            "Guruh: 21-01\n"
            "O'qituvchi: Rahimov B.\n"
            "Muassasa: Toshkent davlat texnika universiteti\n"
            "Shahar: Toshkent\n"
            "Yil: 2026</code>",
            parse_mode=ParseMode.HTML,
        )
        return INFO

    info = {"no_title": True}
    if fan:
        info["fan"] = fan
    context.user_data["info"] = info
    return await _make_plan_step(query.message, context)



# ---------------------------------------------------------------------------
# Titul varaq shablonlari (mustaqil ish va slayd)
# ---------------------------------------------------------------------------
def _tt_cancel_btn():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⏭ Bo'sh qoldirish", callback_data="tt:blank")],
                                 [InlineKeyboardButton("🚫 Titulsiz davom etish", callback_data="tt:skip")]])


async def _tt_ask_next(message, context):
    st = context.user_data.get("tt") or {}
    flds = titul.fields_for(st["key"])
    i = st.get("i", 0)
    if i >= len(flds):
        return await _tt_finish(message, context)
    lang = titul.CATALOG[st["key"]][0]
    q, ex = titul.ASK[lang][flds[i]]
    await message.reply_text("<b>%d/%d. %s</b>\n<i>%s</i>" % (i + 1, len(flds), html.escape(q), html.escape(ex)),
                             reply_markup=_tt_cancel_btn(), parse_mode=ParseMode.HTML)
    return INFO


async def _tt_finish(message, context):
    st = context.user_data.pop("tt")
    info = context.user_data.get("info") or {}
    info["titul"] = {"key": st["key"], "fields": st["f"]}
    try:
        import profil
        _u = getattr(getattr(message, "chat", None), "id", 0)
        if _u:
            profil.save(_u, st["f"])
    except Exception:  # noqa: BLE001
        pass
    if context.user_data.get("kind") == "mustaqil":
        info["no_title"] = True            # botning oddiy titulini qo'shmaymiz — shablon ishlatiladi
    fan = context.user_data.get("fan")
    if fan:
        info["fan"] = fan
    context.user_data["info"] = info
    return await _make_plan_step(message, context)


async def tt_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    parts = query.data.split(":", 2)
    action = parts[1] if len(parts) > 1 else ""
    if not context.user_data.get("kind"):
        await query.message.reply_text("Qaytadan boshlang: /start")
        return MENU
    if action == "skip":
        context.user_data.pop("tt", None)
        info = {"no_title": True}
        if context.user_data.get("fan"):
            info["fan"] = context.user_data["fan"]
        context.user_data["info"] = info
        try:
            await query.message.edit_text("Titul varaq: <b>o'tkazib yuborildi</b> ⏭", parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            pass
        return await _make_plan_step(query.message, context)
    if action == "t" and len(parts) == 3 and parts[2] in titul.CATALOG:
        key = parts[2]
        context.user_data["tt"] = {"key": key, "i": 0, "f": {}}
        try:
            import profil
            _prof = profil.load(query.message.chat.id)
        except Exception:  # noqa: BLE001
            _prof = {}
        if _prof:
            context.user_data["tt"]["saved"] = _prof
            _lab = {"otm": "Universitet", "city": "Shahar", "fak": "Fakultet", "kaf": "Kafedra", "name": "Talaba",
                    "group": "Guruh", "teacher": "O'qituvchi"}
            _txt = "\n".join("• %s: %s" % (_lab[k], html.escape(v)) for k, v in _prof.items() if k in _lab)
            await query.message.edit_text(
                "Titul: <b>%s</b> ✅\n\n💾 <b>Oldingi ma'lumotlaringiz saqlangan:</b>\n%s\n\nShular bilan davom etamizmi?"
                % (html.escape(titul.CATALOG[key][2]), _txt),
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Shu bilan davom etish", callback_data="tt:use")],
                                                   [InlineKeyboardButton("✏️ O'zgartirish", callback_data="tt:edit")]]),
                parse_mode=ParseMode.HTML)
            return INFO
        try:
            await query.message.edit_text(
                "Titul: <b>%s</b> ✅\n<i>Mavzu avtomatik yoziladi. Universitet nomi va shaharni hozir yozasiz, qolganini (fakultet, kafedra, ism, guruh) qalamda to'ldirasiz.</i>"
                % html.escape(titul.CATALOG[key][2]), parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            pass
        return await _tt_ask_next(query.message, context)
    if action == "use" and context.user_data.get("tt"):
        st = context.user_data["tt"]
        st["f"] = dict(st.get("saved") or {})
        st["i"] = len(titul.fields_for(st["key"]))
        return await _tt_ask_next(query.message, context)
    if action == "edit" and context.user_data.get("tt"):
        return await _tt_ask_next(query.message, context)
    if action == "blank" and context.user_data.get("tt"):
        st = context.user_data["tt"]
        st["f"][titul.fields_for(st["key"])[st["i"]]] = ""
        st["i"] += 1
        return await _tt_ask_next(query.message, context)
    return INFO if context.user_data.get("tt") else TITUL


async def tt_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = context.user_data["tt"]
    flds = titul.fields_for(st["key"])
    val = (update.message.text or "").strip()
    st["f"][flds[st["i"]]] = val[:80]
    st["i"] += 1
    return await _tt_ask_next(update.message, context)


def _apply_titul(path, kind, tt, topic):
    f = dict(tt.get("fields") or {})
    f["mavzu"] = topic
    if kind == "prezentatsiya":
        titul.apply_pptx(path, tt["key"], f)
    else:
        titul.prepend_docx(path, tt["key"], f)
    return path


async def get_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("tt"):
        return await tt_text(update, context)
    text = update.message.text or ""
    info = parse_info(text)

    if not info:
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        order = ["fish", "guruh", "fan", "oqituvchi", "muassasa", "shahar", "yil"]
        for i, line in enumerate(lines[: len(order)]):
            info[order[i]] = line

    # Fan: avval yozilgan fan nomi, bo'lmasa shu yerda yozilgani
    fan = context.user_data.get("fan") or info.get("fan")
    if fan:
        info["fan"] = fan
        context.user_data["fan"] = fan

    if not info.get("taklif"):
        for line in text.splitlines():
            low = line.strip().lower()
            if low.startswith("taklif") and ":" in low:
                info["taklif"] = line.split(":", 1)[1].strip()[:600]
                break

    context.user_data["info"] = info

    return await _make_plan_step(update.message, context)


# ---------------------------------------------------------------------------
# 4. Hajm -> reja taklifi
# ---------------------------------------------------------------------------
def _offline_plan():
    return [c for c, _ in CHAPTERS_DEFAULT]


def _subject_keyboard():
    subjects = [
        ("🏗 Materiallar qarshiligi", "matqar"),
        ("⚙️ Nazariy mexanika", "nazmex"),
        ("📐 Oliy matematika", "oliymat"),
        ("⚛️ Fizika", "fizika"),
        ("💻 Informatika", "inform"),
        ("📚 Boshqa fan", "other"),
    ]
    rows = [[InlineKeyboardButton(lbl, callback_data="subj:" + code)] for lbl, code in subjects]
    return InlineKeyboardMarkup(rows)


def _pdf_keyboard():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("📄 PDF yaratish", callback_data="pdf:go")]]
    )


_OBY_TEXT_FILTER = filters.TEXT & ~filters.COMMAND

# Obyektivka qadamlari: (kalit, savol, namuna, majburiy)
OBY_STEPS = [
    ("F.I.SH", "Familiya, ism, otasining ismi", "Masalan: Jorayev Navro'zbek Ikromovich", True),
    ("Tug'ilgan yili", "Tug'ilgan yili", "Kun.oy.yil ko'rinishida. Masalan: 20.03.2007", True),
    ("Tug'ilgan joyi", "Tug'ilgan joyi", "Masalan: Buxoro viloyati Olot tumani", True),
    ("Millati", "Millati", "Masalan: o'zbek", True),
    ("Ma'lumoti", "Ma'lumoti", "Oliy / O'rta maxsus / O'rta", True),
    ("Partiyaviyligi", "Partiyaviyligi", "A'zo bo'lmasa: -", False),
    ("Tamomlagan", "Tamomlagan (o'qish joyi va yili)", "Masalan: 2025-yil 26-maktab (11-sinf)", False),
    ("Mutaxassisligi", "Ma'lumoti bo'yicha mutaxassisligi", "Bilmasangiz: -", False),
    ("Ilmiy darajasi", "Ilmiy darajasi", "Bo'lmasa: yo'q", False),
    ("Ilmiy unvoni", "Ilmiy unvoni", "Bo'lmasa: yo'q", False),
    ("Chet tillari", "Qaysi chet tillarini biladi", "Masalan: ingliz, rus", False),
    ("Mukofot", "Davlat mukofoti bilan taqdirlanganmi", "Bo'lmasa: yo'q", False),
    ("Deputat", "Kengash deputatimi yoki boshqa saylanadigan organ a'zosimi", "Bo'lmasa: yo'q", False),
    ("Sana", "Joriy lavozim sanasi", "Masalan: 2026-yil 7-sentabrdan", True),
    ("Lavozim", "Joriy lavozim (to'liq)",
     "O'qish joyi bo'lsa: universitet + yo'nalish.\nMasalan: Toshkent davlat transport "
     "universiteti yurispridensiya yo'nalishi talabasi", True),
]

_OBY_TOTAL = len(OBY_STEPS) + 2

_OBY_ROLES = [
    "Otasi", "Onasi", "Akasi", "Ukasi", "Opasi", "Singlisi",
    "Turmush o'rtog'i", "O'g'li", "Qizi", "Qaynotasi", "Qaynonasi", "Tog'asi",
    "Amakisi", "Xolasi", "Ammasi", "Buvisi", "Buvasi",
]


def _oby_new():
    return {"lines": [], "mehnat": [], "qarindosh": [], "idx": 0, "rel": ""}


def _oby_state(context):
    st = context.user_data.get("oby")
    if not isinstance(st, dict):
        st = _oby_new()
        context.user_data["oby"] = st
    return st


def _oby_done_kb(action, label):
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=action)]])


def _oby_role_kb(extra="⏭ Qarindoshlarni tugatish"):
    rows, row = [], []
    for r in _OBY_ROLES:
        row.append(InlineKeyboardButton(r, callback_data="obyrole:" + r))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(extra, callback_data="oby:reldone")])
    return InlineKeyboardMarkup(rows)


def _oby_price():
    try:
        return int(os.environ.get("XIZMAT_OBYEKTIVKA") or 5000)
    except ValueError:
        return 5000


async def oby_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """📋 Obyektivka — har bir maydonni bitta-bitta so'raydi."""
    _uid = update.effective_user.id
    _pr = _oby_price()
    if _pr and not _is_free(_uid) and payments.get_balance(_uid) < _pr:
        await update.message.reply_text(
            "💳 Obyektivka narxi: <b>%s so'm</b>, balansingizda yetarli mablag' yo'q (%s so'm).\n"
            "«💳 Balans va to'lov» orqali hisobni to'ldiring." % (_money(_pr), _money(payments.get_balance(_uid))),
            parse_mode=ParseMode.HTML, reply_markup=bottom_menu())
        return MENU
    context.user_data["oby"] = _oby_new()
    await update.message.reply_text(
        "📋 <b>Obyektivka (ma'lumotnoma)</b>\n\n"
        "Ma'lumotlarni bitta-bitta so'rayman. Har savolga javob yozib yuboring.\n"
        "Majburiy bo'lmagan savolni <b>/skip</b> bilan o'tkazib yuborsangiz, "
        "o'sha joyga «-» qo'yiladi.\n\n"
        "Bekor qilish: /cancel",
        parse_mode=ParseMode.HTML,
    )
    return await _oby_ask_step(update.message, context)


async def _oby_ask_step(message, context):
    st = _oby_state(context)
    i = st["idx"]
    if i >= len(OBY_STEPS):
        return await _oby_ask_work(message, context)
    _key, title, hint, req = OBY_STEPS[i]
    txt = ("<b>" + str(i + 1) + "/" + str(_OBY_TOTAL) + " — " + title + "</b>\n\n" + hint)
    txt += "\n\nO'tkazib yuborish: /skip" if not req else ""
    await message.reply_text(txt, parse_mode=ParseMode.HTML)
    return OBY_ASK


async def oby_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = _oby_state(context)
    i = st["idx"]
    if i >= len(OBY_STEPS):
        return await _oby_ask_work(update.message, context)
    key, _title, _hint, req = OBY_STEPS[i]
    val = (update.message.text or "").strip()
    if not val:
        await update.message.reply_text("❗️ Bo'sh bo'lmasin. Javobni yozing.")
        return OBY_ASK
    st["lines"].append(key + ": " + val)
    st["idx"] = i + 1
    return await _oby_ask_step(update.message, context)


async def oby_skip_step(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = _oby_state(context)
    i = st["idx"]
    if i >= len(OBY_STEPS):
        return await oby_work_done(update, context)
    key, _title, _hint, req = OBY_STEPS[i]
    if req:
        await update.message.reply_text("❗️ Bu maydon majburiy — javob yozing.")
        return OBY_ASK
    st["lines"].append(key + ": -")
    st["idx"] = i + 1
    return await _oby_ask_step(update.message, context)


async def _oby_ask_work(message, context):
    st = _oby_state(context)
    n = len(st["mehnat"]) + 1
    await message.reply_text(
        "<b>" + str(len(OBY_STEPS) + 1) + "/" + str(_OBY_TOTAL) + " — MEHNAT FAOLIYATI</b>\n\n"
        + str(n) + "-qator: yillari va ish joyi\n"
        "<code>2013-2024 | Olot tumani 26-maktab o'quvchisi</code>\n"
        "Hozir ishlayotgan bo'lsa: <code>2026-now | universitet talabasi</code>\n\n"
        "Tugatish: pastdagi tugma yoki /skip",
        reply_markup=_oby_done_kb("oby:workdone", "⏭ Mehnatni tugatish"),
        parse_mode=ParseMode.HTML,
    )
    return OBY_WORK


async def oby_work_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = _oby_state(context)
    val = (update.message.text or "").strip()
    parts = [p.strip() for p in val.split("|")]
    davr = parts[0] if parts else ""
    ish = " | ".join(parts[1:]) if len(parts) > 1 else ""
    if not ish:
        await update.message.reply_text(
            "❗️ Ko'rinishi: <code>yillari | ish joyi</code>\n"
            "Masalan: <code>2026-now | Toshkent davlat transport universiteti talabasi</code>",
            parse_mode=ParseMode.HTML,
        )
        return OBY_WORK
    st["mehnat"].append({"davr": davr, "ish": ish})
    return await _oby_ask_work(update.message, context)


async def oby_work_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message if getattr(update, "message", None) else update.callback_query.message
    if getattr(update, "callback_query", None):
        await _safe_answer(update.callback_query)
    st = _oby_state(context)
    await msg.reply_text(
        "<b>" + str(len(OBY_STEPS) + 2) + "/" + str(_OBY_TOTAL) + " — QARINDOSHLAR</b>\n\n"
        "Qarindosh turini tanlang (yoki tugatish):"
        + ("\n\nKiritilgan: " + str(len(st["qarindosh"])) + " ta" if st["qarindosh"] else ""),
        reply_markup=_oby_role_kb(),
        parse_mode=ParseMode.HTML,
    )
    return OBY_REL


async def oby_rel_role(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    role = (query.data or "").split(":", 1)[-1]
    st = _oby_state(context)
    st["rel"] = role
    await query.message.edit_text(
        "<b>" + role + "</b> ma'lumotini yozing:\n\n"
        "<code>F.I.SH | tug'ilgan yili va joyi | ish joyi | turar joyi</code>\n\n"
        "Masalan: <code>Bozorov Ikrom Jo'rayevich | 1983-yil 12-aprel, Buxoro viloyati "
        "Olot tumani | Usta | Buxoro viloyati Olot tumani</code>\n\n"
        "Vafot etgan bo'lsa: <code>F.I.SH | yili va joyi | vafot 2019 | sobiq ishi</code>",
        parse_mode=ParseMode.HTML,
    )
    return OBY_REL


async def oby_rel_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = _oby_state(context)
    role = st.get("rel") or ""
    if not role:
        return await oby_work_done(update, context)
    val = (update.message.text or "").strip()
    if len(val) < 3:
        await update.message.reply_text("❗️ Ma'lumot qisqa. Qayta yozing.")
        return OBY_REL
    st["qarindosh"].append(role + ": " + val)
    st["rel"] = ""
    await update.message.reply_text(
        "✅ Qo'shildi. Yana qarindosh qo'shamizmi?",
        reply_markup=_oby_role_kb("✅ Yetarli — rasmga o'tish"),
    )
    return OBY_REL


async def oby_rel_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    await query.message.edit_text(
        "<b>Yakuniy qadam — 3x4 rasm</b>\n\n"
        "Rasmni yuboring (jpg / png). Rasm kerak bo'lmasa — pastdagi tugmani bosing, "
        "o'sha joyga bo'sh ramka qoladi.",
        reply_markup=_oby_done_kb("oby:nophoto", "⏭ Rasmsiz davom etish"),
        parse_mode=ParseMode.HTML,
    )
    return OBY_PHOTO


async def oby_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("oby"):
        await update.message.reply_text(
            "Avval 📋 Obyektivka tugmasini bosing."
        )
        return MENU
    try:
        _name, raw = await _download(update, context)
    except Exception:  # noqa: BLE001
        await update.message.reply_text(
            "Rasmni yuklab bo'lmadi. Qayta yuboring yoki «Rasmsiz davom etish»ni bosing."
        )
        return OBY_PHOTO
    return await _oby_build(update.message, context, raw)


async def oby_nophoto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    return await _oby_build(query.message, context, None)


async def _oby_build(message, context, photo):
    """Word + PDF tayyorlab yuboradi."""
    st = context.user_data.pop("oby", None) or _oby_new()
    _uid = getattr(getattr(message, "chat", None), "id", 0) or 0
    _pr = _oby_price()
    _paid = False
    if _pr and _uid and not _is_free(_uid):
        if payments.get_balance(_uid) < _pr or not payments.take_balance(_uid, _pr, reason="xizmat:obyektivka"):
            await message.reply_text(
                "💳 Balans yetarli emas. Kerak: <b>%s so'm</b>. «💳 Balans va to'lov» orqali to'ldirib, "
                "obyektivkani qaytadan boshlang." % _money(_pr), parse_mode=ParseMode.HTML, reply_markup=bottom_menu())
            return MENU
        _paid = True
    status = await message.reply_text("📋 Obyektivka tayyorlanmoqda...")
    text = "\n".join(
        list(st["lines"])
        + ["Mehnat: " + w.get("davr", "") + " | " + w.get("ish", "") for w in st["mehnat"]]
        + list(st["qarindosh"])
    )
    data = obyektivka.parse(text)
    try:
        docx_bytes, pdf_bytes = await asyncio.to_thread(
            obyektivka.build_all, data, photo
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("Obyektivka xatosi: %s", exc)
        if _paid:
            try:
                payments.add_balance(_uid, _pr, "xizmat:refund")
            except Exception:  # noqa: BLE001
                log.warning("Obyektivka puli qaytarilmadi", exc_info=True)
        await status.edit_text("❌ Obyektivka tayyorlanmadi%s. Birozdan keyin qayta urinib ko'ring."
                               % (", pul balansga qaytarildi" if _paid else ""))
        return MENU

    safe = re.sub(r"[^A-Za-z0-9_'-]+", "_", data.get("fio") or "")[:40].strip("_")
    safe = safe or "obyektivka"
    try:
        await message.reply_document(
            document=io.BytesIO(docx_bytes),
            filename="Obyektivka_" + safe + ".docx",
            caption="📋 Obyektivka (Word — tahrirlash uchun)",
        )
        if pdf_bytes:
            await message.reply_document(
                document=io.BytesIO(pdf_bytes),
                filename="Obyektivka_" + safe + ".pdf",
                caption="📄 Obyektivka (PDF — chop etish uchun)",
            )
        else:
            await message.reply_text(
                "ℹ️ PDF qismi o'rnatilmagan. Bir marta <b>10_OBYEKTIVKA_ORNATISH.bat</b> "
                "faylini bosing, keyin PDF ham chiqadi. Hozir Word fayli yuborildi.",
                parse_mode=ParseMode.HTML,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("Obyektivka yuborish xatosi: %s", exc)
        await status.edit_text("❌ Faylni yuborib bo'lmadi. /start bilan qayta urinib ko'ring.")
        return MENU

    await status.edit_text(
        "✅ Obyektivka tayyor!\n\n"
        "Word faylni ochib tahrirlashingiz, PDF ni esa shundayligicha chop etishingiz mumkin.\n"
        "Yana kerakmi? Pastdagi tugmalardan tanlang.",
        reply_markup=bottom_menu(),
    )
    return MENU


def _zip_keyboard():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🗜 ZIP yaratish", callback_data="zip:go")]]
    )


def _book_keyboard():
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📚 Manba (kitob) yuboraman", callback_data="book:yes")],
            [InlineKeyboardButton("➡️ Manbasiz davom etish", callback_data="book:no")],
        ]
    )


async def _ask_fan(message):
    await message.reply_text(
        "<b>Fan nomini yozing.</b>\n"
        "Masalan: <i>Axborot texnologiyalari</i>\n\n"
        "Fan titul varaqda va ishlarning sarlavhasida ishlatiladi.\n"
        "Kerak bo'lmasa /skip yozing.",
        parse_mode=ParseMode.HTML,
    )


def _img_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("1", callback_data="img:1"),
                InlineKeyboardButton("2", callback_data="img:2"),
                InlineKeyboardButton("3", callback_data="img:3"),
            ],
            [
                InlineKeyboardButton("4", callback_data="img:4"),
                InlineKeyboardButton("5", callback_data="img:5"),
                InlineKeyboardButton("6", callback_data="img:6"),
            ],
            [InlineKeyboardButton("⬜ Rasmsiz", callback_data="img:0")],
        ]
    )


def _make_plan_sync(topic, kind, size):
    if ai_available():
        try:
            return ai_plan(topic, kind, size), True
        except Exception as exc:  # noqa: BLE001
            log.warning("Reja AI orqali tuzilmadi: %s", exc)
    return _offline_plan(), False


def _batch_delivery_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("\U0001f4e6 Bitta ZIP fayl", callback_data="bd:zip"),
                                  InlineKeyboardButton("\U0001f4c4 Alohida-alohida", callback_data="bd:sep")]])


async def batch_delivery_cb(update, context):
    q = update.callback_query
    await _safe_answer(q)
    context.user_data["batch_mode"] = q.data.split(":", 1)[1]
    try:
        await q.message.edit_text("\U0001f4e6 Natija: <b>%s</b> \u2705" % (
            "bitta ZIP fayl" if context.user_data["batch_mode"] == "zip" else "alohida-alohida fayllar"),
            parse_mode=ParseMode.HTML)
    except Exception:  # noqa: BLE001
        pass
    await _batch_ask_images(q.message, context)
    raise ApplicationHandlerStop


async def _batch_ask_images(message, context):
    """Ko'p mavzu: reja har bir mavzu uchun avtomatik tuziladi - faqat rasm sonini so'raymiz."""
    topics = context.user_data.get("topics") or []
    size = int(context.user_data.get("size") or 10)
    if len(topics) > 5 and not context.user_data.get("batch_mode"):
        await message.reply_text(
            f"\U0001f4da <b>{len(topics)} ta ish</b> tayyorlanadi.\n\n"
            "Natijani qanday yuboray?\n"
            "\U0001f4e6 <b>Bitta ZIP</b> — hammasi bitta faylda\n"
            "\U0001f4c4 <b>Alohida-alohida</b> — har bir ish alohida fayl bo'lib, tayyor bo'lishi bilan keladi",
            reply_markup=_batch_delivery_kb(), parse_mode=ParseMode.HTML)
        return PLAN
    if len(topics) <= 5:
        context.user_data["batch_mode"] = "sep"
    await message.reply_text(
        f"\u2705 <b>{len(topics)} ta mavzu</b> tayyor, har biri taxminan {size} bet.\n"
        "Reja har bir mavzu uchun avtomatik tuziladi.\n\n"
        "<b>Har bir ishga nechta rasm qo'shamiz?</b> (1\u20136 yoki rasmsiz)",
        reply_markup=_img_keyboard(),
        parse_mode=ParseMode.HTML,
    )
    return PLAN


def _toc_keyboard():
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📑 Mundarijali", callback_data="toc:mundarija")],
            [InlineKeyboardButton("📋 Rejali", callback_data="toc:reja")],
        ]
    )


async def toc_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Mustaqil ish: mundarijali yoki rejali bo'lishini tanlash."""
    query = update.callback_query
    await _safe_answer(query)
    choice = query.data.split(":", 1)[1]
    if choice not in ("mundarija", "reja") or not context.user_data.get("kind"):
        await query.message.reply_text("Qaytadan boshlang: /start")
        return MENU
    info = context.user_data.get("info") or {}
    info["toc_mode"] = choice
    context.user_data["info"] = info
    try:
        await query.message.edit_text(
            "Tanlandi: <b>%s</b> ✅" % ("Mundarijali" if choice == "mundarija" else "Rejali"),
            parse_mode=ParseMode.HTML,
        )
    except Exception:  # noqa: BLE001
        pass
    return await _make_plan_step(query.message, context)


async def _make_plan_step(message, context):
    """Hajm tanlangandan keyin reja tuzib, tasdiqlashga beradi."""
    # Mustaqil ish: avval mundarijali yoki rejali ekanini so'raymiz (bir marta)
    if context.user_data.get("kind") == "mustaqil" and not (context.user_data.get("info") or {}).get("toc_mode"):
        await message.reply_text(
            "<b>Ish mundarijali bo'lsinmi yoki rejali?</b>\n"
            "📑 <b>Mundarija</b> — sarlavhalar va sahifa raqamlari bilan.\n"
            "📋 <b>Reja</b> — mavzu va punktlar ro'yxati (sahifa raqamisiz).",
            reply_markup=_toc_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return TITUL
    _uid = getattr(getattr(message, "chat", None), "id", 0)
    _price = _unit_price(context)
    _cnt = max(1, len(context.user_data.get("topics") or []))
    if (_price and _uid and not _is_free(_uid)
            and payments.get_balance(_uid) < _price * _cnt):
        await _not_enough(context, _uid, _uid, _price * _cnt)
        return PLAN

    if context.user_data.get("topics"):
        return await _batch_ask_images(message, context)
    kind = context.user_data.get("kind", "referat")
    topic = context.user_data.get("topic", "")
    size = int(context.user_data.get("size") or 10)

    status = await message.reply_text(
        "🧠 Reja tuzilmoqda, bir oz kuting...\n"
        "<i>Tizim javob bermasa, standart reja avtomatik qo'llanadi.</i>",
        parse_mode=ParseMode.HTML,
    )
    try:
        plan, used_ai = await asyncio.wait_for(
            asyncio.to_thread(_make_plan_sync, topic, kind, size),
            timeout=config.PLAN_TIMEOUT + 10,
        )
    except asyncio.TimeoutError:
        log.warning("Reja tuzish vaqti tugadi - standart reja ishlatiladi")
        plan, used_ai = _offline_plan(), False
    except Exception as exc:  # noqa: BLE001
        log.exception("Reja tuzishda xatolik: %s", exc)
        plan, used_ai = _offline_plan(), False

    if not plan:
        plan, used_ai = _offline_plan(), False
    context.user_data["plan"] = plan

    lines = "\n".join(str(i) + ". " + str(pp) for i, pp in enumerate(plan, start=1))
    mode = "✨ Maxsus reja" if used_ai else "📋 Standart reja"
    unit = "slayddagi" if kind == "prezentatsiya" else "hujjatdagi"

    if kind == "prezentatsiya":
        await status.edit_text(
            "<b>" + mode + ":</b>\n" + lines + "\n\n"
            "Shu reja asosida slaydlar yoziladi.\n"
            "Har bir slaydga rasm avtomatik qo'shiladi.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("✅ Boshlash", callback_data="img:-1")]]
            ),
            parse_mode=ParseMode.HTML,
        )
    else:
        await status.edit_text(
            "<b>" + mode + ":</b>\n" + lines + "\n\n"
            "Shu reja asosida " + unit + " bo'limlar yoziladi.\n"
            "Rejani o'zgartirmoqchi bo'lsangiz — yangi rejani qatorma-qator yozib yuboring.\n\n"
            "<b>Nechta rasm qo'shamiz?</b> (1–6 yoki rasmsiz)",
            reply_markup=_img_keyboard(),
            parse_mode=ParseMode.HTML,
        )
    return PLAN


# ---------------------------------------------------------------------------
# 5. Generatsiya
# ---------------------------------------------------------------------------
# Tugma bosilishini takroran qayta ishlamaslik uchun (plan_callback ikki guruhda ro'yxatdan o'tgan)
_SEEN_CB = {}


def _first_time(query):
    """Bu tugma bosilishi birinchi marta ko'rilyaptimi? Takroriy chaqiruv bo'lsa False."""
    qid = getattr(query, "id", None)
    if not qid:
        return True
    if qid in _SEEN_CB:
        return False
    _SEEN_CB[qid] = time.time()
    while len(_SEEN_CB) > 500:
        _SEEN_CB.pop(next(iter(_SEEN_CB)))
    return True


async def _safe_answer(query, *args, **kwargs):
    """Tugmadagi "soat"ni to'xtatadi. Eskirgan so'rov xatosini e'tiborsiz qoldiradi."""
    try:
        await query.answer(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        low = str(exc).lower()
        if "too old" in low or "query id is invalid" in low or "timeout expired" in low:
            return
        raise


# ---------------------------------------------------------------------------
# 5a. To'lov va balans (qo'lda tasdiqlash)
# ---------------------------------------------------------------------------
PAY_TIERS = (3000, 4000, 5000, 6000)
_DELIVERED = {}


def _money(n):
    return payments.fmt(n)


def _pay_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Hisobni to'ldirish", callback_data="pay:topup")],
        [InlineKeyboardButton("\U0001f4dc To'lovlar tarixi", callback_data="pay:history")],
    ])


def _amount_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(_money(p) + " so'm", callback_data="pay:amt:%d" % p)
         for p in PAY_TIERS[:2]],
        [InlineKeyboardButton(_money(p) + " so'm", callback_data="pay:amt:%d" % p)
         for p in PAY_TIERS[2:]],
        [InlineKeyboardButton("✍️ Boshqa summa", callback_data="pay:amt:other")],
    ])


def _card_text(amount=None):
    card, owner = payments.card_info()
    lines = ["\U0001f4b3 <b>To'lov kartasi</b>"]
    if card:
        lines.append("<code>%s</code>" % html.escape(card))
        if owner:
            lines.append("Egasi: <b>%s</b>" % html.escape(owner))
    else:
        lines.append("⚠️ Karta sozlanmagan — administratorga yozing.")
    if amount:
        lines.append("Summa: <b>%s so'm</b>" % _money(amount))
    return "\n".join(lines)


async def _send_click_qr(message):
    """Click QR kodi (web/click_qr.png bo'lsa) — karta bilan bir qatorda muqobil to'lov usuli."""
    f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "click_qr.png")
    if not os.path.isfile(f):
        return
    try:
        with open(f, "rb") as fh:
            await message.reply_photo(fh, caption="📲 Yoki Click ilovasida QR kodni skanerlab, summani kiriting va to'lang. "
                                                  "Keyin chekni shu yerga yuboring.")
    except Exception:  # noqa: BLE001
        log.warning("Click QR yuborilmadi", exc_info=True)


def _balance_text(uid):
    if _is_free(uid):
        return "\u267e <b>Sizda cheksiz foydalanish:</b> to'lov va kunlik limit yo'q."
    return ("\U0001f4b3 <b>Balansingiz:</b> %s so'm\n\n" % _money(payments.get_balance(uid))
            + payments.prices_html())


async def _not_enough(context, chat_id, uid, price):
    text = (
        "\U0001f4b3 <b>Balans yetarli emas</b>\n\n"
        "Kerak: <b>%s</b> so'm\nBalansda: <b>%s</b> so'm\n\n%s\n\n"
        "To'lovni amalga oshirib, <b>chekni (skrinshot yoki PDF) shu chatga yuboring</b>. "
        "Admin tasdiqlagach balansingiz to'ladi va ishni qayta boshlashingiz mumkin."
        % (_money(price), _money(payments.get_balance(uid)), _card_text(price))
    )
    await context.bot.send_message(
        chat_id=chat_id, text=text, parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("\U0001f4e4 Chek yuborish", callback_data="pay:amt:%d" % price)
        ]]),
    )


def _unit_price(context):
    if context.user_data.get("kind") not in payments.PAID_KINDS:
        return 0
    try:
        size = int(context.user_data.get("size") or 10)
    except (TypeError, ValueError):
        size = 10
    base = payments.price_for(size)
    if context.user_data.get("bundle") and context.user_data.get("kind") == "prezentatsiya":
        return max(1000, int(round(base * (100 - BUNDLE_PCT) / 100.0 / 100.0)) * 100)   # mustaqil ish bilan birga: chegirma
    return base


def _reserve(user, context, count=1):
    """None = pul yetmadi, '' = bepul (admin), aks holda buyurtma ID."""
    price = _unit_price(context)
    if price <= 0 or _is_free(user.id):
        return ""
    return payments.reserve(user.id, price, count)


async def _notify_admin_topup(context, user, tid, amount, file_id, kind):
    aid = _admin_id()
    if not aid:
        return
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Tasdiqlash", callback_data="pay:ok:%d" % tid),
        InlineKeyboardButton("❌ Rad etish", callback_data="pay:no:%d" % tid),
    ]])
    text = (
        "\U0001f4b0 <b>Yangi to'lov cheki</b>\n\n"
        "Foydalanuvchi: %s\nID: <code>%d</code>\nSumma: <b>%s so'm</b>\n"
        "Balansda: %s so'm\nSo'rov: #%d"
        % (html.escape(user.full_name or "-"), user.id, _money(amount),
           _money(payments.get_balance(user.id)), tid)
    )
    try:
        if kind == "photo":
            await context.bot.send_photo(chat_id=aid, photo=file_id, caption=text,
                                         reply_markup=kb, parse_mode=ParseMode.HTML)
        else:
            await context.bot.send_document(chat_id=aid, document=file_id, caption=text,
                                            reply_markup=kb, parse_mode=ParseMode.HTML)
    except Exception:  # noqa: BLE001
        log.exception("Admin to'lov xabari yuborilmadi")
        await context.bot.send_message(chat_id=aid, text=text, reply_markup=kb,
                                       parse_mode=ParseMode.HTML)


async def pay_callback(update, context):
    query = update.callback_query
    await _safe_answer(query)
    uid = update.effective_user.id
    data = query.data

    if data == "pay:balance":
        await query.message.reply_text(_balance_text(uid), reply_markup=_pay_kb(),
                                       parse_mode=ParseMode.HTML)
        return MENU
    if data.startswith("pay:amt:") or data == "pay:topup":
        if not _admin_id() or not payments.card_info()[0]:
            await query.message.reply_text("To‘lov sozlamalari tayyor emas. Administratorga yozing.")
            return MENU
    if data == "pay:topup":
        await query.message.reply_text(
            "Qancha summa to'laysiz?\n<i>Kerakli summani tanlang yoki o'zingiz yozing.</i>",
            reply_markup=_amount_kb(), parse_mode=ParseMode.HTML)
        return MENU
    if data == "pay:history":
        rows = payments.user_topups(uid, 10)
        if not rows:
            text = "Hozircha to'lovlar yo'q."
        else:
            st = {"pending": "⏳ kutilmoqda", "approved": "✅ tasdiqlangan",
                  "rejected": "❌ rad etilgan"}
            text = "\U0001f4dc <b>So'nggi to'lovlaringiz</b>\n\n" + "\n".join(
                "#%d — %s so'm — %s" % (r["id"], _money(r["amount"]),
                                                st.get(r["status"], r["status"]))
                for r in rows)
        await query.message.reply_text(text, parse_mode=ParseMode.HTML)
        return MENU
    if data.startswith("pay:amt:"):
        val = data.split(":", 2)[2]
        context.user_data.pop("pay_wait_amount", None)
        if val == "other":
            context.user_data["pay_amount"] = None
            context.user_data["pay_wait_amount"] = True
            context.user_data["pay_amount_at"] = time.time()
            await query.message.reply_text("Summani so'mda yozing (masalan: 3500).")
            return MENU
        try:
            amount = int(val)
        except ValueError:
            return MENU
        if not payments.TOPUP_MIN <= amount <= payments.TOPUP_MAX:
            await query.message.reply_text("Summa 3 000 — 1 000 000 so'm oralig'ida bo'lsin.")
            return MENU
        context.user_data["pay_amount"] = amount
        context.user_data["pay_amount_at"] = time.time()
        await query.message.reply_text(
            "%s\n\nChekni (skrinshot yoki PDF) shu chatga yuboring." % _card_text(amount),
            parse_mode=ParseMode.HTML)
        await _send_click_qr(query.message)
        return MENU
    return MENU


async def pay_receipt_gate(update, context):
    """Chekni qabul qilish. Faqat summa tanlanganda ishlaydi."""
    msg = update.effective_message
    if msg is None:
        return
    amount = context.user_data.get("pay_amount")
    waiting = bool(context.user_data.get("pay_wait_amount"))
    stamp = context.user_data.get("pay_amount_at") or 0
    if amount is None and not waiting:
        return
    if not stamp or time.time() - stamp > 1800:
        context.user_data.pop("pay_amount", None)
        context.user_data.pop("pay_wait_amount", None)
        context.user_data.pop("pay_amount_at", None)
        return
    uid = update.effective_user.id

    if waiting and msg.text:
        digits = re.sub(r"[^0-9]", "", msg.text)
        if not digits or len(digits) > 7:
            await msg.reply_text("Faqat raqam yozing, masalan: 3500")
            raise ApplicationHandlerStop
        amount = int(digits)
        if not payments.TOPUP_MIN <= amount <= payments.TOPUP_MAX:
            await msg.reply_text("Summa %s — %s so'm oralig'ida bo'lsin."
                                 % (_money(payments.TOPUP_MIN), _money(payments.TOPUP_MAX)))
            raise ApplicationHandlerStop
        context.user_data["pay_amount"] = amount
        context.user_data["pay_amount_at"] = time.time()
        context.user_data.pop("pay_wait_amount", None)
        await msg.reply_text(
            "%s\n\nChekni (skrinshot yoki PDF) shu chatga yuboring." % _card_text(amount),
            parse_mode=ParseMode.HTML)
        await _send_click_qr(msg)
        raise ApplicationHandlerStop

    file_id = kind = uniq = None
    if msg.photo:
        file_id, kind, uniq = msg.photo[-1].file_id, "photo", msg.photo[-1].file_unique_id
    elif msg.document:
        if msg.document.mime_type not in ("application/pdf", "image/jpeg", "image/png"):
            await msg.reply_text("Chek JPG, PNG yoki PDF bo‘lsin.")
            raise ApplicationHandlerStop
        file_id, kind, uniq = msg.document.file_id, "document", msg.document.file_unique_id
    if not file_id:
        await msg.reply_text("Chekni rasm yoki PDF fayl qilib yuboring.")
        raise ApplicationHandlerStop
    if not amount:
        await msg.reply_text("Avval summani tanlang: /balans → Hisobni to'ldirish")
        raise ApplicationHandlerStop
    try:
        tid = payments.create_topup(uid, amount, file_id, kind, uniq)
    except ValueError as exc:
        await msg.reply_text("⚠️ " + str(exc))
        raise ApplicationHandlerStop

    context.user_data.pop("pay_amount", None)
    context.user_data.pop("pay_wait_amount", None)
    context.user_data.pop("pay_amount_at", None)
    await msg.reply_text(
        "✅ <b>Chek qabul qilindi</b>\nSo'rov: #%d\nSumma: <b>%s so'm</b>\n\n"
        "Admin tekshirib tasdiqlaydi — tasdiqlangach xabar keladi."
        % (tid, _money(amount)), parse_mode=ParseMode.HTML)
    await _notify_admin_topup(context, update.effective_user, tid, amount, file_id, kind)
    try:
        import chekkanal
        asyncio.create_task(chekkanal.post(context.bot, uid, tid, amount, file_id, kind, "bot", update.effective_user))
    except Exception:  # noqa: BLE001
        log.warning("Chek kanalga yuborilmadi", exc_info=True)
    try:
        import chekoqish
        asyncio.create_task(chekoqish.review(context.bot, tid, uid, amount, file_id, kind, _admin_id()))
    except Exception:  # noqa: BLE001
        log.warning("Chekni avtomatik tekshirish ishga tushmadi", exc_info=True)
    raise ApplicationHandlerStop


async def pay_admin_decision(update, context):
    query = update.callback_query
    if update.effective_user.id != _admin_id():
        await _safe_answer(query, "Bu faqat admin uchun", show_alert=True)
        return MENU
    await _safe_answer(query)
    ok = query.data.startswith("pay:ok:")
    try:
        tid = int(query.data.rsplit(":", 1)[1])
    except ValueError:
        return MENU
    res = payments.decide_topup(tid, update.effective_user.id, ok)
    if res is None:
        await query.message.reply_text("ℹ️ #%d allaqachon ko'rilgan." % tid)
        return MENU
    if ok:
        try:
            import income
            asyncio.create_task(income.record_approved(context.bot, dict(res)))
        except Exception:  # noqa: BLE001
            log.exception("Daromadga qo'shilmadi")
        try:
            import referral
            asyncio.create_task(referral.paid(context.bot, res["user_id"]))
        except Exception:  # noqa: BLE001
            pass
        try:
            import aksiya
            asyncio.create_task(aksiya.applied(context.bot, res["user_id"], res["amount"]))
        except Exception:  # noqa: BLE001
            pass
    try:
        import chekkanal
        asyncio.create_task(chekkanal.mark(context.bot, tid, ok))
    except Exception:  # noqa: BLE001
        pass
    mark = "✅ Tasdiqlandi" if ok else "❌ Rad etildi"
    try:
        if query.message.caption is not None:
            await query.message.edit_caption(
                caption=(query.message.caption + "\n\n" + mark + " — #%d" % tid)[:1000])
        else:
            await query.message.edit_text((query.message.text or "") + "\n\n" + mark + " — #%d" % tid)
    except Exception:  # noqa: BLE001
        pass
    if ok:
        bal = payments.get_balance(res["user_id"])
        await context.bot.send_message(
            chat_id=res["user_id"],
            text=("✅ <b>To'lov tasdiqlandi</b>\nSumma: <b>%s so'm</b>\n"
                  "Balansingiz: <b>%s so'm</b>\n\nEndi ishni boshlashingiz mumkin."
                  % (_money(res["amount"]), _money(bal))),
            parse_mode=ParseMode.HTML)
    else:
        await context.bot.send_message(
            chat_id=res["user_id"],
            text=("❌ <b>To'lov rad etildi</b> (#%d)\nChek tasdiqlanmadi. "
                  "Savol bo'lsa adminga yozing." % tid),
            parse_mode=ParseMode.HTML)
    return MENU


async def balance_cmd(update, context):
    uid = update.effective_user.id
    arg = (context.args or [""])[0]
    if arg and uid == _admin_id():
        target = int(re.sub(r"[^0-9]", "", arg) or 0)
        if target:
            await update.message.reply_text(
                "Foydalanuvchi <code>%d</code> balansi: <b>%s so'm</b>"
                % (target, _money(payments.get_balance(target))),
                parse_mode=ParseMode.HTML)
            return MENU
    await update.message.reply_text(_balance_text(uid), reply_markup=_pay_kb(),
                                    parse_mode=ParseMode.HTML)
    return MENU


async def prices_cmd(update, context):
    await update.message.reply_text(payments.prices_html(), parse_mode=ParseMode.HTML)


async def tolovlar_cmd(update, context):
    if update.effective_user.id != _admin_id():
        return
    rows = payments.pending_topups(limit=10)
    if not rows:
        await update.message.reply_text("⏳ Kutilayotgan to'lov yo'q.")
        return
    for r in rows:
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Tasdiqlash", callback_data="pay:ok:%d" % r["id"]),
            InlineKeyboardButton("❌ Rad etish", callback_data="pay:no:%d" % r["id"]),
        ]])
        text = "#%d — ID <code>%d</code>, <b>%s so'm</b>" % (r["id"], r["user_id"], _money(r["amount"]))
        try:
            if r.get("file_kind") == "photo":
                await update.message.reply_photo(photo=r["file_id"], caption=text,
                                                 reply_markup=kb, parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_document(document=r["file_id"], caption=text,
                                                    reply_markup=kb, parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            await update.message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)


async def confirm_cmd(update, context):
    if update.effective_user.id != _admin_id():
        await update.message.reply_text("Bu buyruq faqat admin uchun.")
        return
    try:
        uid = int(context.args[0])
        tid = int(context.args[1]) if len(context.args) > 1 else None
    except (IndexError, ValueError):
        await update.message.reply_text("Format: /tasdiq USER_ID [CHEK_ID] yoki /rad USER_ID [CHEK_ID]")
        return
    rows = payments.pending_topups(uid)
    if tid is None:
        if len(rows) != 1:
            await update.message.reply_text("Bu ID uchun %d ta kutilayotgan chek bor. /tolovlar orqali CHEK_ID ni tanlang." % len(rows))
            return
        tid = rows[0]["id"]
    request = payments.get_topup(tid)
    if not request or request["user_id"] != uid:
        await update.message.reply_text("Chek ID va foydalanuvchi ID mos emas.")
        return
    approve = update.message.text.split()[0].split("@")[0] == "/tasdiq"
    row = payments.decide_topup(tid, _admin_id(), approve)
    if row is None:
        await update.message.reply_text("Chek avval ko‘rilgan yoki topilmadi.")
        return
    if approve:
        try:
            import income
            asyncio.create_task(income.record_approved(context.bot, dict(row)))
        except Exception:  # noqa: BLE001
            log.exception("Daromadga qo'shilmadi")
    await update.message.reply_text("✅ Tasdiqlandi." if approve else "❌ Rad etildi.")
    try:
        await context.bot.send_message(chat_id=uid, text=(
            "✅ To‘lov tasdiqlandi: %s so‘m. Balans: %s so‘m. /start bilan ishni boshlang."
            % (_money(row["amount"]), _money(payments.get_balance(uid)))) if approve else
            "❌ Chek rad etildi. Balansingiz o‘zgarmadi.")
    except Exception:
        log.warning("Foydalanuvchiga tasdiq xabari yuborilmadi")


async def unfinished_cmd(update, context):
    if update.effective_user.id != _admin_id():
        return
    rows = payments.held_orders()
    if not rows:
        await update.message.reply_text("Tugallanmagan buyurtma yo‘q.")
        return
    for r in rows:
        await update.message.reply_text("Buyurtma: %s\nID: %d, band: %s so‘m.\nServer uzilgan bo‘lsa, fayl yuborilganini tekshiring.\nQaytarish: /qaytar %s"
            % (r["id"], r["user_id"], _money(r["quantity"] * r["unit_price"]), r["id"]))


async def refund_cmd(update, context):
    if update.effective_user.id != _admin_id():
        return
    if not context.args:
        await update.message.reply_text("Format: /qaytar BUYURTMA_ID. Avval /buyurtmalar orqali tekshiring.")
        return
    oid = context.args[0]
    if oid in _ACTIVE_ORDERS:
        await update.message.reply_text("Bu buyurtma hozir ishlanmoqda. Tugashini kuting.")
        return
    amount = payments.settle(oid, 0)
    await update.message.reply_text("Qaytarildi: %s so‘m." % _money(amount))


async def plus_cmd(update, context):
    """/plus ID SUMMA - chekni ko'rmasdan balansga pul qo'shish; /minus ID SUMMA - xatoni to'g'rilash."""
    if update.effective_user.id != _admin_id():
        return
    command = update.message.text.split()[0].split("@")[0]
    try:
        uid = int(re.sub(r"[^0-9]", "", context.args[0]))
        amount = int(re.sub(r"[^0-9]", "", context.args[1]))
        if uid <= 0 or not 0 < amount <= 10_000_000:
            raise ValueError
    except (IndexError, ValueError):
        await update.message.reply_text(
            "Format: /plus USER_ID SUMMA yoki /minus USER_ID SUMMA\nMasalan: /plus 123456789 6000")
        return
    if command == "/minus":
        if not payments.take_balance(uid, amount, "admin:%d:minus" % update.effective_user.id):
            await update.message.reply_text("Balansda buncha pul yo'q. Hozir: %s so'm." % _money(payments.get_balance(uid)))
            return
        await update.message.reply_text("\u2796 %s so'm ayirildi. <code>%d</code> balansi: <b>%s so'm</b>"
                                        % (_money(amount), uid, _money(payments.get_balance(uid))),
                                        parse_mode=ParseMode.HTML)
        return
    payments.add_balance(uid, amount, "admin:%d:plus" % update.effective_user.id)
    await update.message.reply_text("\u2705 %s so'm qo'shildi. <code>%d</code> balansi: <b>%s so'm</b>"
                                    % (_money(amount), uid, _money(payments.get_balance(uid))),
                                    parse_mode=ParseMode.HTML)
    try:
        await context.bot.send_message(chat_id=uid, text=(
            "\u2705 Hisobingizga %s so'm qo'shildi. Balans: %s so'm. /start bilan ishni boshlang."
            % (_money(amount), _money(payments.get_balance(uid)))))
    except Exception:  # noqa: BLE001
        await update.message.reply_text("Eslatma: foydalanuvchiga xabar yuborilmadi (u botni boshlamagan bo'lishi mumkin).")


async def free_cmd(update, context):
    """/cheksiz ID - cheksiz qilish; /cheksiz_ochir ID - oddiy holatga; /cheksizlar - ro'yxat."""
    if update.effective_user.id != _admin_id():
        return
    command = update.message.text.split()[0].split("@")[0]
    if command == "/cheksizlar" or not context.args:
        ids = payments.list_free()
        text = ("\u267e Cheksiz foydalanuvchilar:\n" + "\n".join("<code>%d</code>" % i for i in ids)) if ids \
            else "Cheksiz ro'yxat bo'sh.\nQo'shish: /cheksiz USER_ID"
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)
        return
    try:
        uid = int(re.sub(r"[^0-9]", "", context.args[0]))
        if uid <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Format: /cheksiz USER_ID")
        return
    if command == "/cheksiz_ochir":
        done = payments.remove_free(uid)
        await update.message.reply_text("\u2705 <code>%d</code> oddiy holatga qaytarildi." % uid if done
                                        else "Bu ID cheksiz ro'yxatda yo'q (yoki UNLIMITED_IDS orqali berilgan).",
                                        parse_mode=ParseMode.HTML)
        return
    payments.add_free(uid)
    await update.message.reply_text("\u267e <code>%d</code> endi cheksiz: to'lov ham, kunlik limit ham yo'q." % uid,
                                    parse_mode=ParseMode.HTML)


async def pay_dispatch(update, context):
    try:
        if update.effective_chat.type != "private":
            await update.effective_message.reply_text("To‘lov uchun botning shaxsiy chatiga yozing.")
            return
        if update.callback_query:
            if re.match(r"^pay:(ok|no):", update.callback_query.data):
                await pay_admin_decision(update, context)
            else:
                await pay_callback(update, context)
        else:
            command = update.message.text.split()[0].split("@")[0]
            handlers = {"/balans": balance_cmd, "/narxlar": prices_cmd,
                        "/tolovlar": tolovlar_cmd, "/tasdiq": confirm_cmd,
                        "/rad": confirm_cmd, "/buyurtmalar": unfinished_cmd,
                        "/qaytar": refund_cmd,
                        "/plus": plus_cmd, "/minus": plus_cmd,
                        "/cheksiz": free_cmd, "/cheksiz_ochir": free_cmd,
                        "/cheksizlar": free_cmd}
            await handlers[command](update, context)
    finally:
        raise ApplicationHandlerStop


async def plan_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _first_time(query):
        return None  # shu bosish allaqachon qayta ishlangan (ikkinchi guruh chaqirig'i)
    log.info("plan_callback: data=%s state=%s", query.data, context.user_data.get("kind"))
    await _safe_answer(query)
    try:
        await query.edit_message_reply_markup(reply_markup=None)  # qayta bosib bo'lmasin
    except Exception:  # noqa: BLE001
        pass
    img_n = 0
    if query.data.startswith("img:"):
        try:
            val = int(query.data.split(":", 1)[1])
            img_n = -1 if val < 0 else max(0, min(val, 6))
        except ValueError:
            img_n = 0
    else:
        img_n = 4 if query.data.endswith("1") else 0
    use_images = img_n > 0
    if context.user_data.get("topics"):
        await _generate_batch(update, context, use_images, img_n, via_message=query.message)
        return MENU
    plan = context.user_data.get("plan")
    if not plan:
        try:
            await query.message.reply_text(
                "Reja topilmadi. /start bilan qaytadan boshlang."
            )
        except Exception:  # noqa: BLE001
            pass
        return MENU
    if context.user_data.get("kind") == "prezentatsiya":
        plan = [p for p in plan]
    await _generate(
        update, context, plan, use_images,
        via_message=query.message, img_target=img_n,
    )
    return MENU


async def plan_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if context.user_data.get("topics"):
        await update.message.reply_text("Rasm sonini yuqoridagi tugmalardan tanlang.")
        return PLAN
    plan = None
    if text.lower() not in ("/skip", "skip", "yo'q", "yoq", "-"):
        plan = [
            re.sub(r"^[\d\s.\-)]+", "", line).strip()
            for line in text.splitlines()
            if line.strip()
        ][:8]
        plan = [p for p in plan if len(p) > 2]
    if not plan:
        plan = context.user_data.get("plan")
    context.user_data["plan"] = plan
    if context.user_data.get("kind") == "prezentatsiya":
        await update.message.reply_text(
            "✅ Reja qabul qilindi.\n\nHar bir slaydga rasm avtomatik qo'shiladi.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Boshlash", callback_data="img:-1")]]),
            parse_mode=ParseMode.HTML,
        )
        return PLAN
    await update.message.reply_text(
        "✅ Reja qabul qilindi.\n\n<b>Nechta rasm qo'shamiz?</b> (1–6 yoki rasmsiz)",
        reply_markup=_img_keyboard(),
        parse_mode=ParseMode.HTML,
    )
    return PLAN


def _fit_pages(data, kind, lang, size, no_title):
    """Hujjatni aynan so'ralgan bet soniga moslaydi (kam bo'lsa - qo'shimcha matn yozdiradi)."""
    got, exact = pagefit.fit(data, size, no_title)
    for _ in range(3):
        if got >= size:
            break
        try:
            ai_engine.extend_document(data, kind=kind, lang=lang,
                                      subs_needed=max(3, (size - got) * 4), paras_each=3)
        except Exception:  # noqa: BLE001
            log.warning("Qo'shimcha matn yozilmadi", exc_info=True)
            break
        got, exact = pagefit.fit(data, size, no_title)
    log.info("Betlar: so'ralgan=%s, hisoblangan=%s", size, got)
    return got


def _row_file(r):
    """storage.user_works qatoridan fayl nomini topadi (ustun nomi har xil bo'lishi mumkin)."""
    try:
        keys = list(r.keys())
    except Exception:  # noqa: BLE001
        keys = list(r) if isinstance(r, dict) else []
    for k in keys:
        if k.lower() in ("fname", "filename", "file_name", "file", "path"):
            v = r[k]
            if v:
                return os.path.basename(str(v))
    return ""


def _my_works_view(uid, user_data):
    """(matn, tugmalar): so'nggi ishlar ro'yxati + yuklab olish tugmalari."""
    rows = storage.user_works(uid)
    if not rows:
        return "Siz hali ish yaratmagansiz.", None
    lines = ["<b>So'nggi ishlaringiz:</b>", ""]
    names, btns = [], []
    saved = []
    try:
        import myfiles as _mf
        if _mf.enabled():
            saved = [dict(x) for x in (_mf.list_files(uid) or [])]
    except Exception:  # noqa: BLE001
        saved = []
    nb = 0
    for r in rows:
        fn = _row_file(r)
        mark = ""
        if fn and os.path.exists(os.path.join(config.OUT_DIR, fn)) and len(names) < 10:
            names.append(fn)
            nb += 1
            mark = " 📥<b>%d</b>" % nb
            btns.append(InlineKeyboardButton("📥 %d" % nb, callback_data="mw:%d" % (len(names) - 1)))
        elif saved and nb < 10:
            # Serverda fayl o'chgan bo'lsa — doimiy saqlangan nusxadan topamiz (vaqti eng yaqini)
            try:
                import datetime as _dt
                t0 = _dt.datetime.fromisoformat(str(r["created_at"]).replace("Z", "+00:00")).timestamp()
                best = min(saved, key=lambda x: abs(float(x.get("ts") or 0) - t0))
                if abs(float(best.get("ts") or 0) - t0) <= 3 * 3600:
                    saved.remove(best)
                    nb += 1
                    mark = " 📥<b>%d</b>" % nb
                    btns.append(InlineKeyboardButton("📥 %d" % nb, callback_data="mf:g:%s" % best["id"]))
            except Exception:  # noqa: BLE001
                pass
        lines.append(f"• {KIND_TITLES.get(r['kind'], r['kind'])} — {r['topic']} <i>({r['created_at'][:10]})</i>{mark}")
    user_data["mw_files"] = names
    kb = []
    for i in range(0, len(btns), 5):
        kb.append(btns[i:i + 5])
    if names:
        lines += ["", "📥 belgili ishlarni pastdagi raqam tugmasi bilan qayta yuklab olasiz."]
    kb.append([InlineKeyboardButton("📦 Barcha saqlangan fayllarim", callback_data="mf:p:0")])
    lines += ["", "ℹ️ Endi tayyor bo'lgan har bir ish «📦 Buyurtmalarim» da doimiy saqlanadi va yuklab olinadi. "
                  "Eski ishlar serverda saqlanmagan bo'lishi mumkin — kerak bo'lsa qayta buyurtma bering."]
    return "\n".join(lines), InlineKeyboardMarkup(kb)


async def my_work_cb(update, context):
    q = update.callback_query
    try:
        await q.answer()
    except Exception:  # noqa: BLE001
        pass
    names = context.user_data.get("mw_files") or []
    try:
        fn = names[int(q.data.split(":")[1])]
    except Exception:  # noqa: BLE001
        await q.message.reply_text("Ro'yxat eskirgan. «📁 Mening ishlarim» ni qayta oching.")
        raise ApplicationHandlerStop
    path = os.path.join(config.OUT_DIR, fn)
    if not os.path.exists(path):
        await q.message.reply_text("Bu fayl serverdan o'chirilgan. Iltimos, ishni qayta buyurtma bering.")
    else:
        try:
            with open(path, "rb") as fh:
                await context.bot.send_document(update.effective_chat.id, fh, filename=fn)
        except Exception:  # noqa: BLE001
            log.warning("Ishni qayta yuborib bo'lmadi", exc_info=True)
            await q.message.reply_text("❌ Faylni yuborib bo'lmadi.")
    raise ApplicationHandlerStop



def _save_file(data, kind):
    """Tayyor tuzilmadan .docx yoki .pptx yaratadi."""
    if kind == "prezentatsiya":
        return create_presentation(data, config.OUT_DIR, stamp=data.get("stamp", ""), theme=data.get("theme"))
    try:
        import imageguard
        k, d = imageguard.clean_doc_images(data, strict=False)
        if d:
            log.info("Hujjat rasmlari: %d ta qoldi, %d ta olib tashlandi (takror/mos emas)", k, d)
    except Exception:  # noqa: BLE001
        log.warning("Rasm tekshiruvi ishlamadi", exc_info=True)
    path = create_document(data, config.OUT_DIR)
    try:
        import docfix
        docfix.fix_file(path)        # mundarija/reja shakli, rus/ingliz ishlarda qolgan o'zbekcha so'zlar
    except Exception:  # noqa: BLE001
        log.warning("docfix ulanmadi", exc_info=True)
    return path


def _count_words(data):
    """Hujjat/slayd hajmini so'z bilan hisoblaydi."""
    words = data.get("words")
    if words:
        return words
    total = 0
    for ch in data.get("chapters") or []:
        for sub in ch.get("subs") or []:
            for par in sub.get("paras") or []:
                total += len(str(par).split())
    for s in data.get("slides") or []:
        for bullet in s.get("bullets") or []:
            total += len(str(bullet).split())
    return total


async def _heartbeat(status, started, stop_evt):
    """Har 12 soniyada holat matnini yangilaydi - bot tirik ekanini ko'rsatadi."""
    while True:
        try:
            await asyncio.wait_for(stop_evt.wait(), timeout=12)
            return
        except asyncio.TimeoutError:
            pass
        except Exception:  # noqa: BLE001
            return

        snap = ai_engine.progress_snapshot()
        elapsed = int(time.time() - started)
        stage = snap.get("stage") or "ishlanmoqda"
        done = int(snap.get("done") or 0)
        total = int(snap.get("total") or 0)
        if total:
            stage = f"{stage} ({done}/{total})"
        text = (
            f"\u23f3 {elapsed} soniya...\n"
            f"{stage}\n\n"
            "Bot ishlayapti, iltimos kuting.\n"
            "Fayl tayyor bo'lishi bilan yuboriladi."
        )
        try:
            await status.edit_text(text)
        except Exception:  # noqa: BLE001
            pass


_BUSY = {}  # user_id -> boshlangan vaqt (bir foydalanuvchi bir vaqtda bitta ish)


async def _generate_inner(update, context, plan, use_images, via_message=None, img_target=None, **kwargs):
    source_text = (context.user_data.get("source") or "")[:8000]
    user = update.effective_user
    kind = context.user_data.get("kind", "referat")
    topic = context.user_data.get("topic", "Mavzu")
    info = context.user_data.get("info", {})
    size = context.user_data.get("size", 10)

    used_today = storage.today_count(user.id)
    if not _is_free(user.id) and kind not in payments.PAID_KINDS and used_today >= config.DAILY_LIMIT:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"Bugungi bepul limit tugadi ({config.DAILY_LIMIT} ta).\nErtaga yana urinib ko'ring \U0001f64f",
            reply_markup=main_menu(),
        )
        return

    _t0 = _BUSY.get(user.id)
    if _t0 and time.time() - _t0 < 400:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="\u23f3 Oldingi ishingiz hali tayyorlanmoqda. Tugashini kuting.",
        )
        return
    _BUSY[user.id] = time.time()

    status = await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text=(
            "\u23f3 Matn bo'lim-bo'lim yozilmoqda va rasmlar qidirilmoqda...\n"
            "1-3 daqiqa olishi mumkin. Kuting, iltimos."
        ),
    )

    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_%d" % (user.id % 100000)
    lang = context.user_data.get("work_lang") or storage.get_lang(update.effective_user.id)
    _script = lang if lang in ("uzc", "uzn") else None
    if _script:
        lang = "uz"          # matn amaldagi lotinda yoziladi, so'ng aniq qoidalar bilan o'giriladi
    path = None
    started = time.time()
    stop_evt = asyncio.Event()
    ai_engine.progress_new()  # shu so'rov uchun alohida jarayon/byudjet (vazifalardan oldin)
    hb = asyncio.create_task(_heartbeat(status, started, stop_evt))

    try:
        ai_engine.progress_reset("reja va bo'limlar tuzilmoqda")
        is_doc = kind != "prezentatsiya"
        no_title = bool((info or {}).get("no_title"))
        img_want = int(img_target or 0)
        img_want = 6 if img_want < 0 else min(img_want, 6)
        ai_engine.set_doc_hint(no_title=no_title, img_n=img_want if is_doc else 0)
        try:
            # Rasmlarni pastda o'zimiz (takrorlanmaydigan qilib) qo'shamiz: shuning uchun bu yerda rasm so'ralmaydi
            data, mode, note = await asyncio.wait_for(
                asyncio.to_thread(
                    workflow.build_work, kind, topic, info, size, plan, False, stamp, False, lang, 0, source_text
                ),
                timeout=max(int(config.GENERATE_TIMEOUT), 240),
            )
        except asyncio.TimeoutError:
            ai_engine.cancel_current()
            raise ai_engine.AIError("Tizim vaqtida javob bermadi. Qaytadan urinib ko'ring.")
        if mode != "ai":
            raise ai_engine.AIError("Tizim hozir band. Qaytadan urinib ko'ring. [%s]" % (str(note or "")[:300]))

        data["kind"] = kind
        if is_doc:
            if img_want > 0:
                ai_engine.progress_reset("rasmlar tanlanmoqda")
                try:
                    await asyncio.wait_for(
                        asyncio.to_thread(slide_images.fill_doc_images, data, config.IMG_DIR, stamp, img_want),
                        timeout=75,
                    )
                except Exception:  # noqa: BLE001
                    log.warning("Hujjat rasmlarini qo'shib bo'lmadi", exc_info=True)
                try:
                    import imageguard
                    _n = await asyncio.wait_for(
                        asyncio.to_thread(imageguard.ensure_doc_images, data, img_want, config.IMG_DIR, stamp), timeout=170)
                    log.info("Hujjatda rasmlar: %s ta", _n)
                except Exception:  # noqa: BLE001
                    log.warning("Rasmlarni tekshirib/to'ldirib bo'lmadi", exc_info=True)
            ai_engine.progress_reset("betlar soni moslanmoqda")
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(_fit_pages, data, kind, lang, size, no_title), timeout=100
                )
            except Exception:  # noqa: BLE001
                log.warning("Betlar sonini moslab bo'lmadi", exc_info=True)

        if kind == "prezentatsiya":
            data["theme"] = context.user_data.get("theme") or make_pptx.DEFAULT_THEME
            want = img_want
            if want > 0:
                ai_engine.progress_reset("rasmlar tanlanmoqda")
                try:
                    ph = await asyncio.wait_for(
                        asyncio.to_thread(slide_photos.fill_all, data, config.IMG_DIR, stamp),
                        timeout=max(int(os.environ.get("IMAGE_TOTAL_BUDGET") or 170), 60) + 40,
                    )
                    log.info("Slayd rasmlari: %s", ph)
                except Exception:  # noqa: BLE001
                    log.warning("Slayd rasmlarini qo'shib bo'lmadi", exc_info=True)
        path = await asyncio.wait_for(
            asyncio.to_thread(_save_file, data, kind), timeout=90
        )
        _tt = (info or {}).get("titul")
        if _tt:
            try:
                path = await asyncio.wait_for(asyncio.to_thread(_apply_titul, path, kind, _tt, topic), timeout=60)
            except Exception:  # noqa: BLE001
                log.warning("Titul varaqni qo'shib bo'lmadi", exc_info=True)
        if _script:
            await asyncio.to_thread(uzscript.convert_file, path, _script)

        img_count = sum(
            1 for ch in data.get("chapters", []) for s in ch.get("subs", []) if s.get("image")
        ) or sum(1 for s in data.get("slides", []) if s.get("image"))

        img_note = ""
        if img_count == 0 and data.get("images_planned"):
            img_note = (
                "\n\u26a0\ufe0f Rasmlar topilmadi (internet yoki Wikimedia ochilmadi).\n"
                "Mos rasm topilmasa, noto‘g‘ri rasm qo‘yilmaydi.\n"
            )

        img_line = (f"\U0001f5bc Rasmlar: {img_count} ta\n" if img_count else "")
        try:
            if _is_free(update.effective_user.id) and kind != "prezentatsiya":
                import imageguard
                img_line += "🔧 rasm diagnostikasi: %s\n" % (json.dumps(imageguard.LAST, ensure_ascii=False)[:400] if imageguard.LAST else "ensure_doc_images chaqirilmadi (yangi bot.py yuklanmagan?)")
        except Exception:  # noqa: BLE001
            pass
        lang_name = {"uzc": "Ўзбекча (кирилл)", "uzn": "Yangi alifbo (Ö Ğ Ş Ç)"}.get(_script) or i18n.LANG_NAMES.get(data.get('lang', 'uz'), "O'zbekcha")
        caption = (
            "\u2705 <b>Tayyor!</b>\n\n"
            f"\U0001f4cc Mavzu: {topic}\n"
            f"\U0001f4e6 Tur: {KIND_TITLES.get(kind, kind)}\n"
            f"\U0001f310 Til: {lang_name}\n"
            f"{img_line}"
            f"{img_note}\n"
            "Faylni ochib, o'z ma'lumotlaringiz bilan to'ldirishingiz mumkin.\n"
            "\U0001f4a1 Word'da mundarija uchun F9 ni bosing.\n\n"
            f"Bugun yaratilgan ishlar: {used_today + 1}"
        )

        with open(path, "rb") as f:
            await context.bot.send_document(
                chat_id=update.effective_chat.id,
                document=InputFile(f, filename=os.path.basename(path)),
                caption=caption,
                parse_mode=ParseMode.HTML,
            )

        _DELIVERED[user.id] = 1
        storage.log_work(user.id, kind, topic, os.path.basename(path))
        await status.delete()

        if mode != "ai":
            warn = (
                "\u26a0\ufe0f <b>Diqqat:</b> tizim hozir band, shuning uchun matn standart "
                "shablon asosida tayyorlandi. Mazmuni umumiyroq bo'ladi.\n"
                "Aniqroq natija uchun birozdan keyin qayta urinib ko'ring."
            )
            if _is_free(update.effective_user.id) and note:
                warn += f"\n\n<i>Sabab (admin uchun): {html.escape(_noai(note)[:250])}</i>"
            await context.bot.send_message(
                chat_id=update.effective_chat.id, text=warn, parse_mode=ParseMode.HTML
            )

    except asyncio.TimeoutError:
        log.exception("Fayl saqlash vaqti tugadi")
        try:
            await status.edit_text(
                "Faylni saqlash cho'zilib ketdi \U0001f614\n"
                "Qaytadan urinib ko'ring yoki /cancel bilan boshidan boshlang."
            )
        except Exception:  # noqa: BLE001
            pass
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("Fayl yaratishda xatolik: %s", exc)
        try:
            err_txt = (
                "Xatolik yuz berdi \U0001f614\n"
                "Iltimos, qaytadan urinib ko'ring yoki /cancel bilan boshidan boshlang."
            )
            if _is_free(user.id):
                err_txt += "\n\n<b>Sabab (admin uchun):</b>\n<code>%s</code>" % html.escape(
                    _noai("%s: %s" % (exc.__class__.__name__, exc))[:350])
            await status.edit_text(err_txt, parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            pass
        return
    finally:
        _BUSY.pop(user.id, None)
        stop_evt.set()
        hb.cancel()
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
        await asyncio.to_thread(workflow.cleanup_images, stamp)
        try:
            import glob as _glob
            for _f in _glob.glob(os.path.join(config.IMG_DIR, "%s_s*.jpg" % stamp)):
                os.remove(_f)
        except OSError:
            pass

    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="Yana biror ish kerakmi? Pastdagi tugmalardan tanlang.",
        reply_markup=bottom_menu(),
    )
    context.user_data.clear()


def _noai(text):
    """Foydalanuvchiga ko'rinadigan matnlardan 'AI' so'zini olib tashlaydi."""
    text = re.sub(r"\bAI\b", "Tizim", str(text))
    return re.sub(r"(?i)\b(gemini|openai|openrouter|claude|anthropic)\b", "xizmat", text)


def _batch_err(exc):
    text = _noai(str(exc).strip() or exc.__class__.__name__)
    return text[:90]


_PAY_BUSY = set()
_ACTIVE_ORDERS = set()


async def _paid_run(update, context, count, action):
    uid = update.effective_user.id
    if uid in _PAY_BUSY:
        await context.bot.send_message(chat_id=update.effective_chat.id,
            text="⏳ Oldingi ishingiz tayyorlanmoqda. Tugashini kuting.")
        return False
    _PAY_BUSY.add(uid)
    order = None
    price = 0
    _DELIVERED[uid] = 0
    try:
        try:
            price = _unit_price(context)
        except (TypeError, ValueError):
            await context.bot.send_message(chat_id=update.effective_chat.id,
                text="Pullik ish uchun 10–30 bet/slayd tanlang. /start")
            return False
        order = _reserve(update.effective_user, context, count)
        if order is None:
            await _not_enough(context, update.effective_chat.id, uid, price * count)
            return False
        if order:
            _ACTIVE_ORDERS.add(order)
        return await action()
    finally:
        delivered = int(_DELIVERED.pop(uid, 0))
        _PAY_BUSY.discard(uid)
        _BUSY.pop(uid, None)
        if order:
            _ACTIVE_ORDERS.discard(order)
            returned = payments.settle(order, delivered)
            try:
                await context.bot.send_message(chat_id=update.effective_chat.id,
                    text="💳 Hisob: %s so‘m. Qaytarildi: %s so‘m. Balans: %s so‘m."
                    % (_money(delivered * price), _money(returned), _money(payments.get_balance(uid))))
            except Exception:
                log.warning("Balans xabari yuborilmadi")
            if delivered > 0:
                try:
                    import rating
                    asyncio.create_task(rating.prompt(context.bot, update.effective_chat.id, context.user_data.get("kind") or "ish"))
                except Exception:  # noqa: BLE001
                    pass
            if delivered > 0 and context.user_data.get("kind") == "mustaqil" and context.user_data.get("topic"):
                try:
                    context.application.bot_data.setdefault("bundle", {})[uid] = (str(context.user_data["topic"])[:120], time.time())
                    await context.bot.send_message(
                        chat_id=update.effective_chat.id,
                        text="🎁 <b>Shu mavzuga slayd ham kerakmi?</b>\nMustaqil ish olganlarga prezentatsiya <b>%d%% arzon</b> (%d soat ichida)." % (BUNDLE_PCT, BUNDLE_HOURS),
                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📊 Arzon narxda slayd olish", callback_data="kind:prezentatsiya:b")]]),
                        parse_mode=ParseMode.HTML)
                except Exception:  # noqa: BLE001
                    log.warning("Bundle taklifi yuborilmadi", exc_info=True)


async def _generate(update, context, plan, use_images, via_message=None, img_target=None, **kwargs):
    return await _paid_run(update, context, 1, lambda: _generate_inner(
        update, context, plan, use_images, via_message=via_message,
        img_target=img_target, **kwargs))


async def _send_doc_retry(bot, chat_id, path, caption):
    """Faylni yuboradi; Telegram «ko'p yuborildi» (RetryAfter) desa kutib qayta urinadi."""
    from telegram.error import RetryAfter
    for attempt in range(4):
        try:
            with open(path, "rb") as f:
                await bot.send_document(chat_id=chat_id, document=InputFile(f, filename=os.path.basename(path)),
                                        caption=caption, read_timeout=120, write_timeout=300)
            return True
        except RetryAfter as exc:
            await asyncio.sleep(float(getattr(exc, "retry_after", 3)) + 1)
        except Exception:  # noqa: BLE001
            log.warning("Fayl yuborilmadi (%d-urinish)", attempt + 1, exc_info=True)
            await asyncio.sleep(2)
    return False


async def _generate_batch_inner(update, context, use_images, img_n, via_message=None):
    """Bir nechta mavzu: parallel tayyorlaydi va hammasini bitta ZIP qilib yuboradi."""
    user = update.effective_user
    chat_id = update.effective_chat.id
    kind = context.user_data.get("kind", "mustaqil")
    topics = list(context.user_data.get("topics") or [])
    info = dict(context.user_data.get("info") or {})
    size = int(context.user_data.get("size") or 10)
    lang = context.user_data.get("work_lang") or storage.get_lang(user.id)
    _script = lang if lang in ("uzc", "uzn") else None
    if _script:
        lang = "uz"
    is_admin = _is_free(user.id)
    daily = int(config.DAILY_LIMIT)
    used_today = storage.today_count(user.id)

    if not is_admin and kind not in payments.PAID_KINDS:
        left = max(0, daily - used_today)
        if left <= 0:
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"Bugungi bepul limit tugadi ({daily} ta).\nErtaga yana urinib ko'ring \U0001f64f",
                reply_markup=main_menu(),
            )
            return
        if len(topics) > left:
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"\u2139\ufe0f Bugungi limitdan {left} ta ish qoldi, shuning uchun birinchi {left} ta mavzu tayyorlanadi.",
            )
            topics = topics[:left]

    _t0 = _BUSY.get(user.id)
    if _t0 and time.time() - _t0 < 400:
        await context.bot.send_message(
            chat_id=chat_id, text="\u23f3 Oldingi ishingiz hali tayyorlanmoqda. Tugashini kuting."
        )
        return
    _BUSY[user.id] = time.time() + 600   # ommaviy ish uzoqroq davom etadi

    n = len(topics)
    label = KIND_TITLES.get(kind, kind)
    mode_sep = (context.user_data.get("batch_mode") or ("sep" if n <= 5 else "zip")) == "sep"
    _where = ("Har bir ish tayyor bo'lishi bilan alohida fayl bo'lib yuboriladi."
              if mode_sep else "Hammasi tayyor bo'lgach bitta ZIP fayl bo'lib yuboriladi.")
    status = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"\u23f3 <b>{n} ta ish tayyorlanmoqda...</b>\n"
            f"{_where} (taxminan 2-8 daqiqa)"
        ),
        parse_mode=ParseMode.HTML,
    )
    _themes = []
    if kind == "prezentatsiya":
        _keys = list(make_pptx.THEMES.keys())
        _first = context.user_data.get("theme") if context.user_data.get("theme") in _keys else (_keys[0] if _keys else None)
        _rest = [k for k in _keys if k != _first]
        random.shuffle(_rest)
        _cycle = ([_first] if _first else []) + _rest
        _themes = [_cycle[i % len(_cycle)] for i in range(n)] if _cycle else []

    base_stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_%d" % (user.id % 100000)
    stamps = [f"{base_stamp}_{i + 1:02d}" for i in range(n)]
    doc_timeout = int(getattr(config, "BATCH_DOC_TIMEOUT", 360))
    parallel = int(getattr(config, "BATCH_PARALLEL", 10))
    results = []
    zips = []

    async def make_one(i, topic):
        ai_engine.progress_new()
        # matn uchun byudjet (navbat kutish vaqtini ham o'z ichiga oladi); rasm va saqlashga zaxira qoladi
        ai_engine.set_budget(max(60, doc_timeout - 90))
        try:
            data, mode, note = await asyncio.to_thread(
                workflow.build_work, kind, topic, dict(info), size, None, use_images,
                stamps[i], False, lang, img_n, "", False,
            )
            if mode != "ai":
                raise ai_engine.AIError("Tizim hozir band. Qaytadan urinib ko'ring. [%s]" % (str(note or "")[:300]))
            if use_images and kind != "prezentatsiya":
                try:
                    import imageguard
                    await asyncio.wait_for(asyncio.to_thread(
                        imageguard.ensure_doc_images, data, img_n, config.IMG_DIR, stamps[i]), timeout=80)
                except Exception:  # noqa: BLE001
                    log.warning("Ommaviy: rasmlarni to'ldirib bo'lmadi", exc_info=True)
            if kind == "prezentatsiya":
                if _themes:
                    data["theme"] = _themes[i]
                if use_images:
                    try:
                        await asyncio.wait_for(asyncio.to_thread(
                            slide_photos.fill_all, data, config.IMG_DIR, stamps[i]), timeout=150)
                    except Exception:  # noqa: BLE001
                        log.warning("Ommaviy: slayd rasmlari qo'shilmadi", exc_info=True)
            path = await asyncio.wait_for(asyncio.to_thread(_save_file, data, kind), timeout=90)
            _tt = (info or {}).get("titul")
            if _tt:
                try:
                    path = await asyncio.wait_for(asyncio.to_thread(_apply_titul, path, kind, _tt, topic), timeout=60)
                except Exception:  # noqa: BLE001
                    log.warning("Ommaviy: titulni qo'shib bo'lmadi", exc_info=True)
            if _script:
                await asyncio.to_thread(uzscript.convert_file, path, _script)
            if mode_sep:
                sent = await _send_doc_retry(
                    context.bot, chat_id, path,
                    "\u2705 %d/%d \u2014 %s" % (i + 1, n, topic[:150]))
                if not sent:
                    return {"ok": False, "error": "Faylni yuborib bo'lmadi. Qayta urinib ko'ring."}
                _DELIVERED[user.id] = min(n, _DELIVERED.get(user.id, 0) + 1)
                return {"ok": True, "path": path, "sent": True}
            return {"ok": True, "path": path}
        except asyncio.CancelledError:
            ai_engine.cancel_current()
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Ommaviy: %d-mavzu bajarilmadi: %s", i + 1, exc)
            return {"ok": False, "error": _batch_err(exc)}

    async def on_update(s):
        try:
            await status.edit_text(
                f"\u23f3 <b>{s['total']} ta ish tayyorlanmoqda</b>\n"
                f"\u2705 tayyor: {s['ok']}   \U0001f504 yozilmoqda: {s['run']}   "
                f"\u23f8 navbatda: {s['wait']}   \u274c xato: {s['fail']}\n"
                f"\U0001f552 {batch.fmt_elapsed(s['elapsed'])}\n\n"
                + ("<i>Har biri tayyor bo'lishi bilan yuboriladi.</i>" if mode_sep else "<i>Hammasi tugagach bitta ZIP fayl yuboriladi.</i>"),
                parse_mode=ParseMode.HTML,
            )
        except Exception:  # noqa: BLE001
            pass

    try:
        results, snap = await batch.run_batch(
            topics, make_one, max_parallel=parallel, doc_timeout=doc_timeout, on_update=on_update
        )
        ok_items = [(i, r) for i, r in enumerate(results) if r and r.get("ok")]

        if ok_items and mode_sep:
            for i, r in ok_items:
                storage.log_work(user.id, kind, topics[i], os.path.basename(r["path"]))
        if ok_items and not mode_sep:
            files = [
                (f"{i + 1:02d}_{batch.safe_name(topics[i])}{os.path.splitext(r['path'])[1]}", r["path"])
                for i, r in ok_items
            ]
            zip_base = f"{batch.safe_name(label)}_{len(ok_items)}ta_{base_stamp}"
            zips = await asyncio.to_thread(batch.make_zip_parts, files, zip_base, config.OUT_DIR)
            for k, zp in enumerate(zips, start=1):
                with zipfile.ZipFile(zp) as sent_zip:
                    delivered_in_part = sum(not item.is_dir() for item in sent_zip.infolist())
                part = f" ({k}/{len(zips)}-qism)" if len(zips) > 1 else ""
                caption = (
                    f"\u2705 <b>Tayyor!</b> {len(ok_items)} ta ish ZIP ichida{part}.\n"
                    f"\U0001f4e6 Tur: {label}\n"
                    f"\U0001f4c4 Hajm: taxminan {size} bet\n\n"
                    "\U0001f4a1 Word'da mundarijani yangilash uchun F9 ni bosing."
                )
                with open(zp, "rb") as f:
                    await context.bot.send_document(
                        chat_id=chat_id,
                        document=InputFile(f, filename=os.path.basename(zp)),
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                        read_timeout=120,
                        write_timeout=300,
                    )
                _DELIVERED[user.id] = min(len(ok_items), _DELIVERED.get(user.id, 0) + delivered_in_part)
            for i, r in ok_items:
                storage.log_work(user.id, kind, topics[i], os.path.basename(r["path"]))

        lines = []
        for i, t in enumerate(topics):
            r = results[i] if i < len(results) else None
            short = html.escape(t if len(t) <= 60 else t[:57] + "...", quote=False)
            if r and r.get("ok"):
                lines.append(f"{i + 1}. \u2705 {short}")
            else:
                why = html.escape((r or {}).get("error") or "bajarilmadi", quote=False)
                lines.append(f"{i + 1}. \u274c {short} \u2014 <i>{why}</i>")
        summary = f"\U0001f4cb <b>Natija: {len(ok_items)} / {n}</b>\n" + "\n".join(lines)
        if len(ok_items) < n:
            summary += (
                "\n\n\u274c belgilangan mavzularni yangi xabar qilib qayta yuboring. "
                "Birozdan keyin qayta urinib ko'ring."
            )
        if not is_admin:
            summary += f"\n\nBugun yaratilgan ishlar: {used_today + len(ok_items)}/{daily}"
        try:
            await status.delete()
        except Exception:  # noqa: BLE001
            pass
        await context.bot.send_message(chat_id=chat_id, text=summary[:4000], parse_mode=ParseMode.HTML)
    except Exception as exc:  # noqa: BLE001
        log.exception("Ommaviy ish xatosi: %s", exc)
        try:
            await status.edit_text(
                "Xatolik yuz berdi \U0001f614\nQaytadan urinib ko'ring yoki /cancel bilan boshidan boshlang."
            )
        except Exception:  # noqa: BLE001
            pass
        return
    finally:
        _BUSY.pop(user.id, None)
        for r in results:
            p = (r or {}).get("path")
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        for zp in zips:
            try:
                os.remove(zp)
            except OSError:
                pass
        for st in stamps:
            await asyncio.to_thread(workflow.cleanup_images, st)

    await context.bot.send_message(
        chat_id=chat_id,
        text="Yana biror ish kerakmi? Pastdagi tugmalardan tanlang.",
        reply_markup=bottom_menu(),
    )
    context.user_data.clear()


async def _generate_batch(update, context, use_images, img_n, via_message=None):
    count = len(context.user_data.get("topics") or [])
    if not count:
        return False
    return await _paid_run(update, context, count, lambda: _generate_batch_inner(
        update, context, use_images, img_n, via_message=via_message))


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text(
        "Bekor qilindi. Pastdagi tugmalardan birini tanlang.",
        reply_markup=bottom_menu(),
    )
    return MENU


_GUIDE_FILE_ID = {}
_GUIDE_INFO = {
    "talaba": ("🎓 <b>Talaba uchun qo'llanma</b>\n1️⃣ Balansni to'ldiring\n2️⃣ Prezentatsiya yoki mustaqil ishni tanlang\n3️⃣ Mavzuni yozing\n4️⃣ Tayyor faylni oling"),
    "maktab": ("🎒 <b>Maktab o'quvchisi uchun qo'llanma</b>\n1️⃣ Balansni to'ldiring\n2️⃣ Mavzu testi yoki boshqa xizmatni tanlang\n3️⃣ Sinf, fan va mavzuni belgilang\n4️⃣ Tayyor faylni oling"),
    "oqituvchi": ("👩‍🏫 <b>O'qituvchi uchun qo'llanma</b>\n1️⃣ Balansni to'ldiring\n2️⃣ «O'qituvchilar» bo'limidan hujjatni tanlang\n3️⃣ Sinf, fan va mavzuni belgilang\n4️⃣ Tayyor faylni oling"),
}


async def _send_one_guide(message, role):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "guide_%s.mp4" % role)
    caption = _GUIDE_INFO[role]
    if _GUIDE_FILE_ID.get(role):
        await message.reply_video(_GUIDE_FILE_ID[role], caption=caption, parse_mode=ParseMode.HTML, supports_streaming=True)
        return True
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        sent = await message.reply_video(f, caption=caption, parse_mode=ParseMode.HTML, supports_streaming=True,
                                         width=540, height=1108)
    try:
        _GUIDE_FILE_ID[role] = sent.video.file_id
    except Exception:  # noqa: BLE001
        pass
    return True


async def _send_guide(message):
    """Rolga mos video qo'llanma (web/guide_<rol>.mp4). Admin uchalasini ko'radi. Faqat foydalanuvchi so'raganda yuboriladi."""
    role = _cur_role()
    roles_to_send = ["talaba", "maktab", "oqituvchi"] if (role is None and _viewer_is_admin()) else [role or "talaba"]
    try:
        ok = False
        for r in roles_to_send:
            ok = await _send_one_guide(message, r) or ok
        if not ok:
            await message.reply_text("Video qo'llanma hozircha tayyor emas. Savolingiz bo'lsa «✍️ Talab va takliflar» orqali yozing.")
    except Exception:  # noqa: BLE001
        log.exception("Video qo'llanmani yuborib bo'lmadi")
        await message.reply_text("Videoni yuborib bo'lmadi. Keyinroq urinib ko'ring.")


async def guide_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _send_guide(update.message)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    mode = "🤖 Tizim: faol" if ai_available() else "📦 oflayn rejim"
    await update.message.reply_text(
        "<b>Buyruqlar</b>\n\n"
        "/start — asosiy menyu\n"
        "/qollanma — video qo'llanma\n"
        "/cancel — jarayonni bekor qilish\n"
        "/stats — bot statistikasi (faqat admin)\n"
        "/hisobot — PDF hisobot (faqat admin)\n"
        "/myid — sizning Telegram ID\n"
        "\n"
        f"Holat: {mode}",
        parse_mode=ParseMode.HTML,
    )


def _where():
    """Bot qayerda ishlayotganini ko'rsatadi (Railway yoki kompyuter)."""
    import socket
    if os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_SERVICE_NAME") or os.getenv("RAILWAY_PROJECT_ID"):
        return "Railway (server)"
    return "kompyuter (%s)" % socket.gethostname()


async def ai_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Tashqi xizmat ulanishini batafsil tekshirish (faqat admin)."""
    if update.effective_user.id != _admin_id():
        return
    msg = await update.message.reply_text("🔌 Xizmat ulanishi tekshirilmoqda... (5-20 soniya)")
    ok, text = await asyncio.to_thread(test_connection)
    info = status_info()
    icon = "✅" if ok else "❌"

    lines = [
        f"{icon} <b>Xizmat holati:</b> {_noai(text)}",
        "",
        f"🔑 Kalit: <code>{info['key']}</code>",
        f"🤖 Model: <code>{info['model']}</code>",
        f"📡 So'rovlar (shu ishga tushishda): {info['calls']}",
    ]
    lines.append(f"📍 Joy: {_where()}")
    lines.append("🧠 Claude kaliti: " + ("BOR" if getattr(config, "ANTHROPIC_API_KEY", "") else "YO'Q (kod yangilanmagan yoki o'zgaruvchi kiritilmagan)"))
    if info["last_ok"]:
        lines.append(f"🕒 Oxirgi muvaffaqiyatli so'rov: {info['last_ok']}")

    if not ok:
        err = info["last_error"] or last_error()
        if err:
            lines.append(f"\n⚠️ <i>Sabab: {err[:200]}</i>")
        lines.append(
            "\n<b>Nima qilish kerak:</b>\n"
            "1) Railway -> Variables (yoki keys.txt) da <code>ANTHROPIC_API_KEY</code> borligini tekshiring\n"
            "2) console.anthropic.com da kalit va balansni tekshiring\n"
            "3) O'zgartirgach qayta deploy qiling (yoki botni qayta ishga tushiring)"
        )
    else:
        lines.append("\nHammasi joyida — matn to'liq tayyorlanadi.")

    await msg.edit_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Bot statistikasi - faqat administratorga yuboriladi."""
    uid = update.effective_user.id
    aid = _admin_id()
    if not aid:
        await update.message.reply_text(
            "Administrator hali belgilanmagan. /start buyrug'ini yuboring."
        )
        return
    if uid != aid:
        await update.message.reply_text("Bu buyruq faqat administrator uchun.")
        return
    await update.message.reply_text(
        _stats_text(), parse_mode=ParseMode.HTML, reply_markup=main_menu(uid)
    )


async def versiya_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Ishlab turgan kod versiyasini ko'rsatadi."""
    await update.message.reply_text(
        "Versiya: <b>" + VERSION + "</b>\n"
        "Rasm soni tanlash: " + ("BOR" if "img_target" in _generate.__code__.co_varnames else "YO'Q") + "\n"
        "Obyektivka (Word+PDF): " + ("BOR" if hasattr(obyektivka, "build_all") else "YO'Q") + "\n"
        "Joy: " + _where() + "\n"
        "Xizmat: " + provider_name() + "\n"
        "Ishga tushgan vaqt: " + __import__("time").strftime("%Y-%m-%d %H:%M"),
        parse_mode=ParseMode.HTML,
    )


async def myid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Foydalanuvchi o'z Telegram ID sini ko'radi."""
    uid = update.effective_user.id
    aid = _admin_id()
    role = "administrator" if uid == aid else "foydalanuvchi"
    await update.message.reply_text(
        "Sizning Telegram ID: <code>" + str(uid) + "</code>\n"
        "Rol: " + role,
        parse_mode=ParseMode.HTML,
    )



# ---------------------------------------------------------------------------
# 6b. Yangi vositalar: manba (kitob), misol yechish, OCR, PDF, ZIP
# ---------------------------------------------------------------------------
SUBJECT_NAMES = {
    "matqar": "Materiallar qarshiligi",
    "nazmex": "Nazariy mexanika",
    "oliymat": "Oliy matematika",
    "fizika": "Fizika",
    "other": "Boshqa fan",
    "inform": "Informatika",
    # Eski kodlar (orqaga moslik uchun):
    "math": "Matematika", "kimyo": "Kimyo",
    "bio": "Biologiya", "geom": "Geometriya", "it": "Informatika",
    "econ": "Iqtisodiyot", "eng": "Ingliz tili",
}

# Misol yechish narxlari (so'm). Qiyinchilikni AI aniqlaydi.
# Fizika va "Boshqa fan" — "qolgan fanlar" qoidasi bilan: har doim 8 000.
SOLVE_PRICES = {
    "oliymat": {"oson": 8000, "o'rtacha": 11000, "qiyin": 13000},
    "matqar": {"oson": 13000, "o'rtacha": 15000, "qiyin": 18000},
    "nazmex": {"oson": 13000, "o'rtacha": 15000, "qiyin": 18000},
}
SOLVE_FIXED_PRICE = 8000
SOLVE_INFORM_PRICE = informatika.PRICE   # informatika: hamma dasturlar uchun bir xil narx
SOLVE_DIFFICULTY_LABEL = {"oson": "🟢 Oson", "o'rtacha": "🟡 O'rtacha", "qiyin": "🔴 Qiyin"}


def solve_price(subject_code, difficulty):
    """Fan + qiyinchilik -> narx (so'm)."""
    if subject_code == "inform":
        return SOLVE_INFORM_PRICE
    table = SOLVE_PRICES.get(subject_code)
    if not table:
        return SOLVE_FIXED_PRICE
    return table.get(difficulty, table["o'rtacha"])


async def _download(update, context):
    """Xabardagi rasm yoki faylni yuklab, (nom, baytlar) qaytaradi."""
    msg = update.message
    photos = getattr(msg, "photo", None) or []
    if photos:
        f = await context.bot.get_file(photos[-1].file_id)
        return "rasm.jpg", bytes(await f.download_as_bytearray())
    doc = getattr(msg, "document", None)
    if doc is not None:
        f = await context.bot.get_file(doc.file_id)
        return (doc.file_name or "fayl"), bytes(await f.download_as_bytearray())
    raise RuntimeError("fayl yoq")


async def book_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    if query.data == "book:yes":
        await query.message.edit_text(
            "📚 Manba matnini yuboring:\n\n"
            "• matnni shu chatga yozib yuboring, yoki\n"
            "• .docx / .txt fayl qilib yuboring.\n\n"
            "Kamida 200 belgi bo'lsin. Bekor qilish: /cancel",
            parse_mode=ParseMode.HTML,
        )
        return BOOK_TEXT
    context.user_data["source"] = ""
    await query.message.edit_text("Yaxshi — manbasiz davom etamiz ✅")
    await _ask_fan(query.message)
    return FAN


async def book_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = ""
    doc = getattr(update.message, "document", None)
    if doc is not None:
        name = (doc.file_name or "").lower()
        try:
            f = await context.bot.get_file(doc.file_id)
            raw = bytes(await f.download_as_bytearray())
        except Exception:  # noqa: BLE001
            await update.message.reply_text("Faylni yuklab bo'lmadi. Qayta yuboring.")
            return BOOK_TEXT
        if name.endswith(".txt"):
            text = raw.decode("utf-8", "ignore")
        elif name.endswith(".docx"):
            try:
                import docx
                d = docx.Document(io.BytesIO(raw))
                text = "\n".join(p.text for p in d.paragraphs if p.text.strip())
            except Exception:  # noqa: BLE001
                await update.message.reply_text("Word faylini o'qib bo'lmadi. Matnni yozib yuboring.")
                return BOOK_TEXT
        else:
            await update.message.reply_text(
                "Faqat .docx yoki .txt qabul qilinadi. Matnni oddiy xabar qilib yuboring."
            )
            return BOOK_TEXT
    else:
        text = update.message.text or ""

    if len(text.strip()) < 200:
        await update.message.reply_text(
            "Matn juda qisqa (kamida 200 belgi kerak). To'liqroq matn yuboring."
        )
        return BOOK_TEXT

    context.user_data["source"] = text.strip()[:8000]
    await update.message.reply_text(
        "✅ Manba qabul qilindi (" + str(len(text)) + " belgi). Shu asosda yoziladi."
    )
    await _ask_fan(update.message)
    return FAN


async def solve_sub(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """1-qadam: fan tanlandi."""
    query = update.callback_query
    await _safe_answer(query)
    code = query.data.split(":", 1)[1]
    if code == "other":
        await query.message.edit_text(
            "📚 <b>Boshqa fan</b>\n\nFan nomini yozing (majburiy).\n"
            "Masalan: <i>Kimyo, Elektrotexnika, Qurilish mexanikasi</i>\n\nBekor qilish: /cancel",
            parse_mode=ParseMode.HTML,
        )
        return SOLVE_FAN
    if code == "inform":
        context.user_data["solve_code"] = "inform"
        context.user_data["solve_subject"] = "Informatika"
        await query.message.edit_text(
            "💻 <b>Informatika</b> — %s so'm\n\nQaysi dasturda yechilsin?" % _money(informatika.PRICE),
            reply_markup=_inform_tool_keyboard(), parse_mode=ParseMode.HTML)
        return SOLVE_SUB
    name = SUBJECT_NAMES.get(code, "Matematika")
    context.user_data["solve_code"] = code
    context.user_data["solve_subject"] = name
    await query.message.edit_text(
        "🧮 <b>" + name + "</b>\n\n"
        "Mavzuni yozing (majburiy). Masala aynan shu mavzu asosida yechiladi.\n"
        "Masalan: <i>Cho'zilish-siqilish, Burilish, Kesish kuchi epyurasi</i>\n\nBekor qilish: /cancel",
        parse_mode=ParseMode.HTML,
    )
    return SOLVE_TOPIC


def _inform_tool_keyboard():
    rows, pair = [], []
    for key, label, _n, _h in informatika.TOOLS:
        pair.append(InlineKeyboardButton(label, callback_data="itool:" + key))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    return InlineKeyboardMarkup(rows)


async def solve_tool(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Informatika: dastur tanlandi."""
    query = update.callback_query
    await _safe_answer(query)
    key = query.data.split(":", 1)[1]
    if key not in informatika.TOOL_BY_KEY:
        key = "auto"
    context.user_data["solve_code"] = "inform"
    context.user_data["solve_tool"] = key
    nm = informatika.tool_name(key)
    context.user_data["solve_subject"] = "Informatika" + (" (%s)" % nm if nm else "")
    await query.message.edit_text(
        "💻 <b>Informatika" + ((" — " + html.escape(nm)) if nm else "") + "</b>\n\n"
        "Mavzuni yozing (majburiy).\n"
        "Masalan: <i>Massivlar, Sikllar, Shartli operator, Jadval formulalari, Diagramma</i>\n\nBekor qilish: /cancel",
        parse_mode=ParseMode.HTML)
    return SOLVE_TOPIC


async def solve_fan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Boshqa fan: fan nomi majburiy yoziladi."""
    name = (update.message.text or "").strip()
    if len(name) < 2:
        await update.message.reply_text("Fan nomini to'liqroq yozing. Masalan: Kimyo.")
        return SOLVE_FAN
    context.user_data["solve_code"] = "other"
    context.user_data["solve_subject"] = name
    await update.message.reply_text(
        "📚 <b>" + name + "</b>\n\n"
        "Mavzuni yozing (majburiy). Masala aynan shu mavzu asosida yechiladi.\n\nBekor qilish: /cancel",
        parse_mode=ParseMode.HTML,
    )
    return SOLVE_TOPIC


async def solve_topic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """2-qadam: mavzu majburiy."""
    topic = (update.message.text or "").strip()
    if len(topic) < 3:
        await update.message.reply_text("Mavzuni to'liqroq yozing (kamida 3 belgi).")
        return SOLVE_TOPIC
    context.user_data["solve_topic"] = topic
    context.user_data["solve_sample"] = ""
    await update.message.reply_text(
        "📌 Mavzu: <b>" + html.escape(topic) + "</b>\n\n"
        "Endi <b>masala shartini</b> yuboring: matn qilib yozing yoki rasm (skrinshot) yuboring.\n"
        "Rasm aniq bo'lsin.\n\nBekor qilish: /cancel",
        parse_mode=ParseMode.HTML)
    return SOLVE_PHOTO


def _extract_sample_text(raw, filename):
    """Namuna faylidan matn ajratadi: txt/docx/pdf/rasm (OCR)."""
    name = (filename or "").lower()
    if name.endswith(".txt"):
        return raw.decode("utf-8", "ignore")
    if name.endswith(".docx"):
        import docx
        d = docx.Document(io.BytesIO(raw))
        return "\n".join(p.text for p in d.paragraphs if p.text.strip())
    if name.endswith(".pdf"):
        for mod in ("pypdf", "PyPDF2"):
            try:
                pdf_mod = __import__(mod)
                reader = pdf_mod.PdfReader(io.BytesIO(raw))
                return "\n".join((pg.extract_text() or "") for pg in reader.pages)
            except Exception:  # noqa: BLE001
                continue
        return ""
    # Rasm bo'lsa — OCR
    try:
        return tools.image_to_text(raw) or ""
    except Exception:  # noqa: BLE001
        return ""


async def solve_sample(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """3-qadam: namuna majburiy — rasm / fayl / matn."""
    text = ""
    try:
        name, raw = await _download(update, context)
        text = _extract_sample_text(raw, name)
    except Exception:  # noqa: BLE001
        text = (update.message.text or "").strip()
    if len((text or "").strip()) < 20:
        await update.message.reply_text(
            "Namuna juda qisqa yoki o'qilmadi. Namuna matni, rasmi yoki faylini "
            "to'liqroq yuboring (kamida 20 belgi).\n\nBekor qilish: /cancel"
        )
        return SOLVE_SAMPLE
    context.user_data["solve_sample"] = text.strip()[:4000]
    await update.message.reply_text(
        "✅ Namuna qabul qilindi (" + str(len(text.strip())) + " belgi).\n\n"
        "Endi <b>masala rasmini</b> yuboring.\n"
        "Rasm aniq, to'g'ridan, soyasiz bo'lsin. Agar rasm o'qilmasa — masalani matn qilib yozishingiz ham mumkin.\n\nBekor qilish: /cancel",
        parse_mode=ParseMode.HTML,
    )
    return SOLVE_PHOTO


async def _read_problem_image(raw):
    """Avval AI (vision) o'qiydi — aniqroq; bo'lmasa OCR."""
    text = ""
    try:
        text = (await asyncio.to_thread(visionread.read_text, raw) or "").strip()
    except Exception:  # noqa: BLE001
        text = ""
    if len(text) < 5:
        try:
            text = (await asyncio.to_thread(tools.image_to_text, raw) or "").strip()
        except Exception:  # noqa: BLE001
            text = ""
    return text


async def solve_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """4-qadam: masala rasmi (yoki matni) -> AI yechadi -> narx -> tasdiqlash."""
    subject = context.user_data.get("solve_subject", "Matematika")
    code = context.user_data.get("solve_code", "other")
    topic = context.user_data.get("solve_topic", "")
    sample = context.user_data.get("solve_sample", "")
    problem_text = ""
    photo_raw = None
    msg = update.message
    if getattr(msg, "photo", None):
        photo_raw = None
        for _try in range(2):
            try:
                _name, photo_raw = await _download(update, context)
                break
            except Exception as exc:  # noqa: BLE001
                log.warning("solve rasm yuklash xatosi: %r", exc)
                await asyncio.sleep(1.5)
        if photo_raw is None:
            await msg.reply_text("Rasmni yuklab bo'lmadi. Qayta yuboring.")
            return SOLVE_PHOTO
        problem_text = await _read_problem_image(photo_raw)
        if len(problem_text) < 5:
            await msg.reply_text(
                "Rasmdagi matn o'qilmadi. Aniqroq, yorug'roq rasm yuboring — "
                "yoki masalani matn qilib yozing."
            )
            return SOLVE_PHOTO
    elif getattr(msg, "document", None):
        try:
            _name, photo_raw = await _download(update, context)
            problem_text = await _read_problem_image(photo_raw)
        except Exception:  # noqa: BLE001
            problem_text = ""
        if len(problem_text) < 5:
            await msg.reply_text("Fayldagi matn o'qilmadi. Rasm yoki matn yuboring.")
            return SOLVE_PHOTO
    else:
        problem_text = (msg.text or "").strip()
        if len(problem_text) < 5:
            await msg.reply_text("Masala juda qisqa. To'liqroq yozing yoki rasmini yuboring.")
            return SOLVE_PHOTO

    if not ai_available():
        await msg.reply_text(
            "Misol yechish xizmati hozircha ishlamayapti (xizmat sozlanmagan). Keyinroq urinib ko'ring."
        )
        return MENU

    context.user_data["solve_photo"] = photo_raw
    context.user_data["solve_problem"] = problem_text
    status = await msg.reply_text("🧮 Yechilmoqda, 10-60 soniya... Qiyinchilik ham aniqlanmoqda.")
    try:
        if code == "inform":
            res = await asyncio.wait_for(
                asyncio.to_thread(informatika.solve, context.user_data.get("solve_tool", "auto"),
                                  problem_text, topic, storage.get_lang(update.effective_user.id)),
                timeout=180)
        else:
          res = await asyncio.wait_for(
            asyncio.to_thread(
                ai_engine.ai_solve, subject,
                (("Mavzu: " + topic + "\n") if topic else "") + problem_text, sample,
                storage.get_lang(update.effective_user.id),
            ),
            timeout=180,
        )
    except asyncio.TimeoutError:
        await status.edit_text("⏳ Vaqt tugadi. Qayta urinib ko'ring.")
        return MENU
    except Exception as exc:  # noqa: BLE001
        log.exception("Misol yechishda xato")
        await status.edit_text("❌ Yechib bo'lmadi.\n<code>" + str(exc)[:150] + "</code>", parse_mode=ParseMode.HTML)
        return MENU

    if code == "matqar":      # balka bo'lsa: reaksiyalar, Q va M ni kod hisoblaydi va epyura chizadi
        try:
            bm = await asyncio.wait_for(asyncio.to_thread(beams.analyze, problem_text, photo_raw), timeout=100)
        except Exception:  # noqa: BLE001
            log.warning("Balka tahlili xatosi", exc_info=True)
            bm = None
        if bm:
            res["beam"] = bm
            res["steps"] = bm["steps"]
            res["final"] = bm["final"]
            res["table"] = bm["rows"]

    difficulty = res.get("difficulty") or "o'rtacha"
    price = 0 if _is_free(update.effective_user.id) else solve_price(code, difficulty)
    context.user_data["solve_result"] = res
    context.user_data["solve_price"] = price
    context.user_data["solve_difficulty"] = difficulty
    bal = payments.get_balance(update.effective_user.id)
    head = (
        "🧮 <b>" + subject + "</b>\n📌 Mavzu: " + topic + "\n"
        "📊 Qiyinchilik: " + SOLVE_DIFFICULTY_LABEL.get(difficulty, difficulty) + "\n"
        "💰 Narx: <b>" + _money(price) + " so'm</b>\n"
        "💳 Balansingiz: " + _money(bal) + " so'm"
    )
    if _is_free(update.effective_user.id):
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Tasdiqlash — PDF olish", callback_data="solve:pay")],
            [InlineKeyboardButton("❌ Bekor qilish", callback_data="solve:cancel")],
        ])
        await status.edit_text(head + "\n\nTasdiqlasangiz javob PDF bo'lib keladi.", reply_markup=kb, parse_mode=ParseMode.HTML)
        return SOLVE_PAY
    if bal >= price:
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Tasdiqlash (" + _money(price) + " so'm)", callback_data="solve:pay")],
            [InlineKeyboardButton("❌ Bekor qilish", callback_data="solve:cancel")],
        ])
        await status.edit_text(head + "\n\nTasdiqlasangiz pul balansdan yechiladi, javob PDF bo'lib keladi.", reply_markup=kb, parse_mode=ParseMode.HTML)
        return SOLVE_PAY
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("💳 Balansni to'ldirish", callback_data="pay:topup")],
        [InlineKeyboardButton("🔄 Balansni tekshirish", callback_data="solve:check")],
        [InlineKeyboardButton("❌ Bekor qilish", callback_data="solve:cancel")],
    ])
    await status.edit_text(
        head + "\n\n❗ Balans yetmaydi. Balansni to'ldiring, keyin «🔄 Balansni tekshirish» ni bosing.",
        reply_markup=kb, parse_mode=ParseMode.HTML,
    )
    return SOLVE_PAY


async def solve_pay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """5-qadam: narx tasdiqlandi -> pul yechiladi -> javob FAQAT PDF."""
    query = update.callback_query
    await _safe_answer(query)
    action = query.data.split(":", 1)[1]
    if action == "cancel":
        context.user_data.pop("solve_result", None)
        await query.message.edit_text("❌ Bekor qilindi.")
        return MENU
    uid = update.effective_user.id
    price = int(context.user_data.get("solve_price") or 0)
    if action == "check":
        bal = payments.get_balance(uid)
        if _is_free(uid) or bal >= price:
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Tasdiqlash (" + _money(price) + " so'm)", callback_data="solve:pay")],
                [InlineKeyboardButton("❌ Bekor qilish", callback_data="solve:cancel")],
            ])
            await query.message.edit_text(
                "✅ Balans yetarli: " + _money(bal) + " so'm. Tasdiqlaysizmi?",
                reply_markup=kb, parse_mode=ParseMode.HTML,
            )
        else:
            await query.answer("Hali ham yetmaydi: " + _money(bal) + " / " + _money(price) + " so'm", show_alert=True)
        return SOLVE_PAY
    # action == "pay"
    res = context.user_data.get("solve_result") or {}
    if not _is_free(uid) and price > 0:
        if payments.get_balance(uid) < price:
            await query.answer("Balans yetmaydi.", show_alert=True)
            return SOLVE_PAY
        if not payments.take_balance(uid, price, reason="solve"):
            await query.answer("To'lovda xato. Qayta urinib ko'ring.", show_alert=True)
            return SOLVE_PAY
    if context.user_data.get("solve_code") == "nazmex":
        await query.message.edit_text("📄 Word (docx) tayyorlanmoqda...")
        try:
            _prob = context.user_data.get("solve_problem") or ""
            if not _prob and res:
                _prob = (res.get("given") or "") + " " + (res.get("formula") or "")
            _ui = context.user_data.get("ui")
            _nz = await asyncio.wait_for(asyncio.to_thread(
                nazmex.solve, _prob, context.user_data.get("solve_topic", ""),
                "rus tilida" if _ui == "ru" else "o'zbek tilida"), timeout=120)
            _dx = await asyncio.to_thread(nazmex.build_docx, _nz, context.user_data.get("solve_photo"), None,
                                          "ru" if _ui == "ru" else "uz")
            if _ui in ("uzc", "uzn"):
                _dx = await asyncio.to_thread(uzscript.convert_docx_bytes, _dx, _ui)
            await context.bot.send_document(
                chat_id=update.effective_chat.id,
                document=InputFile(io.BytesIO(_dx), filename="nazariy_mexanika_yechim.docx"),
                caption="✅ <b>Masala yechimi</b> (Word)\n📌 " + context.user_data.get("solve_topic", ""),
                parse_mode=ParseMode.HTML,
            )
            for key in ("solve_code", "solve_subject", "solve_topic", "solve_sample",
                        "solve_photo", "solve_problem", "solve_result", "solve_price", "solve_difficulty", "solve_tool"):
                context.user_data.pop(key, None)
            await context.bot.send_message(chat_id=update.effective_chat.id,
                                           text="Yana kerakmi? Pastdagi tugmalardan tanlang.", reply_markup=bottom_menu())
            return MENU
        except Exception:  # noqa: BLE001
            log.warning("Nazmex docx xatosi, PDF'ga o'tildi", exc_info=True)
    await query.message.edit_text("📄 PDF tayyorlanmoqda...")
    try:
        pdf_bytes = await asyncio.to_thread(
            _solve_pdf,
            context.user_data.get("solve_subject", "Matematika"),
            context.user_data.get("solve_topic", ""),
            context.user_data.get("solve_photo"),
            res,
            context.user_data.get("ui"),
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("Solve PDF xatosi")
        _back = ""
        if not _is_free(uid) and price > 0:
            try:
                payments.add_balance(uid, price, "solve:refund")
                _back = " Pul balansga qaytarildi."
            except Exception:  # noqa: BLE001
                log.warning("Solve pulini qaytarib bo'lmadi", exc_info=True)
        try:
            import aikey
            _why = aikey.friendly(exc)
        except Exception:  # noqa: BLE001
            _why = "Qayta urinib ko'ring."
        await query.message.reply_text("❌ PDF yaratilmadi." + _back + "\n" + _why)
        return MENU
    await context.bot.send_document(
        chat_id=update.effective_chat.id,
        document=InputFile(io.BytesIO(pdf_bytes), filename="misol_yechimi.pdf"),
        caption="✅ <b>Misol yechimi</b> — faqat PDF.\n📌 " + context.user_data.get("solve_topic", ""),
        parse_mode=ParseMode.HTML,
    )
    for key in ("solve_code", "solve_subject", "solve_topic", "solve_sample",
                "solve_photo", "solve_problem", "solve_result", "solve_price", "solve_difficulty", "solve_tool"):
        context.user_data.pop(key, None)
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="Yana kerakmi? Pastdagi tugmalardan tanlang.",
        reply_markup=bottom_menu(),
    )
    return MENU


# ---------- Yechim PDF'i (faqat PDF) ----------
def _solve_pdf_font():
    """DejaVu bo'lsa — o'zbek harflari to'liq chiqadi; bo'lmasa Helvetica + soddalashtirish."""
    import glob
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for path in glob.glob("/usr/share/fonts/**/DejaVuSans*.ttf", recursive=True) + glob.glob("/usr/local/share/fonts/**/DejaVuSans*.ttf", recursive=True):
        try:
            name = "DejaVu-" + ("Bold" if "Bold" in path else "Regular")
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, path))
            return name, "DejaVu-Bold" if "Bold" in path else name
        except Exception:  # noqa: BLE001
            continue
    return "Helvetica", "Helvetica-Bold"


_PDF_SUB = str.maketrans({
    "ʻ": "'", "ʼ": "'", "‘": "'", "’": "'",
    "ғ": "g'", "Ғ": "G'", "қ": "q", "Қ": "Q",
    "ў": "o'", "Ў": "O'", "ҳ": "h", "Ҳ": "H",
    "ş": "sh", "Ş": "Sh", "ç": "ch", "Ç": "Ch",
    "ğ": "g", "Ğ": "G", "ñ": "n", "ý": "y",
    "±": "+/-", "−": "-", "–": "-", "—": "-",
    "≤": "<=", "≥": ">=", "≠": "!=", "≈": "~",
    "√": "sqrt", "σ": "sigma", "Δ": "Delta", "α": "alfa",
    "β": "beta", "γ": "gamma", "λ": "lambda", "π": "pi",
    "φ": "fi", "ε": "epsilon", "∞": "inf",
})


def _pdf_text(s, font_is_dejavu):
    s = str(s or "")
    return s if font_is_dejavu else s.translate(_PDF_SUB)


def _pdf_mono_font(fallback):
    """Kod uchun monoshirina shrift (DejaVu Sans Mono), topilmasa oddiy shrift."""
    import glob
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "DejaVu-Mono" in pdfmetrics.getRegisteredFontNames():
        return "DejaVu-Mono"
    for path in glob.glob("/usr/share/fonts/**/DejaVuSansMono.ttf", recursive=True) + \
            glob.glob("/usr/local/share/fonts/**/DejaVuSansMono.ttf", recursive=True) + \
            glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "DejaVuSansMono.ttf")):
        try:
            pdfmetrics.registerFont(TTFont("DejaVu-Mono", path))
            return "DejaVu-Mono"
        except Exception:  # noqa: BLE001
            continue
    return "Courier" if not fallback.startswith("DejaVu") else fallback


def _pdf_code_block(blk, font, T):
    """Kod blogi: sarlavha + kulrang fonda, bo'shliqlari saqlangan matn (uzun qatorlar o'raladi)."""
    import textwrap
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Preformatted, Spacer
    mono = _pdf_mono_font(font)
    width = 78 if mono != "Courier" else 86
    lines = []
    for raw in str(blk.get("text") or "").expandtabs(4).split("\n"):
        indent = len(raw) - len(raw.lstrip(" "))
        if len(raw) <= width:
            lines.append(raw)
        else:
            lines.extend(textwrap.wrap(raw, width=width, subsequent_indent=" " * (indent + 4),
                                       break_long_words=True, replace_whitespace=False) or [raw[:width]])
    st_code = ParagraphStyle("code", fontName=mono, fontSize=8.5, leading=11, backColor=colors.Color(0.95, 0.95, 0.97),
                             borderPadding=5, borderColor=colors.Color(0.8, 0.8, 0.85), borderWidth=0.5)
    st_t = ParagraphStyle("codeh", fontName=font if font.startswith("DejaVu") else "Helvetica-Bold", fontSize=11, leading=15)
    out = []
    if blk.get("title"):
        out.append(Paragraph(T(blk["title"]), st_t))
        out.append(Spacer(1, 1.5 * 2.835))
    out.append(Preformatted(T("\n".join(lines)), st_code))
    out.append(Spacer(1, 4 * 2.835))
    return out


def _solve_pdf(subject, topic, photo_raw, res, ui=None):
    """Yechimni PDF qiladi: sarlavha, masala rasmi, berilgan, qadamlar, jadval, javob."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib import colors

    font, font_b = _solve_pdf_font()
    dejavu = font.startswith("DejaVu")
    _RU_PDF = [("Misol / masala yechimi", "Решение задачи"), ("Fan: ", "Предмет: "), ("   |   Mavzu: ", "   |   Тема: "),
               ("Masala:", "Задача:"), ("Berilgan:", "Дано:"), ("Formula:", "Формула:"),
               ("Yechish (qadam-baqadam):", "Решение (по шагам):"), ("Natijalar jadvali:", "Таблица результатов:"),
               ("Javob: ", "Ответ: "), ("Balka sxemasi va epyuralar (Q va M)", "Схема балки и эпюры (Q и M)"),
               ("Yechim namunadagi tartibda, mavzu asosida tuzildi.", "Решение составлено по теме."),
               ("Yechim tanlangan dasturda tuzildi.", "Решение составлено в выбранной программе.")]

    def _loc(s):
        s = str(s)
        if ui in ("uzc", "uzn"):
            return uzscript.convert(s, ui)
        if ui == "ru":
            for a_, b_ in _RU_PDF:
                s = s.replace(a_, b_)
        return s
    T = lambda s: _pdf_text(_loc(s), dejavu)  # noqa: E731
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=18 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm,
                            title="Misol yechimi", author="Talaba Yordamchisi")
    st = ParagraphStyle("body", fontName=font, fontSize=12, leading=17, alignment=TA_LEFT)
    st_c = ParagraphStyle("center", parent=st, alignment=TA_CENTER)
    st_h = ParagraphStyle("h", fontName=font_b, fontSize=16, leading=21, alignment=TA_CENTER)
    st_s = ParagraphStyle("sub", fontName=font_b, fontSize=13, leading=18)
    story = []
    story.append(Paragraph(T("Misol / masala yechimi"), st_h))
    story.append(Paragraph(T("Fan: " + subject + "   |   Mavzu: " + topic), st_c))
    story.append(Spacer(1, 6 * mm))
    if photo_raw:
        try:
            img = RLImage(io.BytesIO(photo_raw), width=150 * mm, height=110 * mm)
            img.hAlign = "CENTER"
            story.append(Paragraph(T("Masala:"), st_s))
            story.append(img)
            story.append(Spacer(1, 4 * mm))
        except Exception:  # noqa: BLE001
            pass
    if res.get("given"):
        story.append(Paragraph(T("Berilgan:"), st_s))
        story.append(Paragraph(T(res["given"]), st))
        story.append(Spacer(1, 3 * mm))
    if res.get("formula"):
        story.append(Paragraph(T("Formula:"), st_s))
        story.append(Paragraph(T(res["formula"]), st))
        story.append(Spacer(1, 3 * mm))
    steps = res.get("steps") or []
    if steps:
        story.append(Paragraph(T("Yechish (qadam-baqadam):"), st_s))
        for i, step in enumerate(steps, start=1):
            story.append(Paragraph(T(f"{i}. {step}"), st))
        story.append(Spacer(1, 3 * mm))
    for blk in (res.get("code") or []):
        try:
            story.extend(_pdf_code_block(blk, font, T))
        except Exception:  # noqa: BLE001
            log.warning("Kod blokini PDF'ga qo'shib bo'lmadi", exc_info=True)
    table = res.get("table") or []
    if table:
        rows = [[Paragraph(T(c), st) for c in row] for row in table]
        t = Table(rows)
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(Paragraph(T("Natijalar jadvali:"), st_s))
        story.append(t)
        story.append(Spacer(1, 3 * mm))
    if res.get("final"):
        story.append(Paragraph(T("Javob: " + res["final"]), st_s))
    _bm = res.get("beam")
    if _bm and _bm.get("png"):
        try:
            from reportlab.platypus import PageBreak
            from PIL import Image as _PILImage
            _w, _h = _PILImage.open(io.BytesIO(_bm["png"])).size
            _maxw, _maxh = 175 * mm, 240 * mm
            _k = min(_maxw / _w, _maxh / _h)
            story.append(PageBreak())
            story.append(Paragraph(T("Balka sxemasi va epyuralar (Q va M)"), st_s))
            _img = RLImage(io.BytesIO(_bm["png"]), width=_w * _k, height=_h * _k)
            _img.hAlign = "CENTER"
            story.append(_img)
        except Exception:  # noqa: BLE001
            log.warning("Epyura rasmini PDF'ga qo'shib bo'lmadi", exc_info=True)
    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph(T("Yechim tanlangan dasturda tuzildi." if res.get("tool") is not None
                             else "Yechim namunadagi tartibda, mavzu asosida tuzildi."), st_c))
    doc.build(story)
    return out.getvalue()


async def ocr_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not tools.ocr_available():
        await update.message.reply_text(
            "Rasmdan matn olish moduli o'rnatilmagan.\n"
            "Bir marta 9_OCR_ORNATISH.bat ni bosing (2-3 daqiqa), keyin botni qayta yoqing."
        )
        return MENU
    try:
        _name, raw = await _download(update, context)
    except Exception:  # noqa: BLE001
        await update.message.reply_text("Rasmni yuklab bo'lmadi. Qayta yuboring.")
        return OCR_PHOTO

    status = await update.message.reply_text(
        "\U0001f50d Matn o'qilmoqda, Word fayl tayyorlanmoqda..."
    )
    docx_bytes = None
    text = ""
    try:
        docx_bytes, text = await asyncio.to_thread(tools.image_to_docx, raw)
    except Exception as exc:  # noqa: BLE001
        log.warning("OCR -> docx xatosi: %s", exc)
        try:
            text = await asyncio.to_thread(tools.image_to_text, raw)
        except Exception as exc2:  # noqa: BLE001
            await status.edit_text("\u274c O'qib bo'lmadi: " + str(exc2)[:120])
            return MENU

    if not (text or "").strip():
        await status.edit_text("Rasmda matn topilmadi. Aniqroq, yorug'roq rasm yuboring.")
        return MENU

    await status.edit_text("\u2705 Tayyor (" + str(len(text)) + " belgi). Word fayl yuborilmoqda...")

    if docx_bytes:
        try:
            await context.bot.send_document(
                chat_id=update.effective_chat.id,
                document=InputFile(io.BytesIO(docx_bytes), filename="matn.docx"),
                caption=(
                    "\U0001f4c4 <b>Word (.docx)</b> — rasmning ko'rinishi saqlangan.\n"
                    "Satr joyi, tekislash, o'lcham va bo'sh masofalar asl rasmga moslandi.\n"
                    "Kichik xatolarni Word'da tuzatib olasiz."
                ),
                parse_mode=ParseMode.HTML,
            )
        except Exception:  # noqa: BLE001
            log.exception("docx yuborilmadi")

    preview = text if len(text) <= 1200 else text[:1200] + "\u2026"
    try:
        await context.bot.send_message(
            chat_id=update.effective_chat.id, text="Matn (tekshirish uchun):\n" + preview
        )
    except Exception:  # noqa: BLE001
        pass
    return MENU


async def pdf_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        _name, raw = await _download(update, context)
    except Exception:  # noqa: BLE001
        await update.message.reply_text("Rasmni yuklab bo'lmadi. Qayta yuboring.")
        return PDF_PHOTO
    imgs = context.user_data.setdefault("pdf_imgs", [])
    imgs.append(raw)
    await update.message.reply_text(
        "✅ " + str(len(imgs)) + " ta rasm qo'shildi. Yana yuboring yoki "
        "«📄 PDF yaratish» tugmasini bosing.",
        reply_markup=_pdf_keyboard(),
    )
    return PDF_PHOTO


async def pdf_go(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    imgs = context.user_data.get("pdf_imgs") or []
    if not imgs:
        await query.message.edit_text("Rasm topilmadi. Avval rasm yuboring.")
        return PDF_PHOTO
    await query.message.edit_text("📄 PDF yig'ilmoqda...")
    try:
        data = await asyncio.to_thread(tools.images_to_pdf, imgs)
    except Exception as exc:  # noqa: BLE001
        await query.message.edit_text("❌ PDF yaratilmadi: " + str(exc)[:120])
        return MENU
    await context.bot.send_document(
        chat_id=update.effective_chat.id,
        document=InputFile(io.BytesIO(data), filename="rasmlar.pdf"),
        caption="📄 " + str(len(imgs)) + " ta rasmdan tayyorlangan PDF.",
    )
    context.user_data["pdf_imgs"] = []
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="Yana kerakmi? Pastdagi tugmalardan tanlang.",
        reply_markup=bottom_menu(),
    )
    return MENU


async def zip_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        name, raw = await _download(update, context)
    except Exception:  # noqa: BLE001
        await update.message.reply_text("Faylni yuklab bo'lmadi. Qayta yuboring.")
        return ZIP_FILES

    if name.lower().endswith(".zip"):
        try:
            files = await asyncio.to_thread(tools.unzip_files, raw)
        except Exception as exc:  # noqa: BLE001
            await update.message.reply_text("❌ " + str(exc)[:150])
            return ZIP_FILES
        await update.message.reply_text("📦 Ichida " + str(len(files)) + " ta fayl bor. Yuborilmoqda...")
        for fn, data in files[:15]:
            try:
                await context.bot.send_document(
                    chat_id=update.effective_chat.id,
                    document=InputFile(io.BytesIO(data), filename=fn),
                )
            except Exception:  # noqa: BLE001
                continue
        return ZIP_FILES

    files = context.user_data.setdefault("zip_files", [])
    files.append((name, raw))
    await update.message.reply_text(
        "✅ " + str(len(files)) + " ta fayl. Yana yuboring yoki «🗜 ZIP yaratish» tugmasini bosing.",
        reply_markup=_zip_keyboard(),
    )
    return ZIP_FILES


async def zip_go(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _safe_answer(query)
    files = context.user_data.get("zip_files") or []
    if not files:
        await query.message.edit_text("Fayl topilmadi. Avval fayl yuboring.")
        return ZIP_FILES
    try:
        data = await asyncio.to_thread(tools.make_zip, files)
    except Exception as exc:  # noqa: BLE001
        await query.message.edit_text("❌ ZIP yaratilmadi: " + str(exc)[:120])
        return MENU
    await context.bot.send_document(
        chat_id=update.effective_chat.id,
        document=InputFile(io.BytesIO(data), filename="arxiv.zip"),
        caption="🗜 " + str(len(files)) + " ta fayl bitta ZIP da.",
    )
    context.user_data["zip_files"] = []
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="Yana kerakmi? Pastdagi tugmalardan tanlang.",
        reply_markup=bottom_menu(),
    )
    return MENU


async def on_error(update, context):
    _et = str(getattr(context, "error", "") or "").lower()
    if "query is too old" in _et or "query id is invalid" in _et:
        log.info("Eskirgan tugma bosilishi e'tiborsiz qoldirildi")
        return
    log.exception("Kutilmagan xatolik", exc_info=context.error)
    try:
        if update and getattr(update, "effective_message", None):
            err = str(getattr(context, "error", "") or "")
            short = (type(getattr(context, "error", None)).__name__ + ": " + err)[:160]
            short = short.replace("&", "and").replace("<", "(").replace(">", ")")
            await update.effective_message.reply_text(
                "Kechirasiz, xatolik yuz berdi.\n"
                "<code>" + short + "</code>\n\n"
                "/start bilan qaytadan urinib ko'ring.",
                parse_mode=ParseMode.HTML,
            )
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# 7. Ishga tushirish
# ---------------------------------------------------------------------------
def main():
    if "TOKEN" in config.BOT_TOKEN or len(config.BOT_TOKEN) < 20:
        print("=" * 62)
        print(" BOT_TOKEN topilmadi!")
        print(" 1) @BotFather dan token oling")
        print(" 2) token.txt fayliga yoki keys.txt ga BOT_TOKEN=... qilib yozing")
        print("=" * 62)
        return

    if not _admin_id():
        raise RuntimeError("Railway Variables da ADMIN_ID ni o‘z Telegram ID ingizga sozlang.")

    # Tarmoq javob bermasa cheksiz kutmaslik uchun umumiy chegara
    socket.setdefaulttimeout(45)

    os.makedirs(config.OUT_DIR, exist_ok=True)
    os.makedirs(config.IMG_DIR, exist_ok=True)
    os.makedirs(config.DATA_DIR, exist_ok=True)

    # Saytdan kelgan buyurtmalarni bajaruvchi ishchi (Supabase jobs).
    # Botga hech qachon xalaqit bermaydi — xato bo'lsa jim o'tkaziladi.
    try:
        import jobs_worker
        jobs_worker.start_thread()
    except Exception as _jw_exc:
        logging.getLogger(__name__).warning("jobs_worker ishga tushmadi: %s", _jw_exc)

    # Konsol yopilganda ham xatolarni ko'rish uchun faylga yozamiz
    log_path = os.path.join(config.DATA_DIR, "bot.log")
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    )
    logging.getLogger().addHandler(file_handler)

    # Ikki nusxa ishga tushib qolsa Telegram to'qnashuvini oldini olamiz
    global _LOCK_SOCKET
    _LOCK_SOCKET = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _LOCK_SOCKET.bind(("127.0.0.1", 47311))
        _LOCK_SOCKET.listen(1)
    except OSError:
        print("Bot allaqachon ishlayapti. Ikkinchi nusxani ishga tushirmang.")
        return

    print(f"Rejim: {'AI - ' + provider_name() if ai_available() else 'oflayn (AI kaliti yo`q)'}")
    print(f"Jurnal fayli: {log_path}")

    # concurrent_updates: bir foydalanuvchining uzoq ishi boshqalarni kutdirmasin
    async def _post_init(application):
        try:  # Bot ichida sayt: chat pastidagi "Ochish" tugmasi
            from telegram import MenuButtonWebApp, WebAppInfo
            await application.bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="Ochish", web_app=WebAppInfo(url=NEW_SITE_URL)))
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).warning("Menyu tugmasini o'rnatib bo'lmadi", exc_info=True)
        # asyncio.to_thread uchun standart oqimlar soni kam (kichik serverda 5-6 ta):
        # ommaviy ishda hamma ish parallel yurishi uchun kattaroq hovuz beramiz
        from concurrent.futures import ThreadPoolExecutor

        asyncio.get_running_loop().set_default_executor(
            ThreadPoolExecutor(max_workers=64, thread_name_prefix="bot")
        )

        # Yangilanish paytida tugamay qolgan pullik ishlar pulini qaytarish.
        # Volume bo'lsa eski nusxa oldin to'xtaydi, shuning uchun hammasi qaytariladi;
        # aks holda faqat 15 daqiqadan eski buyurtmalar (eski nusxa hali ishlayotgan bo'lishi mumkin).
        try:
            age = 0 if os.getenv("RAILWAY_VOLUME_MOUNT_PATH") else 900
            refunds = await asyncio.to_thread(payments.recover_orders, age)
            for uid, amount in refunds:
                try:
                    await application.bot.send_message(
                        chat_id=uid,
                        text=("\u267b\ufe0f Bot yangilangani sabab ishingiz tugallanmadi. %s so'm balansingizga "
                              "qaytarildi. Iltimos, ishni qaytadan boshlang." % _money(amount)),
                    )
                except Exception:  # noqa: BLE001
                    log.warning("Qaytarish xabari yuborilmadi: %s", uid)
        except Exception:  # noqa: BLE001
            log.exception("Tugamagan buyurtmalarni qaytarishda xato")

        try:
            import sys as _sys
            import site_setup
            site_setup.install(_sys.modules[__name__], application)
        except Exception:  # noqa: BLE001
            log.exception("Sayt ulanishini sozlab bo'lmadi")

        try:
            import uiscript
            uiscript.install(application, {
                "bottom_menu": bottom_menu,
                "labels": list(BOTTOM_LABELS.keys()) + list(EXTRA_LABELS) + [ADMIN_PANEL_LABEL] + list(__import__("adminpanel").PANEL_BUTTONS) + [
                    "❌ Bekor qilish", "✅ Tasdiqlash", "⏭ O'tkazib yuborish", "✅ Davom etish"],
                "set_lang": storage.set_lang,
            })
        except Exception:  # noqa: BLE001
            log.exception("Til menyusini ulab bo'lmadi")

        try:
            import kurs
            kurs.install(application, {
                "safe_answer": _safe_answer, "download": _download, "extract_sample_text": _extract_sample_text,
                "read_image": _read_problem_image, "bottom_menu": bottom_menu, "payments": payments,
                "is_free": _is_free, "labels": set(BOTTOM_LABELS.keys()) - {kurs.LABEL},
            })
        except Exception:  # noqa: BLE001
            log.exception("Kurs ishi bo'limini ulab bo'lmadi")

        try:
            import income
            _dom = os.environ.get("RAILWAY_PUBLIC_DOMAIN") or ""
            _site = (os.environ.get("SITE_PUBLIC_URL") or ("https://" + _dom if _dom else "")
                     or "https://umidjonjorayev-production.up.railway.app")
            income.install(application, {"admin_id": _admin_id, "payments": payments, "site_url": _site})
        except Exception:  # noqa: BLE001
            log.exception("Daromad hisobini ulab bo'lmadi")

        try:
            xizmat.install(application, {
                "safe_answer": _safe_answer, "bottom_menu": bottom_menu, "payments": payments, "is_free": _is_free,
                "labels": lambda: (set(BOTTOM_LABELS.keys()) - set(xizmat.ALL_LABELS[2:]))
                | set(__import__("adminpanel").PANEL_BUTTONS) | {ADMIN_PANEL_LABEL},
                "log_work": lambda uid, kind, topic, fname: storage.log_work(uid, kind, topic, fname)})
        except Exception:  # noqa: BLE001
            log.exception("Maktab/o'qituvchi xizmatlarini ulab bo'lmadi")

        try:
            import menusync
            menusync.install(application, {
                "menus": {"main": bottom_menu, "extra": extra_menu, "files": files_menu,
                          "maktab": xizmat.maktab_menu, "oqituvchi": xizmat.oqituvchi_menu, "hujjat": xizmat.hujjat_menu,
                          "m_talaba": lambda: bottom_menu("talaba"), "m_maktab": lambda: bottom_menu("maktab"),
                          "m_oqituvchi": lambda: bottom_menu("oqituvchi"),
                          "x_maktab": lambda: extra_menu("maktab"), "x_oqituvchi": lambda: extra_menu("oqituvchi")},
                "reply": _menusync_reply,
                "track": _CUR_UID})
            application.add_handler(CallbackQueryHandler(role_cb, pattern="^role:"), group=-21)
        except Exception:  # noqa: BLE001
            log.exception("Menyu avto-yangilanishini ulab bo'lmadi")

        try:
            import konspekt
            konspekt.install(application, {
                "safe_answer": _safe_answer, "bottom_menu": bottom_menu, "payments": payments, "is_free": _is_free,
                "labels": set(BOTTOM_LABELS.keys()) - {konspekt.LABEL},
                "log_work": lambda uid, kind, topic, fname: storage.log_work(uid, kind, topic, fname)})
        except Exception:  # noqa: BLE001
            log.exception("Qo'l konspektini ulab bo'lmadi")

        try:
            import monitor
            monitor.install(application, {"admin_id": _admin_id})
        except Exception:  # noqa: BLE001
            log.exception("Xatolar nazoratini ulab bo'lmadi")

        try:
            import aikey
            aikey.install(application, {"admin_id": _admin_id})
        except Exception:  # noqa: BLE001
            log.exception("Claude kaliti nazoratini ulab bo'lmadi")

        try:
            import broadcast
            broadcast.install(application, {"admin_id": _admin_id})
        except Exception:  # noqa: BLE001
            log.exception("Ommaviy xabar bo'limini ulab bo'lmadi")

        application.add_handler(CallbackQueryHandler(my_work_cb, pattern="^mw:"), group=-4)

        try:
            import chekkanal
            chekkanal.install(application, {"admin_id": _admin_id})
        except Exception:  # noqa: BLE001
            log.exception("Chek kanalini ulab bo'lmadi")

        try:
            import testbank
            testbank.install(application, {"admin_id": _admin_id})
        except Exception:  # noqa: BLE001
            log.exception("Tayyor testlarni ulab bo'lmadi")

        try:
            import imgdoc
            imgdoc.install(application, {
                "payments": payments, "is_free": _is_free, "labels": set(BOTTOM_LABELS.keys()) - {imgdoc.LABEL}})
        except Exception:  # noqa: BLE001
            log.exception("Rasmdan Word bo'limini ulab bo'lmadi")

        try:
            import convert
            convert.install(application, {
                "safe_answer": _safe_answer, "bottom_menu": bottom_menu, "payments": payments, "is_free": _is_free,
                "admin_id": _admin_id, "labels": set(BOTTOM_LABELS.keys()) - {convert.LABEL}})
        except Exception:  # noqa: BLE001
            log.exception("Fayl konvertorni ulab bo'lmadi")

        try:
            import extract
            extract.install(application, {"labels": set(BOTTOM_LABELS.keys()) - {extract.LABEL}})
        except Exception:  # noqa: BLE001
            log.exception("Fayldan rasm ajratishni ulab bo'lmadi")

        try:
            import pdffont
            pdffont.install(application, {"labels": (set(BOTTOM_LABELS.keys()) | set(__import__("adminpanel").PANEL_BUTTONS) | {ADMIN_PANEL_LABEL}) - {pdffont.LABEL}})
        except Exception:  # noqa: BLE001
            log.exception("PDF shriftni ulab bo'lmadi")

        try:
            from telegram.ext import TypeHandler as _TH
            application.add_handler(_TH(Update, sub_gate), group=-17)
        except Exception:  # noqa: BLE001
            log.exception("Kanal obunasi tekshiruvini ulab bo'lmadi")

        try:
            import rating
            rating.install(application, {"admin_id": _admin_id})
        except Exception:  # noqa: BLE001
            log.exception("Baho tizimini ulab bo'lmadi")

        try:
            import kassa
            kassa.install(application, {"admin_id": _admin_id})
        except Exception:  # noqa: BLE001
            log.exception("Kassani ulab bo'lmadi")

        for _mod in ("pdftools", "referral"):
            try:
                _m = __import__(_mod)
                _m.install(application, {"labels": (set(BOTTOM_LABELS.keys()) | set(__import__("adminpanel").PANEL_BUTTONS) | {ADMIN_PANEL_LABEL}) - {_m.LABEL}})
            except Exception:  # noqa: BLE001
                log.exception("%s ulab bo'lmadi", _mod)

        try:
            import adminpanel
            adminpanel.install(application, {
                "admin_id": _admin_id, "bottom_menu": bottom_menu, "payments": payments,
                "panel_label": ADMIN_PANEL_LABEL, "track": _CUR_UID})
        except Exception:  # noqa: BLE001
            log.exception("Admin panelni ulab bo'lmadi")

        try:
            import myfiles
            myfiles.install(application, {"safe_answer": _safe_answer})
        except Exception:  # noqa: BLE001
            log.exception("Buyurtmalarim bo'limini ulab bo'lmadi")

        try:
            import kodparol
            kodparol.install(application, {"admin_id": _admin_id, "site_url": NEW_SITE_URL,
                                           "labels": set(BOTTOM_LABELS.keys()) | {ADMIN_PANEL_LABEL, "📦 Buyurtmalarim", "⏰ Eslatma"}})
        except Exception:  # noqa: BLE001
            log.exception("Kod parol ulanmadi")

        try:
            import zaxira
            zaxira.install(application, {"admin_id": _admin_id})
        except Exception:  # noqa: BLE001
            log.exception("Zaxira nusxa ulanmadi")

        try:
            import oyin
            oyin.install(application, {"esc": lambda t: html.escape(str(t), quote=False),
                                       "labels": set(BOTTOM_LABELS.keys()) | {ADMIN_PANEL_LABEL, "📦 Buyurtmalarim", "⏰ Eslatma", "🔐 Kod parol"}})
        except Exception:  # noqa: BLE001
            log.exception("Bonuslar bo'limi ulanmadi")

        try:
            import eslatma
            eslatma.install(application, {"labels": set(BOTTOM_LABELS.keys()) | {ADMIN_PANEL_LABEL, "📦 Buyurtmalarim"},
                                          "esc": lambda t: html.escape(str(t), quote=False)})
        except Exception:  # noqa: BLE001
            log.exception("Eslatma bo'limini ulab bo'lmadi")

    app = (
        ApplicationBuilder().token(config.BOT_TOKEN).concurrent_updates(16)
        .request(HTTPXRequest(connection_pool_size=48, connect_timeout=20, read_timeout=40, write_timeout=40, pool_timeout=20))
        .get_updates_request(HTTPXRequest(connection_pool_size=4, connect_timeout=20, read_timeout=40, write_timeout=40, pool_timeout=20))
        .persistence(persistence.DBPersistence(signature=_STATE_SIG))
        .post_init(_post_init).build()
    )

    conv = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            MessageHandler(_BTN_FILTER, menu_text),
            CallbackQueryHandler(menu_callback, pattern="^(help|my|feedback|stats|lang_menu|extra_menu)$"),
            CallbackQueryHandler(choose_kind, pattern="^kind:"),
            CallbackQueryHandler(work_lang, pattern="^wl:"),
        ],
        states={
            MENU: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(menu_callback, pattern="^(help|my|feedback|stats|lang_menu|extra_menu)$"),
                CallbackQueryHandler(choose_kind, pattern="^kind:"),
            ],
            WLANG: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(work_lang, pattern="^wl:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, work_lang_text),
            ],
            TPL: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(tpl_callback, pattern="^tpl:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, tpl_text),
            ],
            TOPIC: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.TEXT & ~filters.COMMAND, get_topic),
            ],
            FAN: [
                MessageHandler(_BTN_FILTER, menu_text),
                CommandHandler("skip", skip_fan),
                MessageHandler(filters.TEXT & ~filters.COMMAND, get_fan),
            ],
            SIZE: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.TEXT & ~filters.COMMAND, get_pages),
            ],
            TITUL: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(titul_callback, pattern="^titul:"),
                CallbackQueryHandler(toc_callback, pattern="^toc:"),
                CallbackQueryHandler(tt_callback, pattern="^tt:"),
            ],
            INFO: [
                CallbackQueryHandler(tt_callback, pattern="^tt:"),
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.TEXT & ~filters.COMMAND, get_info),
            ],
            FEEDBACK: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.TEXT & ~filters.COMMAND, save_feedback),
            ],
            BOOK_ASK: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(book_callback, pattern="^book:"),
            ],
            BOOK_TEXT: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.Document.ALL, book_text),
                MessageHandler(filters.TEXT  &  ~filters.COMMAND, book_text),
            ],
            SOLVE_SUB: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(solve_sub, pattern="^subj:"),
                CallbackQueryHandler(solve_tool, pattern="^itool:"),
            ],
            SOLVE_FAN: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.TEXT & ~filters.COMMAND, solve_fan),
            ],
            SOLVE_TOPIC: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.TEXT & ~filters.COMMAND, solve_topic),
            ],
            SOLVE_SAMPLE: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.PHOTO, solve_sample),
                MessageHandler(filters.Document.ALL, solve_sample),
                MessageHandler(filters.TEXT & ~filters.COMMAND, solve_sample),
            ],
            SOLVE_PHOTO: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.PHOTO, solve_photo),
                MessageHandler(filters.Document.ALL, solve_photo),
                MessageHandler(filters.TEXT & ~filters.COMMAND, solve_photo),
            ],
            SOLVE_PAY: [
                CallbackQueryHandler(solve_pay, pattern="^solve:(pay|check|cancel)$"),
            ],
            OCR_PHOTO: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(_PHOTO_FILTER, ocr_photo),
            ],
            PDF_PHOTO: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(_PHOTO_FILTER, pdf_photo),
                CallbackQueryHandler(pdf_go, pattern="^pdf:go"),
            ],
            ZIP_FILES: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(filters.Document.ALL | filters.PHOTO, zip_file),
                CallbackQueryHandler(zip_go, pattern="^zip:go"),
            ],
            OBY_ASK: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(_PHOTO_FILTER, oby_photo),
                CommandHandler("skip", oby_skip_step),
                MessageHandler(_OBY_TEXT_FILTER, oby_answer),
            ],
            OBY_WORK: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(oby_work_done, pattern="^oby:workdone$"),
                CommandHandler("skip", oby_work_done),
                MessageHandler(_OBY_TEXT_FILTER, oby_work_answer),
            ],
            OBY_REL: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(oby_rel_role, pattern="^obyrole:"),
                CallbackQueryHandler(oby_rel_done, pattern="^oby:reldone$"),
                MessageHandler(_OBY_TEXT_FILTER, oby_rel_answer),
            ],
            OBY_PHOTO: [
                MessageHandler(_BTN_FILTER, menu_text),
                MessageHandler(_PHOTO_FILTER, oby_photo),
                CallbackQueryHandler(oby_nophoto, pattern="^oby:nophoto$"),
                MessageHandler(_OBY_TEXT_FILTER, oby_answer),
            ],
            PLAN: [
                MessageHandler(_BTN_FILTER, menu_text),
                CallbackQueryHandler(plan_callback, pattern="^(go|img):"),
                CommandHandler("skip", plan_text),
                MessageHandler(filters.TEXT & ~filters.COMMAND, plan_text),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("start", start),
        ],
        allow_reentry=True,
        name="main",
        persistent=True,
    )

    app.add_handler(CallbackQueryHandler(pay_dispatch, pattern="^pay:"), group=-2)
    app.add_handler(CallbackQueryHandler(batch_delivery_cb, pattern="^bd:"), group=-2)
    app.add_handler(CommandHandler("rol", rol_cmd))
    app.add_handler(CommandHandler(["balans", "narxlar", "tolovlar", "tasdiq", "rad", "buyurtmalar", "qaytar",
                                    "plus", "minus", "cheksiz", "cheksiz_ochir", "cheksizlar"],
                                   pay_dispatch), group=-2)
    app.add_handler(MessageHandler((filters.PHOTO | filters.Document.ALL | filters.TEXT)
                                   & ~filters.COMMAND, pay_receipt_gate), group=-1)
    app.add_handler(CallbackQueryHandler(lang_callback, pattern="^lang:"))
    # Zaxira: reja/rasm soni tugmalari suhbat holatidan qat'i nazar ishlaydi
    app.add_handler(
        CallbackQueryHandler(plan_callback, pattern="^(go|img):"), group=1
    )
    app.add_handler(conv)
    # Savol va test (quiz_ptb.py) - conv dan KEYIN: asosiy suhbat o'z holatlarini birinchi ko'radi
    from quiz_ptb import quiz_conv
    app.add_handler(quiz_conv)
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler(["qollanma", "video"], guide_cmd))
    app.add_handler(CommandHandler(["tizim", "ai"], ai_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("myid", myid_cmd))
    app.add_handler(CommandHandler("versiya", versiya_cmd))
    app.add_handler(CommandHandler("sayt", site_cmd))
    app.add_handler(CommandHandler("id", myid_cmd))
    app.add_error_handler(on_error)

    print("Versiya: " + VERSION)
    print("Bot ishga tushdi. To'xtatish uchun Ctrl+C")
    app.run_polling(drop_pending_updates=True, allowed_updates=["message", "callback_query", "poll_answer", "my_chat_member"])


if __name__ == "__main__":
    main()
