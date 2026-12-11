# -*- coding: utf-8 -*-
"""📸 3x4 rasm: foydalanuvchi rasmidagi bosh (yuz o'zgarmaydi) tayyor kostyum ustiga qo'yiladi; 10x15 sm varaq (8 ta) beriladi."""
import asyncio
import base64
import html
import io
import json
import logging
import os
import re
import threading

from PIL import Image, ImageDraw, ImageFont

try:
    import foto34eng as E
    ENGINE_ERR = None
except Exception as _exc:  # noqa: BLE001  (cv2/numpy o'rnatilmagan bo'lishi mumkin)
    E = None
    ENGINE_ERR = str(_exc)

_REPAIR = {"running": False, "done": False, "log": ""}


def _run(cmd):
    import subprocess
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=420)
    return r.returncode, (r.stdout + r.stderr)[-300:]


def repair_cv2():
    """Serverda libxcb yo'q bo'lsa: to'liq opencv o'rniga headless variantini o'rnatadi (apt kerak emas)."""
    global E, ENGINE_ERR
    import importlib
    import sys
    if _REPAIR["running"] or E is not None:
        return
    _REPAIR["running"] = True
    try:
        py = [sys.executable, "-m", "pip"]
        if _run(py + ["--version"])[0] != 0:
            import shutil
            if shutil.which("uv"):
                py = ["uv", "pip", "--python", sys.executable]
            else:
                _run([sys.executable, "-m", "ensurepip", "--upgrade"])
        uninstall = (py + ["uninstall", "-y"]) if py[0] != "uv" else (py + ["uninstall"])
        _run(uninstall + ["opencv-python", "opencv-contrib-python", "opencv-python-headless"])
        code, out = _run(py + ["install", "--no-deps", "--force-reinstall", "opencv-python-headless"])
        _REPAIR["log"] = out
        log.warning("cv2 qayta o'rnatildi (kod %s): %s", code, out[-150:])
        for m in [k for k in sys.modules if k == "cv2" or k.startswith("cv2.") or k == "foto34eng"]:
            sys.modules.pop(m, None)
        import foto34eng as eng
        importlib.reload(eng)
        E, ENGINE_ERR = eng, None
        log.warning("3x4 xizmati ishga tushdi")
        threading.Thread(target=_warm_bg, daemon=True).start()
    except Exception as exc:  # noqa: BLE001
        ENGINE_ERR = str(exc)
        log.warning("cv2 ni tuzatib bo'lmadi: %s", exc)
    finally:
        _REPAIR["running"] = False
        _REPAIR["done"] = True

log = logging.getLogger("foto34")
LABEL = "📸 3x4 rasm"
DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kostyum")
_SEM = threading.Semaphore(2)


def _env(name, default):
    raw = "".join(ch for ch in str(os.environ.get(name) or "") if ch.isdigit())
    return int(raw) if raw else default


P1 = _env("FOTO_NARX", 2000)          # 1 varaq (10x15 sm)
PB = _env("FOTO_NARX_KO", 1600)       # ko'p olinganda har bir varaq
FROM = _env("FOTO_KO_DAN", 8)         # shu sondan boshlab arzon narx
QTY = (1, 2, 3, 4, 5, 8, 10)


def price(n):
    return n * (PB if n >= FROM else P1)


def money(n):
    return "{:,}".format(int(n)).replace(",", " ")


def costumes(g):
    d = os.path.join(DIR, g)
    if not os.path.isdir(d):
        return []
    return sorted((f for f in os.listdir(d) if f.lower().endswith(".png")), key=lambda x: int(re.sub(r"\D", "", x) or 0))


_PREV = {}


