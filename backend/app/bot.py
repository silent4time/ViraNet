"""Admin notification bot. Telegram and Bale share the same Bot API shape
(Bale base URL: https://tapi.bale.ai/bot<token>/). Uses long polling so no public webhook is needed.
A filled Telegram card and a filled Bale card both receive the payment message."""
import json, threading, time, logging, httpx
from . import db, orders, gateway

log = logging.getLogger("bot")
BASES = {"telegram": "https://api.telegram.org", "bale": "https://tapi.bale.ai"}
LOW_BALANCE_THRESHOLD = 1_000_000  # تومان
_last_low_alert = 0.0
_ALERT_COOLDOWN = 3600 * 6  # هر ۶ ساعت یک بار

def _chat(platform, token, chat):
    token = (token or "").strip()
    chat = str(chat or "").strip()
    if token and chat and platform in BASES:
        return {"platform": platform, "token": token, "chat": chat}
    return None

def _token(platform):
    """Bot token for this messenger. The older single-bot fields still count."""
    if platform == "telegram":
        token = (db.get("tg_bot_token") or "").strip()
        if token:
            return token
        if (db.get("bot_platform") or "telegram") == "telegram":
            return (db.get("bot_token") or "").strip()
        return ""
    token = (db.get("bale_bot_token") or "").strip()
    if token:
        return token
    if db.get("bot_platform") == "bale":
        return (db.get("bot_token") or "").strip()
    return ""

def endpoints():
    """The admin's bot chat. There is no separate channel."""
    found = []
    for item in (
        _chat("telegram", _token("telegram"), db.get("tg_chat_id")),
        _chat("bale", _token("bale"), db.get("bale_chat_id")),
    ):
        if item:
            found.append(item)
    if not found:
        item = _chat(db.get("bot_platform") or "telegram", db.get("bot_token"), db.get("admin_chat_id"))
        if item:
            found.append(item)
    return found

def announce(text):
    """One text to each configured admin bot. True if any send lands."""
    targets = endpoints()
    if not targets:
        return False
    ok = False
    for ep in targets:
        r = call_ep(ep, "sendMessage", chat_id=ep["chat"], text=text)
        if r and r.get("ok"):
            ok = True
        else:
            log.warning("bot %s announce failed: %s", ep["platform"], (r or {}).get("description") or r)
    return ok

def _kind(o):
    if (o or {}).get("kind") == "new":
        return "خرید اکانت جدید"
    user = str((o or {}).get("username") or "").strip()
    return f"تمدید اکانت {user}" if user else "تمدید اکانت"

def _facts(o):
    o = o or {}
    return [
        f"نوع: {_kind(o)}",
        f"پلن: {o.get('plan_title') or '-'}",
        f"مبلغ: {fmt(o.get('amount'))} تومان",
        f"شماره سفارش: {o.get('id')}",
    ]

def _until(o):
    try:
        body = json.loads((o or {}).get("result") or "{}")
    except Exception:
        return ""
    return str(body.get("expire_at_jalali") or body.get("expire_at") or "").strip()

def notify_paid(o):
    """Order is done. Sent to the bot only, once, including an automatic bank match."""
    if not o:
        return False
    lines = ["سفارش تأیید شد", ""] + _facts(o)
    user = str(o.get("username") or "").strip()
    if user:
        lines.append(f"نام کاربری: {user}")
    until = _until(o)
    if until:
        lines.append(f"اعتبار تا: {until}")
    return announce("\n".join(lines))

def notify_rejected(o, reason=""):
    if not o:
        return False
    head = reason.strip() or "سفارش رد شد"
    return announce(head + "\n\n" + "\n".join(_facts(o)))

def ask_admin(o):
    """After the SMS window, ask the admin to confirm or reject this deposit."""
    if not o:
        return False
    text = ("مهلت رسیدن پیامک تمام شد\n\n" + "\n".join(_facts(o))
            + "\n\nواریز این سفارش را تأیید یا رد کنید.")
    kb = {"inline_keyboard": [[
        {"text": "تایید سفارش", "callback_data": f"ok:{o['id']}"},
        {"text": "رد سفارش", "callback_data": f"no:{o['id']}"},
    ]]}
    ok = False
    for ep in endpoints():
        r = call_ep(ep, "sendMessage", chat_id=ep["chat"], text=text, reply_markup=kb)
        if r and r.get("ok"):
            ok = True
        else:
            log.warning("bot %s ask failed: %s", ep["platform"], (r or {}).get("description") or r)
    return ok

