import json, os, time, secrets
from . import db, gateway, mailer, mail_template, profiles

MSG_DISABLED = "خرید و تمدید از داخل برنامه هنوز فعال نشده است. برای خرید یا تمدید با پشتیبانی viranet تماس بگیرید."

def enabled():
    """On when the admin switch is saved. If it was never saved, the server env still decides."""
    flag = str(db.get("orders_enabled") or "")
    if flag in ("0", "1"):
        return flag == "1"
    return os.environ.get("VIRANET_ORDERS_ENABLED", "").strip() == "1"

STATUS_FA = {"pending": "در انتظار تایید پرداخت", "processing": "در حال ساخت اکانت",
             "done": "انجام شد", "rejected": "رد شد", "failed": "خطا", "review": "در انتظار بررسی مدیر",
             "expired": "مهلت پرداخت تمام شد"}

def create(kind, plan_id, username, tracking, card_last4, method="card", amount=None):
    if gateway.orders_ready():
        return _create_remote(kind, plan_id, username, tracking, card_last4, method or "card", amount)
    p = db.q("SELECT * FROM plans WHERE id=? AND enabled=1", (plan_id,), one=True)
    if not p:
        raise ValueError("پلن نامعتبر است")
    now = time.time()
    oid = db.q("INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
               "status,created,updated,method) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (secrets.token_urlsafe(16), kind, p["id"], p["title"], p["price_toman"], p["product"],
                username or "", tracking, card_last4 or "", "pending", now, now, method or "card"))
    return db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)

def _create_remote(kind, plan_id, username, tracking, card_last4, method, amount):
    payload = {
        "kind": kind,
        "product_id": str(plan_id),
        "method": method or "card",
        "username": username or "",
        "tracking": tracking or "",
        "card_last4": card_last4 or "",
    }
    asked = int(amount) if amount not in (None, "", 0, "0") else 0
    if asked:
        payload["amount_toman"] = asked
    body = gateway.place_order(payload)
    if not body.get("ok"):
        raise ValueError(body.get("error_fa") or body.get("error") or "سفارش در nvpanel ثبت نشد")
    remote_id = str(body.get("id") or "")
    existing = db.q("SELECT * FROM orders WHERE remote_id=?", (remote_id,), one=True) if remote_id else None
    if existing:
        return existing
    now = time.time()
    oid = db.q("INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
               "status,created,updated,remote_id,method) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (secrets.token_urlsafe(16), kind, 0, body.get("title") or "",
                asked or int(body.get("amount_toman") or 0),
                str(body.get("product_id") or plan_id), username or "", tracking, card_last4 or "",
                body.get("status") or "pending", now, now, remote_id, method or "card"))
    return db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)

def refresh(o):
    """Pull the nvpanel result so the app sees a paid order without a second click."""
    if not o or not o.get("remote_id") or o.get("status") in ("done", "rejected"):
        return o
    body = gateway.order_remote(o["remote_id"])
    if not body.get("ok"):
        return o
    status = body.get("status") or o["status"]
    if status == o.get("status") and status != "done":
        return o
    fields = {"status": status, "error": body.get("error") or ""}
    if status == "done":
        fields["result"] = json.dumps(body, ensure_ascii=False)
        fields["username"] = body.get("username") or o.get("username") or ""
    _set(o["id"], **fields)
    fresh = db.q("SELECT * FROM orders WHERE id=?", (o["id"],), one=True)
    maybe_mail(fresh)
    return fresh

def _set(oid, **kw):
    if kw.get("status") == "done":
        row = db.q("SELECT completed_at FROM orders WHERE id=?", (oid,), one=True)
        if row is not None and not row["completed_at"]:
            kw.setdefault("completed_at", time.time())
    kw["updated"] = time.time()
    db.q(f"UPDATE orders SET {','.join(k+'=?' for k in kw)} WHERE id=?", (*kw.values(), oid))