def preview_sheet(g):
    """Kostyumlar nomerlangan bitta rasm."""
    if g in _PREV:
        return _PREV[g]
    files = costumes(g)
    tw, th = 260, 300
    cols = min(3, max(1, len(files)))
    rows = (len(files) + cols - 1) // cols
    sh = Image.new("RGB", (cols * tw + (cols + 1) * 10, rows * th + (rows + 1) * 10), (214, 222, 235))
    d = ImageDraw.Draw(sh)
    try:
        f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
    except Exception:  # noqa: BLE001
        f = ImageFont.load_default()
    for i, name in enumerate(files):
        im = Image.open(os.path.join(DIR, g, name)).convert("RGBA")
        bb = im.getbbox()
        if bb:
            im = im.crop(bb)
        im.thumbnail((tw, th), Image.LANCZOS)
        x = 10 + (i % cols) * (tw + 10) + (tw - im.width) // 2
        y = 10 + (i // cols) * (th + 10) + (th - im.height) // 2
        sh.paste(im, (x, y), im)
        bx, by = 10 + (i % cols) * (tw + 10), 10 + (i // cols) * (th + 10)
        d.ellipse([bx + 4, by + 4, bx + 50, by + 50], fill=(20, 60, 140))
        d.text((bx + 27, by + 27), str(i + 1), fill="white", font=f, anchor="mm")
    b = io.BytesIO()
    sh.save(b, "JPEG", quality=88)
    _PREV[g] = b.getvalue()
    return _PREV[g]


def vision_box(bgr):
    import cv2
    import ai_engine
    import config
    import visionread
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    h, w = bgr.shape[:2]
    prompt = ('Rasmda tushgan YAGONA odam yuzini toping. Faqat JSON qaytaring: {"x":..,"y":..,"w":..,"h":..}. '
              "Koordinatalar rasm eni/bo'yining 0..1000 qismida (x chapdan, y yuqoridan). Quti qoshlar tepasidan "
              "iyak pastigacha va yuzning chap-o'ng chetigacha bo'lsin (soch kirmasin). Yuz bo'lmasa {} qaytaring.")
    content = [{"type": "text", "text": prompt},
               {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(visionread._jpeg(buf.tobytes())).decode("ascii")}}]
    models = ai_engine._models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""), [config.ANTHROPIC_MODEL])
    for model in models:
        try:
            out = ai_engine._anthropic_raw(model, content, 300, "Faqat JSON qaytar.", 60)
        except Exception:  # noqa: BLE001
            continue
        t = re.sub(r"^```(?:json)?|```$", "", (out or "").strip(), flags=re.M)
        i, j = t.find("{"), t.rfind("}")
        try:
            js = json.loads(t[i:j + 1])
        except ValueError:
            continue
        if all(k in js for k in "xywh") and js["w"] > 40:
            return (int(js["x"] * w / 1000), int(js["y"] * h / 1000), int(js["w"] * w / 1000), int(js["h"] * h / 1000))
    return None


def build(raw, g, n, bg):
    path = os.path.join(DIR, g, costumes(g)[n - 1])
    with _SEM:
        return E.make_photo(raw, path, bg, vision_fn=vision_box)


# ------------------------------------------------------------------ bot
def _warm_bg():
    try:
        if E is not None:
            E.warm()
    except Exception:  # noqa: BLE001
        log.warning("rembg isitilmadi", exc_info=True)