_notice_lock = threading.Lock()

def announce_paid(o):
    """Send the confirmation once. A second caller, even on another thread, does not repeat it."""
    if not o or not o.get("id"):
        return False
    with _notice_lock:
        row = db.q("SELECT status, paid_notified FROM orders WHERE id=?", (o["id"],), one=True)
        if not row or str(row.get("status") or "") != "done" or int(row.get("paid_notified") or 0):
            return False
        db.q("UPDATE orders SET paid_notified=1 WHERE id=? AND COALESCE(paid_notified,0)=0", (o["id"],))
    if notify_paid(o):
        return True
    db.q("UPDATE orders SET paid_notified=0 WHERE id=?", (o["id"],))
    return False

def catch_up_paid(now=None):
    """If the SMS already finished an order and the bot never said so, say it once.

    History older than three hours is marked quietly on the first pass, so a restart
    does not repeat every past renewal.
    """
    if not endpoints():
        return
    now = time.time() if now is None else now
    if str(db.get("paid_notice_ready") or "") != "1":
        db.q(
            "UPDATE orders SET paid_notified=1 WHERE status='done' AND COALESCE(paid_notified,0)=0 "
            "AND COALESCE(completed_at, updated, 0)<?",
            (now - 3 * 3600,),
        )
        db.put("paid_notice_ready", "1")
    rows = db.q(
        "SELECT * FROM orders WHERE status='done' AND COALESCE(paid_notified,0)=0 "
        "AND COALESCE(completed_at, updated, 0)>=? ORDER BY id DESC LIMIT 10",
        (now - 3 * 3600,),
    )
    for o in rows:
        announce_paid(o)

def sweep_deadlines(now=None):
    """When the SMS window closes and the order is still open, ask the admin once."""
    now = time.time() if now is None else now
    from . import orders, viracard_routes
    for o in db.q("SELECT * FROM orders WHERE status='pending' AND COALESCE(receipt,0)=0 "
                  "AND COALESCE(expires,0)>0 AND expires<=?", (now - orders.GRACE_SECONDS,)):
        try:
            # A saved deposit or a paid remote order wins over cancellation.
            viracard_routes.settle_saved_payment(o)
            o = db.q("SELECT * FROM orders WHERE id=?", (o["id"],), one=True)
            orders.auto_cancel(orders.refresh(o), now)
        except Exception:
            log.warning("auto-cancel failed for order %s", o.get("id"), exc_info=True)
    if str(db.get("deadline_sweep_ready") or "") != "1":
        # Do not ask about every old unpaid invoice on the first run.
        db.q(
            "UPDATE orders SET deadline_alerted=1 WHERE COALESCE(deadline_alerted,0)=0 "
            "AND status NOT IN ('done') AND COALESCE(expires,0)>0 AND expires<?",
            (now - 7 * 24 * 3600,),
        )
        db.put("deadline_sweep_ready", "1")
    rows = db.q(
        "SELECT * FROM orders WHERE COALESCE(deadline_alerted,0)=0 AND status NOT IN ('done','rejected','expired','cancelled') "
        "AND COALESCE(expires,0)>0 AND expires<=?",
        (now,),
    )
    for o in rows:
        status = str(o.get("status") or "")
        if status == "processing" and now - float(o.get("expires") or 0) < 180:
            continue
        if not ask_admin(o):
            continue
        db.q("UPDATE orders SET deadline_alerted=1 WHERE id=?", (o["id"],))

def call_ep(ep, method, **data):
    url = f"{BASES[ep['platform']]}/bot{ep['token']}/{method}"
    try:
        return httpx.post(url, json=data, timeout=40).json()
    except Exception as e:
        log.warning("bot %s %s failed: %s", ep["platform"], method, e)
        return None

def call(method, **data):
    eps = endpoints()
    if not eps:
        return None
    return call_ep(eps[0], method, **data)

def fmt(n):
    return f"{int(n or 0):,}"

