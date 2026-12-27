import json, logging, os, threading, time, secrets
from . import db, gateway, mailer, mail_template, profiles, coupons, viracard

MSG_DISABLED = "خرید و تمدید از داخل برنامه هنوز فعال نشده است. برای خرید یا تمدید با پشتیبانی viranet تماس بگیرید."
log = logging.getLogger("orders")

def enabled():
    """On when the admin switch is saved. If it was never saved, the server env still decides."""
    flag = str(db.get("orders_enabled") or "")
    if flag in ("0", "1"):
        return flag == "1"
    return os.environ.get("VIRANET_ORDERS_ENABLED", "").strip() == "1"

STATUS_FA = {"pending": "در انتظار تایید پرداخت", "processing": "در حال ساخت اکانت",
             "done": "انجام شد", "rejected": "رد شد", "failed": "خطا", "review": "در انتظار بررسی مدیر",
             "expired": "مهلت پرداخت تمام شد", "cancelled": "لغو شد"}

PAY_SECONDS = 1800
GRACE_SECONDS = 300

def _unique_settings(unique_amount=None, unique_direction=None):
    if unique_amount is None:
        raw = db.get("viracard_unique_amount")
        use_unique = str(raw).strip().lower() in ("1", "true", "yes", "on")
    else:
        use_unique = bool(unique_amount)
    if unique_direction is None:
        raw_dir = str(db.get("viracard_unique_direction") or "subtract").strip().lower()
    else:
        raw_dir = str(unique_direction).strip().lower()
    direction = "add" if raw_dir == "add" else "subtract"
    return use_unique, direction

def _open_rials():
    rows = db.q("SELECT amount, expected_rial FROM orders WHERE status IN ('pending','review')")
    return [viracard.order_expected_rial(r) for r in rows if viracard.order_expected_rial(r) > 0]

def _apply_coupon(coupon_code, base_toman, plan_id, kind):
    code = str(coupon_code or "").strip()
    if not code:
        return int(base_toman), 0, ""
    res = coupons.evaluate(code, int(base_toman), plan_id=int(plan_id or 0), order_kind=str(kind or ""))
    if not res.get("ok"):
        raise ValueError(res.get("error") or "کد تخفیف معتبر نیست.")
    return int(res["final_toman"]), int(res["discount_toman"]), str(res["code"])

def create(kind, plan_id, username, tracking, card_last4, method="card", amount=None, client="",
           coupon_code="", unique_amount=None, unique_direction=None):
    if gateway.orders_ready():
        return _create_remote(kind, plan_id, username, tracking, card_last4, method or "card",
                              amount, client, coupon_code, unique_amount, unique_direction)
    p = db.q("SELECT * FROM plans WHERE id=? AND enabled=1", (plan_id,), one=True)
    if not p:
        raise ValueError("پلن نامعتبر است")
    base_toman = int(amount) if amount not in (None, "", 0, "0") else int(p["price_toman"] or 0)
    final_toman, disc_toman, norm_code = _apply_coupon(coupon_code, base_toman, p["id"], kind)
    use_unique, direction = _unique_settings(unique_amount, unique_direction)
    now = time.time()
    expires = now + PAY_SECONDS
    c = db.conn()
    try:
        with c:
            c.execute("BEGIN IMMEDIATE")
            used = [viracard.order_expected_rial(dict(r)) for r in c.execute("SELECT amount,expected_rial FROM orders WHERE status IN ('pending','review','processing')")]
            alloc = viracard.allocate_amount(final_toman * 10, used, unique=use_unique, direction=direction)
            if not alloc.get("ok") and use_unique:
                raise ValueError("صدور مبلغ یکتا ممکن نیست؛ دوباره تلاش کنید.")
            expected_rial = int(alloc["expected"]) if alloc.get("ok") else 0
            oid = c.execute(
        "INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
        "status,created,updated,method,client,expires,expected_rial,unique_amount,unique_direction,"
        "base_amount,discount_toman,coupon_code) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (secrets.token_urlsafe(16), kind, p["id"], p["title"], final_toman, p["product"],
         username or "", tracking or "", card_last4 or "", "pending", now, now, method or "card",
         (client or "")[:40], expires, expected_rial, 1 if alloc.get("unique_amount") else 0,
         alloc.get("unique_direction") or direction, base_toman, disc_toman, norm_code),
            ).lastrowid
    finally:
        c.close()
    if norm_code:
        coupons.consume(norm_code)
    return db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)

