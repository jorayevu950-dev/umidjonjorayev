# -*- coding: utf-8 -*-
"""🛠 Admin panel (faqat admin): hisob-kitob, hisobot PDF, yangilik yuborish, foydalanuvchilarim (PDF jadval)."""
import asyncio
import datetime as dt
import html
import logging
import os
import re
import tempfile

log = logging.getLogger("adminpanel")

B_INCOME = "🧾 Hisob-kitob"
B_REPORT = "📊 Hisobot (PDF)"
B_NEWS = "📣 Yangilik yuborish"
B_USERS = "👥 Foydalanuvchilarim"
B_TODAY = "📈 Bugun"
B_AKSIYA = "🎉 Aksiya"
B_KASSA = "💰 Kassa (/plus)"
B_BACK = "⬅️ Asosiy menyu"
PANEL_BUTTONS = (B_TODAY, B_AKSIYA, B_KASSA, B_INCOME, B_REPORT, B_NEWS, B_USERS, B_BACK)

_EMOJI = re.compile("[\U0001F000-\U0001FFFF☀-➿️‍⬀-⯿]+")
TZ = dt.timezone(dt.timedelta(hours=5))


def _clean(t, n=30):
    t = _EMOJI.sub("", html.unescape(str(t or ""))).strip()
    t = re.sub(r"\s+", " ", t)
    return (t[:n - 1] + "…") if len(t) > n else t


def _d(v):
    v = str(v or "")
    return v[:10] if re.match(r"\d{4}-\d{2}-\d{2}", v) else ""


# ------------------------------------------------------------------ ma'lumot
def gather(payments=None):
    """(users, summary). users: [{id, name, username, works, last, joined, balance, source}]"""
    import sqlite3
    users = {}
    notes = []
    try:
        import reports
        c, U, W, sch = reports._stat_source()
        prev = getattr(c, "row_factory", None)
        c.row_factory = sqlite3.Row
        ucols = sch[U]
        uc = next((x for x in ("created_at", "joined_at", "first_seen", "ts", "date") if x in ucols), None)
        wc = next((x for x in ("created_at", "ts", "date") if x in sch[W]), None)
        sel = ["user_id"] + [x for x in ("username", "full_name") if x in ucols] + ([uc] if uc else [])
        for r in c.execute("SELECT %s FROM %s" % (",".join(sel), U)).fetchall():
            users[int(r["user_id"])] = {"id": int(r["user_id"]), "name": (r["full_name"] if "full_name" in ucols else "") or "",
                                        "username": (r["username"] if "username" in ucols else "") or "",
                                        "joined": _d(r[uc]) if uc else "", "works": 0, "last": "", "source": "bot"}
        for r in c.execute("SELECT user_id, COUNT(*) AS n, MAX(%s) AS last FROM %s GROUP BY user_id" % (wc, W)).fetchall():
            u = users.setdefault(int(r["user_id"]), {"id": int(r["user_id"]), "name": "", "username": "", "joined": "",
                                                      "works": 0, "last": "", "source": "bot"})
            u["works"], u["last"] = int(r["n"] or 0), _d(r["last"])
        c.row_factory = prev
    except Exception as exc:  # noqa: BLE001
        log.warning("Bot bazasi o'qilmadi, jurnalga o'tildi: %s", str(exc)[:200])
        try:
            import reports
            with reports._state["lock"], reports._conn() as lc:
                for r in lc.execute("SELECT user_id, username, full_name, ts FROM ev_users").fetchall():
                    users[int(r["user_id"])] = {"id": int(r["user_id"]), "name": r["full_name"] or "", "username": r["username"] or "",
                                                "joined": _d(r["ts"]), "works": 0, "last": "", "source": "bot"}
                for r in lc.execute("SELECT user_id, COUNT(*) AS n, MAX(ts) AS last FROM ev_works GROUP BY user_id").fetchall():
                    u = users.setdefault(int(r["user_id"]), {"id": int(r["user_id"]), "name": "", "username": "", "joined": "",
                                                              "works": 0, "last": "", "source": "bot"})
                    u["works"], u["last"] = int(r["n"]), _d(r["last"])
            notes.append("Hisob jurnal o'rnatilgandan keyingi davrni ko'rsatadi")
        except Exception:  # noqa: BLE001
            log.warning("Jurnal ham o'qilmadi", exc_info=True)
    # sayt foydalanuvchilari (botda yo'qlari)
    try:
        import sitebridge
        if sitebridge.enabled():
            off = 0
            while off < 20000:
                rows = sitebridge.rest("optimus_users", "GET", "?select=telegram_id&order=telegram_id&limit=1000&offset=%d" % off) or []
                for r in rows:
                    tid = int(r["telegram_id"])
                    if tid not in users:
                        users[tid] = {"id": tid, "name": "", "username": "", "joined": "", "works": 0, "last": "", "source": "sayt"}
                if len(rows) < 1000:
                    break
                off += 1000
    except Exception:  # noqa: BLE001
        log.warning("Sayt foydalanuvchilari o'qilmadi", exc_info=True)
    lst = sorted(users.values(), key=lambda u: (-u["works"], u["name"].lower() or "zzz", u["id"]))
    if payments is not None and len(lst) <= 6000:
        for u in lst:
            try:
                u["balance"] = int(payments.get_balance(u["id"]) or 0)
            except Exception:  # noqa: BLE001
                u["balance"] = None
    today = dt.datetime.now(TZ).strftime("%Y-%m-%d")
    summary = {
        "total": len(lst),
        "works": sum(u["works"] for u in lst),
        "active": sum(1 for u in lst if u["works"] > 0),
        "idle": sum(1 for u in lst if u["works"] == 0),
        "new_today": sum(1 for u in lst if u["joined"] == today),
        "notes": notes,
    }
    return lst, summary


