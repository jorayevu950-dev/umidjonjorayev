"""Qo'lda to'lov, balans va atomar buyurtma hisobi. Telegramga bog'liq emas."""
import contextlib
import datetime
import os
import sqlite3
import threading
import uuid
import config

PAID_KINDS = {'prezentatsiya', 'mustaqil'}
PRICE_TIERS = [(10, 11, 3000), (12, 17, 4000), (18, 24, 5000), (25, 30, 6000)]
TOPUP_MIN, TOPUP_MAX = 3000, 1_000_000
_lock = threading.RLock()
_DB_PATH = os.environ.get('PAYMENTS_DB_PATH') or os.path.join(
    os.environ.get('RAILWAY_VOLUME_MOUNT_PATH') or os.path.dirname(os.path.abspath(config.DB_PATH)),
    'payments.db')

def fmt(n):
    return f'{int(n):,}'.replace(',', ' ')

def price_for(size):
    n = int(size)
    for lo, hi, price in PRICE_TIERS:
        if lo <= n <= hi:
            return price
    raise ValueError('Pullik ish hajmi 10–30 bo‘lishi kerak.')

def prices_html():
    return '💵 <b>Narxlar — slayd va mustaqil ish</b>\n' + '\n'.join(
        f'• {lo}–{hi} bet/slayd — <b>{fmt(p)}</b> so‘m' for lo, hi, p in PRICE_TIERS)

def card_info():
    def first(names):
        for name in names:
            v = str(os.environ.get(name) or getattr(config, name, '') or '').strip()
            if v:
                return v
        return ''
    card = first(('PAY_CARD', 'CARD_NUMBER', 'CARD', 'KARTA', 'KARTA_RAQAMI', 'CARD_NUM'))
    owner = first(('PAY_CARD_OWNER', 'CARD_OWNER', 'CARD_HOLDER', 'KARTA_EGASI', 'CARD_NAME'))
    digits = ''.join(c for c in card if c.isdigit())
    if len(digits) == 16:
        card = ' '.join(digits[i:i+4] for i in range(0, 16, 4))
    return card, owner