def approve(oid):
    if not enabled():
        return "خرید و تمدید غیرفعال است؛ چیزی از پنل خریده یا تمدید نشد"
    o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not o: return "سفارش پیدا نشد"
    if o["status"] == "done": return "قبلاً انجام شده"
    if o.get("remote_id"):
        r = gateway.confirm_order(o["remote_id"])
        if r.get("ok") and r.get("status") == "done":
            _set(oid, status="done", result=json.dumps(r, ensure_ascii=False), error="",
                 username=r.get("username") or o.get("username") or "")
            maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
            return "✅ انجام شد " + (r.get("username") or "")
        st = "review" if r.get("status") in ("review", "paid") or r.get("_http") == 202 else "failed"
        _set(oid, status=st, error=r.get("code") or r.get("error") or "error", result=json.dumps(r, ensure_ascii=False))
        return "⚠️ " + (r.get("error_fa") or r.get("error") or st)
    _set(oid, status="processing")
    key = f"viravpn-order-{oid}"          # same key on every retry -> gateway never double-buys
    r = gateway.create(key, o["product"]) if o["kind"] == "new" else gateway.renew(o["username"], key)
    if r.get("ok"):
        _set(oid, status="done", result=json.dumps(r, ensure_ascii=False), error="")
        maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        return "✅ انجام شد " + (r.get("username") or "") + " تا " + str(r.get("expire_at_jalali") or r.get("expire_at") or "")
    code = r.get("code") or r.get("status") or "error"
    st = "review" if r.get("_http") == 202 else "failed"
    _set(oid, status=st, error=code, result=json.dumps(r, ensure_ascii=False))
    return f"⚠️ {code} (با دکمه تایید دوباره، همان کلید تکرار می‌شود و خرید دوباره انجام نمی‌شود)"

def claim_saved_deposit(deposit_id, order_id):
    """Bind one saved card deposit to this invoice.

    A deposit already consumed by another invoice stays there and returns False,
    so the same bank SMS cannot confirm two orders.
    """
    from . import viracard
    viracard.ensure_tables()
    deposit_id = int(deposit_id)
    order_id = int(order_id)
    db.q(
        "UPDATE viracard_deposits SET consumed=1, order_id=?, result='matched' "
        "WHERE id=? AND (COALESCE(consumed,0)=0 OR order_id=?)",
        (order_id, deposit_id, order_id),
    )
    row = db.q("SELECT consumed, order_id FROM viracard_deposits WHERE id=?", (deposit_id,), one=True)
    if not row:
        return False
    return int(row.get("consumed") or 0) == 1 and int(row.get("order_id") or 0) == order_id


def remember_email(oid, email):
    _set(oid, customer_email=email)
    row = db.q("SELECT username FROM orders WHERE id=?", (oid,), one=True)
    user = str((row or {}).get("username") or "").strip()
    if user and email:
        try:
            gateway.set_user_email(user, email)
        except Exception:
            pass


def maybe_mail(o):
    if not o or o.get("status") != "done" or int(o.get("mailed") or 0):
        return
    to = str(o.get("customer_email") or "").strip()
    if not to:
        return
    view = public(o)
    user = str(view.get("username") or "").strip()
    if user:
        try:
            gateway.set_user_email(user, to)
        except Exception:
            pass
    lines = ["پلن: " + str(view.get("plan") or "")]
    if view.get("username"):
        lines.append("نام کاربری: " + str(view["username"]))
    if view.get("password"):
        lines.append("رمز: " + str(view["password"]))
    if not (view.get("username") or view.get("password")):
        return
    # No calendar expiry: nvpanel starts the period on first connection for both
    # new accounts and paid renewals. Plan/offer rows have no duration field, so
    # the note uses the 30-day default.
    lines.append(mail_template.validity_note())
    title = "تمدید اکانت ویرانت" if o.get("kind") == "renew" else "اکانت جدید ویرانت"
    extras = _mail_extras(o)
    files = profiles.order_attachments(o)
    html = mail_template.render(
        kind=o.get("kind"),
        plan=view.get("plan") or "",
        username=view.get("username") or "",
        password=view.get("password") or "",
        server_files=files,
        **extras,
    )
    lines.extend(mail_template.plain_links(
        download_url=extras.get("download_url") or "",
        app_version=extras.get("app_version") or "",
        client_links=extras.get("client_links") or {},
        server_files=files,
    ))
    lines.append("")
    lines.append(mail_template.APP_LOGIN_NOTE)
    attachments = [{"filename": f["filename"], "content": f["content"],
                    "content_type": f["content_type"]} for f in files]
    if not mailer.send(to, title, "\n".join(lines), html=html, attachments=attachments):
        return
    _set(o["id"], mailed=1)


