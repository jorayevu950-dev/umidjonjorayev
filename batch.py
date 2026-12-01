# -*- coding: utf-8 -*-
"""
Ommaviy rejim: bir nechta mavzuni birdan qabul qilib, parallel tayyorlaydi va
hammasini bitta (yoki hajmi katta bo'lsa bir nechta) ZIP faylga joylaydi.

Bu modul Telegram'ga bog'liq emas (sinash oson): faqat asyncio va fayllar bilan ishlaydi.
"""

import asyncio
import os
import re
import time
import zipfile

TG_FILE_LIMIT = 45 * 1024 * 1024   # Telegram bot uchun fayl chegarasi 50 MB - zaxira bilan


def parse_topics(text, limit=None):
    """Matndan mavzular ro'yxati: har qatorda bitta mavzu.

    "1. Mavzu", "2) Mavzu", "- Mavzu" kabi raqam/belgilar olib tashlanadi,
    juda qisqa qatorlar va takrorlar tashlab yuboriladi.
    Qaytaradi: (mavzular, tashlab yuborilganlar soni, limitdan oshib ketgani)
    """
    out, seen, skipped = [], set(), 0
    for line in re.split(r"[\r\n]+", text or ""):
        t = line.strip()
        t = re.sub(r"^(?:\d{1,2}\s*[.)]\s*|\d{1,2}\s+[-–:]\s+|[-•*▪●–—]\s+)", "", t).strip()
        t = re.sub(r"\s+", " ", t)
        if not t:
            continue
        if len(t) < 5:
            skipped += 1
            continue
        t = t[:200]
        key = t.lower()
        if key in seen:
            skipped += 1
            continue
        seen.add(key)
        out.append(t)
    extra = 0
    if limit and len(out) > limit:
        extra = len(out) - limit
        out = out[:limit]
    return out, skipped, extra


def safe_name(text, limit=50):
    t = re.sub(r"[\\/:*?\"<>|]", "", text or "")
    t = re.sub(r"\s+", "_", t.strip())
    return t[:limit].strip("_") or "ish"


def make_zip_parts(files, base_name, out_dir, max_bytes=TG_FILE_LIMIT):
    """files: [(zip ichidagi nom, fayl yo'li)]. Hajm katta bo'lsa bir nechta qismga bo'ladi.
    Qaytaradi: ZIP fayllar yo'llari ro'yxati."""
    groups, cur, size = [], [], 0
    for arc, path in files:
        sz = os.path.getsize(path)
        if cur and size + sz > max_bytes:
            groups.append(cur)
            cur, size = [], 0
        cur.append((arc, path))
        size += sz
    if cur:
        groups.append(cur)
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for i, grp in enumerate(groups, 1):
        name = base_name + (".zip" if len(groups) == 1 else "_%d-qism.zip" % i)
        zp = os.path.join(out_dir, name)
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as z:   # .docx allaqachon siqilgan
            for arc, p in grp:
                z.write(p, arc)
        paths.append(zp)
    return paths


def fmt_elapsed(sec):
    sec = int(sec)
    return "%d:%02d" % (sec // 60, sec % 60)


async def run_batch(topics, make_one, max_parallel=10, doc_timeout=270,
                    on_update=None, update_every=4.0):
    """Mavzularni parallel tayyorlaydi.

    make_one(i, topic) -> {"ok": True/False, ...}  (coroutine)
    on_update(snapshot) -> har update_every soniyada holat bilan chaqiriladi
    Qaytaradi: (natijalar ro'yxati [dict], oxirgi holat)
    """
    n = len(topics)
    state = ["wait"] * n
    results = [None] * n
    started = time.time()
    sem = asyncio.Semaphore(max(1, int(max_parallel)))

    def snapshot():
        return {
            "total": n,
            "ok": sum(1 for s in state if s == "ok"),
            "fail": sum(1 for s in state if s == "fail"),
            "run": sum(1 for s in state if s == "run"),
            "wait": sum(1 for s in state if s == "wait"),
            "elapsed": time.time() - started,
        }

    async def one(i, topic):
        async with sem:
            state[i] = "run"
            try:
                res = await asyncio.wait_for(make_one(i, topic), timeout=doc_timeout)
                if not isinstance(res, dict):
                    res = {"ok": False, "error": "natija yo'q"}
            except asyncio.TimeoutError:
                res = {"ok": False, "error": "vaqt tugadi (%d soniya)" % doc_timeout}
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)[:150] or exc.__class__.__name__}
            results[i] = res
            state[i] = "ok" if res.get("ok") else "fail"

    async def ticker():
        while True:
            await asyncio.sleep(update_every)
            if on_update:
                try:
                    await on_update(snapshot())
                except Exception:  # noqa: BLE001
                    pass

    tick = asyncio.create_task(ticker())
    try:
        await asyncio.gather(*(one(i, t) for i, t in enumerate(topics)))
    finally:
        tick.cancel()
    snap = snapshot()
    if on_update:
        try:
            await on_update(snap)
        except Exception:  # noqa: BLE001
            pass
    return results, snap
