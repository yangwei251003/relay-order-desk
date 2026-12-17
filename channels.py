"""Two in-process test suppliers. They never contact a production service."""
from hashlib import sha256
from secrets import token_hex
import hmac
import json

from calendar import monthrange
from datetime import datetime, timezone

PLANS={"go":("Go",800),"plus":("Plus",2000),"pro100":("Pro 100",10000),
       "pro200":("Pro 200",20000),"pro500":("Pro 500",50000)}
PRODUCTS = [
    {"id":"api","name":"API 预付余额","unit":"美元","values":[5,10,20,50,100],"price":100},
    *[{"id":k,"name":"ChatGPT "+v[0],"unit":"个月","values":[1],"price":v[1]} for k,v in PLANS.items()],
    {"id":"credit","name":"测试点数（旧）","unit":"点","values":[10,30,50],"price":10,"legacy":True},
    {"id":"seat","name":"Codex 订阅（旧）","unit":"天","values":[30,90,180],"price":5,"legacy":True},
]
PRICING={"asof":"2026-12-18","currency":"USD","models":[
    ["GPT-6.3 Astra",8,0.40,40],["GPT-6.2 Sol",2,0.10,10],["GPT-6 Luna",0.10,0.01,0.50]]}
PEOPLE={"person-a":"林风 · 个人 A","person-b":"晓雨 · 个人 B","person-c":"青叶 · 个人 C",
        "person-d":"安宁 · 个人 D","person-e":"晓川 · 个人 E"}
ORGS={"org-a":"松林工作室 · 组织 A","org-b":"云杉工作室 · 组织 B"}
TARGETS={"api":ORGS,"credit":ORGS,"seat":PEOPLE,**{k:PEOPLE for k in PLANS}}

def currency(sku):
    return "CNY" if sku in ("credit","seat") else "USD"

def advance(now, months):
    dt=datetime.fromtimestamp(now,timezone.utc)
    year,m=divmod(dt.year*12 + dt.month-1 + months,12)
    return dt.replace(year=year,month=m+1,day=min(dt.day,monthrange(year,m+1)[1])).timestamp()

SCHEMA="""
CREATE TABLE IF NOT EXISTS service_cases(
 oid TEXT PRIMARY KEY REFERENCES orders(id), state TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS routes(
 oid TEXT PRIMARY KEY REFERENCES orders(id), channel TEXT NOT NULL, item TEXT NOT NULL,
 quote INTEGER NOT NULL, body TEXT, signature TEXT, checked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS deliveries(
 oid TEXT PRIMARY KEY REFERENCES orders(id), issued REAL NOT NULL, viewed REAL);
CREATE TABLE IF NOT EXISTS batches(
 owner TEXT, nonce TEXT, ids TEXT, PRIMARY KEY(owner,nonce));
CREATE TABLE IF NOT EXISTS switches(
 channel TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1);
"""

def sign(secret,text):
    return hmac.new(secret,("sim-provider/v1/"+text).encode(),sha256).hexdigest()


class CreditProvider:
    name="API 服务商"
    ref="credits"
    prefix="ORG"

    def quote(self,sku,qty):
        return (f"LAB-USD-{qty}",qty*100) if sku=="api" else (f"LAB-POINTS-{qty}",qty*7)

    def payload(self,row,target):
        return dict(organization=target,amount=row["qty"],unit="USD" if row["sku"]=="api" else "points",credited=True)

    def apply(self,row,last,now):
        return ((last["balance"] if last else 0)+row["qty"],advance(now,12) if row["sku"]=="api" else None)


class PlanProvider:
    name="订阅渠道"
    ref="plans"
    prefix="SUB"

    def quote(self,sku,qty):
        return (f"LAB-{sku.upper()}-{qty}M",qty*PLANS[sku][1]) if sku in PLANS else (f"LAB-SEAT-{qty}D",qty*4)

    def payload(self,row,target):
        return dict(account=target,plan=row["sku"],duration=row["qty"],unit="month" if row["sku"] in PLANS else "day",active=True)

    def apply(self,row,last,now):
        start=max(now,last["expires"] if last else 0)
        return (None,advance(start,row["qty"]) if row["sku"] in PLANS else start+row["qty"]*86400)


CREDIT, PLAN=CreditProvider(),PlanProvider()
VENDORS={c.ref:c for c in (CREDIT,PLAN)}

def vendor(sku):
    return CREDIT if sku in {"api","credit"} else PLAN