def _create_remote(kind, plan_id, username, tracking, card_last4, method, amount, client="",
                   coupon_code="", unique_amount=None, unique_direction=None):
    asked = int(amount) if amount not in (None, "", 0, "0") else 0
    base_toman = asked
    final_toman = asked
    disc_toman = 0
    norm_code = ""
    if coupon_code and asked > 0:
        final_toman, disc_toman, norm_code = _apply_coupon(coupon_code, asked, plan_id, kind)
    payload = {
        "kind": kind,
        "product_id": str(plan_id),
        "method": method or "card",
        "username": username or "",
        "tracking": tracking or "",
        "card_last4": card_last4 or "",
        "client": (client or "")[:40],
    }
    if final_toman:
        payload["amount_toman"] = final_toman
    body = gateway.place_order(payload)
    if not body.get("ok"):
        raise ValueError(body.get("error_fa") or body.get("error") or "سفارش در nvpanel ثبت نشد")
    remote_id = str(body.get("id") or "")
    existing = db.q("SELECT * FROM orders WHERE remote_id=?", (remote_id,), one=True) if remote_id else None
    if existing:
        return existing
    resolved_toman = final_toman or int(body.get("amount_toman") or 0)
    if coupon_code and not norm_code and resolved_toman > 0:
        base_toman = resolved_toman
        resolved_toman, disc_toman, norm_code = _apply_coupon(coupon_code, resolved_toman, plan_id, kind)
    if not base_toman:
        base_toman = resolved_toman
    use_unique, direction = _unique_settings(unique_amount, unique_direction)
    now = time.time()
    expires = now + PAY_SECONDS
    c = db.conn()
    try:
        with c:
            c.execute("BEGIN IMMEDIATE")
            existing = c.execute("SELECT * FROM orders WHERE remote_id=?", (remote_id,)).fetchone() if remote_id else None
            if existing:
                return dict(existing)
            used = [viracard.order_expected_rial(dict(r)) for r in c.execute("SELECT amount,expected_rial FROM orders WHERE status IN ('pending','review','processing')")]
            alloc = viracard.allocate_amount(resolved_toman * 10, used, unique=use_unique, direction=direction)
            if not alloc.get("ok") and use_unique:
                raise ValueError("صدور مبلغ یکتا ممکن نیست؛ دوباره تلاش کنید.")
            expected_rial = int(alloc["expected"]) if alloc.get("ok") else 0
            oid = c.execute(
        "INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
        "status,created,updated,remote_id,method,client,expires,expected_rial,unique_amount,unique_direction,"
        "base_amount,discount_toman,coupon_code) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (secrets.token_urlsafe(16), kind, 0, body.get("title") or "",
         resolved_toman,
         str(body.get("product_id") or plan_id), username or "", tracking or "", card_last4 or "",
         body.get("status") or "pending", now, now, remote_id, method or "card",
         (client or "")[:40], expires, expected_rial, 1 if alloc.get("unique_amount") else 0,
         alloc.get("unique_direction") or direction, base_toman, disc_toman, norm_code),
            ).lastrowid
    finally:
        c.close()
    if norm_code:
        coupons.consume(norm_code)
    return db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)

def _forget_login(username):
    if not username:
        return
    try:
        from . import login
        login.drop(username)
    except Exception:
        pass


def refresh(o):
    """Pull the nvpanel result so the app sees a paid order without a second click."""
    if not o or not o.get("remote_id") or o.get("status") in ("done", "rejected", "cancelled"):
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
    if status == "done":
        _forget_login(fresh.get("username") if fresh else "")
    maybe_mail(fresh)
    return fresh

def _set(oid, **kw):
    became_done = False
    if kw.get("status") == "done":
        row = db.q("SELECT status, completed_at, paid_notified FROM orders WHERE id=?", (oid,), one=True)
        if row is not None and str(row.get("status") or "") != "done" and not int(row.get("paid_notified") or 0):
            became_done = True
        if row is not None and not row["completed_at"]:
            kw.setdefault("completed_at", time.time())
    kw["updated"] = time.time()
    db.q(f"UPDATE orders SET {','.join(k+'=?' for k in kw)} WHERE id=?", (*kw.values(), oid))
    if not became_done:
        return
    fresh = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    try:
        from . import bot
        if fresh:
            bot.announce_paid(fresh)
    except Exception:
        log.exception("paid notice failed for %s", oid)

