"""End-to-end HTTP checks against isolated ledgers, with no outgoing mail."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image
from app import create_shop, create_admin
from store import Store
from support import MAX_IMAGE
from test_store import SHOP, ADMIN, HEAD


def proof(fmt="PNG"):
    buf=BytesIO()
    exif=Image.Exif()
    exif[270]="remove private metadata"
    Image.new("RGB",(280,180),"white").save(buf,fmt,exif=exif)
    return buf.getvalue()


class HelpDesk(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.store=Store(self.path,{"PUBLIC_ORIGIN":SHOP})
        self.shop=TestClient(create_shop(self.store,False),base_url=SHOP,headers=HEAD)
        self.addCleanup(self.shop.close)
        self.shop.get("/support.html").raise_for_status()
        self.text="订阅尚未到账 <a> 注意安全"
        self.address="buyer@example.org"
        self.nonce=uuid4().hex
        self.image=proof()
        self.api="/manage/tickets"
        self.admin=self.operator()

    def operator(self,mail=False):
        with patch.dict("os.environ",{"SMTP_HOST":"mail.example.org" if mail else "",
                       "SMTP_USER":"desk@example.org","SMTP_PASSWORD":"fixture","SMTP_FROM":"desk@example.org",
                       "SMTP_PORT":"465"}):
            client=TestClient(create_admin(self.store),base_url=ADMIN,headers={"Origin":ADMIN,"X-Relay":"1"})
        self.addCleanup(client.close)
        return client

    def login(self):
        password=(self.path/"merchant.key").read_text()
        result=self.admin.post("/manage/login",json={"password":password}).raise_for_status().json()
        self.admin.headers["Authorization"]="Bearer "+result["access"]

    def send(self,remove="",extra=None,**changes):
        fields={"issue":(None,self.text),"email":(None,self.address),"proof":("proof.png",self.image,"image/png")}
        fields.update(changes)
        fields.pop(remove,None)
        return self.shop.post("/api/support",files=list(fields.items())+(extra or []),
                              headers={"X-Request-ID":self.nonce})

    def create(self):
        response=self.send().raise_for_status().json()
        self.assertEqual(set(response),{"number"})
        self.assertRegex(response["number"],"^AS[A-F0-9]{14}$")
        return self.api+"/"+response["number"]

    def test_required_fields(self):
        for missing in ["issue","proof","email"]:
            with self.subTest(missing=missing):
                self.assertEqual(self.send(remove=missing).status_code,422)
        for field in [dict(issue=(None,"   \t ")),dict(issue=(None,"文"*2001)),
                      dict(email=(None,"not an email")),dict(email=(None,"buyer@example.org\nbcc: mail"))]:
            self.assertEqual(self.send(**field).status_code,422)
        self.login()
        self.assertEqual(self.admin.get(self.api).json()["tickets"],[])

    def test_image_validation_and_duplicate_fields(self):
        for raw,mime in [(b"","image/png"),(b"<svg>","image/jpeg"),(self.image,"image/webp"),
                         (self.image,"text/plain"),(self.image[:35],"image/png"),
                         (self.image.ljust(MAX_IMAGE+1,b" "),"image/png")]:
            self.assertEqual(self.send(proof=("pic.png",raw,mime)).status_code,422)
        double=self.send(extra=[("proof",("two.png",self.image,"image/png"))])
        self.assertIn(double.status_code,[400,422])
        self.assertEqual(self.send(proof=("big.png",b"0"*(MAX_IMAGE+17000),"image/png")).status_code,413)

    def test_boundary_webp_and_jpeg(self):
        for fmt,mime in [("PNG","image/png"),("WEBP","image/webp"),("JPEG","image/jpeg")]:
            self.nonce=uuid4().hex
            buf=proof(fmt)
            if fmt=="PNG":
                buf=buf.ljust(MAX_IMAGE,b"\0")
            self.send(proof=("img",buf,mime)).raise_for_status()
        self.login()
        self.assertEqual(self.admin.get(self.api).json()["count"],3)

    def test_privacy_and_origin(self):
        uri=self.create()
        for url in [self.api,uri,uri+"/photo"]:
            self.assertEqual(self.shop.get(url).status_code,404)
            self.assertEqual(self.admin.get(url).status_code,401)
        self.assertEqual(self.shop.post("/api/support",headers={"Origin":"https://others.example.org"},
                                        files={"proof":("data",self.image,"image/png")}).status_code,403)
        self.login()
        listing=self.admin.get(self.api).json()
        self.assertNotIn(self.address,str(listing))
        self.assertFalse(listing["mail"])
        info=self.admin.get(uri).json()
        self.assertEqual((info["issue"],info["email"],info["status"]),(self.text,self.address,"new"))
        image=self.admin.get(uri+"/photo").raise_for_status()
        self.assertEqual(image.headers["cache-control"],"no-store")
        self.assertEqual(image.headers["content-type"],"image/jpeg")
        with Image.open(BytesIO(image.content)) as img:
            self.assertEqual(img.size,(280,180))
            self.assertFalse(img.getexif())
        with self.store.db() as db:
            details,photo=db.execute("SELECT details,photo FROM tickets").fetchone()
            self.assertNotIn(self.address.encode(),details)
            self.assertNotIn(self.text.encode(),details)
            self.assertNotEqual(photo,image.content)
        self.admin.post("/manage/logout",json={}).raise_for_status()
        self.assertEqual(self.admin.get(uri+"/photo").status_code,401)

    def test_concurrent_retry_and_conflict(self):
        with ThreadPoolExecutor(3) as executor:
            paths=list(executor.map(lambda _: self.create(),range(3)))
        self.assertEqual(len(set(paths)),1)
        self.login()
        self.assertEqual(self.admin.get(self.api+"?state=new").json()["count"],1)
        uri=paths[0]
        def change(op,v):
            return self.admin.post(uri,json={"operation":op,"version":v,"text":"查看领取进度"})
        self.assertEqual(change("reply",1).status_code,503)
        self.assertEqual(change("handling",1).json()["status"],"handling")
        self.assertEqual(change("closed",1).status_code,409)
        self.assertEqual(change("closed",2).json()["status"],"closed")
        self.assertEqual(self.admin.get(self.api+"?state=new").json()["tickets"],[])
        self.assertEqual(self.admin.get(self.api+"?state=closed").json()["count"],0)
        self.assertEqual(change("handling",3).json()["status"],"handling")

    def test_mail_acceptance_and_uncertain_result(self):
        self.admin=self.operator(True)
        self.login()
        uri=self.create()
        message={"operation":"reply","version":1,"text":"请查收回复。"}
        with patch("support.Mail.send") as send:
            self.assertEqual(self.admin.post(uri,json=message).json()["status"],"replied")
            self.assertEqual(self.admin.post(uri,json=message).status_code,409)
            send.assert_called_once_with(self.address,uri.split("/")[-1],message["text"])
        self.nonce=uuid4().hex
        uri=self.create()
        with patch("support.Mail.send",side_effect=TimeoutError()) as send:
            self.assertEqual(self.admin.post(uri,json=message).status_code,502)
            state=self.admin.get(uri).json()
            self.assertEqual(state["status"],"unknown")
            message["version"]=state["version"]
            self.assertEqual(self.admin.post(uri,json=message).status_code,409)
            send.assert_called_once()

    def test_crash_during_reply_needs_review_before_resend(self):
        self.login()
        uri=self.create()
        with self.store.db(True) as db:
            db.execute("UPDATE tickets SET status='sending', updated=0, version=2")
        report=self.admin.get(self.api+"?state=unknown").raise_for_status().json()
        self.assertEqual(report["count"],1)
        self.assertEqual(report["tickets"][0]["status"],"unknown")
        self.assertEqual(self.admin.get(uri).json()["version"],3)
        self.assertEqual(self.admin.post(uri,json={"operation":"handling","version":2}).status_code,409)
        self.assertEqual(self.admin.post(uri,json={"operation":"handling","version":3}).json()["status"],"handling")