def _mail_extras(o=None):
    """Read shop settings at send time so this module does not import main at load."""
    from . import main
    host = main.shop_public_host()
    logo = ("https://" + host + "/static/apple-touch-icon.png") if host else ""
    note = str(db.get("support_text") or "").strip()
    o = o or {}
    return {
        "download_url": main.app_download_url(),
        "app_version": str(db.get("app_version_name") or "").strip(),
        "support_links": main.shop_support_links(),
        "support_text": note,
        "logo_url": logo,
        "app_name": str(db.get("app_name") or "").strip() or "ویرانت",
        "client_links": profiles.client_app_urls(),
    }


def send_account_info(username, password, product_id, product_title, email):
    """Same letter as a finished purchase: plan, username, password and .ovpn files."""
    to = str(email or "").strip()
    user = str(username or "").strip()
    secret = str(password or "")
    if not to or not user or not secret.strip():
        return False
    if "\n" in user or "\r" in user or "\n" in secret or "\r" in secret:
        return False
    fake = {
        "id": 0,
        "status": "done",
        "kind": "new",
        "amount": 0,
        "product": str(product_id or ""),
        "plan_title": str(product_title or ""),
        "username": user,
        "result": json.dumps({"username": user, "password": secret}, ensure_ascii=False),
    }
    view = public(fake)
    files = profiles.order_attachments(fake)
    extras = _mail_extras(fake)
    html = mail_template.render(
        kind="new",
        plan=view.get("plan") or "",
        username=user,
        password=secret,
        server_files=files,
        **extras,
    )
    lines = ["پلن: " + str(view.get("plan") or "")]
    lines.append("نام کاربری: " + user)
    lines.append("رمز: " + secret)
    lines.append(mail_template.validity_note())
    lines.extend(mail_template.plain_links(
        download_url=extras.get("download_url") or "",
        app_version=extras.get("app_version") or "",
        client_links=extras.get("client_links") or {},
        server_files=files,
    ))
    lines.append("")
    lines.append(mail_template.APP_LOGIN_NOTE)
    attachments = [{"filename": f["filename"], "content": f["content"],
                    "content_type": f["content_type"]} for f in files]
    return mailer.send(to, "اطلاعات اکانت ویرانت", "\n".join(lines), html=html, attachments=attachments)


def reject(oid):
    _set(oid, status="rejected"); return "❌ رد شد"

def public(o):
    r = json.loads(o["result"] or "{}") if o["status"] == "done" else {}
    out = {"id": o["id"], "status": o["status"], "status_fa": STATUS_FA.get(o["status"], o["status"]),
            "kind": o["kind"], "plan": o["plan_title"], "amount": o["amount"],
            "username": r.get("username") or o["username"], "password": r.get("password"),
            "expire_at_jalali": r.get("expire_at_jalali"),
            "receipt": bool(o.get("receipt"))}
    if o.get("status") == "pending" and (o.get("method") or "card") == "card" and o.get("amount"):
        out["status_fa"] = "در انتظار واریز"
    if o.get("remote_id"):
        out["pay_ref"] = o["remote_id"]
    if o.get("method"):
        out["method"] = o["method"]
    return out