@contextlib.contextmanager
def _conn():
    os.makedirs(os.path.dirname(os.path.abspath(_DB_PATH)), exist_ok=True)
    con = sqlite3.connect(_DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        con.execute('BEGIN IMMEDIATE')
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()

def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')

def init():
    with _lock, _conn() as c:
        c.execute('CREATE TABLE IF NOT EXISTS balances (user_id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0)')
        c.execute("CREATE TABLE IF NOT EXISTS topups (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', file_id TEXT, file_kind TEXT, created_at TEXT)")
        cols = {r['name'] for r in c.execute('PRAGMA table_info(topups)')}
        for name, typ in [('receipt_key', 'TEXT'), ('admin_id', 'INTEGER'), ('decided_at', 'TEXT')]:
            if name not in cols:
                c.execute(f'ALTER TABLE topups ADD COLUMN {name} {typ}')
        c.execute('CREATE UNIQUE INDEX IF NOT EXISTS receipt_once ON topups(receipt_key) WHERE receipt_key IS NOT NULL')
        c.execute('CREATE TABLE IF NOT EXISTS ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, delta INTEGER NOT NULL, reason TEXT, created_at TEXT)')
        c.execute('CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, unit_price INTEGER NOT NULL, quantity INTEGER NOT NULL, status TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, created_at TEXT, settled_at TEXT)')

def _add(c, uid, amount, reason):
    c.execute('INSERT INTO balances(user_id,balance) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET balance=balance+excluded.balance', (uid, amount))
    c.execute('INSERT INTO ledger(user_id,delta,reason,created_at) VALUES(?,?,?,?)', (uid, amount, reason, _now()))

def get_balance(user_id):
    with _lock, _conn() as c:
        row = c.execute('SELECT balance FROM balances WHERE user_id=?', (int(user_id),)).fetchone()
        return int(row['balance']) if row else 0

def create_topup(user_id, amount, file_id, file_kind, receipt_key=None):
    uid, amount = int(user_id), int(amount)
    if uid <= 0 or not TOPUP_MIN <= amount <= TOPUP_MAX:
        raise ValueError('To‘lov summasi noto‘g‘ri.')
    if file_kind not in ('photo', 'document') or not file_id:
        raise ValueError('Chek fayli topilmadi.')
    with _lock, _conn() as c:
        if receipt_key and c.execute('SELECT id FROM topups WHERE receipt_key=?', (receipt_key,)).fetchone():
            raise ValueError('Bu chek avval yuborilgan. Takroriy chek qabul qilinmadi.')
        pending = c.execute("SELECT COUNT(*) FROM topups WHERE user_id=? AND status='pending'", (uid,)).fetchone()[0]
        if pending >= 3:
            raise ValueError('3 ta chekingiz tasdiq kutmoqda. Admin javobini kuting.')
        cur = c.execute('INSERT INTO topups(user_id,amount,file_id,file_kind,created_at,receipt_key) VALUES(?,?,?,?,?,?)', (uid, amount, file_id, file_kind, _now(), receipt_key))
        return cur.lastrowid

def get_topup(topup_id):
    with _lock, _conn() as c:
        row = c.execute('SELECT * FROM topups WHERE id=?', (int(topup_id),)).fetchone()
        return dict(row) if row else None

def pending_topups(user_id=None, limit=20):
    with _lock, _conn() as c:
        if user_id is None:
            rows = c.execute("SELECT * FROM topups WHERE status='pending' ORDER BY id LIMIT ?", (limit,))
        else:
            rows = c.execute("SELECT * FROM topups WHERE status='pending' AND user_id=? ORDER BY id LIMIT ?", (int(user_id), limit))
        return [dict(r) for r in rows]

def decide_topup(topup_id, admin_id, approve):
    """Holat va balans BITTA tranzaksiyada. Ikki bosish ikki marta pul qo'shmaydi."""
    with _lock, _conn() as c:
        row = c.execute('SELECT * FROM topups WHERE id=?', (int(topup_id),)).fetchone()
        if not row or row['status'] != 'pending':
            return None
        c.execute('UPDATE topups SET status=?,admin_id=?,decided_at=? WHERE id=?', ('approved' if approve else 'rejected', int(admin_id), _now(), int(topup_id)))
        if approve:
            _add(c, row['user_id'], row['amount'], f'topup:{row["id"]}:admin:{int(admin_id)}')
        return dict(row)

def reserve(user_id, unit_price, quantity=1):
    """Yetarli balans bo'lsa mablag'ni band qiladi. Parallel sarflash yo'q."""
    uid, price, qty = int(user_id), int(unit_price), int(quantity)
    if uid <= 0 or price <= 0 or qty <= 0:
        raise ValueError('Buyurtma noto‘g‘ri.')
    total = price * qty
    with _lock, _conn() as c:
        cur = c.execute('UPDATE balances SET balance=balance-? WHERE user_id=? AND balance>=?', (total, uid, total))
        if cur.rowcount != 1:
            return None
        oid = uuid.uuid4().hex
        c.execute('INSERT INTO orders(id,user_id,unit_price,quantity,status,created_at) VALUES(?,?,?,?,?,?)', (oid, uid, price, qty, 'held', _now()))
        c.execute('INSERT INTO ledger(user_id,delta,reason,created_at) VALUES(?,?,?,?)', (uid, -total, f'order:{oid}:reserve', _now()))
        return oid

def settle(order_id, delivered):
    """Yuborilgan fayllar uchun pul qoldiradi, qolganini bir marta qaytaradi."""
    with _lock, _conn() as c:
        row = c.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
        if not row or row['status'] != 'held':
            return 0
        n = max(0, min(int(delivered), row['quantity']))
        refund = (row['quantity'] - n) * row['unit_price']
        if refund:
            _add(c, row['user_id'], refund, f'order:{order_id}:refund')
        c.execute('UPDATE orders SET status=?,delivered=?,settled_at=? WHERE id=?', ('settled', n, _now(), order_id))
        return refund

def held_orders():
    with _lock, _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM orders WHERE status='held' ORDER BY created_at LIMIT 50")]


def add_balance(user_id, amount, reason='admin'):
    """Admin qo'lda qo'shadi (masalan /plus)."""
    amt = int(amount)
    if amt == 0:
        return get_balance(user_id)
    with _lock, _conn() as c:
        _add(c, int(user_id), amt, reason)
    return get_balance(user_id)


def user_topups(user_id, limit=10):
    with _lock, _conn() as c:
        rows = c.execute(
            'SELECT * FROM topups WHERE user_id=? ORDER BY id DESC LIMIT ?',
            (int(user_id), int(limit)))
        return [dict(r) for r in rows]


init()