# ------------------------------------------------------------------ PDF
def _fonts():
    try:
        import reports
        return reports._pdf_fonts()
    except Exception:  # noqa: BLE001
        import glob
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        if "APReg" in pdfmetrics.getRegisteredFontNames():
            return "APReg", "APBold"
        for p in glob.glob("/usr/share/fonts/**/DejaVuSans.ttf", recursive=True):
            b = p.replace("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")
            pdfmetrics.registerFont(TTFont("APReg", p))
            pdfmetrics.registerFont(TTFont("APBold", b if os.path.exists(b) else p))
            return "APReg", "APBold"
        return "Helvetica", "Helvetica-Bold"


def _money(n):
    return "{:,}".format(int(n)).replace(",", " ")


def make_users_pdf(users, summary, path):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    reg, bold = _fonts()
    navy, soft, line = colors.HexColor("#1F3A68"), colors.HexColor("#F2F5FA"), colors.HexColor("#D5DCE8")
    ps = lambda n, **k: ParagraphStyle(n, fontName=k.pop("fontName", reg), **k)  # noqa: E731
    title = ps("t", fontName=bold, fontSize=18, textColor=navy, leading=22)
    sub = ps("s", fontSize=9, textColor=colors.HexColor("#5B6678"), leading=12)
    cell = ps("c", fontSize=8.5, leading=10.5)
    now = dt.datetime.now(TZ)
    doc = SimpleDocTemplate(path, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=14 * mm, title="Foydalanuvchilarim")
    story = [Paragraph("Foydalanuvchilarim", title),
             Paragraph("Hisobot vaqti: %s (Toshkent)" % now.strftime("%d.%m.%Y %H:%M"), sub), Spacer(1, 5 * mm)]
    cards = [("Jami foydalanuvchilar", _money(summary["total"])), ("Jami ishlar", _money(summary["works"])),
             ("Ish qilganlar", _money(summary["active"])), ("Ish qilmaganlar", _money(summary["idle"])),
             ("Bugun yangi", _money(summary["new_today"]))]
    big = ps("b", fontName=bold, fontSize=16, textColor=navy, leading=19, alignment=1)
    small = ps("sm", fontSize=8, textColor=colors.HexColor("#5B6678"), leading=10, alignment=1)
    ct = Table([[Paragraph(v, big) for _, v in cards], [Paragraph(k, small) for k, _ in cards]],
               colWidths=[(297 - 24) / 5.0 * mm] * 5)
    ct.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), soft), ("BOX", (0, 0), (-1, -1), 0.6, line),
                            ("LINEAFTER", (0, 0), (-2, -1), 0.6, line), ("TOPPADDING", (0, 0), (-1, 0), 7),
                            ("BOTTOMPADDING", (0, 1), (-1, 1), 6)]))
    story += [ct, Spacer(1, 6 * mm)]
    head = ["№", "Foydalanuvchi", "Username", "Telegram ID", "Ishlar", "Balans (so'm)", "Qo'shilgan", "Oxirgi ish"]
    data = [head]
    has_bal = any(u.get("balance") is not None for u in users)
    for i, u in enumerate(users, 1):
        data.append([str(i), Paragraph(html.escape(_clean(u["name"]) or "—"), cell),
                     ("@" + _clean(u["username"], 22)) if u["username"] else "—", str(u["id"]), str(u["works"]),
                     (_money(u["balance"]) if u.get("balance") is not None else "—") if has_bal else "—",
                     u["joined"] or "—", u["last"] or "—"])
    widths = [10, 62, 36, 28, 16, 28, 26, 26]
    k = (297 - 24) / float(sum(widths))
    t = Table(data, colWidths=[w * k * mm for w in widths], repeatRows=1)
    st = [("FONTNAME", (0, 0), (-1, 0), bold), ("FONTNAME", (0, 1), (-1, -1), reg), ("FONTSIZE", (0, 0), (-1, 0), 8.5),
          ("FONTSIZE", (0, 1), (-1, -1), 8.5), ("BACKGROUND", (0, 0), (-1, 0), navy), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
          ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (0, -1), "CENTER"), ("ALIGN", (4, 0), (5, -1), "RIGHT"),
          ("ALIGN", (6, 0), (7, -1), "CENTER"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, line),
          ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    for r in range(2, len(data), 2):
        st.append(("BACKGROUND", (0, r), (-1, r), soft))
    for r, u in enumerate(users, 1):
        if u["works"] == 0:
            st.append(("TEXTCOLOR", (4, r), (4, r), colors.HexColor("#9AA3B2")))
    t.setStyle(TableStyle(st))
    story.append(t)
    for n in summary.get("notes", []):
        story += [Spacer(1, 4 * mm), Paragraph("Izoh: " + html.escape(n), sub)]

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont(reg, 8)
        canvas.setFillColor(colors.HexColor("#7A8496"))
        canvas.drawRightString(landscape(A4)[0] - 12 * mm, 7 * mm, "%d-bet" % d.page)
        canvas.drawString(12 * mm, 7 * mm, "MaximusX bot")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path


