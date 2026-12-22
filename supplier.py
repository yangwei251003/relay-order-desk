"""Contract for a contracted subscription supplier, not an OpenAI endpoint."""
import re
import time
from urllib.parse import urlsplit

import httpx

from payments import check, https_origin

CODE = r"PLUS-(?:[A-Z2-7]{4}-){5}[A-Z2-7]{4}"
REF = r"[A-Za-z0-9_-]{12,100}"


class Supplier:
    def __init__(self, env):
        self.origin = https_origin(env["SUPPLY_ORIGIN"])
        self.secret = env["SUPPLY_KEY"]
        check(len(self.secret) >= 32 and self.secret.isascii())
        self.authorize_url = self.origin + "/authorize/plus"

    def call(self, method, path, *, payload=None, key=None):
        headers = {"Authorization": "Bearer "+self.secret, "Accept": "application/json"}
        if key:
            headers["Idempotency-Key"] = key
        res = httpx.request(method, self.origin + path, json=payload, headers=headers,
                            follow_redirects=False, timeout=8, trust_env=False)
        check(res.status_code in (200, 201, 202))
        return res.json()

    def reserve(self, code, key):
        # Exchange only a supplier-issued, one-use reservation. No remote account secrets.
        check(re.fullmatch(CODE, code))
        info = self.call("POST", "/v1/reservations", payload={"code": code, "plan": "plus"}, key=key)
        check(info["plan"] == "plus" and info["eligible"] is True and info["email_verified"] is True)
        check(re.fullmatch(REF, info["reservation"]) and re.fullmatch(REF, info["subject"]))
        check(re.fullmatch(r"[A-Za-z0-9_.+-]{1,4}\*{2,10}[A-Za-z0-9_.+-]{0,4}@[A-Za-z0-9.-]{2,90}\.[A-Za-z]{2,24}",
                           info["masked_email"]))
        check(type(info["valid_until"]) is int and info["valid_until"] >= time.time()+1200)
        return info

    def deliver(self, row, submit):
        if submit:
            obj = self.call("POST", "/v1/orders", key=row["oid"], payload={
                "order_id": row["oid"], "reservation": row["reservation"], "plan": "plus", "months": 1})
        else:
            obj = self.call("GET", "/v1/orders/"+row["oid"])
        check(obj["order_id"] == row["oid"] and obj["reservation"] == row["reservation"]
              and obj["plan"] == "plus" and obj["months"] == 1)
        state = obj["state"]
        check(state in ("pending", "ready", "active", "rejected"))
        if state == "ready":
            url = obj["activation_url"]
            parsed = urlsplit(url)
            check(url.startswith(self.origin+"/activate/") and not parsed.query and not parsed.fragment
                  and re.fullmatch(r"/activate/[a-zA-Z0-9_-]{16,160}", parsed.path))
            check(obj.get("prepaid") is True)
            return state, {"url": url}
        if state == "active":
            check(type(obj["expires"]) is int and obj["expires"] > time.time())
            return state, {"expires": obj["expires"]}
        return state, {}