def notify_order(o):
    text = "سفارش ثبت شد\n\n" + "\n".join(_facts(o)) + "\nمنتظر پیامک واریز هستیم."
    sent = None
    for ep in endpoints():
        r = call_ep(ep, "sendMessage", chat_id=ep["chat"], text=text)
        if r and r.get("ok") and sent is None:
            sent = r
    if sent:
        db.q("UPDATE orders SET tg_msg=? WHERE id=?", (str(sent["result"]["message_id"]), o["id"]))

def notify_receipt(o, photo: bytes, mime: str):
    """Send the customer's bank-receipt photo to every configured admin chat."""
    kind = "خرید اکانت جدید" if o["kind"] == "new" else f"تمدید اکانت {o['username']}"
    caption = (f"رسید ارسال شد\n\nنوع: {kind}\nپلن: {o['plan_title']}\n"
               f"مبلغ: {fmt(o['amount'])} تومان\nشماره سفارش: {o['id']}\n"
               f"ایمیل: {o.get('customer_email') or '-'}\n\n"
               f"اگر پیامک واریز قبلاً با این فاکتور جور شده باشد، با رسیدن این عکس سفارش تکمیل می‌شود. وگرنه از دکمه‌ها استفاده کنید.")
    kb = {"inline_keyboard": [[{"text": "تایید سفارش", "callback_data": f"ok:{o['id']}"},
                               {"text": "رد سفارش", "callback_data": f"no:{o['id']}"}]]}
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(mime, "jpg")
    sent = False
    notes = []
    for ep in endpoints():
        url = f"{BASES[ep['platform']]}/bot{ep['token']}/sendPhoto"
        try:
            resp = httpx.post(url, data={
                "chat_id": ep["chat"],
                "caption": caption,
                "reply_markup": json.dumps(kb, ensure_ascii=False),
            }, files={"photo": (f"receipt.{ext}", photo, mime)}, timeout=60)
            r = resp.json()
        except Exception as e:
            log.warning("bot %s receipt failed: %s", ep["platform"], e)
            notes.append(ep["platform"] + ": " + str(e))
            continue
        if r and r.get("ok"):
            sent = True
        else:
            desc = (r or {}).get("description") or resp.text[:180]
            notes.append(ep["platform"] + ": " + str(desc))
    return sent, "؛ ".join(notes)

def send(text):
    eps = endpoints()
    if not eps:
        return {"ok": False, "error": "توکن یا شناسه چت ذخیره نشده. اول ذخیره تنظیمات را بزنید."}
    notes = []
    ok = False
    for ep in eps:
        name = "تلگرام" if ep["platform"] == "telegram" else "بله"
        r = call_ep(ep, "sendMessage", chat_id=ep["chat"], text=text)
        if r and r.get("ok"):
            ok = True
            notes.append(name + " رسید")
            continue
        desc = str((r or {}).get("description") or "").strip()
        if "can't initiate" in desc or "bot was blocked" in desc:
            desc = "اول در خود ربات دکمه شروع را بزنید"
        elif "chat not found" in desc:
            desc = "شناسه چت پیدا نشد"
        elif "Unauthorized" in desc or "unauthorized" in desc:
            desc = "توکن اشتباه است"
        elif not desc:
            desc = "پاسخ نداد"
        notes.append(name + ": " + desc[:80])
    return {"ok": ok, "error": "؛ ".join(notes)}

def wallet_toman():
    """Same wallet the admin desk shows. /balance sometimes reports 0 in the wrong field."""
    try:
        bal = gateway.balance()
    except Exception:
        bal = None
    if isinstance(bal, dict):
        for key in ("balance_toman", "toman", "balance"):
            if bal.get(key) in (None, ""):
                continue
            try:
                amount = int(bal[key])
            except (TypeError, ValueError):
                continue
            if key != "balance" or amount:
                return amount
    try:
        body = gateway.ops(None, 1)
    except Exception:
        return None
    if isinstance(body, dict) and body.get("balance_toman") not in (None, ""):
        try:
            return int(body["balance_toman"])
        except (TypeError, ValueError):
            return None
    return None

