"""Discount codes (کد تخفیف) for web shop, Android, Windows, and third-party orders."""
import re, time
from . import db

_DIGIT_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_code(raw: str) -> str:
    s = str(raw or "").strip().translate(_DIGIT_TRANS).upper()
    return re.sub(r"[^A-Z0-9_-]", "", s)[:32]


def ensure_table():
    db.q("""CREATE TABLE IF NOT EXISTS coupons(
        id INTEGER PRIMARY KEY,
        code TEXT UNIQUE,
        kind TEXT DEFAULT 'percent',
        value INTEGER DEFAULT 0,
        max_uses INTEGER DEFAULT 0,
        used_count INTEGER DEFAULT 0,
        expires_at REAL DEFAULT 0,
        plan_id INTEGER DEFAULT 0,
        order_kind TEXT DEFAULT '',
        enabled INTEGER DEFAULT 1,
        note TEXT DEFAULT '',
        created REAL
    )""")


def list_coupons():
    ensure_table()
    return db.q("SELECT * FROM coupons ORDER BY id DESC")


def get_coupon(cid: int):
    ensure_table()
    return db.q("SELECT * FROM coupons WHERE id=?", (int(cid),), one=True)


def find_by_code(code: str):
    ensure_table()
    norm = normalize_code(code)
    if not norm:
        return None
    return db.q("SELECT * FROM coupons WHERE code=?", (norm,), one=True)


def save_coupon(
    code: str,
    kind: str = "percent",
    value: int = 0,
    max_uses: int = 0,
    expires_at: float = 0,
    plan_id: int = 0,
    order_kind: str = "",
    enabled: int = 1,
    note: str = "",
    cid: int | None = None,
) -> int:
    ensure_table()
    norm = normalize_code(code)
    if not norm or len(norm) < 2:
        raise ValueError("کد تخفیف باید حداقل ۲ حرف یا عدد لاتین باشد")
    kind = "amount" if str(kind or "").strip().lower() == "amount" else "percent"
    try:
        val = int(value)
    except (TypeError, ValueError):
        raise ValueError("مقدار تخفیف نامعتبر است")
    if val <= 0:
        raise ValueError("مقدار تخفیف باید بیشتر از صفر باشد")
    if kind == "percent" and val > 100:
        raise ValueError("درصد تخفیف نمی‌تواند بیشتر از ۱۰۰ باشد")
    try:
        m_uses = max(0, int(max_uses or 0))
    except (TypeError, ValueError):
        m_uses = 0
    try:
        exp = max(0.0, float(expires_at or 0))
    except (TypeError, ValueError):
        exp = 0.0
    try:
        pid = max(0, int(plan_id or 0))
    except (TypeError, ValueError):
        pid = 0
    okind = str(order_kind or "").strip().lower()
    if okind not in ("", "new", "renew"):
        okind = ""
    en = 1 if int(enabled or 0) else 0
    note = str(note or "").strip()[:160]
    existing = db.q("SELECT id FROM coupons WHERE code=?", (norm,), one=True)
    if cid:
        if existing and int(existing["id"]) != int(cid):
            raise ValueError("این کد تخفیف قبلاً ثبت شده است")
        db.q(
            "UPDATE coupons SET code=?, kind=?, value=?, max_uses=?, expires_at=?, plan_id=?, order_kind=?, enabled=?, note=? WHERE id=?",
            (norm, kind, val, m_uses, exp, pid, okind, en, note, int(cid)),
        )
        return int(cid)
    if existing:
        raise ValueError("این کد تخفیف قبلاً ثبت شده است")
    return int(db.q(
        "INSERT INTO coupons(code, kind, value, max_uses, used_count, expires_at, plan_id, order_kind, enabled, note, created) "
        "VALUES(?,?,?,?,0,?,?,?,?,?,?)",
        (norm, kind, val, m_uses, exp, pid, okind, en, note, time.time()),
    ))


def toggle_coupon(cid: int):
    ensure_table()
    row = get_coupon(cid)
    if not row:
        return None
    nv = 0 if int(row.get("enabled") or 0) else 1
    db.q("UPDATE coupons SET enabled=? WHERE id=?", (nv, int(cid)))
    return nv


def delete_coupon(cid: int):
    ensure_table()
    db.q("DELETE FROM coupons WHERE id=?", (int(cid),))


def evaluate(code: str, base_toman: int, plan_id: int = 0, order_kind: str = "", now: float | None = None) -> dict:
    """Validate a coupon against an order and return computed discount & final amount in toman."""
    ensure_table()
    now = time.time() if now is None else float(now)
    base = max(0, int(base_toman or 0))
    norm = normalize_code(code)
    if not norm:
        return {"ok": False, "error": "کد تخفیف را وارد کنید."}
    row = find_by_code(norm)
    if not row:
        return {"ok": False, "error": "کد تخفیف معتبر نیست."}
    if not int(row.get("enabled") or 0):
        return {"ok": False, "error": "این کد تخفیف غیرفعال است."}
    exp = float(row.get("expires_at") or 0)
    if exp > 0 and now > exp:
        return {"ok": False, "error": "مهلت استفاده از این کد تخفیف به پایان رسیده است."}
    max_uses = int(row.get("max_uses") or 0)
    used = int(row.get("used_count") or 0)
    if max_uses > 0 and used >= max_uses:
        return {"ok": False, "error": "ظرفیت استفاده از این کد تخفیف تکمیل شده است."}
    c_pid = int(row.get("plan_id") or 0)
    if c_pid > 0 and int(plan_id or 0) > 0 and c_pid != int(plan_id):
        return {"ok": False, "error": "این کد تخفیف برای این پلن قابل استفاده نیست."}
    c_kind = str(row.get("order_kind") or "").strip().lower()
    req_kind = str(order_kind or "").strip().lower()
    if c_kind and req_kind and c_kind != req_kind:
        return {"ok": False, "error": "این کد تخفیف فقط برای " + ("خرید جدید" if c_kind == "new" else "تمدید") + " معتبر است."}

    kind = str(row.get("kind") or "percent")
    val = int(row.get("value") or 0)
    if kind == "percent":
        discount = (base * val) // 100
        label = f"{val}٪ تخفیف"
    else:
        discount = min(base, val)
        label = f"{val:,} تومان تخفیف"
    discount = max(0, min(base, int(discount)))
    final_toman = max(0, base - discount)
    return {
        "ok": True,
        "code": norm,
        "kind": kind,
        "value": val,
        "base_toman": base,
        "discount_toman": discount,
        "final_toman": final_toman,
        "final_rial": final_toman * 10,
        "label": label,
        "coupon_id": int(row["id"]),
    }


def consume(code: str) -> bool:
    """Atomically increment used_count if the coupon is still usable."""
    ensure_table()
    norm = normalize_code(code)
    if not norm:
        return False
    row = find_by_code(norm)
    if not row or not int(row.get("enabled") or 0):
        return False
    max_uses = int(row.get("max_uses") or 0)
    if max_uses > 0:
        with db._lock:
            c = db.conn()
            try:
                cur = c.execute(
                    "UPDATE coupons SET used_count = used_count + 1 "
                    "WHERE code=? AND enabled=1 AND used_count < max_uses",
                    (norm,),
                )
                c.commit()
                return cur.rowcount > 0
            finally:
                c.close()
    db.q("UPDATE coupons SET used_count = used_count + 1 WHERE code=? AND enabled=1", (norm,))
    return True
