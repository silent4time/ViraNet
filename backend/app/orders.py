import json, os, time, secrets
from . import db, gateway

MSG_DISABLED = "خرید و تمدید از داخل برنامه هنوز فعال نشده است. برای خرید یا تمدید با پشتیبانی viranet تماس بگیرید."

def enabled():
    """Purchases/renewals reach the gateway's /create and /renew (wallet money). Off unless explicitly enabled."""
    return os.environ.get("VIRANET_ORDERS_ENABLED", "").strip() == "1"

STATUS_FA = {"pending": "در انتظار تایید پرداخت", "processing": "در حال ساخت اکانت",
             "done": "انجام شد", "rejected": "رد شد", "failed": "خطا", "review": "در انتظار بررسی مدیر"}

def create(kind, plan_id, username, tracking, card_last4):
    p = db.q("SELECT * FROM plans WHERE id=? AND enabled=1", (plan_id,), one=True)
    if not p:
        raise ValueError("پلن نامعتبر است")
    now = time.time()
    oid = db.q("INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
               "status,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (secrets.token_urlsafe(16), kind, p["id"], p["title"], p["price_toman"], p["product"],
                username or "", tracking, card_last4 or "", "pending", now, now))
    return db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)

def _set(oid, **kw):
    kw["updated"] = time.time()
    db.q(f"UPDATE orders SET {','.join(k+'=?' for k in kw)} WHERE id=?", (*kw.values(), oid))

def approve(oid):
    if not enabled():
        return "خرید و تمدید غیرفعال است؛ چیزی از پنل خریده یا تمدید نشد"
    o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not o: return "سفارش پیدا نشد"
    if o["status"] == "done": return "قبلاً انجام شده"
    _set(oid, status="processing")
    key = f"viravpn-order-{oid}"          # same key on every retry -> gateway never double-buys
    r = gateway.create(key, o["product"]) if o["kind"] == "new" else gateway.renew(o["username"], key)
    if r.get("ok"):
        _set(oid, status="done", result=json.dumps(r, ensure_ascii=False), error="")
        return "✅ انجام شد " + (r.get("username") or "") + " تا " + str(r.get("expire_at_jalali") or r.get("expire_at") or "")
    code = r.get("code") or r.get("status") or "error"
    st = "review" if r.get("_http") == 202 else "failed"
    _set(oid, status=st, error=code, result=json.dumps(r, ensure_ascii=False))
    return f"⚠️ {code} (با دکمه تایید دوباره، همان کلید تکرار می‌شود و خرید دوباره انجام نمی‌شود)"

def reject(oid):
    _set(oid, status="rejected"); return "❌ رد شد"

def public(o):
    r = json.loads(o["result"] or "{}") if o["status"] == "done" else {}
    return {"id": o["id"], "status": o["status"], "status_fa": STATUS_FA.get(o["status"], o["status"]),
            "kind": o["kind"], "plan": o["plan_title"], "amount": o["amount"],
            "username": r.get("username") or o["username"], "password": r.get("password"),
            "expire_at_jalali": r.get("expire_at_jalali")}
