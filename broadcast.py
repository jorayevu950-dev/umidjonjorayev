"""Mavjud python-telegram-bot ilovasiga xavfsiz yangilik yuborish moduli."""
import asyncio
import contextlib
import datetime
import logging
import os
import sqlite3
import time
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import Forbidden, RetryAfter, TelegramError
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, MessageHandler, filters

log = logging.getLogger(__name__)
ADMIN_ID = 0
_DB = ''
RATE = 15
LABEL = '📢 Yangilik yuborish'
CANCEL = 'Yangilikni bekor qilish'
TTL = 1800
_USER_SOURCE = None
CONTENT = filters.TEXT | filters.PHOTO | filters.VIDEO | filters.AUDIO | filters.VOICE | filters.Document.ALL | filters.ANIMATION | filters.Sticker.ALL | filters.VIDEO_NOTE

@contextlib.contextmanager
def _conn():
    c = sqlite3.connect(_DB, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()


def init_db(path=None):
    global _DB
    base = os.environ.get('RAILWAY_VOLUME_MOUNT_PATH') or os.path.dirname(os.path.abspath(__file__))
    _DB = path or os.environ.get('BROADCAST_DB') or os.path.join(base, 'broadcast.db')
    os.makedirs(os.path.dirname(os.path.abspath(_DB)), exist_ok=True)
    with _conn() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS subscribers(user_id INTEGER PRIMARY KEY,active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            status TEXT NOT NULL, created REAL NOT NULL, finished REAL);
        CREATE TABLE IF NOT EXISTS recipients(
            job_id TEXT NOT NULL,user_id INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'pending',
            PRIMARY KEY(job_id,user_id));
        CREATE INDEX IF NOT EXISTS recipient_status ON recipients(job_id,status);
        ''')
        # Keskin qayta ishga tushishda yetkazilganlik noaniq. Avtomatik takror yubormaymiz.
        c.execute("UPDATE jobs SET status='interrupted',finished=? WHERE status='running'", (time.time(),))
        c.execute("UPDATE jobs SET status='expired' WHERE status='draft' AND created<?", (time.time()-TTL,))


def remember(uid):
    if int(uid) <= 0 or int(uid) == ADMIN_ID:
        return
    with _conn() as c:
        c.execute('INSERT INTO subscribers(user_id) VALUES(?) ON CONFLICT(user_id) DO UPDATE SET active=1', (int(uid),))


def import_existing_users(path):
    """Mavjud bot SQLite bazasidagi users jadvalidan raqamli ID larni oladi."""
    if not path or not os.path.isfile(path) or os.path.abspath(path) == os.path.abspath(_DB):
        return 0
    old = sqlite3.connect('file:' + os.path.abspath(path) + '?mode=ro', uri=True)
    try:
        columns = {r[1] for r in old.execute('PRAGMA table_info(users)')}
        field = next((f for f in ('user_id', 'telegram_id', 'id') if f in columns), None)
        if not field:
            log.warning('Eski users jadvalining ID ustuni topilmadi')
            return 0
        rows = old.execute('SELECT "%s" FROM users' % field)
        count = 0
        with _conn() as c:
            for row in rows:
                try:
                    uid = int(row[0])
                except (ValueError, TypeError):
                    continue
                if uid > 0 and uid != ADMIN_ID:
                    cur = c.execute('INSERT OR IGNORE INTO subscribers(user_id) VALUES(?)', (uid,))
                    count += cur.rowcount
        return count
    finally:
        old.close()


def sync_user_source():
    """Botning o'z Storage.all_user_ids usuli: PostgreSQL ham SQLite ham."""
    if _USER_SOURCE is None:
        return {'source': None, 'added': 0}
    ids = _USER_SOURCE()
    if ids is None:
        raise RuntimeError('Asosiy bazadan foydalanuvchilar ro‘yxati olinmadi.')
    valid = set()
    for value in ids:
        try:
            uid = int(value)
        except (ValueError, TypeError):
            continue
        if uid > 0 and uid != ADMIN_ID:
            valid.add(uid)
    added = 0
    with _conn() as c:
        for uid in valid:
            added += c.execute('INSERT OR IGNORE INTO subscribers(user_id) VALUES(?)', (uid,)).rowcount
    # INSERT OR IGNORE bloklaganlarni avtomatik qayta faollashtirmaydi.
    return {'source': len(valid), 'added': added}


async def refresh_source(message):
    try:
        return await asyncio.to_thread(sync_user_source)
    except Exception:
        log.exception('Asosiy foydalanuvchilar bazasi bilan yangilik ro‘yxati sinxronlashmadi')
        await message.reply_text('⚠️ Asosiy bazadan foydalanuvchilar olinmadi. Yangilik yuborish boshlanmadi. Railway loglarini tekshiring; keyin qayta urinib ko‘ring.')
        raise ApplicationHandlerStop


def active_count():
    with _conn() as c:
        return c.execute('SELECT COUNT(*) FROM subscribers WHERE active=1').fetchone()[0]


def _job(jid):
    with _conn() as c:
        r = c.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()
        return dict(r) if r else None


def _counts(jid):
    with _conn() as c:
        return dict(c.execute('SELECT status,COUNT(*) FROM recipients WHERE job_id=? GROUP BY status', (jid,)))


def _claim(jid):
    with _conn() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()
        if not row or row['status'] != 'draft':
            return 'used'
        if time.time()-row['created'] > TTL:
            c.execute("UPDATE jobs SET status='expired' WHERE id=?", (jid,))
            return 'expired'
        if c.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone():
            return 'busy'
        if c.execute('SELECT COUNT(*) FROM subscribers WHERE active=1').fetchone()[0] == 0:
            return 'empty'
        c.execute("UPDATE jobs SET status='running' WHERE id=?", (jid,))
        c.execute('INSERT INTO recipients(job_id,user_id) SELECT ?,user_id FROM subscribers WHERE active=1', (jid,))
        return 'ok'


def _admin(update):
    return bool(update.effective_user and update.effective_user.id == ADMIN_ID and update.effective_chat and update.effective_chat.type == 'private')


def panel():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(LABEL, callback_data='news:new')],
        [InlineKeyboardButton('👥 Yangilik statistikasi', callback_data='news:stats')],
        [InlineKeyboardButton('⏹ Yangilikni to‘xtatish', callback_data='news:stop')],
        [InlineKeyboardButton('❌ Yangilikni bekor qilish', callback_data='news:cancel')],
    ])


async def track(update, context):
    if not update.effective_chat or update.effective_chat.type != 'private':
        return
    user = update.effective_user
    if not user or user.is_bot:
        return
    remember(user.id)
    # Yangilik tugmasi start_with_news orqali mavjud pastki menyuga qo'shiladi.
    # /start javobini almashtirmaymiz va alohida panel yubormaymiz.


async def _begin(message, context):
    report = await refresh_source(message)
    await message.reply_text('👥 Yangilik qabul qiluvchilar: %d ta faol foydalanuvchi.' % active_count())
    context.user_data['news_wait_at'] = time.time()
    await message.reply_text('📝 Endi yangilikni yuboring: matn, rasm, video yoki fayl.\nAvval ko‘rib, keyin «Yuborish» bilan tasdiqlaysiz.\nBekor qilish: «Yangilikni bekor qilish».', reply_markup=panel())


async def text_entry(update, context):
    if not _admin(update):
        return
    text = (update.effective_message.text or '').strip()
    if text in (LABEL, 'Yangilik yuborish'):
        await _begin(update.effective_message, context)
    else:
        context.user_data.pop('news_wait_at', None)
        await update.effective_message.reply_text('❌ Yangilik kiritish bekor qilindi.')
    raise ApplicationHandlerStop


async def draft(update, context):
    if not _admin(update):
        return
    stamp = context.user_data.get('news_wait_at')
    if not stamp:
        return
    msg = update.effective_message
    if time.time()-stamp > TTL:
        context.user_data.pop('news_wait_at', None)
        await msg.reply_text('Yangilik kiritish vaqti tugagan. «Yangilik yuborish» deb qayta yozing.')
        raise ApplicationHandlerStop
    if msg.media_group_id:
        await msg.reply_text('Albom o‘rniga bitta rasm/video yuboring. Har bir yangilik — bitta xabar.')
        raise ApplicationHandlerStop
    await refresh_source(msg)
    try:
        preview = await context.bot.copy_message(chat_id=ADMIN_ID, from_chat_id=msg.chat_id, message_id=msg.message_id)
    except TelegramError:
        await msg.reply_text('Bu xabardan nusxa olinmadi. Oddiy matn yoki bitta rasm/video/fayl yuboring.')
        raise ApplicationHandlerStop
    jid = uuid.uuid4().hex[:20]
    with _conn() as c:
        c.execute("INSERT INTO jobs(id,chat_id,message_id,status,created) VALUES(?,?,?,'draft',?)", (jid, ADMIN_ID, preview.message_id, time.time()))
    context.user_data.pop('news_wait_at', None)
    await msg.reply_text('👀 Yuqoridagi nusxa %d ta faol foydalanuvchiga yuboriladi. Tasdiqlaysizmi?' % active_count(), reply_markup=InlineKeyboardMarkup([[
        InlineKeyboardButton('✅ Yuborish', callback_data='news:go:'+jid),
        InlineKeyboardButton('❌ Bekor qilish', callback_data='news:no:'+jid),
    ]]))
    raise ApplicationHandlerStop


async def _send(bot, uid, source, mid):
    for attempt in range(3):
        try:
            await bot.copy_message(chat_id=uid, from_chat_id=source, message_id=mid)
            return 'sent'
        except RetryAfter as e:
            if attempt == 2:
                return 'failed'
            wait = e.retry_after.total_seconds() if isinstance(e.retry_after, datetime.timedelta) else float(e.retry_after)
            await asyncio.sleep(wait+1)
        except Forbidden:
            return 'blocked'
        except TelegramError:
            # Noaniq tarmoq xatosida takror nusxa yubormaymiz.
            return 'failed'
    return 'failed'


def _status_text(jid):
    row = _job(jid)
    counts = _counts(jid)
    names = {'done':'✅ Yuborish tugadi','running':'📤 Yuborilmoqda','stopped':'⏹ To‘xtatildi','interrupted':'⚠️ Yuborish uzilib qoldi'}
    title = names.get(row['status'], row['status']) if row else 'Buyurtma topilmadi'
    text = '%s\n\n👥 Jami: %d\n✅ Yetdi: %d\n🚫 Bloklagan: %d\n❌ Xato: %d\n⏳ Qolgan/noaniq: %d' % (
        title, sum(counts.values()), counts.get('sent',0), counts.get('blocked',0), counts.get('failed',0), counts.get('pending',0)+counts.get('sending',0))
    return text


async def run_job(app, jid):
    row = _job(jid)
    note = None
    last = 0
    try:
        try:
            note = await app.bot.send_message(chat_id=ADMIN_ID, text=_status_text(jid), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⏹ To‘xtatish', callback_data='news:stop:'+jid)]]))
        except TelegramError:
            pass
        while True:
            with _conn() as c:
                job = c.execute('SELECT status FROM jobs WHERE id=?', (jid,)).fetchone()
                if job['status'] != 'running':
                    break
                user = c.execute("SELECT user_id FROM recipients WHERE job_id=? AND status='pending' LIMIT 1", (jid,)).fetchone()
                if not user:
                    c.execute("UPDATE jobs SET status='done',finished=? WHERE id=?", (time.time(),jid))
                    break
                uid = user['user_id']
                c.execute("UPDATE recipients SET status='sending' WHERE job_id=? AND user_id=?", (jid,uid))
            result = await _send(app.bot, uid, row['chat_id'], row['message_id'])
            with _conn() as c:
                c.execute('UPDATE recipients SET status=? WHERE job_id=? AND user_id=?', (result,jid,uid))
                if result == 'blocked':
                    c.execute('UPDATE subscribers SET active=0 WHERE user_id=?', (uid,))
            if note and time.monotonic()-last > 5:
                last = time.monotonic()
                try:
                    await note.edit_text(_status_text(jid), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⏹ To‘xtatish', callback_data='news:stop:'+jid)]]))
                except TelegramError:
                    pass
            await asyncio.sleep(1/RATE)
    except BaseException:
        with _conn() as c:
            c.execute("UPDATE jobs SET status='interrupted',finished=? WHERE id=? AND status='running'", (time.time(),jid))
        raise
    finally:
        try:
            if note:
                await note.edit_text(_status_text(jid))
            else:
                await app.bot.send_message(chat_id=ADMIN_ID,text=_status_text(jid))
        except TelegramError:
            log.warning('Yangilik hisoboti yuborilmadi')


async def callback(update, context):
    q = update.callback_query
    if not _admin(update):
        await q.answer('Faqat admin uchun.', show_alert=True)
        raise ApplicationHandlerStop
    await q.answer()
    parts = q.data.split(':')
    action = parts[1]
    jid = parts[2] if len(parts)>2 else ''
    if action == 'new':
        await _begin(q.message,context)
    elif action == 'cancel':
        context.user_data.pop('news_wait_at',None)
        await q.message.reply_text('❌ Yangilik kiritish bekor qilindi.')
    elif action == 'stats':
        report = await refresh_source(q.message)
        with _conn() as c:
            recent = c.execute("SELECT id FROM jobs WHERE status NOT IN ('draft','expired','cancelled') ORDER BY created DESC LIMIT 1").fetchone()
            total = c.execute('SELECT COUNT(*) FROM subscribers').fetchone()[0]
        source_line = ('Asosiy bazada (adminsiz): %d.\n' % report['source']) if report['source'] is not None else ''
        await q.message.reply_text(source_line + '👥 Saqlangan: %d. Faol: %d.\n%s' % (total,active_count(),_status_text(recent['id']) if recent else 'Hali yangilik yuborilmagan.'))
    elif action == 'stop':
        with _conn() as c:
            if jid:
                c.execute("UPDATE jobs SET status='stopped',finished=? WHERE id=? AND status='running'", (time.time(),jid))
            else:
                c.execute("UPDATE jobs SET status='stopped',finished=? WHERE status='running'", (time.time(),))
        await q.message.reply_text('⏹ Qolganlarga yuborish to‘xtatildi. Hozir yuborilayotgan bitta xabar yetishi mumkin.')
    elif action == 'no':
        with _conn() as c:
            changed=c.execute("UPDATE jobs SET status='cancelled' WHERE id=? AND status='draft'",(jid,)).rowcount
        await q.message.reply_text('❌ Bekor qilindi. Hech kimga yuborilmadi.' if changed else 'Bu e’lon avval ko‘rilgan; yuborishni to‘xtatish uchun paneldagi «To‘xtatish»ni bosing.')
    elif action == 'go':
        await refresh_source(q.message)
        result=_claim(jid)
        if result == 'ok':
            context.application.create_task(run_job(context.application,jid), update=update)
            try:
                await q.edit_message_reply_markup(reply_markup=None)
            except TelegramError:
                pass
        else:
            errors={'used':'Bu e’lon avval ko‘rilgan yoki eskirgan. Qayta yuborilmadi.', 'expired':'Tasdiqlash vaqti tugadi. Yangilikni qayta kiriting.', 'empty':'Faol foydalanuvchi yo‘q. Avval ular botni ishga tushirishi kerak.', 'busy':'Oldingi e’lon yuborilmoqda. Tugashini kuting, keyin yana tasdiqlang.'}
            await q.message.reply_text(errors[result])
    raise ApplicationHandlerStop


def setup(app, admin_id=None, users_db=None, user_source=None):
    global ADMIN_ID, RATE, _USER_SOURCE
    if getattr(app,'_news_installed',False) or app.bot_data.get('_news_installed'):
        return
    ADMIN_ID=int(admin_id or os.environ.get('ADMIN_ID') or 0)
    if ADMIN_ID <= 0:
        raise RuntimeError('Railway Variables da ADMIN_ID ni o‘z Telegram raqamli ID ingizga sozlang.')
    RATE=max(1,min(20,int(os.environ.get('BROADCAST_RATE','15'))))
    init_db()
    _USER_SOURCE = user_source
    if user_source is not None:
        try:
            report = sync_user_source()
            log.info('Asosiy bazada %d foydalanuvchi; yangilik ro‘yxatiga %d qo‘shildi', report['source'], report['added'])
        except Exception:
            log.exception('Asosiy baza sinxronlashmadi; yuborishda qayta tekshiriladi')
    elif users_db:
        try:
            added=import_existing_users(users_db)
            log.info('Eski bazadan %d foydalanuvchi olindi',added)
        except (sqlite3.Error,OSError):
            log.exception('Eski foydalanuvchilar bazasi o‘qilmadi; yangi tashriflar saqlanadi')
    app.bot_data['_news_installed']=True
    private=filters.ChatType.PRIVATE
    app.add_handler(MessageHandler(private & filters.UpdateType.MESSAGE,track),group=-100)
    app.add_handler(CallbackQueryHandler(callback,pattern=r'^news:'),group=-99)
    app.add_handler(MessageHandler(private & filters.TEXT & filters.Regex(r'^(?:📢 Yangilik yuborish|Yangilik yuborish|Yangilikni bekor qilish)$'),text_entry),group=-99)
    app.add_handler(MessageHandler(private & ~filters.COMMAND & CONTENT,draft),group=-98)
    log.info('Yangilik moduli tayyor. Faol foydalanuvchilar: %d',active_count())
