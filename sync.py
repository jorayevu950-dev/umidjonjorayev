# -*- coding: utf-8 -*-
"""
Bot -> sayt sinxronlash moduli.

Botda yangi foydalanuvchi / ish / to'lov paydo bo'lganda, ma'lumotni sayt
API ga yuboradi — shunda foydalanuvchi o'z ishlarini saytdagi
"Mening ishlarim" dan, admin esa saytdagi Admin paneldan ko'radi.

Ulash: config.py da SITE_API_URL va SYNC_SECRET to'g'ri bo'lsin
(keys.txt ga SYNC_SECRET=... yozing — Netlify env dagi qiymat bilan bir xil).

Bu modul hech qachon botni to'xtatmaydi: API ishlamasa, xato jimgina
o'tkazib yuboriladi (logga yoziladi, xolos).
"""

import json
import logging
import urllib.request

import config

log = logging.getLogger(__name__)


def _post(payload):
    """Sayt API ga /sync so'rovi. Muvaffaqiyatli bo'lsa True, bo'lmasa False."""
    if not getattr(config, "SYNC_SECRET", ""):
        return False
    try:
        req = urllib.request.Request(
            config.SITE_API_URL.rstrip("/") + "/sync",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Sync-Secret": config.SYNC_SECRET,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception as e:  # noqa: BLE001 - sinxronlash botni to'xtatmasin
        log.warning("Saytga sinxronlashda xato: %s", e)
        return False


def sync_user(tg_id, username=None, first_name=None, photo_url=None):
    """Foydalanuvchi saytdagi ro'yxatda paydo bo'lishi uchun."""
    return _post({
        "type": "user",
        "data": {
            "telegram_id": int(tg_id),
            "username": username,
            "first_name": first_name,
            "photo_url": photo_url,
        },
    })


def sync_work(tg_id, kind, topic, size=None, status="pending", file_name=None):
    """Botda yaratilgan ishni saytga yozish."""
    return _post({
        "type": "work",
        "data": {
            "telegram_id": int(tg_id),
            "kind": kind,
            "topic": topic,
            "size": str(size) if size is not None else None,
            "status": status,
            "file_name": file_name,
        },
    })


def sync_payment(tg_id, amount, method=None, status="pending", proof=None):
    """Botga kelgan to'lovni saytdagi admin panelga yozish."""
    return _post({
        "type": "payment",
        "data": {
            "telegram_id": int(tg_id),
            "amount": float(amount),
            "method": method,
            "status": status,
            "proof": proof,
        },
    })
