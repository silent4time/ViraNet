"""Smoke test with a mocked gateway (no real panel / bot calls)."""
import os, tempfile, json
os.environ["VIRA_DATA_DIR"] = tempfile.mkdtemp()
from unittest import mock
from fastapi.testclient import TestClient
from app import main, gateway, bot
bot.start = lambda: None
c = TestClient(main.app)
fake_user = {"ok": True, "_http": 200, "username": "user1", "password": "Pw1", "status": "فعال",
             "expire_at_jalali": "1405-09-11 12:00", "remaining_days": 25, "product_id": "19"}
with mock.patch.object(gateway, "user", return_value=fake_user):
    r = c.post("/api/login", json={"username": "user1", "password": "Pw1"}); assert r.status_code == 200, r.text
    j = r.json(); assert j["group"] == "new" and len(j["servers"]) == 2, j["group"]
    assert all(s["ovpn"] and s["country"] == "" and "config_count" not in s for s in j["servers"])
    print("login new-group servers:", [s["name"] for s in j["servers"]])
    assert c.post("/api/login", json={"username": "user1", "password": "x"}).status_code == 401
    with mock.patch.dict(fake_user, {"product_id": "7"}):
        old = c.post("/api/login", json={"username": "user1", "password": "Pw1"}).json()["servers"]
        assert len(old) == 7, [s["name"] for s in old]
        assert sum(1 for s in old if s["ovpn"]) == 7
        s7 = [s for s in old if s.get("config_count") == 2]
        assert len(s7) == 1 and s7[0]["country"] == "" and len(s7[0]["ovpns"]) == 2
        rem = [l for l in s7[0]["ovpn"].splitlines() if l.startswith("remote ")]
        assert rem == ["remote s7.novinland.xyz 71 udp", "remote s7.novinland.xyz 70 tcp"], rem
        assert "connect-timeout 15" in s7[0]["ovpn"] and s7[0]["ovpn"].count("<ca>") == 1
        assert all(s["country"] == "" for s in old)
        print("old group:", len(old), "s7 transports:", rem)
sent = []
with mock.patch.object(bot, "call", side_effect=lambda m, **d: sent.append((m, d)) or {"ok": True, "result": {"message_id": 5}}):
    o = c.post("/api/orders", json={"kind": "new", "plan_id": 1, "tracking": "123456", "card_last4": "1234"}).json()
print("bot msg:", sent[0][1]["text"].splitlines()[0], sent[0][1]["reply_markup"]["inline_keyboard"][0][0]["text"])
created = {"ok": True, "_http": 200, "username": "user9", "password": "Pw9", "expire_at_jalali": "1405-10-01"}
with mock.patch.object(gateway, "create", return_value=created) as cr:
    from app import orders; print(orders.approve(o["id"])); print("create args:", cr.call_args)
print(c.get(f"/api/orders/{o['id']}", params={"token": o["token"]}).json())
print(c.get("/api/config").json())
r = c.post("/admin/login", data={"username": "admin", "password": "secret123"}, follow_redirects=False); print("admin", r.status_code)
for p in ["/admin", "/admin/settings", "/admin/servers", "/admin/plans", "/admin/app"]:
    assert c.get(p).status_code == 200, p
print("admin pages OK")
import io
from urllib.parse import unquote
bad = {"format": "viranet-setup-v1", "gateway_token": "secret-value", "profiles": [], "plans": []}
rej = c.post("/admin/setup", files={"file": ("s.json", io.BytesIO(json.dumps(bad).encode()), "application/json")}, follow_redirects=False)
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
rej2 = c.post("/admin/setup", files={"file": ("s.json", io.BytesIO(json.dumps(bad_cc).encode()), "application/json")}, follow_redirects=False)
assert "پذیرفته" in unquote(rej2.headers.get("location", ""))
ok = c.post("/admin/setup", files={"file": ("s.json", io.BytesIO(json.dumps(good).encode()), "application/json")}, follow_redirects=False)
assert ok.status_code == 303 and "وارد" in unquote(ok.headers.get("location", "")), ok.headers
with mock.patch.object(gateway, "user", return_value=fake_user):
    got = c.post("/api/login", json={"username": "user1", "password": "Pw1"}).json()
    assert len(got["servers"]) == 1 and "example.test" in got["servers"][0]["ovpn"] and got["servers"][0]["country"] == ""
    with mock.patch.dict(fake_user, {"product_id": "7"}):
        old = c.post("/api/login", json={"username": "user1", "password": "Pw1"}).json()["servers"]
        assert len(old) == 1 and old[0]["ovpn"] == sample + "#a\n" and old[0]["config_count"] == 2 and old[0]["country"] == ""
        assert len(old[0]["ovpns"]) == 2
assert main.merge_ovpn([sample, sample.replace("PLACEHOLDER", "OTHER").replace("1194 udp", "70 tcp")]) is None
two = main.merge_ovpn([sample, sample.replace("1194 udp", "70 tcp")])
assert [l for l in two.splitlines() if l.startswith("remote")] == ["remote example.test 1194 udp", "remote example.test 70 tcp"]
cfg = c.get("/api/config").json()
assert cfg["card_number"] == "0000" and cfg["plans"][0]["title"] == "نمونه" and "gateway" not in cfg
print("setup import OK")
