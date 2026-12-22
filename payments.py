"""Merchant-direct integrations. Amounts are integer CNY fen throughout."""
import base64
import io
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
import segno
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SHANGHAI = timezone(timedelta(hours=8))
SUBJECT = "ChatGPT Plus 个人订阅 1 个月"
ALI_URL = "https://openapi.alipay.com/gateway.do"
WX_URL = "https://api.mch.weixin.qq.com"


def check(ok):
    if not ok:
        raise ValueError("Invalid channel response or configuration")


def https_origin(value):
    p = urlsplit(value)
    check(p.scheme == "https" and p.hostname and p.username is None and not p.password
          and not p.query and not p.fragment and p.path in ("", "/") and p.port in (None, 443)
          and re.fullmatch(r"[a-z0-9.-]+", p.hostname) and "." in p.hostname)
    return value.rstrip("/")


def keys(priv_file, pub_file):
    priv = serialization.load_pem_private_key(Path(priv_file).read_bytes(), password=None)
    pub = serialization.load_pem_public_key(Path(pub_file).read_bytes())
    check(isinstance(priv, rsa.RSAPrivateKey) and isinstance(pub, rsa.RSAPublicKey)
          and min(priv.key_size, pub.key_size) >= 2048)
    return priv, pub


def sign(key, data):
    sig = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(sig).decode("ascii")


def verify(key, data, signature):
    key.verify(base64.b64decode(signature, validate=True), data, padding.PKCS1v15(), hashes.SHA256())


def money(text):
    check(isinstance(text, str) and re.fullmatch(r"\d{1,8}(?:\.\d{1,2})?", text, re.ASCII))
    whole, _, frac = text.partition(".")
    return int(whole)*100 + int(frac.ljust(2, "0"))


def payment(oid, tx, fen, channel):
    check(isinstance(oid, str) and re.fullmatch(r"SD[A-F0-9]{24}", oid))
    check(isinstance(tx, str) and re.fullmatch(r"[a-zA-Z0-9_-]{5,64}", tx))
    check(type(fen) is int and fen > 0)
    return dict(oid=oid, tx=tx, fen=fen, channel=channel)


class Wechat:
    def __init__(self, origin, env=os.environ):
        self.notify = https_origin(origin) + "/notify/wechat"
        self.appid, self.mch = env["WX_APPID"], env["WX_MCH_ID"]
        self.serial, self.kid = env["WX_CERT_SERIAL"], env["WX_PAY_KEY_ID"]
        self.aes = env["WX_API_V3_KEY"].encode()
        check(len(self.aes) == 32 and self.mch.isdigit() and self.appid
              and re.fullmatch("[a-fA-F0-9]+", self.serial) and self.kid.startswith("PUB_KEY_ID_"))
        self.private, self.public = keys(env["WX_PRIVATE_PEM"], env["WX_PAY_PUBLIC_PEM"])

    def verify_message(self, headers, body):
        ts, nonce = headers["wechatpay-timestamp"], headers["wechatpay-nonce"]
        check(headers["wechatpay-serial"] == self.kid and abs(time.time()-int(ts)) <= 300)
        verify(self.public, f"{ts}\n{nonce}\n".encode()+body+b"\n", headers["wechatpay-signature"])

    def request(self, method, path, data=None):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode() if data else b""
        nonce, ts = secrets.token_hex(16), int(time.time())
        sig = sign(self.private, f"{method}\n{path}\n{ts}\n{nonce}\n".encode()+body+b"\n")
        auth = (f'WECHATPAY2-SHA256-RSA2048 mchid="{self.mch}",nonce_str="{nonce}",'
                f'timestamp="{ts}",serial_no="{self.serial}",signature="{sig}"')
        r = httpx.request(method, WX_URL+path, content=body, timeout=8, trust_env=False,
                          headers={"Authorization": auth, "Accept": "application/json",
                                   "Content-Type": "application/json", "Wechatpay-Serial": self.kid})
        self.verify_message(r.headers, r.content)
        return r.status_code, r.json()

    def create(self, order):
        status, r = self.request("POST", "/v3/pay/transactions/native", {
            "appid": self.appid, "mchid": self.mch, "description": SUBJECT,
            "out_trade_no": order["oid"], "notify_url": self.notify,
            "time_expire": datetime.fromtimestamp(order["deadline"], SHANGHAI).isoformat(),
            "amount": {"total": order["fen"], "currency": "CNY"}})
        check(status == 200 and r["code_url"].startswith("weixin://wxpay/") and len(r["code_url"]) < 512)
        out = io.BytesIO()
        segno.make_qr(r["code_url"]).save(out, kind="png", scale=7, border=4)
        return {"qr": base64.b64encode(out.getvalue()).decode("ascii")}

    def parse(self, obj):
        check(obj["appid"] == self.appid and obj["mchid"] == self.mch
              and obj["trade_type"] == "NATIVE" and obj["trade_state"] == "SUCCESS"
              and obj["amount"]["currency"] == "CNY")
        return payment(obj["out_trade_no"], obj["transaction_id"], obj["amount"]["total"], "wechat")

    def notice(self, headers, body):
        self.verify_message(headers, body)
        event = json.loads(body)
        check(event["event_type"] == "TRANSACTION.SUCCESS")
        item = event["resource"]
        check(item["algorithm"] == "AEAD_AES_256_GCM" and item["original_type"] == "transaction")
        plain = AESGCM(self.aes).decrypt(item["nonce"].encode(), base64.b64decode(item["ciphertext"]),
                                        item.get("associated_data", "").encode())
        return self.parse(json.loads(plain))

    def query(self, row):
        status, obj = self.request("GET", f'/v3/pay/transactions/out-trade-no/{row["oid"]}?mchid={self.mch}')
        if status == 404 and obj.get("code") == "ORDER_NOT_EXIST":
            return "absent"
        check(status == 200 and obj["out_trade_no"] == row["oid"] and obj["mchid"] == self.mch)
        if obj["trade_state"] == "SUCCESS":
            return self.parse(obj)
        if obj["trade_state"] in {"CLOSED", "PAYERROR"}:
            return "closed"
        check(obj["trade_state"] in {"NOTPAY", "USERPAYING"})
        return "waiting"


