"""Offline acceptance suite. No real accounts or payment calls."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from PIL import Image
from app import create_shop, create_admin
from store import Store, PLANS, Reject
from supplier import Supplier

SHOP = "https://shop.example.org"
ADMIN = "http://127.0.0.1:8766"
HEAD = {"Origin":SHOP,"X-Relay":"1"}
CODE = "PLUS-ABCD-EFGH-IJKL-MNOP-QRST-UVWX"


class LocalSupplier:
    authorize_url = "https://provider.example.org/authorize/plus"
    calls = 0
    timeout = False
    def reserve(self,code,key):
        return dict(subject="buyer", reservation=key[:32], masked_email="u***@example.org",
                    valid_until=int(time.time())+2400)
    def deliver(self,order,submit):
        if submit:
            self.calls+=1
            if self.timeout:
                raise TimeoutError()
            return "ready",{"url":"https://provider.example.org/activate/sample"}
        return "active",{"expires":int(time.time())+2000000}


class LocalChannel:
    creates=0
    def create(self,r):
        self.creates+=1
        return {"qr":"placeholder"}
    def query(self,r):
        return dict(channel=r["channel"],oid=r["oid"],tx="localFixture11",fen=r["fen"])


class Shop(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)
        self.t=int(time.time())
        self.store=Store(self.path,{"PUBLIC_ORIGIN":SHOP},lambda:self.t)
        self.shop=create_shop(self.store,False)
        self.a=self.client()
        self.b=self.client()
        self.admin=TestClient(create_admin(self.store),base_url=ADMIN,headers={"Origin":ADMIN,"X-Relay":"1"})
        self.addCleanup(self.admin.close)
        self.prices={k:(16285 if k=="plus" else None) for k in PLANS}
        self.key=(self.path/"merchant.key").read_text()

    def client(self):
        c=TestClient(self.shop,base_url=SHOP,headers=HEAD)
        self.addCleanup(c.close)
        c.get("/api/catalog").raise_for_status()
        return c

    def enable(self):
        self.store.vendor=LocalSupplier()
        self.store.origin=SHOP
        self.store.channels={"wechat":LocalChannel(),"alipay":LocalChannel()}
        self.store.live=self.store.authorized=True
        self.store.support="Example"
        self.store.update(1,self.prices,False)

    def login(self):
        access=self.admin.post("/manage/login",json={"password":self.key}).raise_for_status().json()["access"]
        self.admin.headers.update({"Authorization":"Bearer "+access})

    def reserve(self,customer=None):
        info=(customer or self.a).post("/api/reserve",json={"code":CODE,"revision":2}).raise_for_status().json()
        self.assertEqual(info["email"],"u***@example.org")
        return dict(ref=info["ref"],revision=2,fen=info["fen"],confirmed=True,method="wechat")

    def order(self):
        payload=self.reserve()
        return self.a.post("/api/checkout",json=payload).raise_for_status().json()

    def test_closed_and_removed_routes(self):
        c=self.a.get("/api/catalog").json()
        self.assertFalse(c["open"])
        self.assertEqual(c["prices"],dict.fromkeys(PLANS))
        for path in ["/api/ops","/api/orders","/api/shop","/api/ops/demo","/admin","/console/admin.js",
                     "/manage/overview","/private/merchant.key","/docs","/api/current/other"]:
            self.assertEqual(self.a.get(path).status_code,404)
        for path in ["/","/site/storefront.js","/site/storefront.css","/support.html","/site/support.js","/site/support.css"]:
            text=self.a.get(path).raise_for_status().text
            for forbidden in ("测试","模拟","沙箱","交付中心","我的订单","商家工作台","API 预付","/api/auth"):
                self.assertNotIn(forbidden,text)
        self.assertEqual(self.a.post("/api/reserve",json={"code":CODE,"revision":1}).status_code,503)
        self.assertEqual(self.store.summary()["stats"]["total"],0)

    def test_transparent_storefront_art(self):
        for name in ["sky","solid","outline","duo","glass","onyx","cloud","sun"]:
            with self.subTest(name=name):
                r=self.a.get("/site/"+name+".webp").raise_for_status()
                self.assertEqual(r.headers["content-type"],"image/webp")
                with Image.open(BytesIO(r.content)) as art:
                    self.assertEqual(art.format,"WEBP")
                    self.assertGreaterEqual(min(art.size),100)
                    self.assertEqual(art.getchannel("A").getextrema(),(0,255))
                    self.assertEqual(art.getpixel((0,0))[-1],0)
        self.assertEqual(self.a.get("/site/customer.webp").status_code,404)

    def test_merchant_required_distinct_and_logout(self):
        self.assertEqual(self.admin.get("/manage/overview").status_code,401)
        self.assertEqual(self.admin.post("/manage/login",json={"password":"X"*34}).status_code,403)
        self.login()
        self.admin.get("/manage/overview").raise_for_status()
        self.assertNotIn(self.key,self.admin.get("/manage/overview").text)
        self.assertEqual(self.admin.get("/api/catalog").status_code,404)
        self.admin.post("/manage/logout",json={}).raise_for_status()
        self.assertEqual(self.admin.get("/manage/overview").status_code,401)

    def test_pricing_conflict_and_persistence(self):
        self.login()
        all_five=dict(zip(PLANS,[1,14875,39900,70500,179900]))
        payload=dict(revision=1,prices=all_five,paused=False)
        self.admin.post("/manage/settings",json=payload).raise_for_status()
        self.assertEqual(self.a.get("/api/catalog").json()["prices"],all_five)
        self.assertEqual(self.admin.post("/manage/settings",json=payload).status_code,409)
        self.assertEqual(Store(self.path,{}).catalog()["prices"],all_five)
        self.assertFalse(self.store.catalog()["open"])
        for value in [-1,0,True,1.9,10000000,"199.99"]:
            r=self.admin.post("/manage/settings",json=dict(payload,revision=2,prices=dict(all_five,plus=value)))
            self.assertEqual(r.status_code,422)

    def test_forbid_credentials_direct_and_cross_origin(self):
        self.enable()
        for code in ("not-a-code",'{"login":"data"}',"x"*500):
            result=self.a.post("/api/reserve",json=dict(code=code,revision=2))
            self.assertEqual(result.status_code,422)
            self.assertNotIn(code,result.text)
        self.assertEqual(self.a.post("/api/reserve",json=dict(code=CODE,revision=2,token="no")).status_code,422)
        self.assertEqual(self.a.post("/api/reserve",json={"code":CODE,"revision":2},headers={"Origin":"https://unrelated.example.org"}).status_code,403)
        self.assertEqual(self.a.get("/api/catalog",headers={"Host":"wrong.example.org"}).status_code,400)

    def test_unconfirmed_forged_plan_or_amount_and_owner(self):
        self.enable()
        payload=self.reserve()
        for change in ({"sku":"go"},{"sku":"api"},{"fen":1},{"method":"cash"},{"confirmed":False},{"revision":1}):
            self.assertGreaterEqual(self.a.post("/api/checkout",json=dict(payload,**change)).status_code,400)
        self.assertEqual(self.b.post("/api/checkout",json=payload).status_code,403)
        self.assertEqual(self.store.channels["wechat"].creates,0)

    def test_disabled_and_reprice_after_verify(self):
        self.enable()
        payload=self.reserve()
        self.store.update(2,dict(self.prices,plus=100),False)
        self.assertEqual(self.a.post("/api/checkout",json=payload).status_code,409)
        self.store.update(3,self.prices,True)
        self.assertEqual(self.a.post("/api/checkout",json=payload).status_code,503)

    def test_expired_reservation(self):
        self.enable()
        payload=self.reserve()
        self.t+=310
        self.assertEqual(self.a.post("/api/checkout",json=payload).status_code,409)

    def test_repeat_and_duplicate_callback(self):
        self.enable()
        payload=self.reserve()
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(lambda _:self.a.post("/api/checkout",json=payload).raise_for_status().json()["oid"],range(8)))
        self.assertEqual(len(set(results)),1)
        self.assertEqual(self.store.channels["wechat"].creates,1)
        self.assertIsNone(self.b.get("/api/current").json()["order"])
        self.assertFalse(self.store.tick())
        self.assertEqual(self.store.vendor.calls,0)
        oid=results[0]
        self.assertEqual(self.a.get("/payment-return?status=SUCCESS",follow_redirects=False).status_code,303)
        self.assertEqual(self.a.get("/api/current").json()["order"]["status"],"waiting")
        for ch,amt in [("alipay",16285),("wechat",16284)]:
            with self.assertRaises(Reject):
                self.store.accept(oid,"localFixture11",amt,ch)
        self.store.update(2,dict(self.prices,plus=20000),True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _:self.store.accept(oid,"localFixture11",16285,"wechat"),range(8)))
            list(pool.map(lambda _:self.store.tick(),range(4)))
        self.assertEqual(self.store.vendor.calls,1)
        got=self.a.get("/api/current").json()["order"]
        self.assertEqual(got["status"],"ready")
        self.assertNotIn("qr",got)
        self.assertNotIn(got["url"],str(self.store.summary()))
        self.t+=21
        self.store.tick()
        self.assertEqual(self.a.get("/api/current").json()["order"]["status"],"active")
        self.assertEqual(self.store.summary()["stats"]["revenue"],16285)

    def test_query_missing_callback_and_supplier_timeout(self):
        self.enable()
        self.store.vendor.timeout=True
        self.order()
        self.t+=21
        self.store.tick()
        self.store.tick()
        self.assertEqual(self.store.vendor.calls,1)
        self.assertEqual(self.a.get("/api/current").json()["order"]["status"],"issuing")
        restarted=Store(self.path,{},lambda:self.t)
        restarted.vendor=self.store.vendor
        self.t+=50
        restarted.tick()
        self.assertEqual(restarted.vendor.calls,1)
        self.assertEqual(self.a.get("/api/current").json()["order"]["status"],"active")

    def test_late_payment_no_duplicate_purchase(self):
        self.enable()
        r=self.order()
        self.t+=700
        self.store.accept(r["oid"],"localFixture11",16285,"wechat")
        self.assertFalse(self.store.tick())
        self.assertEqual(self.a.get("/api/current").json()["order"]["status"],"review")
        self.assertEqual(self.store.vendor.calls,0)

    def test_block_multiple_reservations_same_account(self):
        self.enable()
        self.order()
        self.assertEqual(self.b.post("/api/checkout",json=self.reserve(self.b)).status_code,409)

    def test_provider_subject_link_and_eligibility(self):
        provider=Supplier({"SUPPLY_ORIGIN":"https://vendor.example.org","SUPPLY_KEY":"q"*34})
        r=dict(oid="sale",reservation="abc")
        res=dict(order_id="sale",reservation="abc",months=1,plan="plus",state="ready",prepaid=True,
                 activation_url="https://vendor.example.org/activate/"+("a"*19))
        for change in [dict(activation_url="https://else.example.org/activate/name"),
                       dict(plan="go"),dict(reservation="bad"),dict(prepaid=False)]:
            with patch.object(provider,"call",return_value=dict(res,**change)),self.assertRaises(ValueError):
                provider.deliver(r,True)
        with patch.object(provider,"call",return_value=res):
            self.assertEqual(provider.deliver(r,True)[0],"ready")
        with patch.object(provider,"call",return_value={"eligible":False,"plan":"plus"}),self.assertRaises(ValueError):
            provider.reserve(CODE,"abc")
