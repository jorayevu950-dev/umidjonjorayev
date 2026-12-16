# -*- coding: utf-8 -*-
"""Aksiya: hisob to'ldirilganda bonus (foizda), muddati bilan. Boshlanganda kanalga avtomatik post chiqadi."""
import asyncio
import datetime
import logging
import os
import sqlite3
import threading

log = logging.getLogger("aksiya")
_LOCK = threading.Lock()
TZ = datetime.timezone(datetime.timedelta(hours=5))
MAX_PCT = int(os.environ.get("AKSIYA_MAX", "50"))


def _db():
    d = "/app/data" if os.path.isdir("/app/data") else "."
    con = sqlite3.connect(os.path.join(d, "aksiya.db"), timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)")
    return con


def _get(k):
    with _LOCK:
        con = _db()
        try:
            r = con.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
            return r[0] if r else None
        finally:
            con.close()


def _set(k, v):
    with _LOCK:
        con = _db()
        try:
            con.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)", (k, v))
            con.commit()
        finally:
            con.close()


def start(pct, days):
    until = datetime.datetime.now(TZ) + datetime.timedelta(days=days)
    _set("pct", str(int(pct)))
    _set("until", until.isoformat(timespec="minutes"))
    return until


def stop():
    _set("pct", "0")


def active():
    """-> (foiz, tugash_vaqti) yoki (0, None)"""
    try:
        pct = int(_get("pct") or 0)
        until = _get("until")
        if pct <= 0 or not until:
            return 0, None
        u = datetime.datetime.fromisoformat(until)
        if u.tzinfo is None:
            u = u.replace(tzinfo=TZ)
        if datetime.datetime.now(TZ) > u:
            return 0, None
        return pct, u
    except Exception:  # noqa: BLE001
        return 0, None


def _fmt(n):
    return "{:,}".format(int(n)).replace(",", " ")


async def applied(bot, user_id, amount):
    """To'lov tasdiqlanganda: aksiya bor bo'lsa bonus qo'shadi."""
    try:
        pct, _u = active()
        if not pct:
            return
        bonus = int(int(amount) * pct / 100)
        if bonus <= 0:
            return
        import payments
        payments.add_balance(user_id, bonus, "aksiya:%d%%" % pct)
        try:
            await bot.send_message(user_id, "🎉 Aksiya bonusi: hisobingizga qo'shimcha <b>%s so'm</b> (+%d%%) qo'shildi!" % (_fmt(bonus), pct), parse_mode="HTML")
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        log.warning("Aksiya bonusi berilmadi", exc_info=True)


def post_text(pct, until):
    return ("🎉 <b>AKSIYA!</b>\n\nHisobingizni to'ldiring va <b>+%d%% bonus</b> oling!\n"
            "Masalan, 10 000 so'm to'ldirsangiz, hisobingizga <b>%s so'm</b> tushadi.\n\n"
            "⏳ Aksiya %s gacha amal qiladi.\n\n🤖 Botga o'tish: %s"
            % (pct, _fmt(10000 + 10000 * pct // 100), until.strftime("%d.%m.%Y"),
               os.environ.get("BOT_URL", "t.me/samostayatelnayabot")))


async def announce(bot, pct, until):
    """Kanalga aksiya postini joylaydi. -> (ok, xato_matni)"""
    ch = os.environ.get("KANAL_ID", "@MaximusXkanal")
    try:
        await bot.send_message(ch, post_text(pct, until), parse_mode="HTML")
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:150]
