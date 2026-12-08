"""Rasmdagi masala matnini AI (Claude vision) orqali o'qish — OCR o'qiy olmasa zaxira."""
import base64
import io
import logging

import ai_engine
import config

log = logging.getLogger(__name__)

SYSTEM = ("Sen rasmdagi matnni aniq ko'chiruvchi o'qish dasturisan. Faqat rasmdagi matnni "
          "o'zgartirmasdan, to'liq qaytarasan. Izoh, tarjima yoki yechim yozmaysan.")
PROMPT = ("Rasmdagi matnni (masala sharti, formulalar, jadvallar, kod) to'liq ko'chirib yoz. "
          "Rasmda matn yo'q yoki o'qib bo'lmasa, faqat: NOTEXT")


def _jpeg(raw):
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        # kichik rasmlarni kattalashtirish, kattalarini cheklash
        if max(w, h) < 1000:
            k = 1000 / max(w, h)
            im = im.resize((int(w * k), int(h * k)), Image.LANCZOS)
        elif max(w, h) > 2000:
            k = 2000 / max(w, h)
            im = im.resize((int(w * k), int(h * k)), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=90)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return raw


def available():
    try:
        return bool(getattr(config, "ANTHROPIC_API_KEY", "")) and not ai_engine._is_dead("claude")
    except Exception:  # noqa: BLE001
        return False


def read_text(raw):
    """Rasm baytlaridan matn. Topilmasa ''."""
    if not available():
        return ""
    content = [
        {"type": "text", "text": PROMPT},
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                     "data": base64.b64encode(_jpeg(raw)).decode("ascii")}},
    ]
    models = ai_engine._models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""),
                                  [config.ANTHROPIC_MODEL])
    for model in models:
        try:
            text = ai_engine._anthropic_raw(model, content, 1500, SYSTEM, 45)
            text = (text or "").strip()
            if text and text.upper() != "NOTEXT":
                return text
            return ""
        except Exception as exc:  # noqa: BLE001
            log.warning("vision OCR xatosi (%s): %s", model, str(exc)[:150])
    return ""
