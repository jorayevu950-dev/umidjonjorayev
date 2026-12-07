# -*- coding: utf-8 -*-
"""
Saytdan kelgan buyurtmalarni bajaruvchi ishchi.

Sayt (Netlify) buyurtmani Supabase dagi optimus_jobs jadvaliga yozadi.
Bu ishchi Railway da bot bilan yonma-yon ishlaydi:
  1. pending buyurtmani oladi -> working ga o'tkazadi
  2. botning o'zi ishlatadigan workflow/ai_engine bilan yasaydi
  3. tayyor faylni Supabase Storage (job-files) ga yuklaydi
  4. buyurtmani done + file_url bilan yangilaydi

Ishga tushish: bot.py main() da jobs_worker.start_thread() chaqiriladi.
Hech qachon botni to'xtatmaydi — hamma xato ushlanadi.
Kerakli Railway Variables: SUPABASE_URL, SUPABASE_KEY (service_role).
"""

import io
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request

import config

log = logging.getLogger(__name__)

POLL_INTERVAL = 10  # soniya
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")

FILE_KINDS = {"referat", "mustaqil", "amaliy", "tezis", "prezentatsiya", "slaydlar"}


def _sb(method, path, body=None, binary=None, content_type="application/json"):
    url = config.SUPABASE_URL.rstrip("/") + path
    data = binary if binary is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
    req = urllib.request.Request(url, data=data, method=method, headers={
        "apikey": config.SUPABASE_KEY,
        "Authorization": "Bearer " + config.SUPABASE_KEY,
        "Content-Type": content_type,
        "Prefer": "return=representation",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError("Supabase %s: %s" % (e.code, e.read().decode("utf-8", "ignore")[:300]))
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        return raw


def _claim_job():
    rows = _sb("GET", "/rest/v1/optimus_jobs?status=eq.pending&order=created_at.asc&limit=1&select=*")
    if not rows:
        return None
    job = rows[0]
    updated = _sb("PATCH", "/rest/v1/optimus_jobs?id=eq.%s" % job["id"],
                  body={"status": "working", "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    if not updated:
        return None
    job["status"] = "working"
    return job


def _finish_job(job_id, patch):
    patch = dict(patch)
    patch["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _sb("PATCH", "/rest/v1/optimus_jobs?id=eq.%s" % job_id, body=patch)


def _upload_file(job_id, file_path, file_name):
    with open(file_path, "rb") as f:
        blob = f.read()
    key = "jobs/%s/%s" % (job_id, file_name)
    _sb("PUT", "/storage/v1/object/job-files/%s?upsert=true" % key,
        binary=blob, content_type="application/octet-stream")
    return config.SUPABASE_URL.rstrip("/") + "/storage/v1/object/public/job-files/" + key


def _process_job(job):
    kind = job["kind"]
    topic = job["topic"]
    size = int(job.get("size") or 10)
    lang = job.get("lang") or "uz"
    meta = job.get("meta") or {}
    log.info("Sayt buyurtmasi: %s | %s | %s", kind, size, topic[:60])

    if kind == "misol":
        from ai_engine import ai_solve
        subject = meta.get("subject") or "Matematika"
        answer = ai_solve(subject, topic, lang=lang, topic=topic)
        _finish_job(job["id"], {"status": "done", "result_text": str(answer)[:20000]})
        return

    from ai_engine import ai_plan
    from workflow import build_work
    from make_docx import create_document
    from make_pptx import create_presentation

    info = {
        "ism": meta.get("student_name") or "",
        "talaba": meta.get("student_name") or "",
        "student": meta.get("student_name") or "",
        "guruh": meta.get("group_name") or "",
        "group": meta.get("group_name") or "",
        "fan": meta.get("subject") or "",
        "subject": meta.get("subject") or "",
    }
    plan = ai_plan(topic, kind=kind, size=size, lang=lang)
    data, mode, note = build_work(kind, topic, info, size, plan, lang=lang)
    if not data:
        raise RuntimeError("Yasab bo'lmadi: %s" % (note or "noma'lum xato"))

    os.makedirs(OUT_DIR, exist_ok=True)
    if kind in ("prezentatsiya", "slaydlar"):
        path = create_presentation(data, OUT_DIR)
    else:
        path = create_document(data, OUT_DIR)
    file_name = os.path.basename(path)
    file_url = _upload_file(job["id"], path, file_name)
    try:
        os.remove(path)
    except OSError:
        pass
    _finish_job(job["id"], {"status": "done", "file_name": file_name, "file_url": file_url})


def run_forever():
    if not config.SUPABASE_URL or not config.SUPABASE_KEY:
        log.warning("jobs_worker: SUPABASE_URL/KEY yo'q — sayt buyurtmalari ishlamaydi.")
        return
    log.info("jobs_worker ishga tushdi (sayt buyurtmalari).")
    while True:
        try:
            job = _claim_job()
            if not job:
                time.sleep(POLL_INTERVAL)
                continue
            try:
                _process_job(job)
            except Exception as exc:  # noqa: BLE001
                log.exception("Buyurtma xatosi %s", job["id"])
                try:
                    _finish_job(job["id"], {"status": "failed", "error": str(exc)[:500]})
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            log.exception("jobs_worker sikl xatosi")
            time.sleep(POLL_INTERVAL)


def start_thread():
    t = threading.Thread(target=run_forever, daemon=True, name="jobs_worker")
    t.start()
    return t
