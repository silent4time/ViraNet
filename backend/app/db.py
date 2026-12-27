"""SQLite storage. Every setting lives here and is editable from the admin panel."""
import json, os, sqlite3, threading, time, pathlib

def _resolve_data_dir():
    """Prefer VIRANET_DATA_DIR. VIRA_DATA_DIR remains a read alias. Nothing is deleted."""
    for key in ("VIRANET_DATA_DIR", "VIRA_DATA_DIR"):
        val = os.environ.get(key)
        if val:
            return pathlib.Path(val)
    return pathlib.Path(__file__).resolve().parent.parent / "data"

def _resolve_db_path(data):
    """Keep using an existing viravpn.db. New directories get viranet.db."""
    newer = data / "viranet.db"
    older = data / "viravpn.db"
    if older.exists() and not newer.exists():
        return older
    return newer

DATA_DIR = _resolve_data_dir()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = _resolve_db_path(DATA_DIR)
_lock = threading.RLock()

DEFAULT_SETTINGS = {
    "app_name": "viranet",
    "panel_name": "ویرانت",
    "app_package": "ir.viravpn.app",
    "backend_public_url": "https://vpn.example.com",   # put into the APK by the offline builder
    "gateway_url": "http://127.0.0.1:8090",   # gateway on the same server
    "gateway_token": "",                                 # NV Panel gateway Bearer token (never sent to app)
    "gateway_orders_token": "",                          # viranet-scoped token for orders only (never sent to app)
    "card_number": "",
    "card_holder": "",
    "card_bank": "",
    "viracard_unique_amount": "0",                       # "1" enables unique amount allocation
    "viracard_unique_direction": "subtract",             # "subtract" (default, never raises price) | "add"
    "bot_platform": "telegram",                          # telegram | bale (kept for the older single-bot path)
    "bot_token": "",
    "admin_chat_id": "",
    "tg_bot_token": "",
    "tg_chat_id": "",
    "bale_bot_token": "",
    "bale_chat_id": "",
    "support_text": "",
    "shop_support": [],                                  # customer-page social links: kind, label, url
    "default_group": "old",                              # group used when product_id not mapped
    "template_apk_url": "https://github.com/silent4time/ViraNet/releases",
    "github_token": "",
    "app_icon": "",                                      # file name in data/ (png)
    "orders_enabled": "",                                # "" follows the env flag; "0" or "1" is the panel switch
    "shop_public_host": "",                             # customer shop domain; empty means the shop link is off
    "user_panel_url": "https://nvlshop.site/shop",      # «صفحه کاربری» in the Windows and Android apps
    "support_email": "vira.apps.official@gmail.com",    # «پشتیبانی» opens a mail to this address
    "shop_hero_title": "خرید و تمدید اکانت ویرانت، ساده و بدون پیچیدگی",
    "shop_hero_text": "مبلغ فاکتور را کارت‌به‌کارت کنید؛ با تأیید واریز، اکانت خودکار ساخته یا تمدید می‌شود.",
    "shop_points": ["تأیید خودکار واریز", "مشخصات در ایمیل و همین صفحه", "یک اکانت در هر فاکتور"],
    "client_profiles_dir": "",                           # override with VIRANET_CLIENT_PROFILES_DIR (outside webroot)
    "openvpn_connect_url": "https://openvpn.net/client/",
    "openvpn_android_url": "https://play.google.com/store/apps/details?id=net.openvpn.openvpn",
    "openvpn_ios_url": "https://apps.apple.com/us/app/openvpn-connect/id590379981",
    "openvpn_linux_url": "https://openvpn.net/connect-docs/linux-clients/",
    "openvpn_for_android_url": "https://play.google.com/store/apps/details?id=de.blinkt.openvpn",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS groups(id INTEGER PRIMARY KEY, code TEXT UNIQUE, title TEXT);
CREATE TABLE IF NOT EXISTS product_map(product_id TEXT PRIMARY KEY, group_code TEXT);
CREATE TABLE IF NOT EXISTS servers(id INTEGER PRIMARY KEY, group_code TEXT, name TEXT, ovpn TEXT,
    sort INTEGER DEFAULT 0, enabled INTEGER DEFAULT 1, country TEXT, slot INTEGER);
CREATE TABLE IF NOT EXISTS plans(id INTEGER PRIMARY KEY, title TEXT, price_toman INTEGER, product TEXT,
    kind TEXT DEFAULT 'both', enabled INTEGER DEFAULT 1, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, token TEXT, kind TEXT, plan_id INTEGER,
    plan_title TEXT, amount INTEGER, product TEXT, username TEXT, tracking TEXT, card_last4 TEXT,
    status TEXT, result TEXT, error TEXT, created REAL, updated REAL, tg_msg TEXT);
CREATE TABLE IF NOT EXISTS bot_notices(
    order_id INTEGER NOT NULL, event TEXT NOT NULL, recipient TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'claimed', created REAL NOT NULL,
    PRIMARY KEY(order_id,event,recipient));
CREATE TABLE IF NOT EXISTS builds(id INTEGER PRIMARY KEY, status TEXT, created REAL, finished REAL,
    apk TEXT, log TEXT);
CREATE TABLE IF NOT EXISTS coupons(id INTEGER PRIMARY KEY, code TEXT UNIQUE, kind TEXT DEFAULT 'percent',
    value INTEGER DEFAULT 0, max_uses INTEGER DEFAULT 0, used_count INTEGER DEFAULT 0,
    expires_at REAL DEFAULT 0, plan_id INTEGER DEFAULT 0, order_kind TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1, note TEXT DEFAULT '', created REAL);
"""

def conn():
    c = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    c.row_factory = sqlite3.Row
    return c

def q(sql, args=(), one=False):
    with _lock:
        c = conn()
        try:
            cur = c.execute(sql, args); c.commit()
            rows = [dict(r) for r in cur.fetchall()]
            if sql.lstrip().upper().startswith("INSERT"):
                return cur.lastrowid
            return (rows[0] if rows else None) if one else rows
        finally:
            c.close()

def change(sql, args=()):
    """Return affected rows for atomic compare-and-set operations, across workers."""
    with _lock:
        c = conn()
        try:
            with c:
                return c.execute(sql, args).rowcount
        finally:
            c.close()

def get(key):
    r = q("SELECT value FROM settings WHERE key=?", (key,), one=True)
    return json.loads(r["value"]) if r else DEFAULT_SETTINGS.get(key, "")

def put(key, value):
    q("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
      (key, json.dumps(value, ensure_ascii=False)))

def all_settings():
    s = dict(DEFAULT_SETTINGS)
    for r in q("SELECT key,value FROM settings"):
        s[r["key"]] = json.loads(r["value"])
    return s

def migrate():
    """Add optional admin-only columns. Empty country and null slot stay valid."""
    cols = {r["name"] for r in q("PRAGMA table_info(servers)")}
    if "country" not in cols:
        q("ALTER TABLE servers ADD COLUMN country TEXT")
    if "slot" not in cols:
        q("ALTER TABLE servers ADD COLUMN slot INTEGER")
    ocols = {r["name"] for r in q("PRAGMA table_info(orders)")}
    for col, spec in (
        ("remote_id", "TEXT"),
        ("method", "TEXT"),
        ("customer_email", "TEXT"),
        ("mailed", "INTEGER DEFAULT 0"),
        ("completed_at", "REAL"),
        ("receipt", "INTEGER DEFAULT 0"),
        ("client", "TEXT"),
        ("expires", "REAL"),
        ("expected_rial", "INTEGER"),
        ("unique_amount", "INTEGER DEFAULT 0"),
        ("unique_direction", "TEXT DEFAULT 'subtract'"),
        ("base_amount", "INTEGER"),
        ("discount_toman", "INTEGER DEFAULT 0"),
        ("coupon_code", "TEXT"),
        ("paid_notified", "INTEGER DEFAULT 0"),
        ("deadline_alerted", "INTEGER DEFAULT 0"),
        ("receipt_started", "REAL DEFAULT 0"),
    ):
        if col not in ocols:
            q(f"ALTER TABLE orders ADD COLUMN {col} {spec}")
    q("""CREATE TABLE IF NOT EXISTS coupons(
        id INTEGER PRIMARY KEY, code TEXT UNIQUE, kind TEXT DEFAULT 'percent',
        value INTEGER DEFAULT 0, max_uses INTEGER DEFAULT 0, used_count INTEGER DEFAULT 0,
        expires_at REAL DEFAULT 0, plan_id INTEGER DEFAULT 0, order_kind TEXT DEFAULT '',
        enabled INTEGER DEFAULT 1, note TEXT DEFAULT '', created REAL
    )""")

def init():
    with _lock:
        c = conn(); c.executescript(SCHEMA); c.commit(); c.close()
    migrate()
    if q("SELECT COUNT(*) n FROM groups", one=True)["n"] == 0:
        seed()

def seed():
    """Prefill defaults (all editable later in the admin panel)."""
    q("INSERT INTO groups(code,title) VALUES('new','۲ سرور')")
    q("INSERT INTO groups(code,title) VALUES('old','۷ سرور')")
    q("INSERT INTO product_map(product_id,group_code) VALUES('19','new')")
    seed_dir = pathlib.Path(__file__).resolve().parent.parent / "seed"
    fa = "۰۱۲۳۴۵۶۷۸۹"
    for code, n in (("new", 2), ("old", 8)):
        for i in range(1, n + 1):
            f = seed_dir / f"{code}-{i}.ovpn"
            if f.exists():
                # Old group keeps both s7 profiles under one user-facing slot. Country stays empty.
                label = 7 if code == "old" and i >= 7 else i
                name = "سرور " + "".join(fa[int(d)] for d in str(label))
                q("INSERT INTO servers(group_code,name,ovpn,sort,country,slot) VALUES(?,?,?,?,?,?)",
                  (code, name, f.read_text(), i, "", label))
    q("INSERT INTO plans(title,price_toman,product,sort) VALUES('یک ماهه',0,'19',1)")
