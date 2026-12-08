# -*- coding: utf-8 -*-
"""
Sayt ulanishini botga BITTA qo'shimcha qator bilan ulaydi (bot.py ni qayta yozish shart emas).

bot.py dagi _post_init oxiriga qo'shiladi:

        try:
            import site_setup
            site_setup.install(sys.modules[__name__], application)
        except Exception:
            log.exception("Sayt ulanishini sozlab bo'lmadi")

install(): sitebridge.worker() ni ishga tushiradi, saytga kirish tasdiqlash (/start login_123456) tugmasini
qo'shadi va bot ichidagi ish tarixi / to'lov / foydalanuvchi yozuvlarini saytga ham yozib boradi.
SUPABASE_URL/KEY yo'q bo'lsa hech narsa qilmaydi.
"""
import asyncio
import datetime
import logging
import os
import re
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.constants import ParseMode
from telegram.ext import (ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters)

import reports
import sitebridge
import webapp

log = logging.getLogger("site_setup")


def install(B, application):
    """B - bot moduli (sys.modules[__name__]); application - telegram Application."""
    try:
        reports.install(B, application)      # admin hisobotlari (sayt ulanmagan bo'lsa ham ishlaydi)
    except Exception:  # noqa: BLE001
        log.exception("Admin hisobotlarini yoqib bo'lmadi")
    if not sitebridge.enabled():
        log.info("Sayt ulanishi o'chiq: SUPABASE_URL / SUPABASE_KEY yo'q")
        return
    ref = {"app": application}

    # ------------------------------------------------------------------ fayl yaratish (Telegramsiz)
    def generate(kind, topic, info, size, lang):
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_site%d" % (int(time.time() * 1000) % 100000)
        B.ai_engine.progress_new()
        B.ai_engine.progress_reset("reja va bo'limlar tuzilmoqda")
        is_doc = kind != "prezentatsiya"
        no_title = bool((info or {}).get("no_title"))
        img_want = 4 if is_doc else 6
        B.ai_engine.set_doc_hint(no_title=no_title, img_n=img_want if is_doc else 0)
        try:
            plan, _used = B._make_plan_sync(topic, kind, size)
            if not plan:
                plan = B._offline_plan()
            data, mode, note = B.workflow.build_work(kind, topic, dict(info or {}), size, plan, False, stamp,
                                                     False, lang, 0, "")
            if mode != "ai":
                raise B.ai_engine.AIError("Tizim hozir band. [%s]" % (str(note or "")[:200]))
            data["kind"] = kind
            if is_doc:
                try:
                    B.slide_images.fill_doc_images(data, B.config.IMG_DIR, stamp, img_want)
                except Exception:  # noqa: BLE001
                    log.warning("Sayt buyurtmasi: hujjat rasmlari qo'shilmadi", exc_info=True)
                try:
                    B._fit_pages(data, kind, lang, size, no_title)
                except Exception:  # noqa: BLE001
                    log.warning("Sayt buyurtmasi: betlar soni moslanmadi", exc_info=True)
            else:
                want_theme = str((info or {}).get("theme") or "")
                data["theme"] = want_theme if want_theme in B.make_pptx.THEMES else B.make_pptx.DEFAULT_THEME
                try:
                    B.ai_engine.progress_reset("rasmlar tanlanmoqda")
                    log.info("Sayt buyurtmasi slayd rasmlari: %s", B.slide_photos.fill_all(data, B.config.IMG_DIR, stamp))
                except Exception:  # noqa: BLE001
                    log.warning("Sayt buyurtmasi: slayd rasmlari qo'shilmadi", exc_info=True)
            return B._save_file(data, kind), note
        finally:
            try:
                B.workflow.cleanup_images(stamp)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ Telegramga xabar / fayl
    async def send_text(uid, text):
        await ref["app"].bot.send_message(chat_id=uid, text=text)

    async def send_file(uid, path, caption):
        with open(path, "rb") as f:
            await ref["app"].bot.send_document(
                chat_id=uid, document=InputFile(f, filename=os.path.basename(path)), caption=caption,
                read_timeout=120, write_timeout=300)

    async def notify_admin(text):
        aid = B._admin_id()
        if aid:
            await ref["app"].bot.send_message(chat_id=aid, text=text, parse_mode=ParseMode.HTML)

    def log_work(uid, kind, topic, size, file_name):
        B.storage.log_work(uid, kind, topic, file_name)   # (monkeypatch quyida saytga ham yozadi)

    def theme_list():
        out = []
        for key, th in B.make_pptx.THEMES.items():
            out.append({"key": key, "name": th.get("name", key), "emoji": th.get("emoji", ""),
                        "colors": [th.get(c, "FFFFFF") for c in ("bg", "title_bg", "head_bg", "accent")],
                        "preview": os.path.isfile(os.path.join(B._PREVIEW_DIR, key + ".jpg")),
                        "default": key == B.make_pptx.DEFAULT_THEME})
        return out

    webapp.set_themes(theme_list, B._PREVIEW_DIR)

    sitebridge.configure(
        generate=generate, is_free=B._is_free, paid_kinds=tuple(B.payments.PAID_KINDS),
        price_for=B.payments.price_for, reserve=B.payments.reserve, settle=B.payments.settle,
        get_balance=B.payments.get_balance, active_orders=getattr(B, "_ACTIVE_ORDERS", None),
        send_file=send_file, send_text=send_text, notify_admin=notify_admin, log_work=log_work)

    # ------------------------------------------------------------------ saytga kirish tasdiqlash
    async def login_start(update, context):
        m = re.match(r"^/start(?:@\w+)?\s+login_(\d{6})$", (update.message.text or "").strip())
        if not m:
            return
        code = m.group(1)
        await update.message.reply_text(
            sitebridge.login_text(code), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ Ha, men kirmoqchiman", callback_data="sl:y:" + code),
                InlineKeyboardButton("❌ Yo'q", callback_data="sl:n:" + code)]]))
        raise ApplicationHandlerStop

    async def login_callback(update, context):
        query = update.callback_query
        try:
            await query.answer()
        except Exception:  # noqa: BLE001
            pass
        try:
            _, act, code = query.data.split(":")
        except ValueError:
            raise ApplicationHandlerStop
        user = update.effective_user
        if act != "y":
            await query.edit_message_text("❌ Bekor qilindi. Kirish tasdiqlanmadi.")
            raise ApplicationHandlerStop
        ok = await asyncio.to_thread(sitebridge.confirm_login, code, user.id, user.username or "", user.full_name or "")
        try:
            bal = B.payments.get_balance(user.id)
        except Exception:  # noqa: BLE001
            bal = None
        await asyncio.to_thread(sitebridge.push_user, user.id, user.username or "", user.full_name or "", bal)
        await query.edit_message_text(
            "✅ Saytga kirish tasdiqlandi. Saytga qaytishingiz mumkin, sahifa o'zi ochiladi." if ok else
            "⌛ Kod eskirgan yoki topilmadi. Saytda yangi kod oling.")
        raise ApplicationHandlerStop

    async def site_open(update, context):
        user = update.effective_user
        token = await asyncio.to_thread(sitebridge.make_login_link, user.id, user.username or "", user.full_name or "")
        base = B.NEW_SITE_URL
        url = base + "/#in=" + token if token else base
        await update.message.reply_text(
            "🌐 <b>Optimus sayti</b>\n\nPastdagi tugma sizni saytga to'g'ridan-to'g'ri kiritadi "
            "(havola 5 daqiqa amal qiladi, uni boshqaga yubormang)." if token else
            "🌐 <b>Optimus sayti</b>\n\n" + base,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🌐 Saytga kirish", url=url)]]))
        raise ApplicationHandlerStop

    async def app_open(update, context):
        apk = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "optimus.apk")
        if not os.path.isfile(apk):
            await update.message.reply_text("📱 Android ilovasi tez orada. Hozircha «🌐 Sayt» tugmasi orqali saytdan foydalaning.")
            raise ApplicationHandlerStop
        await update.message.reply_text(
            "📱 <b>Optimus — Android ilovasi</b>\n\nFaylni bosib o'rnating. Telefon so'rasa, «Shu manbadan o'rnatishga "
            "ruxsat berish»ni yoqing. «Play Protect» ogohlantirsa, «Baribir o'rnatish» ni tanlang (ilova rasmiy, "
            "do'konda emas, shuning uchun shunday chiqadi).", parse_mode=ParseMode.HTML)
        with open(apk, "rb") as f:
            await update.message.reply_document(InputFile(f, filename="Optimus.apk"), read_timeout=120, write_timeout=300)
        raise ApplicationHandlerStop

    async def rasmtest(update, context):
        if update.effective_user.id != B._admin_id():
            return
        await update.message.reply_text("🔎 Rasm manbalari tekshirilmoqda (30-60 soniya)...")
        text, sample = await asyncio.to_thread(B.slide_photos.diagnose, B.config.IMG_DIR)
        await update.message.reply_text("🖼 <b>Rasm manbalari</b>\n\n" + text, parse_mode=ParseMode.HTML)
        if sample:
            with open(sample, "rb") as f:
                await update.message.reply_photo(f, caption="AI yaratgan namunaviy rasm")
        raise ApplicationHandlerStop

    application.add_handler(MessageHandler(filters.Regex(r"^/rasmtest(@\w+)?$"), rasmtest), group=-3)
    application.add_handler(MessageHandler(filters.Regex(r"^(/ilova(@\w+)?|📱 Ilova \(Android\))$"), app_open), group=-3)
    application.add_handler(MessageHandler(filters.Regex(r"^(/sayt(@\w+)?|🌐 Sayt)$"), site_open), group=-3)
    application.add_handler(MessageHandler(filters.Regex(r"^/start(?:@\w+)?\s+login_\d{6}$"), login_start), group=-3)
    application.add_handler(CallbackQueryHandler(login_callback, pattern=r"^sl:[yn]:\d{6}$"), group=-3)

    # ------------------------------------------------------------------ bot yozuvlarini saytga ham yozish
    st = B.storage
    _orig_log_work, _orig_add_user = st.log_work, st.add_user

    def log_work2(user_id, kind, topic, file_name):
        _orig_log_work(user_id, kind, topic, file_name)
        sitebridge.spawn(sitebridge.push_work, user_id, kind, topic, None, file_name)

    def add_user2(user_id, username, full_name, *a, **kw):
        res = _orig_add_user(user_id, username, full_name, *a, **kw)
        try:
            bal = B.payments.get_balance(user_id)
        except Exception:  # noqa: BLE001
            bal = None
        sitebridge.spawn(sitebridge.push_user, user_id, username or "", full_name or "", bal)
        return res

    st.log_work, st.add_user = log_work2, add_user2

    P = B.payments
    _orig_create, _orig_decide = P.create_topup, P.decide_topup

    def create_topup2(user_id, amount, *a, **kw):
        tid = _orig_create(user_id, amount, *a, **kw)
        sitebridge.spawn(sitebridge.push_payment, tid, user_id, amount, "pending")
        return tid

    def decide_topup2(topup_id, admin_id, approve):
        res = _orig_decide(topup_id, admin_id, approve)
        if res:
            sitebridge.spawn(sitebridge.push_payment, topup_id, res["user_id"], res["amount"],
                             "approved" if approve else "rejected")
            sitebridge.spawn(sitebridge.sync_balance_of, res["user_id"])
        return res

    P.create_topup, P.decide_topup = create_topup2, decide_topup2

    application.create_task(sitebridge.worker())
    try:
        webapp.start(admin_id=B._admin_id(), bot_token=getattr(B.config, "BOT_TOKEN", ""),
                     bot_username=getattr(application.bot, "username", None))
    except Exception:  # noqa: BLE001
        log.exception("Sayt serverini ishga tushirib bo'lmadi")
    log.info("Sayt ulanishi yoqildi")
