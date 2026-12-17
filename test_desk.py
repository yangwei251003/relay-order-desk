import json
from concurrent.futures import ThreadPoolExecutor
import tempfile
from pathlib import Path
import unittest
from fastapi.testclient import TestClient
from app import create
from desk import Desk, Problem

BASE = "http://127.0.0.1:8764"
H = {"Origin": BASE, "X-Relay-Lab": "1"}


class LabTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "lab.sqlite"
        self.t = 1900000000
        self.d = Desk(self.path, lambda: self.t)
        self.i = 0

    def start(self, mode="normal", target="org-a", sku="credit", qty=10, pay=True):
        self.i += 1
        oid = self.d.start("alice", str(self.i), sku, qty, mode, target)
        if pay:
            self.d.pay("alice",oid)
        return oid

    def process(self, n=4):
        for _ in range(n):
            self.t += 5
            self.d.tick()

    def row(self,oid):
        return self.d.detail("alice",oid)

    def test_not_paid(self):
        oid = self.start(pay=False)
        self.process()
        self.assertEqual(self.row(oid)["status"], "pending")
        self.assertFalse(self.d.accounts("alice"))

    def test_credit_addition(self):
        self.start()
        self.start(qty=30)
        self.start(qty=50,target="org-b")
        self.process()
        self.assertEqual(self.d.accounts("alice")["org-a"]["balance"],40)
        self.assertEqual(self.d.accounts("alice")["org-b"]["balance"],50)
        self.assertFalse(self.d.accounts("bob"))

    def test_subscription_renewal(self):
        a = self.start(target="person-a",sku="seat",qty=30)
        self.process()
        first = self.row(a)["grant"]
        self.assertEqual(first["expires"],first["applied"]+30*86400)
        b = self.start(target="person-a",sku="seat",qty=90)
        self.process()
        self.assertEqual(self.row(b)["grant"]["expires"],first["expires"]+90*86400)

    def test_stale_order_after_restart(self):
        oid = self.start("timeout")
        self.process(2)
        self.assertEqual(self.row(oid)["status"], "unknown")
        self.assertFalse(self.d.accounts("alice"))
        self.d = Desk(self.path,lambda:self.t)
        self.process()
        self.assertEqual(self.row(oid)["status"],"applied")
        with self.d.tx(False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM upstream").fetchone()[0],1)

    def test_reject_refund(self):
        oid = self.start("reject")
        self.process()
        self.assertTrue(self.row(oid)["refund"])
        self.assertNotIn("grant",self.row(oid))
        self.assertEqual(self.d.pay("alice",oid),"duplicate")
        self.assertEqual(self.row(oid)["status"],"refunded")

    def test_wrong_recipient(self):
        oid = self.start("mismatch")
        self.process()
        self.assertEqual(self.row(oid)["status"],"review")
        self.assertNotIn("grant",self.row(oid))
        self.assertNotIn("code",self.row(oid))

    def test_checkout_idempotency(self):
        oid = self.start()
        self.assertEqual(self.d.start("alice","1","credit",10,"normal","org-a"), oid)
        with self.assertRaises(Problem):
            self.d.start("alice","1","credit",10,"normal","org-b")

    def test_payment_forgery(self):
        oid = self.start(pay=False)
        with self.d.tx(False) as db:
            raw,ts,sig = self.d._fixture(self.d._owned(db,oid,"alice"))
        for args in [(raw,ts,"00"),(raw,ts-500,self.d._signature(ts-500,raw))]:
            with self.assertRaises(Problem):
                self.d.payment_notice(*args)
        for changes in [dict(cents=1),dict(merchant="other"),dict(currency="USD"),dict(status="unpaid")]:
            edited = json.dumps(dict(json.loads(raw),**changes)).encode()
            with self.assertRaises(Problem):
                self.d.payment_notice(edited,ts,self.d._signature(ts,edited))
        self.assertEqual(self.row(oid)["status"],"pending")

    def test_duplicate_notices(self):
        oid = self.start(pay=False)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: self.d.pay("alice",oid),range(12)))
        self.assertEqual(results.count("accepted"),1)
        self.assertEqual(results.count("duplicate"),11)
        self.process()
        self.assertEqual(self.row(oid)["grant"]["balance"],10)

    def test_voucher_concurrency(self):
        oid = self.start(target="voucher")
        self.process()
        code = self.row(oid)["code"]
        with self.assertRaises(Problem):
            self.d.claim("alice",oid,"BAD","org-a")
        with self.assertRaises(Problem):
            self.d.claim("bob",oid,code,"org-a")
        def claim(i):
            try:
                self.d.claim("alice",oid,code,"org-b")
                return 1
            except Problem:
                return 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(claim,range(12))),1)
        self.assertNotIn("code",self.row(oid))
        self.assertEqual(self.d.accounts("alice")["org-b"]["balance"],10)
        with self.assertRaises(Problem):
            self.d.cancel("alice",oid)

    def test_voucher_refund(self):
        oid = self.start(target="voucher")
        self.process()
        code = self.row(oid)["code"]
        self.d.cancel("alice",oid)
        with self.assertRaises(Problem):
            self.d.claim("alice",oid,code,"org-a")
        self.process()
        self.assertEqual(self.row(oid)["status"],"refunded")

    def test_late_payment(self):
        oid = self.start(pay=False)
        with self.d.tx(False) as db:
            notice = self.d._fixture(self.d._owned(db,oid,"alice"))
        self.d.cancel("alice",oid)
        self.d.payment_notice(*notice)
        self.process()
        self.assertEqual(self.row(oid)["status"],"refunded")
        self.assertFalse(self.d.accounts("alice"))

    def test_http_isolation(self):
        srv = create(desk=self.d,worker=False)
        with TestClient(srv,base_url=BASE) as a,TestClient(srv,base_url=BASE) as b:
            self.assertEqual(a.get("/").status_code,200)
            params = dict(nonce="abcdefghijklm",sku="seat",qty=30,mode="normal",target="person-a")
            self.assertEqual(a.post("/api/orders",json=params).status_code,403)
            self.assertEqual(a.post("/api/orders",headers=H,json=dict(params,target="org-a")).status_code,400)
            self.assertEqual(a.post("/api/orders",headers=H,json=dict(params,cents=1)).status_code,422)
            self.assertEqual(a.post("/api/orders",headers=H,json=dict(params,session="invalid")).status_code,422)
            oid = a.post("/api/orders",headers=H,json=params).json()["id"]
            path = "/api/orders/"+oid
            self.assertEqual(b.get(path).status_code,404)
            self.assertEqual(b.post(path+"/pay",headers=H).status_code,404)
            self.assertEqual(a.post(path+"/pay",headers=H).json()["notification"],"accepted")
            self.process()
            self.assertEqual(a.get(path).json()["status"],"applied")
            self.assertEqual(b.get("/api/shop").json()["accounts"],{})


if __name__ == "__main__":
    unittest.main()
