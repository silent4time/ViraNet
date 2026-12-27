"""Optional merchant account and IBAN details: synthetic, no bank/gateway calls."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

os.environ["VIRANET_DATA_DIR"] = tempfile.mkdtemp(prefix="viranet-details-")
os.environ["VIRANET_COOKIE_INSECURE"] = "1"
os.environ["VIRANET_ORDERS_ENABLED"] = "1"
from admintest import login, headers
from fastapi.testclient import TestClient
from app import bot, db, gateway, main, orders, viracard

CARD = "1111222233331234"
OTHER = "1111222233335678"
ACCOUNT = "000001234567"
BBAN = "0000000000000000000001"
IBAN = "IR%02d%s" % (98 - int(BBAN + "182700") % 97, BBAN)
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


class DetailsTests(unittest.TestCase):
    def setUp(self):
        db.init()
        viracard.ensure_tables()
        db.q("DELETE FROM orders")
        db.q("DELETE FROM viracard_cards")
        db.q("UPDATE plans SET price_toman=400000 WHERE id=1")
        db.put("orders_enabled", "1")
        db.put("viracard_unique_amount", "0")
        db.put("shop_public_host", "shop.test")
        main._admin_fail.reset()
        self.c = TestClient(main.app)
        login(self.c, "admin", "synthetic-secret-1234")
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(gateway,"orders_ready",return_value=False).start()
        mock.patch.object(bot,"notify_order",return_value=None).start()

    def card(self, n=CARD, **kw):
        return viracard.save_card(n, "synthetic holder", "synthetic bank", **kw)

    def invoice(self, suffix="1234"):
        return orders.create("new", 1, "", "", suffix, amount=400000)

    def test_admin_create_and_edit_existing_card(self):
        r = self.c.post("/admin/cards/add", data={"number":CARD,"holder":"holder","bank":"bank",
                      "account_number":ACCOUNT.translate(FA),"iban":IBAN.lower().translate(FA)},
                      headers=headers(self.c),follow_redirects=False)
        self.assertEqual(r.status_code,303)
        row, = viracard.list_cards()
        self.assertEqual((row["account_number"],row["iban"]),(ACCOUNT,IBAN))
        page = self.c.get("/admin/cards").text
        self.assertIn('name="account_number"',page)
        self.assertIn('name="iban"',page)
        self.assertIn(ACCOUNT,page)
        self.assertIn(IBAN,page)
        self.assertIn("/admin/cards/%d/details" % row["id"],page)
        edited = self.c.post(f"/admin/cards/{row['id']}/details",data={"account_number":"000987654321","iban":""},
                            headers=headers(self.c),follow_redirects=False)
        self.assertEqual(edited.status_code,303)
        fresh, = viracard.list_cards()
        self.assertEqual((fresh["account_number"],fresh["iban"],fresh["holder"],fresh["bank"]),("000987654321","","holder","bank"))

    def test_invalid_fields_never_save_partial_updates(self):
        cid = self.card(account_number=ACCOUNT,iban=IBAN)
        wrong_iban = IBAN[:-1] + ("2" if IBAN[-1]!="2" else "3")
        r = self.c.post(f"/admin/cards/{cid}/details",data={"account_number":"999999","iban":wrong_iban},
                        headers=headers(self.c),follow_redirects=False)
        self.assertIn("معتبر نیست",unquote(r.headers["location"]))
        row, = viracard.list_cards()
        self.assertEqual((row["account_number"],row["iban"]),(ACCOUNT,IBAN))
        for value in ("1234","bad1234","1"*41):
            with self.assertRaises(ValueError): viracard.normalize_account(value)
        with self.assertRaises(ValueError): viracard.normalize_iban("IR"+"1"*23)

    def test_iban_bare_digits_and_check_digit_range(self):
        self.assertEqual(viracard.normalize_iban(IBAN[2:].translate(FA)), IBAN)
        for bad_check in ("00", "01", "99"):
            # Construct a synthetic IBAN that passes mod-97 but uses disallowed
            # check digits, ensuring the range check is independent.
            bban = next(str(i).zfill(22) for i in range(97)
                        if int(str(i).zfill(22) + "1827" + bad_check) % 97 == 1)
            with self.assertRaises(ValueError):
                viracard.normalize_iban("IR" + bad_check + bban)

    def test_api_legacy_omitted_fields_preserved(self):
        cid=self.card(account_number=ACCOUNT,iban=IBAN)
        r=self.c.post("/admin/viracard/cards",json={"number":CARD,"holder":"updated","bank":"bank"},headers=headers(self.c))
        self.assertTrue(r.json()["ok"])
        row,=viracard.list_cards()
        self.assertEqual(row["id"],cid)
        self.assertEqual((row["account_number"],row["iban"]),(ACCOUNT,IBAN))
        r=self.c.post("/admin/viracard/cards",json={"number":CARD,"account_number":"","iban":""},headers=headers(self.c))
        self.assertTrue(r.json()["ok"])
        self.assertEqual(viracard.payment_details(viracard.list_cards()[0]),{"account_number":"","iban":""})

    def test_invoice_api_exact_card_and_no_catalog_disclosure(self):
        self.card(OTHER,account_number="222222222")
        self.card(CARD,account_number=ACCOUNT,iban=IBAN)
        order=self.c.post("/api/orders",json={"kind":"new","plan_id":1,"card_last4":"1234"}).json()
        self.assertEqual(order["card"],CARD)
        self.assertEqual(order["account_number"],ACCOUNT)
        self.assertEqual(order["iban"],IBAN)
        self.assertEqual(order["rial"],4000000)
        r=self.c.get(f"/api/orders/{order['id']}?token={order['token']}").json()
        self.assertEqual((r["account_number"],r["iban"]),(ACCOUNT,IBAN))
        self.assertEqual(self.c.get(f"/api/orders/{order['id']}?token=wrong").status_code,404)
        cfg=self.c.get("/api/config").text
        self.assertNotIn(ACCOUNT,cfg)
        self.assertNotIn(IBAN,cfg)

    def test_web_checkout_and_owned_order(self):
        self.card(CARD,account_number=ACCOUNT,iban=IBAN)
        web=TestClient(main.app)
        host={"host":"shop.test"}
        with mock.patch.object(gateway,"orders_ready",return_value=True), mock.patch.object(gateway,"place_order",return_value={"ok":True,"id":"synthetic-order","status":"pending","title":"plan","product_id":1,"amount_toman":400000}), mock.patch.object(gateway,"order_remote",return_value={"ok":True,"status":"pending"}):
            state=web.get("/shop/data",headers=host).json()
            csrf=state["csrf"]
            response=web.post("/shop/checkout",json={"email":"test@example.test","lines":[{"kind":"new","plan_id":1,"qty":1}]},headers={**host,"x-shop-csrf":csrf})
            self.assertEqual(response.status_code,200,response.text)
            order,=response.json()["orders"]
            self.assertEqual((order["pay_number"],order["account_number"],order["iban"]),(CARD,ACCOUNT,IBAN))
            same,=web.get("/shop/orders",headers=host).json()["orders"]
            self.assertEqual((same["account_number"],same["iban"]),(ACCOUNT,IBAN))
            self.assertEqual(TestClient(main.app).get("/shop/orders",headers=host).json()["orders"],[])

    def test_failed_or_expired_card_never_substitutes_other_details(self):
        self.card(OTHER,account_number="222222222",iban=IBAN)
        self.card(CARD,account_number=ACCOUNT,iban=IBAN)
        o=self.invoice()
        db.q("UPDATE viracard_cards SET enabled=0 WHERE number=?",(CARD,))
        view=orders.public(o)
        self.assertEqual((view["card"],view["account_number"],view["iban"]),("","",""))
        self.assertNotIn("pay_number",main._shop_public_order(o))
        db.q("UPDATE viracard_cards SET enabled=1 WHERE number=?",(CARD,))
        db.q("UPDATE orders SET expires=? WHERE id=?",(time.time()-5,o["id"]))
        fresh=db.q("SELECT * FROM orders WHERE id=?",(o["id"],),one=True)
        self.assertEqual(orders.public(fresh)["account_number"],"")
        fresh["status"]="done"
        self.assertEqual(orders.public(fresh)["iban"],"")

    def test_duplicate_card_suffix_fails_closed_for_display(self):
        self.card(CARD,account_number=ACCOUNT)
        self.card("9999888877771234",account_number="999999999")
        o=self.invoice()
        self.assertEqual(orders.public(o)["card"],"")
        self.assertEqual(orders.public(o)["account_number"],"")
        self.assertEqual(main.customer_cards(),[])

    def test_legacy_migration_and_masked_account(self):
        db.q("DROP TABLE viracard_cards")
        db.q("CREATE TABLE viracard_cards(id INTEGER PRIMARY KEY, number TEXT UNIQUE,holder TEXT,bank TEXT,account TEXT,sms_sender TEXT,sms_sample TEXT,enabled INTEGER DEFAULT 1,created REAL)")
        db.q("INSERT INTO viracard_cards(number,account,sms_sender,enabled) VALUES(?,?,?,1)",(CARD,"1234","legacy"))
        viracard.ensure_tables()
        viracard.ensure_tables()
        row,=viracard.list_cards()
        self.assertEqual((row["account"],row["iban"],row["sms_sender"]),("1234","","legacy"))
        o=self.invoice()
        self.assertEqual(orders.public(o)["account_number"],"")
        viracard.update_payment_details(row["id"],"1234",IBAN)
        self.assertEqual(orders.public(o)["iban"],IBAN)
        self.assertEqual(orders.public(o)["account_number"],"")

    def test_matching_still_uses_exact_amount_and_destination_card(self):
        self.card(CARD,account_number=ACCOUNT,iban=IBAN)
        o=self.invoice()
        now=int(time.time())
        self.assertEqual(viracard.match_deposit({"rial":4000000,"card_last4":"1234","occurred_at":now},[o])["status"],"matched")
        self.assertEqual(viracard.match_deposit({"rial":3999990,"card_last4":"1234","occurred_at":now},[o])["status"],"none")
        self.assertEqual(viracard.match_deposit({"rial":4000000,"card_last4":"9999","sms_account_last4":"1234","occurred_at":now},[o])["status"],"none")

if __name__=="__main__":
    unittest.main()