def provision(db,row,flow,secret):
    # In the lab all local effects and the purchase key commit together.
    oid=row["id"]
    dest="wrong-subject" if row["mode"]=="mismatch" else flow["subject"]
    v=vendor(row["sku"])
    route=db.execute("SELECT * FROM routes WHERE oid=?", (oid,)).fetchone()
    if not route: # V0.2 in-flight checkout, no retroactive cost estimates
        db.execute("INSERT INTO upstream VALUES(?,?,?,?,?,?)",
                   (oid,row["sku"],row["qty"],"SIM-"+token_hex(6).upper(),
                    "rejected" if row["mode"]=="reject" else "issued",dest))
        return
    ref=v.prefix+"-"+token_hex(6).upper()
    outcome="rejected" if row["mode"]=="reject" else "issued"
    payload={"order":oid,"receipt":ref,"vendor":v.ref,"item":route["item"],"state":outcome,
             "cost":0 if outcome=="rejected" else route["quote"],
             "result":v.payload(row,dest) if outcome=="issued" else None}
    text=json.dumps(payload,sort_keys=True)
    stamp="invalid" if row["mode"]=="signature" else sign(secret,text)
    db.execute("INSERT INTO upstream VALUES(?,?,?,?,?,?)",(oid,row["sku"],row["qty"],ref,outcome,dest))
    db.execute("UPDATE routes SET body=?,signature=? WHERE oid=?", (text,stamp,oid))


def authentic(db,row,flow,po,secret):
    route=db.execute("SELECT * FROM routes WHERE oid=?",(row["id"],)).fetchone()
    if not route:
        return po["receipt"].startswith("SIM-")  # historical V0.2 response format only
    v=vendor(row["sku"])
    db.execute("UPDATE routes SET checked=checked+1 WHERE oid=?",(row["id"],))
    body=route["body"]
    if not body or not hmac.compare_digest(sign(secret,body),route["signature"] or ""):
        return False
    expected={"order":row["id"],"receipt":po["receipt"],"vendor":v.ref,"item":route["item"],
              "state":po["state"],"cost":0 if po["state"]=="rejected" else route["quote"],
              "result":v.payload(row,flow["subject"]) if po["state"]=="issued" else None}
    return route["channel"]==v.ref and body==json.dumps(expected,sort_keys=True)


def dashboard(db,owner):
    # Deliberately exclude buyer cookies, proof, verification codes and full provider payloads.
    records=db.execute("""SELECT o.id,o.sku,o.created,o.qty,o.cents,o.status,o.receipt,substr(o.owner,1,8) AS customer,
       (SELECT note FROM history WHERE oid=o.id ORDER BY seq DESC LIMIT 1) as latest,
       s.state as service,c.subject,c.supplier,c.funds,r.channel,r.item,r.quote,r.checked,
       g.applied,g.expires,g.balance,d.issued,d.viewed FROM routes r
       JOIN orders o ON o.id=r.oid JOIN checks c ON c.oid=o.id
       LEFT JOIN service_cases s ON s.oid=o.id LEFT JOIN grants g ON g.oid=o.id LEFT JOIN deliveries d ON d.oid=o.id
       WHERE o.sku NOT IN ('seat','credit') AND (? IS NULL OR o.owner=?) ORDER BY o.created DESC,o.rowid DESC""",(owner,owner))
    switches={r[0]:bool(r[1]) for r in db.execute("SELECT * FROM switches")}
    result=[]
    for r in records:
        result.append(dict(r,
            net=r["cents"] if r["funds"]=="captured" and r["status"]!="refunded" else 0,
            returned=r["cents"] if r["status"]=="refunded" else 0,
            captured=r["cents"] if r["funds"] in ("captured","refunded") else 0,
            held=r["cents"] if r["funds"]=="held" else 0,
            cost=r["quote"] if r["supplier"]=="confirmed" and r["status"]!="refunded" else 0,
            uncertain=r["quote"] if r["supplier"] in ("uncertain","pending") else 0))
    return {"scope":"all" if owner is None else "browser","rows":result,
            "routes":[dict(id=v.ref,name=v.name,enabled=switches.get(v.ref,True),
                           products=[dict(sku=p["id"],units=i,item=v.quote(p["id"],i)[0],
                                          cost=v.quote(p["id"],i)[1],cents=i*p["price"])
                                     for p in PRODUCTS if vendor(p["id"])==v and not p.get("legacy")
                                     for i in p["values"]]) for v in VENDORS.values()]}
