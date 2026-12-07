# -*- coding: utf-8 -*-
"""
Bot -> sayt sinxronlash moduli.

Botda yangi foydalanuvchi / ish / to'lov paydo bo'lganda, ma'lumotni sayt
API ga yuboradi — shunda foydalanuvchi o'z ishlarini saytdagi
"Mening ishlarim" dan, admin esa saytdagi Admin paneldan ko'radi.

Ulash: config.py da SITE_API_URL va SYNC_SECRET to'g'ri bo'lsin
(keys.txt ga SYNC_SECRET=... yozing — Netlify env dagi qiymat bilan bir xil).

Bu modul hech qachon botni to'xtatmaydi: so'rov alohida daemon oqimda
yuboriladi, API ishlamasa xato jimgina o'tkazib yuboriladi.
"""

import json
import logging
import threading
import urllib.request

import config

log = logging.getLogger(__name__)


def _post(payload):
    """Sayt API ga /sync so'rovi (daemon oqimda — botni kutturmaydi)."""
    if not getattr(config, "SYNC_SECRET", ""):
        return False

    def _send():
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

    threading.Thread(target=_send, daemon=True).start()
    return True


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


def sync_work(tg_id, kind, topic, size=None, status="done", file_name=None):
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


def sync_payment(tg_id, amount, method=None, status="pending", proof=None, payment_id=None):
    """Botga kelgan to'lovni saytdagi admin panelga yozish.

    payment_id berilsa, bir xil to'lov qayta-qayta yozilmaydi — holati
    yangilanadi (masalan chek: pending -> approved).
    """
    data = {
        "telegram_id": int(tg_id),
        "amount": float(amount),
        "method": method,
        "status": status,
        "proof": proof,
    }
    if payment_id is not None:
        data["id"] = payment_id
    return _post({"type": "payment", "data": data})


def sync_login(code, tg_id, username=None, first_name=None):
    """Saytga kirish kodini tasdiqlash — SINXRON (natija kutiladi).

    Bot /start login_123456 ni olganda chaqiradi. Sayt API /sync ga
    type=login yuboradi; API kodni tasdiqlab foydalanuvchini yozadi.
    """
    if not getattr(config, "SYNC_SECRET", ""):
        return False
    try:
        req = urllib.request.Request(
            config.SITE_API_URL.rstrip("/") + "/sync",
            data=json.dumps({
                "type": "login",
                "data": {
                    "code": str(code),
                    "telegram_id": int(tg_id),
                    "username": username,
                    "first_name": first_name,
                },
            }).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Sync-Secret": config.SYNC_SECRET,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status == 200
    except Exception as e:  # noqa: BLE001 - botni to'xtatmasin
        log.warning("Saytga kirishni tasdiqlashda xato: %s", e)
        return False
