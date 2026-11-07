"""Client for silent4time/nvpanel-gateway (shapes taken from its README):
GET /user/{u}?with_password=1, POST /create {idempotency_key, product}, POST /renew {username, ref_id},
GET /op/{id}, GET /balance. Idempotency key is a JSON body field (not a header)."""
import httpx
from . import db

def _c():
    url = db.get("gateway_url").rstrip("/")
    # trust_env is off so an ambient HTTP(S)_PROXY cannot see the gateway token.
    return httpx.Client(base_url=url, timeout=120, trust_env=False,
                        headers={"Authorization": f"Bearer {db.get('gateway_token')}"})

def _j(r):
    try:
        body = r.json()
    except Exception:
        body = {"ok": False, "code": "bad_response", "text": r.text[:300]}
    body["_http"] = r.status_code
    return body

def user(username, with_password=True):
    with _c() as c:
        return _j(c.get(f"/user/{username}", params={"with_password": "1"} if with_password else None))

def create(key, product=None):
    data = {"idempotency_key": key}
    if product:
        data["product"] = str(product)
    with _c() as c:
        return _j(c.post("/create", json=data))

def renew(username, key):
    with _c() as c:
        return _j(c.post("/renew", json={"username": username, "ref_id": key}))

def op(op_id):
    with _c() as c:
        return _j(c.get(f"/op/{op_id}"))

def balance():
    with _c() as c:
        return _j(c.get("/balance", params={"cached": "1"}))

def health():
    with _c() as c:
        return _j(c.get("/health"))
