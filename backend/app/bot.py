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
    """Admin chats. Approve and reject buttons stay here, not on the channel."""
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

def channels():
    """Announcement channels. Same bot, a different chat, and no approve buttons."""
    admin = {(e["platform"], e["chat"]) for e in endpoints()}
    found = []
    for item in (
        _chat("telegram", _token("telegram"), db.get("tg_channel_id")),
        _chat("bale", _token("bale"), db.get("bale_channel_id")),
    ):
        if item and (item["platform"], item["chat"]) not in admin:
            found.append(item)
    return found

def announce(text):
    """One text to the admin chat and, when set, the channel. True if any send lands."""
    targets = endpoints() + channels()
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
    if o.get("kind") == "new":
        return "خرید اکانت جدید"
    user = str(o.get("username") or "").strip()
    return f"تمدید اکانت {user}" if user else "تمدید اکانت"

def _facts(o):
    return [
        f"نوع: {_kind(o)}",
        f"پلن: {o.get('plan_title') or '-'}",
        f"مبلغ: {fmt(o.get('amount'))} تومان",
        f"شماره سفارش: {o.get('id')}",
    ]

def notify_paid(o):
    """Confirmed payment: admin chat and channel, including an automatic bank match."""
    if not o:
        return False
    lines = ["تراکنش تأیید شد", ""] + _facts(o)
    user = str(o.get("username") or "").strip()
    if user and o.get("kind") != "new":
        lines.append(f"نام کاربری: {user}")
    until = ""
    try:
        import json as _json
        body = _json.loads(o.get("result") or "{}")
        user = user or str(body.get("username") or "").strip()
        if o.get("kind") == "new" and user:
            lines.append(f"نام کاربری: {user}")
        until = str(body.get("expire_at_jalali") or body.get("expire_at") or "").strip()
    except Exception:
        until = ""
    if until:
        lines.append(f"اعتبار تا: {until}")
    return announce("\n".join(lines))

_UNCONFIRMED = {
    "pending": "در مهلت واریز، پرداختی با این فاکتور جور نشد",
    "review": "تا پایان مهلت، بررسی یا تطبیق واریز تمام نشد",
    "failed": "تلاش تأیید خطا داد",
    "rejected": "سفارش رد یا لغو شد",
    "processing": "تأیید تا پایان مهلت تمام نشد",
    "expired": "مهلت واریز تمام شد",
}

def notify_unconfirmed(o):
    """The pay window ended and the order is still not done, whatever the reason."""
    if not o:
        return False
    status = str(o.get("status") or "")
    reason = _UNCONFIRMED.get(status, "در مهلت تعیین‌شده تراکنش تأیید نشد")
    lines = ["مهلت واریز تمام شد و تراکنش تأیید نشد", ""] + _facts(o)
    lines.append(f"دلیل: {reason}")
    err = str(o.get("error") or "").strip()
    if err:
        lines.append("جزئیات: " + err[:180])
    return announce("\n".join(lines))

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

def deliver_paid_notices(now=None):
    """Send a missed confirmation. The first pass may include the last two days; later only six hours."""
    if not endpoints() and not channels():
        return
    now = time.time() if now is None else now
    first = str(db.get("paid_notice_ready") or "") != "1"
    since = now - (48 * 3600 if first else 6 * 3600)
    rows = db.q(
        "SELECT * FROM orders WHERE status='done' AND COALESCE(paid_notified,0)=0 "
        "AND COALESCE(completed_at,0)>=? ORDER BY completed_at DESC LIMIT 20",
        (since,),
    )
    failed = False
    for o in rows:
        if not announce_paid(o):
            failed = True
    if first and not failed:
        db.put("paid_notice_ready", "1")

def sweep_deadlines(now=None):
    """Tell the admin once when a pay window closes without a confirmed transaction."""
    now = time.time() if now is None else now
    if str(db.get("deadline_sweep_ready") or "") != "1":
        # Do not flood the channel with every old unpaid invoice on the first run.
        db.q(
            "UPDATE orders SET deadline_alerted=1 WHERE COALESCE(deadline_alerted,0)=0 "
            "AND status!='done' AND COALESCE(expires,0)>0 AND expires<?",
            (now - 3 * 3600,),
        )
        db.put("deadline_sweep_ready", "1")
    rows = db.q(
        "SELECT * FROM orders WHERE COALESCE(deadline_alerted,0)=0 AND status!='done' "
        "AND COALESCE(expires,0)>0 AND expires<=?",
        (now,),
    )
    for o in rows:
        status = str(o.get("status") or "")
        if status == "processing" and now - float(o.get("expires") or 0) < 180:
            continue
        if not notify_unconfirmed(o):
            continue
        if status == "pending":
            from . import orders as ordmod
            ordmod._set(o["id"], status="expired")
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
    kind = "خرید اکانت جدید" if o["kind"] == "new" else f"تمدید اکانت {o['username']}"
    text = (f"یک پیش‌فاکتور صادر شد\n\nنوع: {kind}\nپلن: {o['plan_title']}\n"
            f"مبلغ: {fmt(o['amount'])} تومان\nشماره سفارش: {o['id']}\n"
            f"هنوز پرداخت نشده و رسیدی نرسیده است.")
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
    kb = {"inline_keyboard": [[{"text": "✅ تایید پرداخت", "callback_data": f"ok:{o['id']}"},
                               {"text": "❌ رد", "callback_data": f"no:{o['id']}"}]]}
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
    else:
        res = orders.reject(int(oid))
    call_ep(ep, "answerCallbackQuery", callback_query_id=cb["id"], text=str(res)[:180])
    cid = (msg.get("chat") or {}).get("id")
    mid = msg.get("message_id")
    line = "\n\nنتیجه: " + str(res)
    empty_keys = {"inline_keyboard": []}
    if msg.get("photo") or msg.get("document"):
        base = msg.get("caption") or ""
        call_ep(ep, "editMessageCaption", chat_id=cid, message_id=mid,
                caption=(base + line)[:1024], reply_markup=empty_keys)
    else:
        base = msg.get("text") or msg.get("caption") or ""
        call_ep(ep, "editMessageText", chat_id=cid, message_id=mid,
                text=(base + line)[:4000], reply_markup=empty_keys)

def loop():
    offsets = {"telegram": 0, "bale": 0}
    last_balance_check = 0.0
    last_orders = 0.0
    while True:
        now = time.time()
        if now - last_orders > 30:
            try:
                deliver_paid_notices(now)
                sweep_deadlines(now)
            except Exception:
                log.exception("order notices failed")
            last_orders = now
        eps = endpoints()
        if not eps:
            time.sleep(10)
            continue
        # چک موجودی هر ۱۰ دقیقه
        if time.time() - last_balance_check > 600:
            check_low_balance()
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
