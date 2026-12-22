"""Exercise the merchant wire formats with ephemeral keys and zero external traffic."""
from pathlib import Path
import base64
import json
import secrets
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient
import httpx
from app import create_shop
from payments import Wechat, Alipay
from store import Store
from test_store import LocalSupplier, SHOP, CODE, HEAD


def sign(key,raw):
    return base64.b64encode(key.sign(raw,padding.PKCS1v15(),hashes.SHA256())).decode()


def flat(d):
    return "&".join(k+"="+d[k] for k in sorted(d) if d[k]).encode()


class Payments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.merchant=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.bank=rsa.generate_private_key(public_exponent=65537,key_size=2048)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder=Path(tmp.name)
        sk,pk=folder/"merchant.pem",folder/"provider.pem"
        sk.write_bytes(self.merchant.private_bytes(serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        pk.write_bytes(self.bank.public_key().public_bytes(serialization.Encoding.PEM,
                        serialization.PublicFormat.SubjectPublicKeyInfo))
        self.env=dict(PUBLIC_ORIGIN=SHOP,RELAY_CONTACT="Example",RELAY_OPEN="1",RELAY_AUTHORIZED="1",
                      WX_APPID="wxexample",WX_MCH_ID="1234567890",WX_CERT_SERIAL="ABCD",
                      WX_PAY_KEY_ID="PUB_KEY_ID_001",WX_API_V3_KEY=secrets.token_hex(16),
                      WX_PRIVATE_PEM=sk,WX_PAY_PUBLIC_PEM=pk,ALI_PRIVATE_PEM=sk,ALI_PUBLIC_PEM=pk,
                      ALI_APP_ID="123454321",ALI_SELLER_ID="9999999",ALI_WAP="1")
        self.d=Store(folder,self.env)
        self.d.vendor=LocalSupplier()
        self.d.update(1,dict(self.d.catalog()["prices"],plus=15001),False)
        self.wx,self.ali=self.d.channels["wechat"],self.d.channels["alipay"]
        self.c=TestClient(create_shop(self.d,False),base_url=SHOP)
        self.addCleanup(self.c.close)
        self.c.get("/api/catalog").raise_for_status()
        self.row=dict(oid="SD"+"A"*24,fen=15001,deadline=int(time.time())+600,mobile=False)

    def start(self,method):
        res=self.c.post("/api/reserve",headers=HEAD,json={"code":CODE,"revision":2}).raise_for_status().json()
        data=dict(ref=res["ref"],fen=15001,revision=2,method=method,confirmed=True)
        return self.c.post("/api/checkout",headers=HEAD,json=data).raise_for_status().json()

    def wx_headers(self,body,age=0):
        ts=str(int(time.time())-age)
        sig=sign(self.bank,(ts+"\nnonce\n").encode()+body+b"\n")
        return {"wechatpay-serial":self.wx.kid,"wechatpay-timestamp":ts,
                "wechatpay-nonce":"nonce","wechatpay-signature":sig}

    def wx_receipt(self,oid,**change):
        return dict(dict(appid=self.wx.appid,mchid=self.wx.mch,trade_type="NATIVE",trade_state="SUCCESS",
                 out_trade_no=oid,transaction_id="wxlocal123",amount=dict(total=15001,currency="CNY")),**change)

    def wx_event(self,obj,age=0):
        enc=AESGCM(self.wx.aes).encrypt(b"123456789012",json.dumps(obj).encode(),b"transaction")
        raw=json.dumps(dict(event_type="TRANSACTION.SUCCESS",resource=dict(original_type="transaction",
           algorithm="AEAD_AES_256_GCM",associated_data="transaction",nonce="123456789012",
           ciphertext=base64.b64encode(enc).decode()))).encode()
        return raw,self.wx_headers(raw,age)

    def wx_mock(self,method,url,**kwargs):
        self.assertEqual(method,"POST")
        self.assertEqual(url,"https://api.mch.weixin.qq.com/v3/pay/transactions/native")
        headers=kwargs["headers"]
        items={k:v.strip('"') for k,v in (x.split("=",1) for x in headers["Authorization"].split(" ",1)[1].split(","))}
        body=kwargs["content"]
        msg=("POST\n/v3/pay/transactions/native\n"+items["timestamp"]+"\n"+items["nonce_str"]+"\n").encode()+body+b"\n"
        self.merchant.public_key().verify(base64.b64decode(items["signature"]),msg,padding.PKCS1v15(),hashes.SHA256())
        self.assertEqual(json.loads(body)["amount"],{"total":15001,"currency":"CNY"})
        payload=b'{"code_url":"weixin://wxpay/bizpayurl?pr=sample"}'
        return httpx.Response(200,headers=self.wx_headers(payload),content=payload)

    def test_native_order_and_encrypted_callback(self):
        with patch("payments.httpx.request",side_effect=self.wx_mock):
            row=self.start("wechat")
        self.assertTrue(base64.b64decode(row["qr"]).startswith(b"\x89PNG"))
        raw,headers=self.wx_event(self.wx_receipt(row["oid"]))
        for _ in range(2):
            res=self.c.post("/notify/wechat",content=raw,headers=headers)
            self.assertEqual(res.status_code,204)
        self.assertEqual(self.d.summary()["stats"]["revenue"],15001)
        self.d.tick()
        self.assertEqual(self.d.vendor.calls,1)

    def test_native_bad_signature_and_transaction(self):
        with patch("payments.httpx.request",side_effect=self.wx_mock):
            row=self.start("wechat")
        for change in [dict(mchid="bad"),dict(appid="bad"),dict(amount={"total":1,"currency":"CNY"}),
                       dict(trade_state="NOTPAY"),dict(amount={"total":15001,"currency":"USD"})]:
            raw,h=self.wx_event(self.wx_receipt(row["oid"],**change))
            self.assertEqual(self.c.post("/notify/wechat",content=raw,headers=h).status_code,400)
        raw,h=self.wx_event(self.wx_receipt(row["oid"]),age=400)
        self.assertEqual(self.c.post("/notify/wechat",content=raw,headers=h).status_code,400)
        raw,h=self.wx_event(self.wx_receipt(row["oid"]))
        self.assertEqual(self.c.post("/notify/wechat",content=raw+b" ",headers=h).status_code,400)
        self.assertEqual(self.d.summary()["stats"]["revenue"],0)
        self.assertEqual(self.d.vendor.calls,0)

    def test_native_signed_response_required(self):
        with patch("payments.httpx.request",return_value=httpx.Response(200,json={"code_url":"invalid"})):
            self.assertEqual(self.start("wechat")["status"],"checking")

    def test_native_query(self):
        raw=json.dumps(self.wx_receipt(self.row["oid"])).encode()
        with patch("payments.httpx.request",return_value=httpx.Response(200,headers=self.wx_headers(raw),content=raw)):
            self.assertEqual(self.wx.query(self.row)["fen"],15001)

    def test_alipay_sign_and_wap(self):
        for mobile,method in [(False,"alipay.trade.page.pay"),(True,"alipay.trade.wap.pay")]:
            fields=self.ali.create(dict(self.row,mobile=mobile))["form"]
            self.assertEqual(fields["method"],method)
            self.assertEqual(json.loads(fields["biz_content"])["total_amount"],"150.01")
            self.assertEqual(fields["notify_url"],SHOP+"/notify/alipay")
            sig=fields.pop("sign")
            self.merchant.public_key().verify(base64.b64decode(sig),flat(fields),padding.PKCS1v15(),hashes.SHA256())

    def ali_notice(self,oid,**change):
        fields=dict(dict(app_id=self.ali.appid,seller_id=self.ali.seller,trade_status="TRADE_SUCCESS",
                  out_trade_no=oid,trade_no="localalipay123",total_amount="150.01"),**change)
        return urlencode(dict(fields,sign=sign(self.bank,flat(fields)),sign_type="RSA2")).encode()

    def test_ali_paid_and_repeat(self):
        row=self.start("alipay")
        raw=self.ali_notice(row["oid"])
        for _ in range(3):
            self.assertEqual(self.c.post("/notify/alipay",content=raw).text,"success")
        self.d.tick()
        self.assertEqual(self.d.vendor.calls,1)
        self.assertEqual(self.d.summary()["stats"]["revenue"],15001)

    def test_ali_reject_wrong_seller_duplicate_field_and_bad_amount(self):
        oid=self.start("alipay")["oid"]
        raw=self.ali_notice(oid)
        for original in [self.ali_notice(oid,seller_id="bad"), self.ali_notice(oid,total_amount="150.00"),
                         self.ali_notice(oid,app_id="bad"),raw+b"&total_amount=150.01",
                         raw.replace(b"150.01",b"250.01")]:
            self.assertEqual(self.c.post("/notify/alipay",content=original).text,"failure")
        self.c.post("/notify/alipay",content=self.ali_notice(oid,trade_status="WAIT_BUYER_PAY"))
        self.assertEqual(self.d.summary()["stats"]["revenue"],0)

    def test_ali_signed_query(self):
        d=json.dumps(dict(code="10000",trade_no="locala1234",out_trade_no=self.row["oid"],
                          total_amount="150.01",trade_status="TRADE_SUCCESS"))
        content='{"alipay_trade_query_response":'+d+',"sign":"'+sign(self.bank,d.encode())+'"}'
        def post(value):
            return httpx.Response(200,content=value.encode(),request=httpx.Request("POST","https://example.org"))
        with patch("payments.httpx.post",return_value=post(content)):
            self.assertEqual(self.ali.query(self.row)["fen"],15001)
        with patch("payments.httpx.post",return_value=post(content.replace("150.01","150.00"))), self.assertRaises(Exception):
            self.ali.query(self.row)