def approve(oid):
    if not enabled():
        return "خرید و تمدید غیرفعال است؛ چیزی از پنل خریده یا تمدید نشد"
    o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not o: return "سفارش پیدا نشد"
    if o["status"] == "done": return "قبلاً انجام شده"
    if o.get("remote_id"):
        r = gateway.confirm_order(o["remote_id"])
        if r.get("ok") and r.get("status") == "done":
            user = r.get("username") or o.get("username") or ""
            _set(oid, status="done", result=json.dumps(r, ensure_ascii=False), error="",
                 username=user)
            _forget_login(user)
            maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
            return "✅ انجام شد " + (r.get("username") or "")
        st = "review" if r.get("status") in ("review", "paid") or r.get("_http") == 202 else "failed"
        _set(oid, status=st, error=r.get("code") or r.get("error") or "error", result=json.dumps(r, ensure_ascii=False))
        return "⚠️ " + (r.get("error_fa") or r.get("error") or st)
    _set(oid, status="processing")
    key = f"viravpn-order-{oid}"          # same key on every retry -> gateway never double-buys
    r = gateway.create(key, o["product"]) if o["kind"] == "new" else gateway.renew(o["username"], key)
    if r.get("ok"):
        user = r.get("username") or o.get("username") or ""
        _set(oid, status="done", result=json.dumps(r, ensure_ascii=False), error="", username=user)
        _forget_login(user)
        maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        return "✅ انجام شد " + (r.get("username") or "") + " تا " + str(r.get("expire_at_jalali") or r.get("expire_at") or "")
    code = r.get("code") or r.get("status") or "error"
    st = "review" if r.get("_http") == 202 else "failed"
    _set(oid, status=st, error=code, result=json.dumps(r, ensure_ascii=False))
    return f"⚠️ {code} (با دکمه تایید دوباره، همان کلید تکرار می‌شود و خرید دوباره انجام نمی‌شود)"

def claim_saved_deposit(deposit_id, order_id):
    """Bind one saved card deposit to this invoice so one SMS never settles two orders."""
    viracard.ensure_tables()
    deposit_id = int(deposit_id)
    order_id = int(order_id)
    c = db.conn()
    try:
        with c:
            c.execute("BEGIN IMMEDIATE")
            dep = c.execute("SELECT consumed,order_id,result FROM viracard_deposits WHERE id=?", (deposit_id,)).fetchone()
            order = c.execute("SELECT status FROM orders WHERE id=?", (order_id,)).fetchone()
            if not dep or not order or dep["consumed"] or dep["result"] == "collision":
                return False
            if order["status"] not in ("pending", "review"):
                return False
            # The same invoice cannot consume two different deposits even when
            # separate webhook workers simultaneously see the order as open.
            if c.execute("SELECT 1 FROM viracard_deposits WHERE order_id=? AND consumed=1", (order_id,)).fetchone():
                return False
            c.execute("UPDATE viracard_deposits SET consumed=1,order_id=?,result='matched' WHERE id=?", (order_id, deposit_id))
            c.execute("UPDATE orders SET status='processing',updated=? WHERE id=?", (time.time(), order_id))
            return True
    finally:
        c.close()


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


CLOSED = ("done", "rejected", "cancelled", "expired")
def reject(oid):
    """Only the atomic winner closes an order, and sends its notice."""
    marks = ",".join("?" * len(CLOSED))
    return db.change("UPDATE orders SET status='rejected', updated=? WHERE id=? AND status NOT IN (%s)" % marks,
                     (time.time(), oid, *CLOSED)) == 1


def cancel_unpaid(oid):
    """Customer cancellation must not overwrite a newly paid order or uploaded receipt."""
    now = time.time()
    return db.change("UPDATE orders SET status='cancelled', updated=?, deadline_alerted=1 "
                     "WHERE id=? AND status='pending' AND COALESCE(receipt,0)=0 "
                     "AND COALESCE(receipt_started,0)<?",
                     (now, oid, now - 120)) == 1