def canonical(fields):
    return "&".join(f"{k}={v}" for k,v in sorted(fields.items()) if v != "").encode("utf-8")


class Alipay:
    def __init__(self, origin, env=os.environ):
        self.origin = https_origin(origin)
        self.appid, self.seller = env["ALI_APP_ID"], env["ALI_SELLER_ID"]
        check(self.appid.isdigit() and self.seller.isdigit())
        self.private, self.public = keys(env["ALI_PRIVATE_PEM"], env["ALI_PUBLIC_PEM"])
        self.wap = env.get("ALI_WAP") == "1"

    def payload(self, method, content, page=False):
        f = dict(app_id=self.appid, method=method, format="JSON", charset="utf-8", sign_type="RSA2",
                 timestamp=datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S"), version="1.0",
                 biz_content=json.dumps(content, ensure_ascii=False, separators=(",", ":")))
        if page:
            f.update(notify_url=self.origin+"/notify/alipay", return_url=self.origin+"/payment-return")
        f["sign"] = sign(self.private, canonical(f))
        return f

    def create(self, order):
        mobile = order["mobile"] and self.wap
        method = "alipay.trade.wap.pay" if mobile else "alipay.trade.page.pay"
        f = self.payload(method, dict(out_trade_no=order["oid"], subject=SUBJECT,
                    total_amount="%d.%02d" % divmod(order["fen"], 100),
                    product_code="QUICK_WAP_WAY" if mobile else "FAST_INSTANT_TRADE_PAY",
                    time_expire=datetime.fromtimestamp(order["deadline"], SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")), True)
        return {"form": f}

    def parse(self, f):
        check(f["trade_status"] in {"TRADE_SUCCESS", "TRADE_FINISHED"})
        return payment(f["out_trade_no"], f["trade_no"], money(f["total_amount"]), "alipay")

    def notice(self, headers, body):
        fields = parse_qsl(body.decode("utf-8"), strict_parsing=True, keep_blank_values=True,
                           max_num_fields=100, errors="strict")
        f = dict(fields)
        check(len(f) == len(fields) and f.pop("sign_type") == "RSA2")
        signature = f.pop("sign")
        verify(self.public, canonical(f), signature)
        check(f["app_id"] == self.appid and f["seller_id"] == self.seller
              and f.get("trans_currency", "CNY") == "CNY")
        if f["trade_status"] not in {"TRADE_SUCCESS", "TRADE_FINISHED"}:
            return None
        return self.parse(f)

    def query(self, row):
        f = self.payload("alipay.trade.query", {"out_trade_no": row["oid"]})
        r = httpx.post(ALI_URL+"?charset=utf-8", data=f, timeout=8, trust_env=False)
        r.raise_for_status()
        text = r.content.decode("utf-8")
        # Signature covers the exact serialized response object, not re-serialized JSON.
        m = re.match(r'\s*\{\s*"alipay_trade_query_response"\s*:\s*', text)
        check(m)
        obj, end = json.JSONDecoder().raw_decode(text, m.end())
        verify(self.public, text[m.end():end].encode(), json.loads(text)["sign"])
        if obj.get("sub_code") == "ACQ.TRADE_NOT_EXIST":
            return "absent"
        check(obj["code"] == "10000" and obj["out_trade_no"] == row["oid"])
        if obj["trade_status"] == "TRADE_CLOSED":
            return "closed"
        if obj["trade_status"] == "WAIT_BUYER_PAY":
            return "waiting"
        return self.parse(obj)
