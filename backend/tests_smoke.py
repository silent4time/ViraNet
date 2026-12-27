"""Smoke test with a mocked gateway (no real panel / bot calls)."""
import os, tempfile, json
os.environ["VIRA_DATA_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")
from unittest import mock
from fastapi.testclient import TestClient
from app import main, gateway, bot
bot.start = lambda: None
c = TestClient(main.app)
fake_user = {"ok": True, "_http": 200, "username": "user1", "password": "Pw1", "status": "فعال",
             "expire_at_jalali": "1405-09-11 12:00", "remaining_days": 25, "product_id": "19"}
with mock.patch.object(gateway, "user", return_value=fake_user):
    r = c.post("/api/login", json={"username": "user1", "password": "Pw1"}); assert r.status_code == 200, r.text
    j = r.json(); assert j["group"] == "mr" and "servers" not in j and "password" not in j, j
    assert c.post("/api/login", json={"username": "user1", "password": "x"}).status_code == 401
    from app import login as _login; _login.reset()
    with mock.patch.dict(fake_user, {"product_id": "7"}):
        assert c.post("/api/login", json={"username": "user1", "password": "Pw1"}).json()["group"] == "s1s7"
# servers_of still drives the admin panel / builder export; the login API no longer sends profiles.
old = main.servers_of("old")
assert len(old) == 7, [s["name"] for s in old]
s7 = [s for s in old if s.get("config_count") == 2]
assert len(s7) == 1 and len(s7[0]["ovpns"]) == 2
rem = [l for l in s7[0]["ovpn"].splitlines() if l.startswith("remote ")]
assert rem == ["remote s7.novinland.xyz 71 udp", "remote s7.novinland.xyz 70 tcp"], rem
print("old group:", len(old), "s7 transports:", rem)
# Orders are off by default: nothing may reach /create or /renew.
with mock.patch.object(gateway, "create") as cr0, mock.patch.object(gateway, "renew") as rn0:
    off = c.post("/api/orders", json={"kind": "new", "plan_id": 1, "tracking": "123456", "card_last4": "1234"})
    assert off.status_code == 503, off.text
    from app import orders as _orders
    assert "غیرفعال" in _orders.approve(1) and not cr0.called and not rn0.called
os.environ["VIRANET_ORDERS_ENABLED"] = "1"   # mocked below; no real gateway call
sent = []
from app import db as _db
_db.put("tg_bot_token", "123:test-token"); _db.put("tg_chat_id", "1")   # fake values; call_ep is mocked
main.viracard_routes.viracard.save_card("1111222233331234", "نمونه", "نمونه")  # synthetic valid-length card
_db.q("UPDATE plans SET price_toman=1000 WHERE id=1")
with mock.patch.object(bot, "call_ep", side_effect=lambda ep, m, **d: sent.append((m, d)) or {"ok": True, "result": {"message_id": 5}}):
    o = c.post("/api/orders", json={"kind": "new", "plan_id": 1, "tracking": "123456", "card_last4": "1234"}).json()
assert o.get("id") and sent, (o, sent)
assert sent[0][1]["text"].startswith("سفارش ثبت شد") and not sent[0][1].get("reply_markup")
print("bot msg:", sent[0][1]["text"].splitlines()[0])
created = {"ok": True, "_http": 200, "username": "user9", "password": "Pw9", "expire_at_jalali": "1405-10-01"}
with mock.patch.object(gateway, "create", return_value=created) as cr, mock.patch.object(bot, "call_ep", return_value={"ok": True}):
    from app import orders; print(orders.approve(o["id"])); print("create args:", cr.call_args)
print(c.get(f"/api/orders/{o['id']}", params={"token": o["token"]}).json())
print(c.get("/api/config").json())
from admintest import login, headers
r = login(c, "admin", "secret123"); print("admin", r.status_code)
for p in ["/admin", "/admin/settings", "/admin/servers", "/admin/plans", "/admin/app"]:
    assert c.get(p).status_code == 200, p
print("admin pages OK")
import io
from urllib.parse import unquote
bad = {"format": "viranet-setup-v1", "gateway_token": "secret-value", "profiles": [], "plans": []}
rej = c.post("/admin/setup", files={"file": ("s.json", io.BytesIO(json.dumps(bad).encode()), "application/json")}, headers=headers(c), follow_redirects=False)
assert rej.status_code == 303 and "پذیرفته" in unquote(rej.headers.get("location", "")), rej.headers
sample = "client\ndev tun\nremote example.test 1194 udp\n<ca>\nPLACEHOLDER\n</ca>\n"
good = {"format": "viranet-setup-v1", "app_name": "viranet", "card_number": "0000", "card_holder": "نمونه",
        "card_bank": "نمونه", "support_text": "راهنما",
        "plans": [{"title": "نمونه", "price_toman": 1000, "kind": "both"}],
        "profiles": [
            {"group": "new", "name": "نمونه", "country": "", "slot": 1, "ovpn": sample},
            {"group": "old", "name": "ردیف هفت", "country": "", "slot": 7, "ovpn": sample + "#a\n"},
            {"group": "old", "name": "ردیف هفت", "country": "", "slot": 7, "ovpn": sample + "#b\n"},
        ]}
bad_cc = json.loads(json.dumps(good)); bad_cc["profiles"][0]["country"] = "ایران"
rej2 = c.post("/admin/setup", files={"file": ("s.json", io.BytesIO(json.dumps(bad_cc).encode()), "application/json")}, headers=headers(c), follow_redirects=False)
assert "پذیرفته" in unquote(rej2.headers.get("location", ""))
ok = c.post("/admin/setup", files={"file": ("s.json", io.BytesIO(json.dumps(good).encode()), "application/json")}, headers=headers(c), follow_redirects=False)
assert ok.status_code == 303 and "وارد" in unquote(ok.headers.get("location", "")), ok.headers
os.environ.pop("VIRANET_ORDERS_ENABLED", None)
got = main.servers_of("new")
assert len(got) == 1 and "example.test" in got[0]["ovpn"] and got[0]["country"] == ""
old = main.servers_of("old")
assert len(old) == 1 and old[0]["ovpn"] == sample + "#a\n" and old[0]["config_count"] == 2 and old[0]["country"] == ""
assert len(old[0]["ovpns"]) == 2
assert main.merge_ovpn([sample, sample.replace("PLACEHOLDER", "OTHER").replace("1194 udp", "70 tcp")]) is None
two = main.merge_ovpn([sample, sample.replace("1194 udp", "70 tcp")])
assert [l for l in two.splitlines() if l.startswith("remote")] == ["remote example.test 1194 udp", "remote example.test 70 tcp"]
cfg = c.get("/api/config").json()
assert _db.get("card_number") == "0000"  # legacy setup value is imported
assert cfg["card_number"] == "1111222233331234"  # checkout only uses ViraCard entries
assert cfg["plans"][0]["title"] == "نمونه" and "gateway" not in cfg
print("setup import OK")
