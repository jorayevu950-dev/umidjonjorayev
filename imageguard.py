# -*- coding: utf-8 -*-
"""Hujjatdagi rasmlarni tekshiradi: takrorlarni olib tashlaydi, mavzuga mos kelmaydiganini qo'ymaydi."""
import base64
import hashlib
import io
import logging
import os

log = logging.getLogger(__name__)
LAST = {}          # oxirgi ishning rasm diagnostikasi (admin uchun)

SYSTEM = "Sen talaba hujjatiga rasm tanlaydigan qattiqqo'l muharrirsan. Faqat YES yoki NO deb javob ber."
PROMPT = ("Hujjat mavzusi: «{topic}». Bo'lim: «{title}».\n"
          "Bu rasm shu bo'limga ANIQ va tushunarli ILLYUSTRATSIYA bo'ladimi? NO deb javob ber, agar: rasm tasodifiy hujjat/lavha/"
          "plakat/skrinshot/matn surati bo'lsa; asosiy matni chet tilida (bizga tushunarsiz) bo'lsa; mavzuga bevosita aloqasi "
          "bo'lmasa; logotip, xarita yoki sifatsiz/zerikarli surat bo'lsa. Faqat mavzuga mos aniq tasvirgina YES.\nFaqat: YES yoki NO")


def _md5(path):
    return hashlib.md5(open(path, "rb").read()).hexdigest()


def _jpeg(path, side=700):
    from PIL import Image
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((side, side))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=80)
        return b.getvalue()


def _check(path, topic, title):
    """True=mos, False=mos emas, None=tekshirib bo'lmadi."""
    try:
        import ai_engine
        import config
        import visionread
        if not visionread.available():
            return None
        content = [{"type": "text", "text": PROMPT.format(topic=topic, title=title)},
                   {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                "data": base64.b64encode(_jpeg(path)).decode("ascii")}}]
        models = ai_engine._models_of(getattr(config, "ANTHROPIC_VISION_MODEL", ""), [config.ANTHROPIC_MODEL])
        for m in models:
            try:
                ans = (ai_engine._anthropic_raw(m, content, 10, SYSTEM, 40) or "").strip().upper()
                return ans.startswith("YES")
            except Exception as exc:  # noqa: BLE001
                log.info("Rasm tekshiruvi xatosi: %s", str(exc)[:120])
    except Exception:  # noqa: BLE001
        log.info("Rasm tekshiruvi ishlamadi", exc_info=True)
    return None


def clean_doc_images(data, strict=True):
    """data['chapters'][*]['subs'][*]['image'] ni tozalaydi. Qaytaradi: (qoldi, olib tashlandi)."""
    topic = data.get("topic") or ""
    seen, kept, dropped = set(), 0, 0
    for ch in data.get("chapters") or []:
        for sub in ch.get("subs") or []:
            p = sub.get("image")
            if not p:
                continue
            ok = False
            try:
                if os.path.exists(p):
                    h = _md5(p)
                    if h in seen:
                        ok = False            # aynan bir xil rasm takrorlangan
                    else:
                        if strict:
                            res = _check(p, topic, sub.get("title") or ch.get("title") or "")
                            ok = res is True  # mos deb tasdiqlanmasa qo'ymaymiz (noto'g'ri rasmdan ko'ra rasmsiz yaxshi)
                        else:
                            ok = True
                        if ok:
                            seen.add(h)
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                kept += 1
            else:
                dropped += 1
                for k in ("image", "image_caption", "image_credit"):
                    sub.pop(k, None)
    return kept, dropped


def ensure_doc_images(data, want, img_dir, stamp):
    """Hujjatga `want` ta mos rasm qo'yadi: eskilarini tekshiradi, yetmasa slayd rasm qidirgichi (Pixabay/Wikimedia + Claude
    tekshiruvi, kerak bo'lsa generatsiya) bilan to'ldiradi. Qaytaradi: qo'yilgan rasmlar soni."""
    want = 6 if want is None or int(want) < 0 else min(int(want), 6)
    if want <= 0:
        return 0
    LAST.clear()
    LAST["want"] = want
    LAST["kept_old"] = clean_doc_images(data, strict=True)
    subs = [s for ch in data.get("chapters") or [] for s in ch.get("subs") or []]
    have = sum(1 for s in subs if s.get("image") and os.path.exists(s.get("image")))
    need = want - have
    if need > 0 and subs:
        cand = [s for s in subs if not s.get("image")]
        if need < len(cand):
            step = len(cand) / need
            cand = [cand[int(k * step)] for k in range(need)]
        pseudo = {"topic": data.get("topic"), "slides": []}
        for s in cand:
            pseudo["slides"].append({
                "title": s.get("title") or "",
                "bullets": [str(p)[:160] for p in (s.get("paras") or [])[:2]],
                "image_query": s.get("image_query") or "",
                "image_caption": s.get("title") or "",
            })
        try:
            import slide_photos
            LAST["fill"] = slide_photos.fill_all(pseudo, img_dir, stamp + "_d")
        except Exception as exc:  # noqa: BLE001
            LAST["error"] = str(exc)[:150]
            log.warning("Hujjat rasmlarini to'ldirib bo'lmadi", exc_info=True)
        for s, ps in zip(cand, pseudo["slides"]):
            if ps.get("image") and os.path.exists(ps["image"]):
                s["image"] = ps["image"]
                import re as _re
                t = _re.sub(r"^\s*\d+(\.\d+)*\.?\s*", "", str(s.get("title") or ""))
                s["image_caption"] = t[:110]
                s["image_credit"] = ps.get("image_source") or "bepul rasm banki"
    clean_doc_images(data, strict=False)       # takrorlarni olib tashlash
    LAST["final"] = sum(1 for s in subs if s.get("image"))
    return LAST["final"]
