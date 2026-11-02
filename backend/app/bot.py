"""Admin notification bot. Telegram and Bale share the same Bot API shape
(Bale base URL: https://tapi.bale.ai/bot<token>/). Uses long polling so no public webhook is needed."""
import threading, time, logging, httpx
from . import db, orders

log = logging.getLogger("bot")
BASES = {"telegram": "https://api.telegram.org", "bale": "https://tapi.bale.ai"}

def _url(method):
    return f"{BASES.get(db.get('bot_platform'), BASES['telegram'])}/bot{db.get('bot_token')}/{method}"

def call(method, **data):
    if not db.get("bot_token"):
        return None
    try:
        return httpx.post(_url(method), json=data, timeout=40).json()
    except Exception as e:
        log.warning("bot %s failed: %s", method, e); return None

def fmt(n):
    return f"{int(n or 0):,}"

def notify_order(o):
    kind = "خرید اکانت جدید" if o["kind"] == "new" else f"تمدید اکانت {o['username']}"
    text = (f"یک پرداخت جدید انجام شده است\n\nنوع: {kind}\nپلن: {o['plan_title']}\n"
            f"مبلغ: {fmt(o['amount'])} تومان\nکد پیگیری: {o['tracking']}\n"
            f"چهار رقم آخر کارت: {o['card_last4'] or '-'}\nشماره سفارش: {o['id']}")
    kb = {"inline_keyboard": [[{"text": "✅ تایید پرداخت", "callback_data": f"ok:{o['id']}"},
                               {"text": "❌ رد", "callback_data": f"no:{o['id']}"}]]}
    r = call("sendMessage", chat_id=db.get("admin_chat_id"), text=text, reply_markup=kb)
    if r and r.get("ok"):
        db.q("UPDATE orders SET tg_msg=? WHERE id=?", (str(r["result"]["message_id"]), o["id"]))

def send(text):
    return call("sendMessage", chat_id=db.get("admin_chat_id"), text=text)

def _handle(cb):
    data = cb.get("data", "")
    chat = str(cb.get("message", {}).get("chat", {}).get("id", ""))
    if chat != str(db.get("admin_chat_id")):
        call("answerCallbackQuery", callback_query_id=cb["id"], text="دسترسی ندارید"); return
    act, _, oid = data.partition(":")
    if act == "ok":
        call("answerCallbackQuery", callback_query_id=cb["id"], text="در حال انجام…")
        res = orders.approve(int(oid))
    else:
        res = orders.reject(int(oid))
        call("answerCallbackQuery", callback_query_id=cb["id"], text="رد شد")
    msg = cb.get("message", {})
    call("editMessageText", chat_id=msg.get("chat", {}).get("id"), message_id=msg.get("message_id"),
         text=(msg.get("text", "") + "\n\nنتیجه: " + res))

def loop():
    offset = 0
    while True:
        if not db.get("bot_token"):
            time.sleep(10); continue
        r = call("getUpdates", offset=offset, timeout=30, allowed_updates=["callback_query"])
        if not r or not r.get("ok"):
            time.sleep(5); continue
        for u in r["result"]:
            offset = u["update_id"] + 1
            if "callback_query" in u:
                try:
                    _handle(u["callback_query"])
                except Exception as e:
                    log.exception("callback: %s", e)

def start():
    threading.Thread(target=loop, daemon=True).start()
