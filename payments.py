"""Qo'lda to'lov, balans va atomar buyurtma hisobi. Telegramga bog'liq emas."""
import datetime
import os
import threading
import uuid
import config
import db


def _sync_to_site(fn_name, *args, **kwargs):
    """Saytga sinxronlash — botni hech qachon to'xtatmaydi."""
    try:
        import sync as _sync_mod
        getattr(_sync_mod, fn_name)(*args, **kwargs)
    except Exception:
        pass

PAID_KINDS = {'prezentatsiya', 'mustaqil'}
PRICE_TIERS = [(10, 11, 3000), (12, 17, 4000), (18, 24, 5000), (25, 30, 6000)]
TOPUP_MIN, TOPUP_MAX = 3000, 1_000_000
_lock = threading.RLock()
_DB_PATH = os.environ.get('PAYMENTS_DB_PATH') or os.path.join(
    os.environ.get('RAILWAY_VOLUME_MOUNT_PATH') or os.path.dirname(os.path.abspath(config.DB_PATH)),
    'payments.db')
db.set_sqlite_path(config.DB_PATH)  # faqat DATABASE_URL bo'lmaganda (kompyuterda) ishlatiladi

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

_conn = db.tx

def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')

def init():
    with _lock, _conn() as c:
        c.execute('CREATE TABLE IF NOT EXISTS balances (user_id BIGINT PRIMARY KEY, balance BIGINT NOT NULL DEFAULT 0)')
        c.execute("CREATE TABLE IF NOT EXISTS topups (id %s, user_id BIGINT NOT NULL, amount BIGINT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', file_id TEXT, file_kind TEXT, created_at TEXT)" % db.ID_PK)
        for name, typ in [('receipt_key', 'TEXT'), ('admin_id', 'BIGINT'), ('decided_at', 'TEXT')]:
            db.ensure_column(c, 'topups', name, typ)
        c.execute('CREATE UNIQUE INDEX IF NOT EXISTS receipt_once ON topups(receipt_key) WHERE receipt_key IS NOT NULL')
        c.execute('CREATE TABLE IF NOT EXISTS ledger (id %s, user_id BIGINT NOT NULL, delta BIGINT NOT NULL, reason TEXT, created_at TEXT)' % db.ID_PK)
        c.execute('CREATE TABLE IF NOT EXISTS free_users (user_id BIGINT PRIMARY KEY, added_at TEXT)')
        c.execute('CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, unit_price BIGINT NOT NULL, quantity INTEGER NOT NULL, status TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, created_at TEXT, settled_at TEXT)')

def _add(c, uid, amount, reason):
    c.execute('INSERT INTO balances(user_id,balance) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET balance=balances.balance+excluded.balance', (uid, amount))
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
        cur = c.execute('INSERT INTO topups(user_id,amount,file_id,file_kind,created_at,receipt_key) VALUES(?,?,?,?,?,?) RETURNING id', (uid, amount, file_id, file_kind, _now(), receipt_key))
        topup_id = int(cur.fetchone()[0])
    # Chek yuborildi — admin saytda "Kutilmoqda" holatida ko'radi.
    _sync_to_site("sync_payment", uid, amount, "topup", "pending", None, f"topup-{topup_id}")
    return topup_id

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
        row = c.execute('SELECT * FROM topups WHERE id=?' + db.FOR_UPDATE, (int(topup_id),)).fetchone()
        if not row or row['status'] != 'pending':
            return None
        new_status = 'approved' if approve else 'rejected'
        c.execute('UPDATE topups SET status=?,admin_id=?,decided_at=? WHERE id=?', (new_status, int(admin_id), _now(), int(topup_id)))
        if approve:
            _add(c, row['user_id'], row['amount'], f'topup:{row["id"]}:admin:{int(admin_id)}')
        saved = dict(row)
    # Admin qarori — saytdagi to'lov holati ham yangilanadi.
    _sync_to_site("sync_payment", saved['user_id'], saved['amount'], "topup", new_status, None, f"topup-{topup_id}")
    return saved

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
        row = c.execute('SELECT * FROM orders WHERE id=?' + db.FOR_UPDATE, (order_id,)).fetchone()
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
    # Admin qo'lda pul qo'shdi — saytdagi admin panelda ham ko'rinadi.
    _sync_to_site("sync_payment", int(user_id), amt, "admin", "approved", reason)
    return get_balance(user_id)


def user_topups(user_id, limit=10):
    with _lock, _conn() as c:
        rows = c.execute(
            'SELECT * FROM topups WHERE user_id=? ORDER BY id DESC LIMIT ?',
            (int(user_id), int(limit)))
        return [dict(r) for r in rows]


# ---------- Cheksiz (bepul) foydalanuvchilar ----------
_free_cache = None


def _env_free_ids():
    ids = set()
    for part in str(os.environ.get('UNLIMITED_IDS') or '').replace(';', ',').replace(' ', ',').split(','):
        digits = ''.join(ch for ch in part if ch.isdigit())
        if digits:
            ids.add(int(digits))
    return ids


def _load_free():
    global _free_cache
    with _lock, _conn() as c:
        rows = c.execute('SELECT user_id FROM free_users').fetchall()
    _free_cache = {int(r['user_id']) for r in rows} | _env_free_ids()
    return _free_cache


def is_free(user_id):
    """Cheksiz ro'yxatdagi ID: to'lov ham, kunlik limit ham yo'q."""
    cache = _free_cache if _free_cache is not None else _load_free()
    return int(user_id) in cache


def add_free(user_id):
    uid = int(user_id)
    with _lock, _conn() as c:
        c.execute('INSERT INTO free_users(user_id, added_at) VALUES(?,?) ON CONFLICT(user_id) DO NOTHING', (uid, _now()))
    _load_free()


def remove_free(user_id):
    with _lock, _conn() as c:
        cur = c.execute('DELETE FROM free_users WHERE user_id=?', (int(user_id),))
        removed = cur.rowcount > 0
    _load_free()
    return removed


def list_free():
    cache = _free_cache if _free_cache is not None else _load_free()
    return sorted(cache)


def take_balance(user_id, amount, reason='admin:minus'):
    """Admin xato qo'shilgan pulni ayiradi. Balansdan ko'p ayirib bo'lmaydi."""
    uid, amt = int(user_id), int(amount)
    if amt <= 0:
        return False
    with _lock, _conn() as c:
        cur = c.execute('UPDATE balances SET balance=balance-? WHERE user_id=? AND balance>=?', (amt, uid, amt))
        if cur.rowcount != 1:
            return False
        c.execute('INSERT INTO ledger(user_id,delta,reason,created_at) VALUES(?,?,?,?)', (uid, -amt, reason, _now()))
    return True


def recover_orders(max_age_seconds=0):
    """
    Server qayta ishga tushganda tugamay qolgan ('held') buyurtmalar pulini qaytaradi.
    max_age_seconds=0 - hammasi; aks holda faqat shu yoshdan katta buyurtmalar.
    [(user_id, qaytarilgan_summa), ...] qaytaradi.
    """
    out = []
    now = datetime.datetime.now(datetime.timezone.utc)
    for r in held_orders():
        try:
            age = (now - datetime.datetime.fromisoformat(r['created_at'])).total_seconds()
        except (TypeError, ValueError):
            age = 10 ** 9
        if max_age_seconds and age < max_age_seconds:
            continue
        amount = settle(r['id'], 0)
        if amount:
            out.append((int(r['user_id']), int(amount)))
    return out


init()
