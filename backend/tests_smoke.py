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
    print("login new-group servers:", [s["name"] for s in j["servers"]])
    assert c.post("/api/login", json={"username": "user1", "password": "x"}).status_code == 401
    with mock.patch.dict(fake_user, {"product_id": "7"}):
        print("old group:", len(c.post("/api/login", json={"username": "user1", "password": "Pw1"}).json()["servers"]))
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
for p in ["/admin", "/admin/settings", "/admin/servers", "/admin/plans", "/admin/build"]:
    assert c.get(p).status_code == 200, p
print("admin pages OK")