def build_users_pdf(payments=None):
    users, summary = gather(payments)
    fd, path = tempfile.mkstemp(prefix="foydalanuvchilar_", suffix=".pdf")
    os.close(fd)
    make_users_pdf(users, summary, path)
    return path, summary


# ------------------------------------------------------------------ bot
def install(app, helpers):
    from telegram import KeyboardButton, ReplyKeyboardMarkup, Update
    from telegram.constants import ParseMode
    from telegram.ext import ApplicationHandlerStop, MessageHandler, TypeHandler, filters
    admin_id = helpers["admin_id"]
    PANEL = helpers["panel_label"]
    track = helpers["track"]

    def is_admin(update):
        u = update.effective_user
        return bool(u) and int(u.id) == int(admin_id() or 0)

    def kb():
        rows = [[KeyboardButton(B_TODAY), KeyboardButton(B_INCOME)], [KeyboardButton(B_REPORT), KeyboardButton(B_USERS)],
                [KeyboardButton(B_NEWS), KeyboardButton(B_AKSIYA)], [KeyboardButton(B_KASSA), KeyboardButton(B_BACK)]]
        return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True, input_field_placeholder="Admin panel")

    async def mark(update, context):        # har bir yangilanishda: kim yozyapti (bottom_menu admin ekanini bilishi uchun)
        u = update.effective_user
        if u:
            track.set(int(u.id))

    async def show_panel(update, context):
        await update.effective_message.reply_text("🛠 <b>Admin panel</b>\n\nKerakli bo'limni tanlang:", reply_markup=kb(),
                                                  parse_mode=ParseMode.HTML)

    async def send_users(update, context):
        msg = update.effective_message
        status = await msg.reply_text("⏳ Jadval tayyorlanmoqda...")
        path = None
        try:
            path, sm = await asyncio.to_thread(build_users_pdf, helpers.get("payments"))
            with open(path, "rb") as fh:
                await context.bot.send_document(
                    msg.chat_id, fh, filename="Foydalanuvchilarim_%s.pdf" % dt.datetime.now(TZ).strftime("%Y%m%d_%H%M"),
                    caption="👥 Jami foydalanuvchilar: %d\n📝 Jami ishlar: %d\n✅ Ish qilganlar: %d" % (sm["total"], sm["works"], sm["active"]))
            await status.delete()
        except Exception as exc:  # noqa: BLE001
            log.warning("Foydalanuvchilar PDF xatosi", exc_info=True)
            await status.edit_text("⚠️ Jadval tayyorlanmadi: %s: %s" % (type(exc).__name__, str(exc)[:300]))
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass

    async def on_text(update, context):
        msg = update.effective_message
        if not msg or not msg.text or not is_admin(update):
            return
        text = msg.text.strip()
        log.info("Admin panel matni: %r", text)
        if context.user_data.get("ak") and text not in PANEL_BUTTONS and text != PANEL and not text.startswith("/"):
            await set_aksiya(update, context, text)
            raise ApplicationHandlerStop
        if "Yangilik yuborish" in text:
            text = B_NEWS
        if text == PANEL:
            await show_panel(update, context)
        elif text == B_BACK:
            await msg.reply_text("Asosiy menyu 👇", reply_markup=helpers["bottom_menu"]())
        elif text == B_TODAY:
            await send_today(update, context)
        elif text == B_AKSIYA:
            await show_aksiya(update, context)
        elif text == B_KASSA:
            import kassa
            t = await asyncio.to_thread(kassa.totals)
            await msg.reply_text(kassa.report_text(), parse_mode=ParseMode.HTML, reply_markup=kassa._kb(t["left"]))
        elif text == B_INCOME:
            import income
            await income.cmd_admin(update, context)
        elif text == B_REPORT:
            import reports
            await msg.reply_text(reports.MENU_TEXT, parse_mode=ParseMode.HTML, reply_markup=reports.menu_markup())
        elif text == B_NEWS:
            context.user_data["bc"] = {"stage": "wait"}
            await msg.reply_text("📣 Foydalanuvchilarga yuboriladigan xabarni shu yerga yuboring (matn, rasm yoki video — izohi bilan).\nBekor qilish: /cancel")
        elif text == B_USERS:
            await send_users(update, context)
        else:
            return
        raise ApplicationHandlerStop

    async def send_today(update, context):
        msg = update.effective_message
        note = await msg.reply_text("⏳ Hisoblanyapti...")
        try:
            import reports
            now = dt.datetime.now(reports.TZ)
            title, s, e, ps, pe = reports.period_to_date("bugun", now)
            text = await asyncio.to_thread(reports.build, title, s, e, ps, pe, True, True)
            try:
                import rating
                text += rating.summary_text(7)
            except Exception:  # noqa: BLE001
                pass
            await note.edit_text(text[:4000], parse_mode=ParseMode.HTML)
        except Exception:  # noqa: BLE001
            log.warning("Bugungi ko'rsatkichlar xatosi", exc_info=True)
            await note.edit_text("❌ Ko'rsatkichlarni hisoblab bo'lmadi.")

    async def show_aksiya(update, context):
        import aksiya
        pct, until = aksiya.active()
        cur = ("Hozir faol: <b>+%d%%</b>, %s gacha." % (pct, until.strftime("%d.%m.%Y %H:%M"))) if pct else "Hozir aksiya yo'q."
        context.user_data["ak"] = True
        await update.effective_message.reply_text(
            "🎉 <b>Aksiya</b>\n%s\n\nHisob to'ldirganlarga bonus beriladi. Yangi aksiya uchun <b>foiz va kunlar sonini</b> yozing, masalan: <code>10 3</code> (10%% bonus, 3 kun).\n"
            "O'chirish uchun: <code>0</code>\nChiqish uchun boshqa tugmani bosing." % cur, parse_mode=ParseMode.HTML)

    async def set_aksiya(update, context, text):
        import aksiya
        msg = update.effective_message
        nums = re.findall(r"\d+", text)
        context.user_data.pop("ak", None)
        if not nums:
            await msg.reply_text("Raqam yozing. Masalan: 10 3")
            context.user_data["ak"] = True
            return
        pct = int(nums[0])
        if pct == 0:
            aksiya.stop()
            await msg.reply_text("✅ Aksiya o'chirildi.")
            return
        days = int(nums[1]) if len(nums) > 1 else 3
        if not 1 <= pct <= aksiya.MAX_PCT or not 1 <= days <= 30:
            await msg.reply_text("Foiz 1–%d, kunlar 1–30 oralig'ida bo'lsin. Masalan: 10 3" % aksiya.MAX_PCT)
            context.user_data["ak"] = True
            return
        until = aksiya.start(pct, days)
        ok, err = await aksiya.announce(context.bot, pct, until)
        await msg.reply_text("✅ Aksiya boshlandi: +%d%%, %s gacha.\n%s" % (
            pct, until.strftime("%d.%m.%Y"),
            "📢 Kanalga post joylandi." if ok else "⚠️ Kanalga joylab bo'lmadi: " + err))

    async def cmd_users(update, context):
        if is_admin(update):
            await send_users(update, context)
            raise ApplicationHandlerStop

    from telegram.ext import CommandHandler
    app.add_handler(TypeHandler(Update, mark), group=-16)
    app.add_handler(CommandHandler("foydalanuvchilar", cmd_users), group=-15)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text), group=-15)
