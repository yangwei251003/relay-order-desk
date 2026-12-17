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
            self.verify(oid)
            self.authorize(oid)
        return oid

    def verify(self,oid,subject=None):
        r=self.row(oid)
        dest=subject or (r["target"] if r["target"]!="voucher" else "org-a")
        self.d.verify("alice",oid,dest,r.get("entry",""))
        return self.row(oid)

    def authorize(self,oid,**args):
        r=self.row(oid)
        payload=dict(proof=r.get("proof",""), subject=r["subject"], cents=r["cents"], accepted=True)
        self.d.pay("alice",oid,**dict(payload,**args))

    def no_spend(self,oid):
        row=self.row(oid)
        self.assertEqual((row["captured"], row["held"],row["supplier"]), (0,0,"none"))
        with self.d.tx(False) as db:
            for table in ("upstream","grants"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table} WHERE oid=?",(oid,)).fetchone()[0],0)

    def process(self, n=4):
        for _ in range(n):
            self.t += 8
            self.d.tick()

    def row(self,oid):
        return self.d.detail("alice",oid)

    def test_not_paid(self):
        oid = self.start(pay=False)
        self.process()
        self.assertEqual(self.row(oid)["status"], "binding")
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


    def test_verify_first_and_scope(self):
        o=self.start(pay=False)
        with self.assertRaises(Problem):
            self.authorize(o)
        for dest in ["person-a","org-b"]:
            with self.assertRaises(Problem):
                self.verify(o,dest)
        self.no_spend(o)
        r=self.verify(o)
        for change in [dict(proof="a"*64),dict(accepted=False),dict(cents=1),dict(subject="org-b")]:
            with self.assertRaises(Problem):
                self.authorize(o,**change)
        other=self.start(pay=False)
        self.verify(other)
        with self.assertRaises(Problem):
            self.authorize(other,proof=r["proof"])
        self.process()
        self.no_spend(o)
        self.no_spend(other)

    def test_freeze_then_capture(self):
        o=self.start()
        self.assertEqual((self.row(o)["status"],self.row(o)["held"]),("held",100))
        self.t+=3
        self.d.tick()
        self.assertEqual(self.row(o)["supplier"],"none")
        self.process(1)
        self.assertEqual(self.row(o)["status"],"buying")
        self.assertEqual(self.row(o)["captured"],0)
        self.process(1)
        r=self.row(o)
        self.assertEqual((r["status"],r["grant"]["balance"],r["captured"]),("settling",10,0))
        self.process(1)
        self.assertEqual(self.row(o)["captured"],100)
        self.assertEqual(self.row(o)["held"],0)

    def test_expired_authorization(self):
        a=self.start(pay=False)
        self.verify(a)
        self.t+=601
        with self.assertRaises(Problem):
            self.authorize(a)
        self.process()
        self.assertEqual(self.row(a)["status"],"expired")
        self.no_spend(a)
        b=self.start()
        self.t+=120
        self.process()
        self.assertEqual(self.row(b)["status"],"released")
        self.no_spend(b)

    def test_revoke_and_ineligible(self):
        a=self.start("revoked")
        b=self.start("ineligible",pay=False)
        self.verify(b)
        self.process()
        self.assertEqual(self.row(a)["status"],"released")
        self.assertEqual(self.row(b)["status"],"blocked")
        self.no_spend(a)
        self.no_spend(b)

    def test_cancel_after_hold(self):
        o=self.start()
        self.d.cancel("alice",o)
        self.process()
        self.no_spend(o)
        self.assertEqual(self.row(o)["status"],"released")

    def test_cannot_cancel_inflight(self):
        o=self.start()
        self.process(1)
        with self.assertRaises(Problem):
            self.d.cancel("alice",o)

    def test_reject_without_charge(self):
        o=self.start("reject")
        self.process()
        r=self.row(o)
        self.assertEqual((r["status"],r["funds"],r["supplier"],r["captured"]),
                         ("released","released","declined",0))
        self.assertNotIn("grant",r)

    def test_wrong_recipient(self):
        oid=self.start("mismatch")
        self.process()
        self.assertEqual(self.row(oid)["status"],"review")
        self.assertNotIn("grant",self.row(oid))
        self.assertEqual(self.row(oid)["captured"],0)
        self.t+=122
        self.process()
        self.assertEqual(self.row(oid)["held"],0)
        self.assertEqual(self.row(oid)["supplier"],"uncertain")

    def test_capture_failed(self):
        o=self.start("capturefail")
        self.process()
        r=self.row(o)
        self.assertEqual((r["status"],r["captured"],r["supplier"]),("collection",0,"confirmed"))
        self.assertEqual(r["grant"]["balance"],10)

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
        self.assertEqual(self.row(oid)["status"],"binding")


    def test_duplicate_authorization(self):
        oid=self.start(pay=False)
        r=self.verify(oid)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: self.d.pay("alice",oid,r["proof"],"org-a",100,True),range(12)))
        self.assertEqual(results.count("accepted"),1)
        self.assertEqual(results.count("duplicate"),11)
        self.process()
        with self.d.tx(False) as db:
            for table in ("upstream","grants","notices"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],1)
        self.assertEqual(self.row(oid)["captured"],100)

    def test_non_funded_voucher(self):
        oid=self.start(target="voucher",pay=False)
        code=self.row(oid)["entry"]
        self.process()
        self.no_spend(oid)
        with self.assertRaises(Problem):
            self.d.verify("alice",oid,"org-a","wrong")
        with self.assertRaises(Problem):
            self.d.verify("bob",oid,"org-a",code)
        self.verify(oid,"org-b")
        self.no_spend(oid)
        with self.assertRaises(Problem):
            self.d.verify("alice",oid,"org-a",code)
        self.authorize(oid)
        self.process()
        self.assertEqual(self.d.accounts("alice")["org-b"]["balance"],10)

    def test_legacy(self):
        oid=self.start(target="voucher",pay=False)
        with self.d.tx() as db:
            db.execute("DELETE FROM checks WHERE oid=?",(oid,))
            db.execute("UPDATE orders SET status='ready',receipt='legacy',due=NULL WHERE id=?",(oid,))
            db.execute("INSERT INTO upstream VALUES(?,?,?,?,?,?)",(oid,"credit",10,"legacy","issued","voucher"))
        self.d.claim("alice",oid,self.row(oid)["code"],"org-b")
        self.assertEqual(self.row(oid)["status"],"claimed")
        self.assertEqual(self.d.accounts("alice")["org-b"]["balance"],10)

    def test_late_or_unsolicited_signed_hold(self):
        oid=self.start(pay=False)
        self.verify(oid)
        with self.d.tx(False) as db:
            notice=self.d._fixture(self.d._owned(db,oid,"alice"))
        self.d.cancel("alice",oid)
        self.d.payment_notice(*notice)
        self.process()
        self.no_spend(oid)
        self.assertEqual(self.row(oid)["status"],"released")

    def test_http_isolation(self):
        srv = create(desk=self.d,worker=False)
        with TestClient(srv,base_url=BASE) as a,TestClient(srv,base_url=BASE) as b:
            self.assertEqual(a.get("/").status_code,200)
            params=dict(nonce="abcdefghijklm",sku="seat",qty=180,mode="normal",target="person-a")
            self.assertEqual(a.post("/api/orders",json=params).status_code,403)
            self.assertEqual(a.post("/api/orders",headers=H,json=dict(params,target="org-a")).status_code,400)
            self.assertEqual(a.post("/api/orders",headers=H,json=dict(params,cents=1)).status_code,422)
            self.assertEqual(a.post("/api/orders",headers=H,json=dict(params,session="invalid")).status_code,422)
            oid=a.post("/api/orders",headers=H,json=params).json()["id"]
            path="/api/orders/"+oid
            self.assertEqual(b.get(path).status_code,404)
            self.assertEqual(a.post(path+"/pay",headers=H,json={}).status_code,422)
            r=a.post(path+"/verify",headers=H,json={"subject":"person-a"}).json()
            body=dict(proof=r["proof"],subject="person-a",cents=r["cents"],accepted=True)
            self.assertEqual(b.post(path+"/pay",headers=H,json=body).status_code,404)
            self.assertEqual(a.post(path+"/pay",headers=H,json=body).json()["notification"],"accepted")
            self.process()
            self.assertEqual(a.get(path).json()["status"],"applied")
            self.assertEqual(b.get("/api/shop").json()["accounts"],{})


if __name__ == "__main__":
    unittest.main()
