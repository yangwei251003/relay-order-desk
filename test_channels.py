"""Acceptance tests for the browser contract, both providers and both roles."""
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import unittest
import tempfile
from fastapi.testclient import TestClient
from test_desk import BASE,H
from app import create
from desk import Desk,Problem
from channels import advance,PLANS

PAIR=dict(nonce="pair-test-00001",confirm=True,total=3000,org="org-a",person="person-b",tier="plus")

class StoreTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.t=1900000000
        self.d=Desk(Path(folder.name)/"db.sqlite",clock=lambda:self.t)
        self.app=create(desk=self.d,worker=False)
        self.a=self.client()
        self.b=self.client()
        self.i=0

    def client(self):
        c=TestClient(self.app,base_url=BASE,headers=H)
        self.addCleanup(c.close)
        c.get("/api/shop").raise_for_status()
        return c

    def admin(self):
        password=(self.d.path.parent/"merchant.key").read_text()
        self.b.post("/api/ops/unlock",json={"code":password}).raise_for_status()

    def report(self,c=None):
        return (c or self.a).get("/api/ops").json()

    def step(self,n=4):
        for _ in range(n):
            self.t+=8
            self.d.tick()

    def pair(self,**kw):
        return self.a.post("/api/ops/demo",json=dict(PAIR,**kw))

    def order(self,sku="api",qty=10,mode="normal",code=False,person="person-a"):
        self.i+=1
        dest="org-a" if sku=="api" else person
        req={"sku":sku,"qty":qty,"target":"voucher" if code else dest,
             "nonce":"customer-00000"+str(self.i),"mode":mode}
        o=self.a.post("/api/orders",json=req).raise_for_status().json()
        path="/api/orders/"+o["id"]
        v=self.a.post(path+"/verify",json={"entry":o.get("entry",""),"subject":dest}).raise_for_status().json()
        if v["status"]=="verified":
            self.a.post(path+"/pay",json=dict(subject=dest,cents=o["cents"],proof=v["proof"],accepted=True)).raise_for_status()
        return o["id"]

    def detail(self,oid):
        return self.a.get("/api/orders/"+oid).raise_for_status().json()

    def service(self,oid,action):
        return self.b.post(f"/api/ops/cases/{oid}/{action}",json={})

    def refund(self,oid):
        return self.a.post(f"/api/orders/{oid}/refund",json={})

    def test_price_and_entire_catalog(self):
        catalog=self.a.get("/api/shop").json()
        live={p["id"]:p for p in catalog["products"] if not p.get("legacy")}
        self.assertEqual({k:v["price"] for k,v in live.items()},
                         {"api":100,"go":800,"plus":2000,"pro100":10000,"pro200":20000,"pro500":50000})
        self.assertEqual(live["api"]["values"],[5,10,20,50,100])
        self.assertEqual(catalog["pricing"]["models"][1][1:],[2,.10,10])
        for i,qty in enumerate(live["api"]["values"]):
            self.order(qty=qty,code=bool(i%2))
        for tier,dest in zip(PLANS,"abcde"):
            self.order(tier,1,person="person-"+dest,code=tier=="plus")
        self.step()
        shop=self.a.get("/api/shop").json()
        self.assertEqual(shop["accounts"]["org-a"]["balance"],185)
        self.assertEqual(len(shop["inbox"]),10)
        for r in self.report()["rows"]:
            self.assertEqual((r["status"],r["checked"],r["net"],r["cost"]),("applied",1,r["cents"],r["cents"]))
            self.assertEqual(r["expires"],advance(r["applied"],12 if r["sku"]=="api" else 1))

    def test_batch_repeats_and_receipts(self):
        oids=self.pair().raise_for_status().json()["orders"]
        self.assertEqual(oids,self.pair().json()["orders"])
        self.assertEqual(sum(r["held"] for r in self.report()["rows"]),3000)
        self.step()
        self.assertEqual(sum(r["net"] for r in self.report()["rows"]),3000)
        self.assertEqual(sum(r["cost"] for r in self.report()["rows"]),3000)
        self.assertEqual(self.pair().json()["orders"],oids)
        self.assertEqual(len(self.report()["rows"]),2)
        for oid in oids:
            path=f"/api/orders/{oid}/read"
            self.assertEqual(self.b.post(path,json={}).status_code,404)
            for _ in range(2):
                self.a.post(path,json={}).raise_for_status()
        self.assertTrue(all(r["viewed"] for r in self.report()["rows"]))

    def test_batch_rollback_on_invalid_tier_and_inputs(self):
        for values in (dict(confirm=False),dict(total=20),dict(person="org-a"),dict(tier="seat"),dict(confirm=1)):
            self.assertGreaterEqual(self.pair(**values).status_code,400)
        self.assertEqual(self.report()["rows"],[])
        self.pair().raise_for_status()
        self.assertEqual(self.pair(org="org-b").status_code,409)
        self.assertEqual(self.pair(nonce="other-action-00001").status_code,409)
        self.step()
        self.assertEqual(self.pair(nonce="other-action-00002",tier="go",total=1800).status_code,409)
        self.assertEqual(len(self.report()["rows"]),2)
        self.assertEqual(sum(r["held"] for r in self.report()["rows"]),0)

    def test_concurrent_double_click_batch(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(lambda _:self.pair().raise_for_status().json()["orders"],range(6)))
        self.assertEqual(len(set(map(tuple,result))),1)
        self.step()
        self.assertEqual(len(self.report()["rows"]),2)

    def test_admin_isolation_control_and_release(self):
        self.pair().raise_for_status()
        self.assertEqual(self.report(self.b)["rows"],[])
        url="/api/ops/routes/credits"
        self.assertEqual(self.b.post(url,json={"enabled":False}).status_code,403)
        self.assertEqual(self.b.post("/api/ops/unlock",json={"code":"."*40}).status_code,403)
        self.admin()
        report=self.report(self.b)
        self.assertEqual(report["scope"],"all")
        for row in report["rows"]:
            self.assertFalse({"owner","proof","entry","signature","body","payment"}.intersection(row))
        self.b.post(url,json={"enabled":False}).raise_for_status()
        self.step()
        self.assertEqual({r["sku"]:r["status"] for r in self.report()["rows"]},{"api":"released","plus":"applied"})
        self.assertEqual(self.pair(person="person-a",nonce="paused-route-004").status_code,409)
        self.b.post(url,json={"enabled":True}).raise_for_status()
        self.b.post("/api/ops/lock",json={}).raise_for_status()
        self.assertEqual(self.report(self.b)["rows"],[])

    def test_inflight_pause_finishes_original_only(self):
        self.pair()
        self.step(1)
        self.d.switch("plans",False)
        self.step()
        self.assertTrue(all(r["status"]=="applied" for r in self.report()["rows"]))

    def test_denied_auth_and_ineligible_and_reject(self):
        for m in ("declined","ineligible","reject","revoked"):
            oid=self.order(mode=m)
            self.step()
            row=self.detail(oid)
            self.assertEqual((row["held"],row["captured"]),(0,0))
            self.assertNotIn("grant",row)
            self.assertEqual(row["supplier"],"declined" if m=="reject" else "none")

    def test_refund_only_one_deposit_once(self):
        oid=self.order(qty=5)
        self.order(qty=50)
        self.step()
        self.refund(oid).raise_for_status()
        self.refund(oid).raise_for_status()
        self.assertEqual(self.service(oid,"approve").status_code,403)
        self.admin()
        for _ in range(2):
            self.service(oid,"approve").raise_for_status()
        self.assertEqual(self.service(oid,"deny").status_code,409)
        self.assertEqual(self.refund(oid).status_code,409)
        self.assertEqual(self.a.get("/api/shop").json()["accounts"]["org-a"]["balance"],50)
        rows=self.report()["rows"]
        self.assertEqual([sum(r[k] for r in rows) for k in ("net","cost","returned")],[5000,5000,500])

    def test_plan_refund_or_deny(self):
        self.admin()
        oid=self.order("plus",1)
        b=self.order("pro100",1,person="person-b")
        self.step()
        for k in (oid,b):
            self.refund(k).raise_for_status()
        self.service(oid,"approve").raise_for_status()
        self.service(b,"deny").raise_for_status()
        self.assertEqual(self.refund(b).status_code,409)
        self.assertEqual(self.detail(b)["captured"],10000)
        self.assertNotIn("person-a",self.a.get("/api/shop").json()["accounts"])
        new=self.order("go",1)
        self.step()
        self.assertEqual(self.detail(new)["status"],"applied")

    def test_forged_receipt_late_release_and_void(self):
        self.admin()
        a=self.order(mode="signature")
        b=self.order("plus",1,"mismatch")
        self.step()
        for oid in (a,b):
            r=self.detail(oid)
            self.assertEqual((r["status"],r["captured"]),("review",0))
            self.assertNotIn("grant",r)
        self.assertEqual(sum(r["uncertain"] for r in self.report()["rows"]),3000)
        self.t+=125
        self.step()
        for oid in (a,b):
            self.assertEqual(self.detail(oid)["held"],0)
            self.service(oid,"void").raise_for_status()
        self.assertEqual(sum(r["uncertain"] for r in self.report()["rows"]),0)

    def test_capture_loss(self):
        self.admin()
        o=self.order(mode="capturefail")
        self.step()
        self.service(o,"waive").raise_for_status()
        r=self.report()["rows"][0]
        self.assertEqual((r["cost"],r["net"],r["status"]),(1000,0,"waived"))
        self.assertEqual(self.detail(o)["grant"]["balance"],10)

    def test_natural_month_leap_and_expired_balance(self):
        def utc(y,m,d):
            return datetime(y,m,d,23,19,tzinfo=timezone.utc).timestamp()
        self.assertEqual(advance(utc(2028,1,31),1),utc(2028,2,29))
        self.assertEqual(advance(utc(2028,2,29),12),utc(2029,2,28))
        self.order()
        self.step()
        self.t+=367*86400
        self.assertEqual(self.a.get("/api/shop").json()["accounts"]["org-a"]["balance"],0)
        oid=self.order(qty=20)
        self.step()
        self.assertEqual(self.detail(oid)["grant"]["balance"],20)

    def test_sku_and_currency_guard(self):
        for sku,qty in (("credit",10),("seat",30),("plus",30),("api",1),("api",True)):
            r=self.a.post("/api/orders",json=dict(nonce="invalid-sku-0001",sku=sku,qty=qty,mode="normal",target="voucher"))
            self.assertGreaterEqual(r.status_code,400)
        self.assertFalse(self.report()["rows"])
        import json
        oid=self.d.start("local","a","api",10,"normal","org-a")
        with self.d.tx(False) as db:
            raw,ts,_=self.d._fixture(self.d._owned(db,oid,"local"))
        raw=json.dumps(dict(json.loads(raw),currency="CNY")).encode()
        with self.assertRaises(Problem):
            self.d.payment_notice(raw,ts,self.d._signature(ts,raw))

    def test_duplicate_prevention_and_unread(self):
        oid=self.order()
        blocked=self.order()
        self.assertEqual(self.detail(blocked)["status"],"blocked")
        self.step()
        self.admin()
        self.assertEqual(self.report()["unread"],1)
        self.assertEqual(self.report(self.b)["unread"],0)
        self.a.post(f"/api/orders/{oid}/read",json={}).raise_for_status()
        self.assertEqual(self.report()["unread"],0)
        self.assertNotEqual(self.order(mode="timeout"),oid)
        self.step(2)
        other=self.order(qty=20)
        self.assertEqual(self.detail(other)["status"],"blocked")

    def test_pause_reenable_never_resumes_old_hold(self):
        oid=self.order("go",1)
        self.d.switch("plans",False)
        self.d.switch("plans",True)
        self.assertEqual(self.detail(oid)["status"],"released")
        self.step()
        self.assertEqual(self.detail(oid)["supplier"],"none")

    def test_callback_damage_or_restart_after_grant(self):
        oid=self.order()
        self.step(1)
        with self.d.tx() as db:
            db.execute("UPDATE routes SET quote=quote+1 WHERE oid=?",(oid,))
        self.step()
        self.assertEqual(self.detail(oid)["status"],"review")
        self.assertNotIn("grant",self.detail(oid))
        plan=self.order("go",1)
        self.step(2)
        self.t+=125
        self.step()
        self.assertEqual(self.detail(plan)["status"],"collection")
        self.assertEqual(self.detail(plan)["captured"],0)
        self.assertEqual(len(self.a.get("/api/shop").json()["inbox"]),1)

    def test_late_pause_plan_and_cross_browser_privacy(self):
        oid=self.order("plus",1)
        self.step()
        self.assertEqual(self.b.post(f"/api/orders/{oid}/refund",json={}).status_code,404)
        self.assertEqual(self.b.get("/api/shop").json()["inbox"],[])
        self.admin()
        self.assertEqual(self.b.get(f"/api/orders/{oid}").status_code,404)
        self.assertEqual(self.b.get("/private/merchant.key").status_code,404)
        self.assertEqual(self.b.get("/assets/merchant.key").status_code,404)
        self.assertEqual(self.b.get("/api/ops",headers={"Host":"invalid.local"}).status_code,400)
        self.assertEqual(self.b.post("/api/ops/routes/plans",headers={"Origin":"https://invalid.local"},
                                     json={"enabled":False}).status_code,403)
        self.t+=32*86400
        self.assertEqual(self.refund(oid).status_code,409)
        current=self.order("pro200",1)
        self.step()
        self.assertEqual(self.detail(current)["status"],"applied")

    def test_complete_dual_channel_matrix(self):
        # A distinct test customer per scenario. No cookie or plan carries between cases.
        stages={"normal":("applied",True,True),"timeout":("applied",True,True),
                "capturefail":("collection",True,False),"reject":("released",False,False),
                "declined":("blocked",False,False),"revoked":("released",False,False),
                "ineligible":("blocked",False,False),"signature":("review",False,False),
                "mismatch":("review",False,False)}
        for i,(mode,expected) in enumerate(stages.items()):
            with self.subTest(mode=mode):
                self.a=self.client()
                ids=[self.order("api",10,mode,bool(i%2)),self.order("plus",1,mode,not i%2)]
                self.step()
                for oid in ids:
                    r=self.detail(oid)
                    self.assertEqual((r["status"],"grant" in r,bool(r["captured"])),expected)
                    if expected[2]:
                        self.assertEqual(r["captured"],r["cents"])
                    self.assertEqual(r["held"],r["cents"] if expected[0]=="review" else 0)
                self.assertEqual(len(self.a.get("/api/shop").json()["inbox"]),2 if expected[1] else 0)
        self.admin()
        rows=self.report(self.b)["rows"]
        self.assertEqual(len(rows),18)
        self.assertEqual([sum(r[k] for r in rows) for k in ("net","cost","uncertain","held")],
                         [6000,9000,6000,6000])
        self.t+=121
        self.step()
        self.assertFalse(sum(r["held"] for r in self.report(self.b)["rows"]))
        self.assertEqual(len(self.report(self.b)["rows"]),18)