def time_left(o, now=None):
    """Seconds left to pay and then to send a receipt. Empty once neither timer applies."""
    expires = float(o.get("expires") or 0)
    if o.get("status") != "pending" or o.get("receipt") or expires <= 0:
        return {}
    now = time.time() if now is None else now
    return {"pay_left": max(0, int(expires - now)),
            "grace_left": max(0, int(expires + GRACE_SECONDS - max(now, expires)))}

def auto_cancel(o, now=None):
    """Cancel an unpaid order without a receipt after the grace time. Returns the fresh row."""
    now = time.time() if now is None else now
    if not o or o.get("status") != "pending" or o.get("receipt"):
        return o
    expires = float(o.get("expires") or 0)
    if expires <= 0 or now < expires + GRACE_SECONDS:
        return o
    if now - float(o.get("receipt_started") or 0) < 120:
        return o
    changed = db.change(
        "UPDATE orders SET status='cancelled', updated=?, deadline_alerted=1 "
        "WHERE id=? AND status='pending' AND COALESCE(receipt,0)=0 AND COALESCE(receipt_started,0)<?",
        (now, o["id"], now - 120)) == 1
    fresh = db.q("SELECT * FROM orders WHERE id=?", (o["id"],), one=True) or o
    # Old invoices left over from before this rule are closed without a message.
    if changed and now - expires < 24 * 3600:
        try:
            from . import bot
            bot.notify_rejected(fresh, "سفارش به دلیل پایان مهلت واریز و ارسال رسید، خودکار لغو شد")
        except Exception:
            log.warning("auto-cancel notice failed", exc_info=True)
    return fresh

def _shown_expire(result):
    """Jalali date the apps can print. A Gregorian expire_at is converted; a blank stays blank."""
    jalali = str((result or {}).get("expire_at_jalali") or "").strip()
    if jalali:
        return jalali
    raw = str((result or {}).get("expire_at") or "").strip()
    if not raw:
        return None
    head = raw[:4]
    if head.isdigit() and 1300 <= int(head) <= 1499:
        return raw
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        import jdatetime
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("Asia/Tehran"))
        wall = dt.astimezone(ZoneInfo("Asia/Tehran")).replace(tzinfo=None)
        return jdatetime.datetime.fromgregorian(datetime=wall).strftime("%Y/%m/%d")
    except Exception:
        return None


def public(o):
    r = json.loads(o["result"] or "{}") if o["status"] == "done" else {}
    rial = viracard.order_expected_rial(o)
    card_info = viracard.card_by_last4(o.get("card_last4") or "") or {}
    created = float(o.get("created") or 0)
    expires = int(o.get("expires") or (created + 1800)) if created else 0
    token = str(o.get("token") or "")
    oid = int(o.get("id") or 0)
    amount = int(o.get("amount") or 0)
    base_amount = int(o.get("base_amount") or amount)
    unique_flag = bool(o.get("unique_amount")) or (rial > 0 and amount > 0 and rial != amount * 10)
    direction = str(o.get("unique_direction") or "subtract")
    out = {
        "id": oid,
        "status": o["status"],
        "status_fa": STATUS_FA.get(o["status"], o["status"]),
        "kind": o["kind"],
        "plan": o["plan_title"],
        "amount": amount,
        "base_amount": base_amount,
        "discount_toman": int(o.get("discount_toman") or 0),
        "coupon_code": str(o.get("coupon_code") or ""),
        "rial": rial,
        "card": str(card_info.get("number") or ""),
        "holder": str(card_info.get("holder") or ""),
        "bank": str(card_info.get("bank") or ""),
        "expires": expires,
        **time_left(o),
        "status_url": f"/api/orders/{oid}?token={token}" if oid and token else "",
        "unique_amount": unique_flag,
        "unique_direction": direction,
        "username": r.get("username") or o["username"],
        "password": r.get("password"),
        "expire_at_jalali": _shown_expire(r),
        "receipt": bool(o.get("receipt")),
        "client": o.get("client") or "",
    }
    if o.get("status") in ("pending", "processing", "review") and card_info and o.get("card_last4") and out.get("pay_left") != 0:
        out.update(viracard.payment_details(card_info))
    else:
        out.update({"account_number": "", "iban": ""})
    if o.get("status") == "pending" and (o.get("method") or "card") == "card" and o.get("amount"):
        out["status_fa"] = "در انتظار واریز"
    if o.get("remote_id"):
        out["pay_ref"] = o["remote_id"]
    if o.get("method"):
        out["method"] = o["method"]
    return out