def install(app, helpers):
    threading.Thread(target=_warm_bg, daemon=True).start()
    if E is None and ENGINE_ERR and ("libxcb" in ENGINE_ERR or "libGL" in ENGINE_ERR or "cv2" in ENGINE_ERR):
        threading.Thread(target=repair_cv2, daemon=True).start()
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K, InputFile
    from telegram.constants import ParseMode
    from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters
    H = helpers

    def kb_gender():
        return K([[B("👨 Erkak kostyumi", callback_data="f34:g:erkak"), B("👩 Ayol kostyumi", callback_data="f34:g:ayol")],
                  [B("❌ Bekor", callback_data="f34:no")]])

    def kb_costume(g):
        k = len(costumes(g))
        rows = [[B(str(i), callback_data="f34:c:%d" % i) for i in range(1, k + 1)][j:j + 5] for j in range(0, k, 5)]
        rows = [r for r in rows if r]
        rows.append([B("⬅️ Orqaga", callback_data="f34:back"), B("❌ Bekor", callback_data="f34:no")])
        return K(rows)

    def kb_bg():
        return K([[B("⚪ Oq fon", callback_data="f34:b:oq"), B("🔵 Ko'k fon", callback_data="f34:b:kok")],
                  [B("⬅️ Orqaga", callback_data="f34:cb"), B("❌ Bekor", callback_data="f34:no")]])

    def kb_qty():
        rows, cur = [], []
        for q in QTY:
            cur.append(B("%d varaq · %s" % (q, money(price(q))), callback_data="f34:q:%d" % q))
            if len(cur) == 2:
                rows.append(cur)
                cur = []
        if cur:
            rows.append(cur)
        rows.append([B("⬅️ Orqaga", callback_data="f34:bb"), B("❌ Bekor", callback_data="f34:no")])
        return K(rows)

    def kb_final(free):
        return K([[B("✅ Olish", callback_data="f34:ok")],
                  [B("👔 Boshqa kostyum", callback_data="f34:again"), B("🎨 Fonni almashtirish", callback_data="f34:bgsw")],
                  [B("❌ Bekor", callback_data="f34:no")]])

    async def start(update, context):
        if E is None and _REPAIR["running"]:
            await update.effective_message.reply_text("📸 Xizmat sozlanmoqda, 2-3 daqiqadan keyin qayta urinib ko'ring.")
            return
        if E is None:
            log.error("3x4 ishlamayapti: %s", ENGINE_ERR)
            adm = ""
            aid = H.get("admin_id")
            if aid and int(update.effective_user.id) == int(aid() or 0):
                adm = "\n\n🛠 Admin: requirements.txt ga <code>opencv-python-headless</code> va <code>numpy</code> qo'shing.\nXato: %s" % html.escape(str(ENGINE_ERR)[:150])
            await update.effective_message.reply_text("📸 Bu xizmat hozircha sozlanmagan. Keyinroq urinib ko'ring." + adm, parse_mode=ParseMode.HTML)
            return
        context.user_data["f34"] = {"stage": "g"}
        await update.effective_message.reply_text(
            "📸 <b>3x4 rasm</b>\n\nRasmingizdagi <b>yuz o'zgarmaydi</b> — faqat kiyim kostyumga almashtiriladi, fon oq yoki ko'k bo'ladi.\n\n"
            "💰 Narx (10x15 sm varaq, har varaqda 8 ta 3x4):\n• 1 varaq — <b>%s</b> so'm\n• 2 varaq — <b>%s</b> so'm\n• %d va undan ko'p — har varaq <b>%s</b> so'm\n\n"
            "Kostyum turini tanlang:" % (money(P1), money(price(2)), FROM, money(PB)),
            reply_markup=kb_gender(), parse_mode=ParseMode.HTML)

    async def run_photo(context, chat_id, st, status):
        try:
            im = await asyncio.wait_for(asyncio.to_thread(build, st["raw"], st["g"], st["c"], st["bg"]), timeout=120)
        except E.FotoError as exc:
            await status.edit_text("❗ " + str(exc) + "\n\nBoshqa rasm yuboring.")
            return False
        except Exception as exc:  # noqa: BLE001
            log.warning("3x4 xatosi", exc_info=True)
            await status.edit_text("❌ Tayyorlab bo'lmadi. Yuzi aniq, yorug'da, old tomondan tushgan rasm yuboring.\n" + html.escape(str(exc)[:80]))
            return False
        st["img"] = im
        pv = im.resize((300, 400), Image.LANCZOS)
        b = io.BytesIO()
        pv.save(b, "JPEG", quality=88)
        b.seek(0)
        await status.delete()
        await context.bot.send_photo(chat_id, b, caption="Natija (kichik ko'rinish). Yuzingiz asl rasmdagidek. Yoqsa «✅ Olish» ni bosing.",
                                     reply_markup=kb_final(False))
        st["stage"] = "final"
        return True

    async def on_msg(update, context):
        msg = update.effective_message
        if not msg:
            return
        text = (msg.text or "").strip()
        if text == LABEL:
            await start(update, context)
            raise ApplicationHandlerStop
        st = context.user_data.get("f34")
        if not st:
            return
        if text.startswith("/") or text in H.get("labels", ()):
            context.user_data.pop("f34", None)
            return
        if st.get("stage") != "photo":
            return
        raw = None
        if getattr(msg, "photo", None):
            f = await context.bot.get_file(msg.photo[-1].file_id)
            raw = bytes(await f.download_as_bytearray())
        elif getattr(msg, "document", None) and (msg.document.mime_type or "").startswith("image/"):
            if (msg.document.file_size or 0) > 15 * 1024 * 1024:
                await msg.reply_text("Rasm 15 MB dan oshmasin.")
                raise ApplicationHandlerStop
            f = await context.bot.get_file(msg.document.file_id)
            raw = bytes(await f.download_as_bytearray())
        else:
            await msg.reply_text("Rasmingizni yuboring (foto yoki rasm fayli).")
            raise ApplicationHandlerStop
        st["raw"] = raw
        status = await msg.reply_text("⏳ Tayyorlanmoqda, 10–30 soniya...")
        await run_photo(context, msg.chat_id, st, status)
        raise ApplicationHandlerStop

    async def deliver(context, chat_id, uid, st, qmsg):
        n = st["n"]
        cost = price(n)
        charged = False
        if cost and not H["is_free"](uid):
            pay = H["payments"]
            if pay.get_balance(uid) < cost or not pay.take_balance(uid, cost, reason="foto34"):
                await context.bot.send_message(chat_id, "❗ Balans yetmaydi (kerak: %s so'm). «💳 Balans va to'lov» orqali to'ldiring va «✅ Olish» ni qayta bosing." % money(cost))
                return False
            charged = True
        try:
            im = st["img"]
            sh = await asyncio.to_thread(E.sheet, im, 8)
            single = await asyncio.to_thread(E.to_jpeg, im.resize((E.CW, E.CH), Image.LANCZOS), 200)
            pdf = await asyncio.to_thread(E.sheets_pdf, sh, n)
            sjpg = await asyncio.to_thread(E.to_jpeg, sh, 300)
            await context.bot.send_document(chat_id, InputFile(io.BytesIO(single), filename="3x4_rasm.jpg"), caption="✅ 3x4 rasm (600×800)")
            await context.bot.send_document(chat_id, InputFile(io.BytesIO(sjpg), filename="10x15_varaq.jpg"),
                                            caption="🖨 10x15 sm varaq (8 ta 3x4), 300 dpi")
            await context.bot.send_document(chat_id, InputFile(io.BytesIO(pdf), filename="10x15_%d_varaq.pdf" % n),
                                            caption="📄 Chop etish uchun PDF: %d varaq" % n)
            return True
        except Exception:  # noqa: BLE001
            log.warning("3x4 yuborishda xato", exc_info=True)
            if charged:
                try:
                    H["payments"].add_balance(uid, cost, "foto34:refund")
                except Exception:  # noqa: BLE001
                    pass
            await context.bot.send_message(chat_id, "❌ Yuborib bo'lmadi" + (", pul qaytarildi" if charged else "") + ". Qayta urinib ko'ring.")
            return False

    async def on_cb(update, context):
        q = update.callback_query
        await H["safe_answer"](q)
        st = context.user_data.get("f34")
        parts = q.data.split(":")
        act = parts[1]
        chat_id = q.message.chat_id
        if act == "no" or not st:
            context.user_data.pop("f34", None)
            try:
                await q.message.edit_reply_markup(reply_markup=None)
            except Exception:  # noqa: BLE001
                pass
            await context.bot.send_message(chat_id, "❌ Yopildi." if act == "no" else "Seans tugagan. «📸 3x4 rasm» ni qayta oching.")
            raise ApplicationHandlerStop
        if act == "g" and parts[2] in ("erkak", "ayol"):
            st.update(stage="c", g=parts[2])
            if not costumes(parts[2]):
                await q.message.edit_text("Bu bo'limda hozircha kostyum yo'q.")
                raise ApplicationHandlerStop
            await q.message.delete()
            await context.bot.send_photo(chat_id, preview_sheet(parts[2]), caption="Kostyum raqamini tanlang:", reply_markup=kb_costume(parts[2]))
        elif act == "back":
            await q.message.delete()
            await start_msg(context, chat_id)
        elif act == "c" and st.get("g"):
            k = int(parts[2])
            if 1 <= k <= len(costumes(st["g"])):
                st.update(c=k, stage="b")
                await q.message.edit_caption(caption="Kostyum №%d tanlandi. Fonni tanlang:" % k, reply_markup=kb_bg())
        elif act == "cb":
            await q.message.edit_caption(caption="Kostyum raqamini tanlang:", reply_markup=kb_costume(st["g"]))
        elif act == "b" and parts[2] in E.BG:
            st.update(bg=parts[2])
            if st.get("raw") and st.get("n"):
                status = await context.bot.send_message(chat_id, "⏳ Fon almashtirilmoqda...")
                await run_photo(context, chat_id, st, status)
            else:
                st["stage"] = "q"
                await q.message.edit_caption(caption="Nechta 10x15 varaq kerak? (har varaqda 8 ta 3x4)", reply_markup=kb_qty())
        elif act == "bb":
            await q.message.edit_caption(caption="Fonni tanlang:", reply_markup=kb_bg())
        elif act == "q" and st.get("stage") == "q":
            n = int(parts[2])
            if n in QTY:
                st.update(n=n, stage="photo")
                await q.message.edit_caption(caption="Tanlandi: kostyum №%d, %s fon, %d varaq — %s so'm." % (
                    st["c"], "oq" if st["bg"] == "oq" else "ko'k", n, money(price(n))), reply_markup=None)
                await context.bot.send_message(
                    chat_id, "📷 Endi rasmingizni yuboring.\n\nTalab: yuz aniq, yorug'da, old tomondan, bitta odam. "
                             "Rasmni <b>fayl</b> qilib yuborsangiz sifati yaxshiroq bo'ladi. To'lov rasm yoqqandan keyin olinadi.",
                    parse_mode=ParseMode.HTML)
        elif act == "again":
            st.update(stage="g")
            st.pop("img", None)
            await context.bot.send_message(chat_id, "Kostyum turini tanlang:", reply_markup=kb_gender())
        elif act == "bgsw":
            st["bg"] = "kok" if st.get("bg") == "oq" else "oq"
            status = await context.bot.send_message(chat_id, "⏳ Fon almashtirilmoqda...")
            await run_photo(context, chat_id, st, status)
        elif act == "ok" and st.get("stage") == "final" and st.get("img") is not None:
            ok = await deliver(context, chat_id, update.effective_user.id, st, q.message)
            if ok:
                context.user_data.pop("f34", None)
        raise ApplicationHandlerStop

    async def start_msg(context, chat_id):
        context.user_data["f34"] = {"stage": "g"}
        await context.bot.send_message(chat_id, "Kostyum turini tanlang:", reply_markup=kb_gender())

    app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, on_msg), group=-6)
    app.add_handler(CallbackQueryHandler(on_cb, pattern="^f34:"), group=-6)