def check_low_balance():
    """اگر موجودی زیر ۱ میلیون بود و قبلاً اعلان نداده بود، پیام می‌فرستد."""
    global _last_low_alert
    now = time.time()
    if now - _last_low_alert < _ALERT_COOLDOWN:
        return
    try:
        amount = wallet_toman()
        if amount is None or amount >= LOW_BALANCE_THRESHOLD:
            return
        send(f"⚠️ موجودی ویرانت زیر ۱ میلیون تومان است\n\nموجودی فعلی: {fmt(amount)} تومان")
        _last_low_alert = now
    except Exception as e:
        log.warning("low balance check failed: %s", e)

_RECHARGE_MIN = 1_000  # تومان؛ افزایش کمتر از این را شارژ حساب نمی‌کنیم

def check_recharge():
    """اگر موجودی نسبت به دفعهٔ قبل بالا رفته باشد، مبلغ شارژ و موجودی جدید را می‌فرستد."""
    try:
        amount = wallet_toman()
        if amount is None:
            return
        raw = db.get("bot_last_balance")
        try:
            previous = int(raw) if raw not in (None, "") else None
        except (TypeError, ValueError):
            previous = None
        db.put("bot_last_balance", amount)
        if previous is None:
            return
        added = amount - previous
        if added < _RECHARGE_MIN:
            return
        send(f"✅ موجودی شارژ شد\n\nمبلغ شارژ: {fmt(added)} تومان\nموجودی جدید: {fmt(amount)} تومان")
        if amount >= LOW_BALANCE_THRESHOLD:
            global _last_low_alert
            _last_low_alert = 0.0
    except Exception as e:
        log.warning("recharge check failed: %s", e)

def _handle(ep, cb):
    data = cb.get("data", "")
    msg = cb.get("message") or {}
    chat = str((msg.get("chat") or {}).get("id", ""))
    if chat != ep["chat"]:
        call_ep(ep, "answerCallbackQuery", callback_query_id=cb["id"], text="دسترسی ندارید")
        return
    act, _, oid = data.partition(":")
    if not oid.isdigit():
        call_ep(ep, "answerCallbackQuery", callback_query_id=cb["id"], text="سفارش نامعتبر است")
        return
    if act == "ok":
        res = orders.approve(int(oid))
        fresh = db.q("SELECT status FROM orders WHERE id=?", (int(oid),), one=True) or {}
        done = fresh.get("status") == "done"
    else:
        rejected = orders.reject(int(oid))
        res = "سفارش رد شد" if rejected else "این سفارش قبلاً بسته شده است"
        done = False
    row = db.q("SELECT * FROM orders WHERE id=?", (int(oid),), one=True)
    call_ep(ep, "answerCallbackQuery", callback_query_id=cb["id"],
            text=("سفارش تأیید شد" if done else str(res))[:180])
    cid = (msg.get("chat") or {}).get("id")
    mid = msg.get("message_id")
    # The ask, buttons included, is removed. The result is a new message.
    call_ep(ep, "deleteMessage", chat_id=cid, message_id=mid)
    if act != "ok":
        if rejected:
            notify_rejected(row or {"id": int(oid), "kind": "", "plan_title": "", "amount": 0})
    elif not done:
        call_ep(ep, "sendMessage", chat_id=cid, text=("تأیید سفارش انجام نشد\n\n" + str(res))[:4000])

def loop():
    offsets = {"telegram": 0, "bale": 0}
    last_balance_check = 0.0
    last_orders = 0.0
    while True:
        now = time.time()
        if now - last_orders > 30:
            try:
                sweep_deadlines(now)
                catch_up_paid(now)
            except Exception:
                log.exception("order notices failed")
            last_orders = now
        eps = endpoints()
        if not eps:
            time.sleep(10)
            continue
        # چک موجودی هر ۱۰ دقیقه: کمبود و شارژ
        if time.time() - last_balance_check > 600:
            check_low_balance()
            check_recharge()
            last_balance_check = time.time()
        progressed = False
        for ep in eps:
            r = call_ep(ep, "getUpdates", offset=offsets[ep["platform"]], timeout=15)
            if not r or not r.get("ok"):
                continue
            progressed = True
            for u in r["result"]:
                offsets[ep["platform"]] = u["update_id"] + 1
                if "callback_query" in u:
                    try:
                        _handle(ep, u["callback_query"])
                    except Exception as e:
                        log.exception("callback: %s", e)
        if not progressed:
            time.sleep(5)

def start():
    threading.Thread(target=loop, daemon=True).start()
