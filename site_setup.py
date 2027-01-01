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
        if kind == "konspekt":
            import konspekt
            m = (info or {}).get("_meta") or {}
            book = None
            if m.get("book_key"):
                book = konspekt.book_text(_stor_get(m["book_key"]), m.get("book_name") or "kitob.pdf")
            parts = konspekt.build_parts(topic, (info or {}).get("fan") or topic or "Fan", int(size or 3), lang or "uz",
                                         (info or {}).get("paper") or "chiziq", book)
            stamp_ = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            paths = []
            for i_, (pdf, _n) in enumerate(parts, 1):
                pth = os.path.join(B.config.OUT_DIR, "konspekt_%s%s.pdf" % (stamp_, "" if len(parts) == 1 else "_%d" % i_))
                with open(pth, "wb") as fh:
                    fh.write(pdf)
                paths.append(pth)
            if info is not None:
                info["_parts"] = paths[1:]
            return paths[0], ""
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


    # ------------------------------------------------------------------ misol / kurs ishi / test (sayt)
    import threading as _th
    _KURS_LOCK = _th.Lock()          # kurs.py umumiy holatdan foydalanadi: bir vaqtda bitta ish

    def _stor_get(key):
        import myfiles
        return myfiles.download(key)

    def _read_photo_text(raw):
        text = ""
        try:
            import visionread
            text = (visionread.read_text(raw) or "").strip()
        except Exception:  # noqa: BLE001
            text = ""
        if len(text) < 5:
            try:
                text = (B.tools.image_to_text(raw) or "").strip()
            except Exception:  # noqa: BLE001
                text = ""
        return text

    def quote(kind, topic, info, lang):
        """(narx, holat). Misolda narx qiyinchilikka bog'liq, shuning uchun avval yechiladi."""
        m = (info or {}).get("_meta") or {}
        if kind.startswith("xz_"):
            import xizmat
            key = kind[3:]
            raw, fname = None, ""
            if m.get("file_key"):
                raw, fname = _stor_get(m["file_key"]), m.get("file_name") or ""
            v, price = xizmat.site_clean(key, m.get("xz") or {}, raw, fname)
            return int(price), {"v": v}
        if kind == "test":
            return 0, None
        if kind == "kurs":
            import kurs
            return int(kurs.price({"kind": m.get("kurs_kind") or "ish", "draw": False})), None
        code = m.get("solve_code") or "oliymat"
        subject = (m.get("subject") or "Boshqa fan") if code == "other" else B.SUBJECT_NAMES.get(code, "Matematika")
        photo = _stor_get(m["photo_key"]) if m.get("photo_key") else None
        problem = (m.get("problem") or "").strip()
        if photo and len(problem) < 5:
            problem = _read_photo_text(photo)
        if len(problem) < 5:
            raise ValueError("Masala matni o'qilmadi")
        if code == "inform":
            res = B.informatika.solve(m.get("tool") or "auto", problem, topic, lang)
        else:
            res = B.ai_engine.ai_solve(subject, (("Mavzu: " + topic + "\n") if topic else "") + problem,
                                       (m.get("sample") or ""), lang)
        if code == "matqar":
            try:
                bm = B.beams.analyze(problem, photo)
            except Exception:  # noqa: BLE001
                bm = None
            if bm:
                res["beam"] = bm
                res["steps"] = bm["steps"]
                res["final"] = bm["final"]
                res["table"] = bm["rows"]
        price = B.solve_price(code, res.get("difficulty") or "o'rtacha")
        return int(price), {"res": res, "photo": photo, "problem": problem, "subject": subject, "code": code}

    def _out(name):
        return os.path.join(B.config.OUT_DIR, "%s_%s" % (datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f"), name))

    def gen_misol(topic, info, lang):
        stt = info["_state"]
        ui = "ru" if lang == "ru" else None
        if stt["code"] == "nazmex":
            import nazmex
            nz = nazmex.solve(stt["problem"], topic, "rus tilida" if lang == "ru" else "o'zbek tilida")
            data = nazmex.build_docx(nz, stt["photo"], None, "ru" if lang == "ru" else "uz")
            pth = _out("nazariy_mexanika_yechim.docx")
        else:
            data = B._solve_pdf(stt["subject"], topic, stt["photo"], stt["res"], ui)
            pth = _out("misol_yechimi.pdf")
        with open(pth, "wb") as fh:
            fh.write(data)
        return pth

    def gen_kurs(topic, info, lang):
        import kurs
        m = info.get("_meta") or {}
        st = {"kind": m.get("kurs_kind") or "ish", "fan": (info.get("fan") or m.get("subject") or ""),
              "area": m.get("area") or "calc", "draw": False, "ui": "ru" if lang == "ru" else "uz"}
        with _KURS_LOCK:
            res = kurs.generate(m.get("task") or "", m.get("sample") or "", topic, st)
        if res.get("files"):
            import io
            import zipfile
            zb = io.BytesIO()
            with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("kurs_ishi.docx", res["docx"])
                for nm, content in res["files"]:
                    z.writestr(nm, content)
            pth, data = _out("kurs_ishi.zip"), zb.getvalue()
        else:
            pth, data = _out("kurs_ishi.docx"), res["docx"]
        with open(pth, "wb") as fh:
            fh.write(data)
        return pth

    def gen_test(topic, info, size, lang):
        import docx
        from docx.shared import Pt
        m = info.get("_meta") or {}
        ochiq = m.get("mode") == "ochiq"
        n = max(5, min(40, int(size or 10)))
        fan = info.get("fan") or ""
        L = "rus tilida" if lang == "ru" else "o'zbek tilida"
        if ochiq:
            shape = '{"items":[{"q":"savol","a":"qisqa aniq javob"}]}'
            what = "%d ta ochiq savol va har biriga qisqa javob" % n
        else:
            shape = '{"items":[{"q":"savol","o":["variant 1","variant 2","variant 3","variant 4"],"a":0}]}'
            what = ("%d ta test savoli: har birida 4 ta variant, bittasi to'g'ri; a — to'g'ri variantning raqami (0 dan 3 gacha). "
                    "To'g'ri javoblar joylashuvi aralash bo'lsin" % n)
        p = ("Talabalar uchun %s tuz.\nFan: %s\nMavzu: %s\nTil: %s.\nSavollar aniq, bir ma'noli, fanga mos bo'lsin; "
             "takror bo'lmasin.\nJSON: %s" % (what, fan or "umumiy", topic, L, shape))
        d = B.ai_engine._json_call(p, max_tokens=min(12000, 1500 + n * 260), temperature=0.4)
        items = [it for it in ((d or {}).get("items") or []) if isinstance(it, dict) and str(it.get("q") or "").strip()]
        if len(items) < 3:
            raise B.ai_engine.AIError("Savollar tuzilmadi")
        doc = docx.Document()
        doc.styles["Normal"].font.name = "Times New Roman"
        doc.styles["Normal"].font.size = Pt(12)
        doc.add_heading(("Savollar: " if ochiq else "Test: ") + topic[:150], level=1)
        if fan:
            doc.add_paragraph("Fan: " + fan)
        for i, it in enumerate(items, 1):
            doc.add_paragraph("%d. %s" % (i, str(it["q"]).strip()))
            if not ochiq:
                for j, o in enumerate((it.get("o") or [])[:4]):
                    doc.add_paragraph("%s) %s" % ("ABCD"[j], str(o).strip()))
        doc.add_page_break()
        doc.add_heading("Javoblar", level=1)
        for i, it in enumerate(items, 1):
            if ochiq:
                doc.add_paragraph("%d. %s" % (i, str(it.get("a") or "").strip()))
            else:
                try:
                    ai = int(it.get("a"))
                except (TypeError, ValueError):
                    ai = 0
                doc.add_paragraph("%d. %s" % (i, "ABCD"[max(0, min(3, ai))]))
        pth = _out("test.docx")
        doc.save(pth)
        return pth

    _gen_doc = generate

    def gen_xz(kind, info):
        import xizmat
        st = (info or {}).get("_state") or {}
        v = st.get("v")
        if not v:
            raise RuntimeError("Xizmat ma'lumoti yo'q")
        blob, name = xizmat.site_build(kind[3:], v)
        pth = _out(re.sub(r"[^A-Za-z0-9._-]+", "_", name) if name else "ish.docx")
        with open(pth, "wb") as fh:
            fh.write(blob)
        if v.get("_pdf"):                       # obyektivka: Word + PDF (PDF qo'shimcha fayl sifatida)
            pp = _out(re.sub(r"[^A-Za-z0-9._-]+", "_", v.get("_pdfname") or "obyektivka.pdf"))
            with open(pp, "wb") as fh:
                fh.write(v["_pdf"])
            info["_parts"] = [pp]
        return pth

    def generate(kind, topic, info, size, lang):      # noqa: F811
        if kind.startswith("xz_"):
            return gen_xz(kind, info), ""
        if kind == "konspekt":
            return _gen_doc(kind, topic, info, size, lang)
        if kind == "misol":
            return gen_misol(topic, info, lang), ""
        if kind == "kurs":
            return gen_kurs(topic, info, lang), ""
        if kind == "test":
            return gen_test(topic, info, size, lang), ""
        return _gen_doc(kind, topic, {k: v for k, v in (info or {}).items() if not str(k).startswith("_")}, size, lang)

    webapp.set_themes(theme_list, B._PREVIEW_DIR)

    sitebridge.configure(
        generate=generate, is_free=B._is_free, paid_kinds=tuple(B.payments.PAID_KINDS),
        price_for=B.payments.price_for, reserve=B.payments.reserve, settle=B.payments.settle,
        get_balance=B.payments.get_balance, active_orders=getattr(B, "_ACTIVE_ORDERS", None),
        send_file=send_file, send_text=send_text, notify_admin=notify_admin, log_work=log_work,
        konspekt_price=__import__("konspekt").price_for, quote=quote,
        xz_timeout=__import__("xizmat").site_timeout,
        today_count=B.storage.today_count, daily_limit=int(B.config.DAILY_LIMIT))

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
            "🌐 <b>MaximusX sayti</b>\n\nPastdagi tugma sizni saytga to'g'ridan-to'g'ri kiritadi "
            "(havola 5 daqiqa amal qiladi, uni boshqaga yubormang)." if token else
            "🌐 <b>MaximusX sayti</b>\n\n" + base,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🌐 Saytga kirish", url=url)]]))
        raise ApplicationHandlerStop

    async def app_open(update, context):
        apk = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "optimus.apk")
        if not os.path.isfile(apk):
            await update.message.reply_text("📱 Android ilovasi tez orada. Hozircha «🌐 Sayt» tugmasi orqali saytdan foydalaning.")
            raise ApplicationHandlerStop
        await update.message.reply_text(
            "📱 <b>MaximusX — Android ilovasi</b>\n\nFaylni bosib o'rnating. Telefon so'rasa, «Shu manbadan o'rnatishga "
            "ruxsat berish»ni yoqing. «Play Protect» ogohlantirsa, «Baribir o'rnatish» ni tanlang (ilova rasmiy, "
            "do'konda emas, shuning uchun shunday chiqadi).", parse_mode=ParseMode.HTML)
        with open(apk, "rb") as f:
            await update.message.reply_document(InputFile(f, filename="MaximusX.apk"), read_timeout=120, write_timeout=300)
        raise ApplicationHandlerStop

    async def rasmtest(update, context):
        if update.effective_user.id != B._admin_id():
            return
        await update.message.reply_text("🔎 Rasm manbalari tekshirilmoqda (30-60 soniya)...")
        text, sample = await asyncio.to_thread(B.slide_photos.diagnose, B.config.IMG_DIR)
        await update.message.reply_text("🖼 <b>Rasm manbalari</b>\n\n" + text, parse_mode=ParseMode.HTML)
        if sample:
            with open(sample, "rb") as f:
                await update.message.reply_photo(f, caption="Namunaviy rasm")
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

    # ------------------------------------------------------------------ saytda to'lov va admin tasdiqlash
    loop = asyncio.get_running_loop()

    def run_async(coro, timeout=90):
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)

    async def _topup_async(uid, amount, raw, mime):
        import html as _h
        import io as _io
        bot = ref["app"].bot
        aid = B._admin_id()
        if not aid:
            raise ValueError("Admin sozlanmagan. Keyinroq urinib ko'ring.")
        kind = "photo" if mime.startswith("image") else "document"
        cap = "\U0001f4b0 Saytdan to'lov cheki — ID %d, %s so'm (qayta ishlanmoqda...)" % (uid, B._money(amount))
        if kind == "photo":
            msg = await bot.send_photo(chat_id=aid, photo=_io.BytesIO(raw), caption=cap)
            file_id, uniq = msg.photo[-1].file_id, msg.photo[-1].file_unique_id
        else:
            msg = await bot.send_document(chat_id=aid, document=InputFile(_io.BytesIO(raw), filename="chek.pdf"),
                                          caption=cap)
            file_id, uniq = msg.document.file_id, msg.document.file_unique_id
        try:
            tid = P.create_topup(uid, amount, file_id, kind, uniq)
        except ValueError:
            try:
                await bot.delete_message(chat_id=aid, message_id=msg.message_id)
            except Exception:  # noqa: BLE001
                pass
            raise
        try:
            import chekkanal
            asyncio.create_task(chekkanal.post(bot, uid, tid, amount, file_id, kind, "sayt"))
        except Exception:  # noqa: BLE001
            pass
        try:
            import chekoqish
            asyncio.create_task(chekoqish.review(bot, tid, uid, amount, file_id, kind, aid))
        except Exception:  # noqa: BLE001
            pass
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Tasdiqlash", callback_data="pay:ok:%d" % tid),
                                    InlineKeyboardButton("❌ Rad etish", callback_data="pay:no:%d" % tid)]])
        text = ("\U0001f4b0 <b>Yangi to'lov cheki (sayt)</b>\n\nFoydalanuvchi ID: <code>%d</code>\n"
                "Summa: <b>%s so'm</b>\nBalansda: %s so'm\nSo'rov: #%d"
                % (uid, B._money(amount), B._money(P.get_balance(uid)), tid))
        try:
            await bot.edit_message_caption(chat_id=aid, message_id=msg.message_id, caption=text,
                                           reply_markup=kb, parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            await bot.send_message(chat_id=aid, text=text, reply_markup=kb, parse_mode=ParseMode.HTML)
        try:
            await bot.send_message(chat_id=uid, text="✅ Saytdan yuborgan chekingiz qabul qilindi (#%d, %s so'm). "
                                   "Admin tasdiqlagach balansingiz to'ladi." % (tid, B._money(amount)))
        except Exception:  # noqa: BLE001
            pass
        return tid

    def site_topup(uid, amount, raw, mime):
        return run_async(_topup_async(int(uid), int(amount), raw, mime))

    async def _decide_async(tid, approve):
        bot = ref["app"].bot
        req = await asyncio.to_thread(P.get_topup, tid)
        if not req:
            return False, "Bunday to'lov topilmadi"
        res = await asyncio.to_thread(P.decide_topup, tid, B._admin_id(), approve)
        if res is None:
            return False, "Bu to'lov avval ko'rilgan"
        try:
            if approve:
                bal = P.get_balance(res["user_id"])
                await bot.send_message(chat_id=res["user_id"], text=(
                    "✅ To'lov tasdiqlandi: %s so'm. Balansingiz: %s so'm." % (B._money(res["amount"]), B._money(bal))))
            else:
                await bot.send_message(chat_id=res["user_id"], text="❌ To'lov rad etildi (#%d). Savol bo'lsa adminga yozing." % tid)
        except Exception:  # noqa: BLE001
            pass
        try:
            import chekkanal
            asyncio.create_task(chekkanal.mark(bot, tid, bool(approve)))
        except Exception:  # noqa: BLE001
            pass
        if approve:
            try:
                import income
                asyncio.create_task(income.record_approved(bot, dict(res)))
            except Exception:  # noqa: BLE001
                log.warning("Daromadga qo'shilmadi", exc_info=True)
        return True, "Tasdiqlandi" if approve else "Rad etildi"

    def site_decide(tid, approve):
        return run_async(_decide_async(int(tid), bool(approve)))

    def pay_info():
        card, owner = P.card_info()
        lines = []
        if card:
            lines.append("Karta: %s" % card)
        if owner:
            lines.append("Egasi: %s" % owner)
        return {"card": card or "", "owner": owner or "", "text": "\n".join(lines),
                "min": int(P.TOPUP_MIN), "max": int(P.TOPUP_MAX),
                "tiers": [int(x) for x in getattr(B, "PAY_TIERS", [10000, 20000, 50000, 100000])]}

    def income_summary():
        import income
        return income.summary_dict()

    def bot_stats():
        out = {}
        ov = reports.overall()
        if ov:
            out["overall"] = {k: v for k, v in ov.items() if isinstance(v, (int, float, str))}
            out["kinds"] = ov.get("kinds") or []
            out["top_users"] = ov.get("top_users") or []
        try:
            import datetime as _dt
            now = _dt.datetime.now(reports.TZ)
            mid = reports._midnight(now.date())
            for nm, a in (("today", mid), ("d7", mid - _dt.timedelta(days=6)), ("d30", mid - _dt.timedelta(days=29))):
                c = reports.collect(a, now + _dt.timedelta(minutes=1))
                out[nm] = {k: c.get(k, 0) for k in ("new_users", "works", "active_users", "sales", "topup", "refund", "revenue")}
        except Exception:  # noqa: BLE001
            log.warning("Bot davr statistikasi olinmadi", exc_info=True)
        return out

    def xz_clean(key, v, raw, fname):
        import xizmat
        cv, price = xizmat.site_clean(key, v or {}, raw, fname)
        out = {k: val for k, val in cv.items() if k not in ("_raw", "_photo", "_pdf")}
        if raw and key not in ("obyektivka", "rezyume"):
            out["topic"] = "(fayl) " + (fname or "hujjat")[:120]
        return out, price

    import xizmat as _xz
    webapp.CFG.update(translate_fn=_xz.quick_translate, xz_schema_fn=_xz.site_schema, xz_clean_fn=xz_clean, stats_fn=bot_stats)
    webapp.CFG.update(upload_fn=sitebridge.upload, topup_fn=site_topup, decide_fn=site_decide, payinfo_fn=pay_info, income_fn=income_summary)

    application.create_task(sitebridge.worker())
    try:
        webapp.start(admin_id=B._admin_id(), bot_token=getattr(B.config, "BOT_TOKEN", ""),
                     bot_username=getattr(application.bot, "username", None))
    except Exception:  # noqa: BLE001
        log.exception("Sayt serverini ishga tushirib bo'lmadi")
    log.info("Sayt ulanishi yoqildi")
