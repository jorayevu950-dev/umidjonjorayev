# -*- coding: utf-8 -*-
"""Mijozlar fikri (sayt). Supabase Storage (reviews/index.json) yoki, o'chiq bo'lsa, mahalliy fayl."""
import hashlib
import json
import logging
import os
import threading
import time

log = logging.getLogger("reviews")
_LOCK = threading.Lock()
_KEY = "reviews/index.json"
MAX = 500
_cache = {"t": 0, "items": None}


def _local_path():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    return os.path.join(d, "reviews.json")


def _read():
    try:
        import sitebridge
        if sitebridge.enabled():
            import myfiles
            return json.loads(myfiles.download(_KEY).decode("utf-8"))
    except Exception:  # noqa: BLE001
        pass
    try:
        with open(_local_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return []


def _write(items):
    raw = json.dumps(items[:MAX], ensure_ascii=False).encode("utf-8")
    try:
        import sitebridge
        if sitebridge.enabled():
            sitebridge.upload(_KEY, raw, "application/json")
    except Exception:  # noqa: BLE001
        log.warning("Fikrlar Supabase'ga yozilmadi", exc_info=True)
    try:
        with open(_local_path(), "wb") as f:
            f.write(raw)
    except Exception:  # noqa: BLE001
        pass


def all_items(fresh=False):
    with _LOCK:
        if not fresh and _cache["items"] is not None and time.time() - _cache["t"] < 60:
            return list(_cache["items"])
        items = _read()
        _cache.update(t=time.time(), items=items)
        return list(items)


def rid(uid):
    return hashlib.md5(("mx%s" % uid).encode()).hexdigest()[:8]


def summary(limit=12):
    items = sorted(all_items(), key=lambda x: -x.get("ts", 0))
    n = len(items)
    avg = round(sum(x.get("stars", 0) for x in items) / n, 1) if n else 0
    pub = [{"name": x.get("name", ""), "stars": x.get("stars", 5), "text": x.get("text", ""), "ts": x.get("ts", 0),
            "id": rid(x.get("uid"))} for x in items[:limit]]
    return {"count": n, "avg": avg, "items": pub}


def put(uid, name, stars, text):
    stars = max(1, min(5, int(stars)))
    text = " ".join(str(text or "").split())[:300]
    if len(text) < 5:
        raise ValueError("Fikrni kamida bir necha so'z bilan yozing")
    with _LOCK:
        items = _read()
        items = [x for x in items if x.get("uid") != uid]
        items.insert(0, {"uid": uid, "name": str(name or "Mijoz")[:30], "stars": stars, "text": text, "ts": int(time.time())})
        _write(items)
        _cache.update(t=time.time(), items=items)


def remove(review_id):
    with _LOCK:
        items = [x for x in _read() if rid(x.get("uid")) != review_id]
        _write(items)
        _cache.update(t=time.time(), items=items)
