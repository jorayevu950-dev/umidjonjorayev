# -*- coding: utf-8 -*-
"""Claude kaliti va krediti nazorati (faqat admin uchun xabar) + foydalanuvchiga xavfsiz xato matni.

1) Har 30 daqiqada juda kichik sinov so'rovi yuboradi (narxi deyarli nol):
   - kalit yaroqsiz / muddati tugagan (401, 403)  -> adminga xabar
   - kredit tugagan                                  -> adminga xabar
   Muammo davom etsa har 6 soatda eslatadi; tuzalsa "tiklandi" deb xabar beradi.
2) Kredit to'ldirilgach ai_engine ichidagi "o'lik provayder" belgisini o'zi tozalaydi,
   shunda botni qayta ishga tushirish shart bo'lmaydi.
3) friendly(exc): foydalanuvchiga xom API xatosi o'rniga tushunarli matn qaytaradi.

Sozlash (ixtiyoriy, Railway Variables):
  AIKEY_CHECK_MIN   - tekshiruv oralig'i daqiqada (standart 30, 0 = o'chirilgan)
  AIKEY_CHECK_MODEL - sinov uchun model (standart claude-haiku-5-5)
"""
import asyncio
import html
import json
import logging
import os
import time
import urllib.error
import urllib.request

log = logging.getLogger("aikey")

_st = {"bad": "", "since": 0.0, "last_alert": 0.0}
REMIND_SEC = 6 * 3600


def friendly(exc):
    """Foydalanuvchiga ko'rsatiladigan qisqa matn (texnik tafsilotsiz)."""
    s = str(exc).lower()
    if any(w in s for w in ("401", "403", "authentication", "api-key", "api key", "credit balance", "billing",
                            "invalid x-api", "permission", "quota")):
        return "Tizimda vaqtincha nosozlik bor. Administrator xabardor qilindi, birozdan so'ng qayta urinib ko'ring."
    if any(w in s for w in ("429", "overloaded", "529", "503", "502", "500", "band")):
        return "Tizim hozir band. 1-2 daqiqadan so'ng qayta urinib ko'ring."
    if any(w in s for w in ("timeout", "timed out", "vaqt")):
        return "Vaqt tugadi. Qayta urinib ko'ring."
    return "Kutilmagan xato. Qayta urinib ko'ring, takrorlansa administratorga yozing."


def _probe():
    """('ok'|'key'|'credit'|'skip', tafsilot)"""
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if not key:
        return "skip", "kalit kiritilmagan"
    base = (os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com").rstrip("/")
    model = (os.environ.get("AIKEY_CHECK_MODEL") or "claude-haiku-5-5").strip()
    body = json.dumps({"model": model, "max_tokens": 1,
                       "messages": [{"role": "user", "content": "1"}]}).encode()
    req = urllib.request.Request(
        base + "/v1/messages", data=body, method="POST",
        headers={"x-api-key": key, "anthropic-version": os.environ.get("ANTHROPIC_VERSION") or "2023-06-01",
                 "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return "ok", str(r.status)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            detail = ""
        low = detail.lower()
        if e.code in (401, 403):
            return "key", detail
        if e.code == 400 and ("credit" in low or "billing" in low):
            return "credit", detail
        if e.code == 402:
            return "credit", detail
        return "skip", "%s %s" % (e.code, detail[:100])
    except Exception as exc:  # noqa: BLE001  (tarmoq uzilishi va h.k.)
        return "skip", str(exc)[:100]


def _revive_engine():
    """Claude tuzalgach ai_engine dagi faqat "claude" o'lik belgisini tozalaydi (boshqa provayderlarga tegmaydi)."""
    try:
        import ai_engine
        d = getattr(ai_engine, "_DEAD", None)
        lock = getattr(ai_engine, "_DEAD_LOCK", None)
        if d and d.get("claude"):
            if lock:
                with lock:
                    d.pop("claude", None)
            else:
                d.pop("claude", None)
            log.info("ai_engine: claude belgisi tozalandi")
    except Exception:  # noqa: BLE001
        log.warning("ai_engine ni tiklab bo'lmadi", exc_info=True)


TEXT = {
    "key": ("🔑 <b>Claude kaliti ishlamayapti</b>\n"
            "Kalit yaroqsiz yoki muddati tugagan. Bot va sayt buyurtmalari bajarilmaydi.\n\n"
            "Tuzatish: console.anthropic.com → API keys → yangi kalit (muddat: «Никогда») → "
            "Railway Variables → <code>ANTHROPIC_API_KEY</code> ni almashtiring."),
    "credit": ("💳 <b>Claude krediti tugadi</b>\n"
               "Bot va sayt buyurtmalari bajarilmaydi.\n\n"
               "Tuzatish: console.anthropic.com → Billing → balansni to'ldiring. "
               "To'ldirgach bot o'zi tiklanadi (30 daqiqagacha)."),
}


async def _alert(app, admin, text):
    if not admin:
        return
    try:
        await app.bot.send_message(admin, text, parse_mode="HTML")
    except Exception:  # noqa: BLE001
        log.warning("Adminga xabar yuborilmadi", exc_info=True)


async def _loop(app, admin_fn):
    minutes = int(os.environ.get("AIKEY_CHECK_MIN") or 30)
    if minutes <= 0:
        return
    await asyncio.sleep(150)
    while True:
        try:
            state, detail = await asyncio.to_thread(_probe)
            admin = admin_fn() if callable(admin_fn) else None
            now = time.time()
            if state in ("key", "credit"):
                log.warning("Claude tekshiruvi: %s (%s)", state, detail[:120])
                if _st["bad"] != state or now - _st["last_alert"] > REMIND_SEC:
                    if _st["bad"] != state:
                        _st["since"] = now
                    _st["bad"] = state
                    _st["last_alert"] = now
                    await _alert(app, admin, TEXT[state])
            elif state == "ok":
                if _st["bad"]:
                    await asyncio.to_thread(_revive_engine)
                    _st["bad"] = ""
                    await _alert(app, admin, "✅ <b>Claude yana ishlayapti.</b> Buyurtmalar bajariladi.")
                else:
                    await asyncio.to_thread(_revive_engine)
        except Exception:  # noqa: BLE001
            log.warning("Kalit tekshiruvi xatosi", exc_info=True)
        await asyncio.sleep(max(5, minutes) * 60)


def install(application, helpers):
    application.create_task(_loop(application, helpers.get("admin_id")))
    log.info("Claude kaliti nazorati yoqildi")
