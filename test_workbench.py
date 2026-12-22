"""Two real ASGI clients and isolated data. No network, real keys or payments."""
from io import BytesIO
from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from app import create_admin, create_shop
from store import Store, PLANS
from test_store import LocalChannel, LocalSupplier, SHOP, ADMIN, CODE
from workbench import rotate_key


class DeskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path, {"PUBLIC_ORIGIN": SHOP})
        self.store.vendor = LocalSupplier()
        self.store.channels = {"wechat": LocalChannel()}
        self.store.live = self.store.authorized = True
        self.store.support = "help"
        self.prices = {plan: 2200 if plan=="plus" else None for plan in PLANS}
        self.store.update(1, self.prices, False)
        self.admin = create_admin(self.store)
        self.a = self.operator("teacher")
        self.b = self.operator("merchant")
        self.customer = self.client(create_shop(self.store, False), SHOP)
        self.customer.get("/")
        picture = BytesIO()
        Image.new("RGB", (12,12), "white").save(picture, "PNG")
        self.png = picture.getvalue()

    def client(self, app, url=ADMIN):
        client = TestClient(app, base_url=url, headers={"Origin":url,"X-Relay":"1"})
        self.addCleanup(client.close)
        return client

    def operator(self, name, app=None, url=ADMIN):
        c = self.client(app or self.admin, url)
        password = (self.path/(name+".key")).read_text().strip()
        data = c.post("/manage/login", json={"password":password}).raise_for_status().json()
        self.assertEqual(data["user"], name)
        c.headers["Authorization"] = "Bearer "+data["access"]
        return c

    def ticket(self, nonce):
        res = self.customer.post("/api/support", headers={"X-Request-ID":nonce},
            data={"issue":"question", "email":"customer@example.org"},
            files={"proof":("proof.png",self.png,"image/png")})
        return res.raise_for_status().json()["number"]

    def order(self):
        reservation = self.customer.post("/api/reserve",json={"revision":2,"code":CODE}).raise_for_status().json()
        res = self.customer.post("/api/checkout",json={"revision":2,"fen":2200,"ref":reservation["ref"],
                                                       "confirmed":True,"method":"wechat"})
        return res.raise_for_status().json()["oid"]

    @staticmethod
    def counts(c):
        return c.get("/manage/alerts").raise_for_status().json()

    def read(self, who, area, through, all=False):
        return who.post("/manage/seen",json=dict(area=area, through=through, all=all)).raise_for_status().json()

    def test_equal_management_privileges_and_conflicts(self):
        num = self.ticket(uuid4().hex)
        uri = "/manage/tickets/"+num
        for i, client in enumerate((self.a,self.b)):
            revision = i+2
            settings = dict(revision=revision,prices=self.prices,paused=not i)
            client.post("/manage/settings",json=settings).raise_for_status()
            self.assertEqual(client.post("/manage/settings",json=settings).status_code,409)
            client.get("/manage/overview").raise_for_status()
            self.assertEqual(client.get(uri).json()["email"],"customer@example.org")
            client.get(uri+"/photo").raise_for_status()
            client.post(uri,json={"operation":("handling","closed")[i],"version":i+1}).raise_for_status()
        self.assertEqual(self.counts(self.b)["tickets"]["pending"],0)

    def test_order_read_does_not_change_other_user_or_material_status(self):
        oid = self.order()
        first = self.counts(self.a)["orders"]
        self.assertEqual((first["unseen"],first["kind"]),(1,"created"))
        self.assertEqual(self.read(self.a,"orders",first["latest"])["orders"]["unseen"],0)
        self.assertEqual(self.counts(self.b)["orders"]["unseen"],1)
        self.assertEqual(self.a.get("/manage/overview?unread=true").json()["orders"],[])
        self.assertEqual(len(self.b.get("/manage/overview?unread=true").json()["orders"]),1)
        self.store.accept(oid,"transaction-A",2200,"wechat")
        self.store.accept(oid,"transaction-A",2200,"wechat")
        self.assertEqual(self.counts(self.b)["orders"]["unseen"],1)
        second = self.read(self.a,"orders",first["latest"],True)["orders"]
        self.assertEqual((second["unseen"],second["kind"]),(1,"paid"))
        self.assertEqual(self.a.get("/manage/overview?state=paid").json()["orders"][0]["notice"]["id"],second["latest"])
        self.assertEqual(self.a.get("/manage/overview?state=expired").json()["orders"],[])
        self.read(self.a,"orders",second["latest"],True)
        with self.store.db(True) as db:
            self.store.move(db,oid,"review")
        third = self.counts(self.a)["orders"]
        self.assertEqual((third["unseen"],third["kind"],third["pending"]),(1,"review",1))
        current = self.read(self.a,"orders",third["latest"])["orders"]
        self.assertEqual((current["unseen"],current["pending"]),(0,1))

    def test_dedup_independent_seen_cursors_and_restart(self):
        nonce = uuid4().hex
        self.assertEqual(self.ticket(nonce),self.ticket(nonce))
        before = self.counts(self.a)["tickets"]
        self.assertEqual(before["unseen"],1)
        self.assertNotIn("customer@",str(before))
        self.ticket(uuid4().hex)
        self.read(self.a,"tickets",before["latest"],True)
        self.assertEqual(len(self.a.get("/manage/tickets?unread=true").json()["tickets"]),1)
        self.assertEqual(len(self.b.get("/manage/tickets?unread=true").json()["tickets"]),2)
        again = self.operator("teacher",create_admin(self.store))
        state = self.counts(again)["tickets"]
        self.assertEqual((state["unseen"],state["pending"]),(1,2))
        self.assertEqual(self.counts(self.b)["tickets"]["unseen"],2)
        self.assertEqual(self.read(self.b,"orders",state["latest"],True)["tickets"]["unseen"],2)
        self.assertEqual(self.read(self.a,"tickets",state["latest"],True)["tickets"]["pending"],2)
        self.assertEqual(self.counts(again)["tickets"]["unseen"],0)

    def test_late_payment_still_warns_about_manual_review(self):
        oid = self.order()
        with self.store.db(True) as db:
            self.store.move(db, oid, "review")
        self.read(self.a, "orders", self.counts(self.a)["orders"]["latest"])
        self.store.accept(oid, "late-payment", 2200, "wechat")
        item = self.counts(self.a)["orders"]
        self.assertEqual((item["unseen"], item["pending"], item["kind"]), (1, 1, "review"))

    def test_rotation_and_logout_are_isolated(self):
        with self.assertRaises(ValueError):
            rotate_key(self.path, "receipts")
        rotate_key(self.path, "teacher")
        self.assertEqual(self.a.get("/manage/alerts").status_code,401)
        self.b.get("/manage/alerts").raise_for_status()
        new = self.operator("teacher")
        new.post("/manage/logout",json={}).raise_for_status()
        self.assertEqual(new.get("/manage/overview").status_code,401)
        self.b.get("/manage/overview").raise_for_status()

    def test_https_isolation_and_anonymous_requests(self):
        host = "https://desk.example.org"
        app = create_admin(self.store, origin=host)
        c = self.client(app, host)
        for path in ["/manage/alerts","/manage/overview","/manage/tickets"]:
            self.assertEqual(c.get(path).status_code,401)
            self.assertEqual(self.customer.get(path).status_code,404)
        self.assertEqual(c.post("/manage/seen",json=dict(area="orders",through=3)).status_code,401)
        self.assertEqual(c.post("/manage/login",headers={"Origin":SHOP},json={"password":"x"*42}).status_code,403)
        self.assertEqual(c.get("/private/teacher.key").status_code,404)
        self.assertEqual(c.get("/",headers={"host":"else.example.org"}).status_code,400)
        self.operator("teacher",app,host).get("/manage/alerts").raise_for_status()
        with self.assertRaises(ValueError):
            create_admin(self.store,origin=SHOP)

    def test_pagination_filter_and_no_leaked_keys(self):
        with self.store.db(True) as db:
            for i in range(33):
                db.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?)",
                    (str(i),"o","t","u***@example.org","test"+str(i),1,1,1))
                db.execute("""INSERT INTO sales(oid,owner,target,masked,ref,fen,channel,created,status)
                              VALUES(?,?,?,?,?,?,?,?,?)""",
                    ("SD"+format(i,"024X"),"o","t","u***@example.org",str(i),2200,"wechat",int(time.time()),"waiting"))
        one = self.a.get("/manage/overview?state=waiting").json()
        two = self.a.get("/manage/overview?state=waiting&before="+str(one["next"])).json()
        self.assertEqual(len({r["oid"] for r in one["orders"]+two["orders"]}),33)
        self.assertIsNone(two["next"])
        self.assertEqual(self.a.get("/manage/overview?state=oops").status_code,400)
        for name in ("teacher","merchant"):
            self.assertNotIn((self.path/(name+".key")).read_text().strip(),str(one))
        fresh = self.client(self.admin)
        for file in ["admin.css","admin.js","alerts.js","tickets.js","glass.webp"]:
            fresh.get("/console/"+file).raise_for_status()
        self.assertEqual(fresh.get("/console/merchant.key").status_code,404)
