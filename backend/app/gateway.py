"""Client for silent4time/nvpanel-gateway (shapes taken from its README):
GET /user/{u}?with_password=1, POST /create {idempotency_key, product}, POST /renew {username, ref_id},
GET /op/{id}, GET /balance. Idempotency key is a JSON body field (not a header)."""
import os
from urllib.parse import quote
import httpx
from . import db

TIMEOUT = httpx.Timeout(60.0, connect=5.0)   # panel lookups can take ~55 s

def url():
    """NV_GATEWAY_URL (from /etc/viranet/viranet.env) wins over the admin-panel setting."""
    return (os.environ.get("NV_GATEWAY_URL") or db.get("gateway_url") or "").rstrip("/")

def token():
    """NV_GATEWAY_TOKEN (env file, mode 600) wins over the admin-panel setting. Never sent to the app."""
    return (os.environ.get("NV_GATEWAY_TOKEN") or db.get("gateway_token") or "").strip()

def _c():
    # trust_env is off so an ambient HTTP(S)_PROXY cannot see the gateway token.
    return httpx.Client(base_url=url(), timeout=TIMEOUT, trust_env=False,
                        headers={"Authorization": f"Bearer {token()}"})

def _j(r):
    try:
        body = r.json()
    except Exception:
        body = {"ok": False, "code": "bad_response", "text": r.text[:300]}
    body["_http"] = r.status_code
    return body

def user(username, with_password=True):
    with _c() as c:
        return _j(c.get("/user/" + quote(username, safe=""), params={"with_password": "1"} if with_password else None))

def create(key, product=None, wait=60):
    data = {"idempotency_key": key}
    if product:
        data["product"] = str(product)
    t = httpx.Timeout(wait, connect=5.0)
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        return _j(c.post("/create", json=data))

def renew(username, key, product=None, wait=60):
    data = {"username": username, "ref_id": key}
    if product:
        data["product"] = str(product)
    t = httpx.Timeout(wait, connect=5.0)
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        return _j(c.post("/renew", json=data))

def op(op_id):
    with _c() as c:
        return _j(c.get(f"/op/{op_id}"))

def balance():
    with _c() as c:
        return _j(c.get("/balance", params={"cached": "1"}))

def services():
    """Stored nvpanel user list. Uses the full or read-only gateway token, never the ViraNet orders token."""
    t = httpx.Timeout(20.0, connect=5.0)
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        return _j(c.get("/services"))

def sync_services():
    t = httpx.Timeout(180.0, connect=5.0)
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        return _j(c.post("/services/sync"))

def user_email(username):
    with _c() as c:
        return _j(c.get("/services/email/" + quote(str(username or ""), safe="")))

def set_user_email(username, email, require_known=False):
    with _c() as c:
        return _j(c.post("/services/email", json={
            "username": username, "email": email, "require_known": bool(require_known)}))

def health():
    # The session pill is on every admin page. A dead gateway must not hold the page for a minute.
    t = httpx.Timeout(8.0, connect=3.0)
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        return _j(c.get("/health"))

def ops(status=None, limit=30):
    params = {"limit": str(int(limit))}
    if status:
        params["status"] = status
    t = httpx.Timeout(12.0, connect=3.0)
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        return _j(c.get("/ops", params=params))

def recheck(op_id):
    t = httpx.Timeout(70.0, connect=5.0)
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        return _j(c.post(f"/ops/{int(op_id)}/recheck"))

def panel_tool(action, payload=None, wait=130):
    t = httpx.Timeout(wait, connect=5.0)
    data = {"action": action, **(payload or {})}
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        return _j(c.post("/tools", json=data))

def captcha_image():
    t = httpx.Timeout(8.0, connect=3.0)
    with httpx.Client(base_url=url(), timeout=t, trust_env=False,
                      headers={"Authorization": f"Bearer {token()}"}) as c:
        r = c.get("/session/captcha")
        return r.status_code, r.content

def orders_token():
    """Separate from the read-only login token. Never sent to the app."""
    return (os.environ.get("NV_GATEWAY_ORDERS_TOKEN") or db.get("gateway_orders_token") or "").strip()

def orders_ready():
    return bool(url()) and bool(orders_token())

def _orders():
    return httpx.Client(base_url=url(), timeout=TIMEOUT, trust_env=False,
                        headers={"Authorization": f"Bearer {orders_token()}"})

def catalog():
    """Sell prices from NV Panel. A read-only login token may read this."""
    with _c() as c:
        return _j(c.get("/viranet/catalog"))

def shop():
    with _orders() as c:
        return _j(c.get("/viranet/shop"))

def save_shop(payload):
    with _orders() as c:
        return _j(c.post("/viranet/shop", json=payload))

def place_order(payload):
    with _orders() as c:
        return _j(c.post("/viranet/orders", json=payload))

def order_remote(public_id):
    with _orders() as c:
        return _j(c.get("/viranet/orders/" + quote(str(public_id), safe="")))

def confirm_order(public_id):
    with _orders() as c:
        return _j(c.post("/viranet/orders/" + quote(str(public_id), safe="") + "/confirm"))
