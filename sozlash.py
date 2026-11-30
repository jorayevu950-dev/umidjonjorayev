# -*- coding: utf-8 -*-
"""Birinchi ishga tushirish yordamchisi.

Vazifasi: bot tokeni bor-yo'qligini tekshirish, kerak bo'lsa bir marta so'rash
va keys.txt ga yozib qo'yish. Keyin botni ishga tushirish.
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
KEYS_PATH = os.path.join(BASE, "keys.txt")
PLACEHOLDER = "BU_YERGA_TOKEN_QOYING"
TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_\-]{25,}$")

OK = "[ OK ]"
WARN = "[ ?? ]"
NO = "[ XATO ]"


def _read_lines():
    if not os.path.exists(KEYS_PATH):
        return []
    with open(KEYS_PATH, encoding="utf-8-sig") as f:
        return f.read().splitlines()


def _write_lines(lines):
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")


def get_value(lines, name):
    name = name.upper()
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        if k.strip().upper() == name:
            return v.strip().strip('"').strip("'")
    return ""


def set_value(lines, name, value):
    name_u = name.upper()
    out, done = [], False
    for line in lines:
        s = line.strip()
        if not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip().upper()
            if k == name_u:
                out.append("%s=%s" % (name_u, value))
                done = True
                continue
        out.append(line)
    if not done:
        out.append("%s=%s" % (name_u, value))
    return out


def check_token(token, api_base="https://api.telegram.org"):
    """Tokenni Telegram'da tekshiradi. Qaytaradi: (holat, ma'lumot)
    holat: 'ok' (info = bot username), 'invalid' (token yaroqsiz), 'offline' (tekshirib bo'lmadi)."""
    try:
        with urllib.request.urlopen("%s/bot%s/getMe" % (api_base, token), timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        if data.get("ok"):
            return "ok", (data.get("result") or {}).get("username", "")
        return "invalid", str(data.get("description", ""))[:80]
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 404):
            return "invalid", "Unauthorized"
        return "offline", "HTTP %s" % exc.code
    except Exception as exc:  # noqa: BLE001
        return "offline", str(exc)[:80]


def run_bot(cmd=None, cwd=BASE, out=print, sleep=time.sleep, delay=10,
            max_fast_crashes=5, fast_window=180):
    """Botni ishga tushiradi. Yiqilsa - o'zi qayta ishga tushiradi.
    Qisqa vaqtda ketma-ket ko'p yiqilsa - to'xtaydi (cheksiz aylanib qolmasin)."""
    cmd = cmd or [sys.executable, "bot.py"]
    crashes = []
    while True:
        code = subprocess.call(cmd, cwd=cwd)
        if code == 0:
            return 0
        now = time.time()
        crashes = [c for c in crashes if now - c < fast_window] + [now]
        out("Bot to'xtadi (kod: %s)." % code)
        if len(crashes) >= max_fast_crashes:
            out("Bot qisqa vaqtda %d marta yiqildi - qayta urinish to'xtatildi." % len(crashes))
            out("3_DIAGNOSTIKA.bat ni ishlating va dastur\\bot_jurnal.txt oxirini ko'ring.")
            return code
        out("%d soniyadan keyin qayta ishga tushadi..." % delay)
        sleep(delay)


def ensure_token(ask=input, out=print, check=check_token):
    """Tokenni tekshiradi; kerak bo'lsa so'raydi va keys.txt ga yozadi."""
    # Server (Railway) rejimi: token muhit o'zgaruvchisida bo'lsa - hech narsa so'ralmaydi
    env_token = (os.environ.get("BOT_TOKEN") or "").strip().strip('"').strip("'")
    if env_token:
        state, info = check(env_token) if TOKEN_RE.match(env_token) else ("invalid", "shakli noto'g'ri")
        if state == "invalid":
            out(NO + " Muhit o'zgaruvchisidagi BOT_TOKEN yaroqsiz (%s). Railway -> Variables da tekshiring." % info)
            return None
        out(OK + " BOT_TOKEN muhit o'zgaruvchisidan olindi" + (" (@%s)" % info if state == "ok" else ""))
        return env_token
    lines = _read_lines()
    token = get_value(lines, "BOT_TOKEN")
    if TOKEN_RE.match(token or ""):
        state, info = check(token)
        if state == "ok":
            out(OK + " Telegram tokeni to'g'ri (@%s)" % info)
            return token
        if state == "offline":
            out(WARN + " Tokenni Telegram'da tekshirib bo'lmadi (internet?): %s" % info)
            out("     Token saqlangan, davom etamiz.")
            return token
        out(NO + " Telegram bu tokenni QABUL QILMADI (eskirgan yoki bekor qilingan).")
        out("     @BotFather -> /mybots -> botingiz -> API Token dan YANGI tokenni oling.")

    out("")
    out("BOT TOKENI KERAK (faqat birinchi marta)")
    out("  1) Telegramda @BotFather ni oching")
    out("  2) /mybots - botingizni tanlang - API Token")
    out("  3) Chiqqan qatorni nusxalab, pastga qo'ying (Ctrl+V) va Enter bosing")
    out("")
    while True:
        try:
            raw = ask("Token: ")
        except (EOFError, KeyboardInterrupt, OSError, RuntimeError):
            out("\nToken kiritilmadi. 1_BOSHLASH.bat ni bosib tokenni kiriting,")
            out("yoki dastur\\keys.txt ni oching va BOT_TOKEN=... qatoriga yangi tokenni yozing.")
            return None
        token = (raw or "").strip().strip('"').strip("'")
        token = token.replace(" ", "")
        if TOKEN_RE.match(token):
            state, info = check(token)
            if state == "invalid":
                out(WARN + " Telegram bu tokenni qabul qilmadi. To'g'ri nusxalaganingizni tekshiring.")
                continue
            break
        out(WARN + " Bu tokenga o'xshamadi. Namuna: 8123456789:AAH... (raqam, : belgisi, harflar)")

    lines = set_value(lines or [], "BOT_TOKEN", token)
    _write_lines(lines)
    out(OK + " Token saqlandi (…%s). Boshqa sozlash kerak emas." % token[-6:])
    return token


def main():
    out = print
    out("=" * 58)
    out("   TALABA YORDAMCHISI - BOT")
    out("=" * 58)

    lines = _read_lines()
    model = get_value(lines, "AI_MODEL") or "gpt-4o-mini"
    out(OK + " AI tayyor: “%s” (bepul)" % model)

    token = ensure_token()
    if not token:
        return 1

    out("")
    out("Bot ishga tushmoqda... (bu oynani yopmang)")
    out("To'xtatish: shu oynada Ctrl+C yoki 2_TOXTATISH.bat")
    out("-" * 58)
    try:
        code = run_bot()
    except KeyboardInterrupt:
        code = 0
    out("-" * 58)
    out("Bot to'xtadi (kod: %s)" % code)
    return 0


if __name__ == "__main__":
    sys.exit(main())
