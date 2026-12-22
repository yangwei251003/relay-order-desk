"""Storefront and operator share this ledger. No fulfillment before payment."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time

from cryptography.fernet import Fernet

from payments import Alipay, Wechat, https_origin
from supplier import Supplier

PLANS = {"go":"Go", "plus":"Plus", "pro100":"Pro 100", "pro200":"Pro 200", "pro500":"Pro 500"}
STATES = {"creating":"生成付款单中", "waiting":"等待支付", "checking":"核对付款中",
          "expired":"付款单已关闭", "paid":"支付成功，等待交付", "issuing":"交付处理中",
          "ready":"待领取订阅", "active":"订阅已生效", "review":"待人工核对"}


class Reject(Exception):
    def __init__(self, message, status=409):
        self.status = status
        super().__init__(message)


def need(cond, msg, status=409):
    if not cond:
        raise Reject(msg, status)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def local_secret(folder, name, factory):
    path = folder / name
    if not path.exists():
        with path.open("xb") as f:
            f.write(factory())
        path.chmod(0o600)
    return path.read_bytes().strip()


class Store:
    def __init__(self, folder, env=None, clock=time.time):
        env = os.environ if env is None else env
        base = Path(folder)
        base.mkdir(exist_ok=True, parents=True)
        self.path = base / "subscriptions.sqlite3"
        self.clock = clock
        self.box = Fernet(local_secret(base, "receipts.key", Fernet.generate_key))
        self.channels = {}
        self.vendor = None
        self.origin = ""
        self.lock = threading.Lock()
        self.live = env.get("RELAY_OPEN") == "1"
        self.authorized = env.get("RELAY_AUTHORIZED") == "1"
        self.support = env.get("RELAY_CONTACT", "").strip()[:100]
        self.issues = {}
        for name, init in (
            ("origin", lambda: https_origin(env["PUBLIC_ORIGIN"])),
            ("supplier", lambda: Supplier(env)),
            ("wechat", lambda: Wechat(self.origin, env)),
            ("alipay", lambda: Alipay(self.origin, env))
        ):
            try:
                obj = init()
                if name == "origin":
                    self.origin = obj
                elif name == "supplier":
                    self.vendor = obj
                else:
                    self.channels[name] = obj
            except Exception as err:
                self.issues[name] = "缺少 "+str(err.args[0]) if isinstance(err, KeyError) else "请检查配置或证书"
        with self.db(True) as con:
            con.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY, revision INTEGER, paused INTEGER, prices TEXT);
            CREATE TABLE IF NOT EXISTS edits(seq INTEGER PRIMARY KEY, stamp INTEGER, revision INTEGER, snapshot TEXT);
            CREATE TABLE IF NOT EXISTS reservations(
              ref TEXT PRIMARY KEY, owner TEXT NOT NULL, target TEXT NOT NULL, masked TEXT NOT NULL,
              ticket TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL, valid_until INTEGER NOT NULL, revision INTEGER);
            CREATE TABLE IF NOT EXISTS sales(
              oid TEXT PRIMARY KEY, owner TEXT NOT NULL, target TEXT NOT NULL, masked TEXT NOT NULL,
              ref TEXT UNIQUE NOT NULL REFERENCES reservations(ref), fen INTEGER NOT NULL CHECK(fen>0),
              channel TEXT NOT NULL, mobile INTEGER, created INTEGER, deadline INTEGER, status TEXT NOT NULL,
              pay_data BLOB, transaction_id TEXT UNIQUE, paid INTEGER, delivery BLOB, due INTEGER,
              note TEXT DEFAULT '', attempts INTEGER DEFAULT 0);
            CREATE INDEX IF NOT EXISTS ix_owner ON sales(owner,created DESC);
            CREATE INDEX IF NOT EXISTS ix_due ON sales(due);
            CREATE INDEX IF NOT EXISTS ix_target ON sales(target,status);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, oid TEXT, stamp INTEGER, kind TEXT);
            """)
            con.execute("INSERT OR IGNORE INTO config VALUES(1,1,0,?)", (json.dumps(dict.fromkeys(PLANS)),))

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, timeout=6)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def now(self):
        return int(self.clock())

    def pack(self, obj):
        return self.box.encrypt(json.dumps(obj).encode())

    def unpack(self, raw):
        return json.loads(self.box.decrypt(raw))

    def config(self, db):
        r = db.execute("SELECT * FROM config WHERE id=1").fetchone()
        prices = json.loads(r["prices"])
        ready = bool(self.live and self.authorized and self.origin and self.support and self.vendor
                     and self.channels and prices["plus"] and not r["paused"])
        return {"revision": r["revision"], "paused": bool(r["paused"]), "prices": prices, "open": ready,
                "methods": list(self.channels) if ready else [], "contact": self.support,
                "authorize": self.vendor.authorize_url if ready else None,
                "wap": bool(ready and getattr(self.channels.get("alipay"), "wap", False))}

    def catalog(self):
        with self.db() as db:
            return self.config(db)

    def update(self, revision, prices, paused):
        need(set(prices)==set(PLANS) and all(
             v is None or (type(v) is int and 1 <= v <= 9999999) for v in prices.values()),
             "售价应在 0.01 至 99999.99 元之间，也可以留空", 422)
        with self.db(True) as db:
            changed = db.execute("""UPDATE config SET prices=?,paused=?,revision=revision+1
                                   WHERE id=1 AND revision=?""",(json.dumps(prices), int(paused), revision))
            need(changed.rowcount, "价格已被更新，请重新载入后编辑")
            db.execute("INSERT INTO edits(stamp,revision,snapshot) VALUES(?,?,?)",
                       (self.now(),revision+1,json.dumps({"prices":prices,"paused":paused})))
            return self.config(db)

    def summary(self, search="", state="", before=None, *, inbox=None, person="", unread=False):
        need(not state or state in STATES,"无效订单状态",400)
        with self.db() as db:
            c = self.config(db)
            condition = """AND oid IN (SELECT n.ref FROM desk_notices n LEFT JOIN desk_reads r
                    ON n.id=r.notice AND r.person=? WHERE n.area='orders' AND r.notice IS NULL)""" if unread else ""
            args = (search.upper(),state,state,before,before) + ((person,) if unread else ())
            orders = [dict(x) for x in db.execute("""SELECT rowid seq,oid,masked,fen,channel,created,status,paid,note
                FROM sales WHERE instr(oid,?)>0 AND (?='' OR status=?) AND (? IS NULL OR rowid<?)
                """ + condition + " ORDER BY rowid DESC LIMIT 31", args)]
            if inbox:
                inbox.label(db, person, "orders", orders, "oid")
            stats = db.execute("""SELECT count(*) total, coalesce(sum(CASE WHEN paid IS NOT NULL THEN fen END),0) revenue,
                    count(CASE WHEN status='review' THEN 1 END) attention FROM sales""").fetchone()
            return {"catalog":c,"orders":orders[:30],"next":orders[29]["seq"] if len(orders)>30 else None,
                    "stats":dict(stats), "states":STATES,
                    "issues":self.issues, "authorized":self.authorized, "live":self.live,
                    "lastEdit": db.execute("SELECT max(stamp) FROM edits").fetchone()[0]}

    def reserve(self, owner, code, revision):
        c = self.catalog()
        need(c["open"], "订阅暂未开放", 503)
        need(revision == c["revision"], "价格已更新，请刷新页面")
        # Never persist the one-use code or a personal login token.
        try:
            info = self.vendor.reserve(code, digest(owner+":"+code+":"+str(revision)))
        except Exception:
            raise Reject("授权码无效、已过期或当前账号不符合条件，请重新授权", 422)
        with self.db(True) as db:
            latest = self.config(db)
            need(latest["open"] and latest["revision"]==revision, "商品信息已变化，请重新确认")
            ref, target = secrets.token_hex(16), digest(info["subject"])
            expiry = min(self.now()+300, info["valid_until"]-900)
            need(expiry > self.now(), "授权即将过期，请重新获取")
            ticket = info["reservation"]
            old = db.execute("SELECT * FROM reservations WHERE ticket=?", (ticket,)).fetchone()
            if old:
                need(old["owner"]==owner and old["target"]==target and old["revision"]==revision
                     and old["expires"]>self.now(), "请使用新的授权码")
                ref,expiry = old["ref"], old["expires"]
            else:
                db.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?)",
                           (ref,owner,target,info["masked_email"],ticket,expiry,info["valid_until"],revision))
            return {"ref":ref, "email":info["masked_email"], "until":expiry, "fen":c["prices"]["plus"]}

    def log(self, db, oid, kind):
        db.execute("INSERT INTO events(oid,stamp,kind) VALUES(?,?,?)",(oid,self.now(),kind))

    def move(self, db, oid, status, delay=None, note=""):
        db.execute("UPDATE sales SET status=?,due=?,note=? WHERE oid=?",
                   (status,None if delay is None else self.now()+delay,note,oid))
        self.log(db,oid,status)

    def checkout(self, owner, ref, revision, fen, method, confirmed, mobile):
        need(confirmed is True, "请先确认接收账号", 400)
        with self.db(True) as db:
            c = self.config(db)
            r = db.execute("SELECT * FROM reservations WHERE ref=? AND owner=?", (ref,owner)).fetchone()
            need(r, "请重新核验账号", 403)
            old = db.execute("SELECT * FROM sales WHERE ref=?", (ref,)).fetchone()
            if old:
                need(old["channel"]==method and old["fen"]==fen, "同一笔订单不能切换支付方式或修改金额")
                return self.public(old)
            need(c["open"] and method in c["methods"], "暂时无法使用该支付方式", 503)
            need(c["revision"]==revision==r["revision"] and fen==c["prices"]["plus"], "价格已更新，请重新确认")
            need(r["expires"]>self.now() and r["valid_until"]>self.now()+800, "授权已过期，请重新核验")
            need(not db.execute("""SELECT 1 FROM sales WHERE (owner=? OR target=?)
                   AND status NOT IN ('expired','active')""",(owner,r["target"])).fetchone(),
                 "有待处理的原单，请勿重复付款")
            active = db.execute("SELECT delivery FROM sales WHERE target=? AND status='active'",(r["target"],))
            need(not any(self.unpack(x["delivery"])["expires"]>self.now() for x in active), "账号已有生效订阅")
            oid = "SD"+secrets.token_hex(12).upper()
            now = self.now()
            db.execute("""INSERT INTO sales(oid,owner,target,masked,ref,fen,channel,mobile,created,deadline,status,due)
                  VALUES(?,?,?,?,?,?,?,?,?,?,'creating',?)""",
                       (oid,owner,r["target"],r["masked"],ref,fen,method,int(mobile),now,now+600,now+25))
            self.log(db,oid,"creating")
            row = db.execute("SELECT * FROM sales WHERE oid=?", (oid,)).fetchone()
        try:
            payload = self.pack(self.channels[method].create(row))
        except Exception:
            payload = None
        with self.db(True) as db:
            if db.execute("UPDATE sales SET pay_data=? WHERE oid=? AND status='creating'",(payload,oid)).rowcount:
                self.move(db,oid,"waiting" if payload else "checking",12)
            return self.public(db.execute("SELECT * FROM sales WHERE oid=?",(oid,)).fetchone())

    def public(self, r):
        info = {k:r[k] for k in ("oid","status","channel","fen","deadline","masked","paid")}
        info["label"] = STATES[r["status"]]
        if r["status"]=="waiting" and r["deadline"]>self.now() and r["pay_data"]:
            info.update(self.unpack(r["pay_data"]))
        if r["status"] in ("ready","active") and r["delivery"]:
            info.update(self.unpack(r["delivery"]))
        return info

    def current(self, owner):
        with self.db() as db:
            r = db.execute("SELECT * FROM sales WHERE owner=? ORDER BY created DESC,rowid DESC LIMIT 1",(owner,)).fetchone()
            return self.public(r) if r else None

    def accept(self, oid, tx, fen, channel):
        # Both active queries and callbacks converge here, under a write lock.
        with self.db(True) as db:
            r = db.execute("SELECT * FROM sales WHERE oid=?", (oid,)).fetchone()
            need(r and r["fen"]==fen and r["channel"]==channel,"支付记录不符",400)
            tid = channel+":"+tx
            if r["paid"] is not None:
                need(r["transaction_id"]==tid,"交易号冲突")
                return
            need(not db.execute("SELECT 1 FROM sales WHERE transaction_id=?", (tid,)).fetchone(),"交易号已占用")
            db.execute("UPDATE sales SET paid=?,transaction_id=?,pay_data=NULL,attempts=0 WHERE oid=?",
                       (self.now(),tid,oid))
            if r["status"] in ("expired","review") or self.now()>r["deadline"]+60:
                self.move(db,oid,"review",note="到账时间异常，请核对原支付与退款状态")
            else:
                self.move(db,oid,"paid",0)

    def tick(self):
        now = self.now()
        with self.db(True) as db:
            r = db.execute("""SELECT s.*,v.ticket reservation,v.valid_until FROM sales s
               JOIN reservations v ON s.ref=v.ref WHERE due<=? ORDER BY due LIMIT 1""",(now,)).fetchone()
            if not r:
                return False
            state,oid = r["status"],r["oid"]
            if state=="paid":
                if not self.vendor or not self.authorized or r["valid_until"]<=now:
                    self.move(db,oid,"review",note="已付款，授权或预留失效，核实后处理退款")
                    return True
                # Commit before the first external POST. Crash recovery only queries the same order.
                self.move(db,oid,"issuing",45)
            db.execute("UPDATE sales SET due=?,attempts=attempts+1 WHERE oid=?", (now+45,oid))
        if state in ("creating","waiting","checking"):
            try:
                result = self.channels[r["channel"]].query(r)
                if isinstance(result,dict):
                    need(result["oid"]==oid, "支付单号不符")
                    self.accept(**result)
                    return True
            except Exception:
                result = "unknown"
            with self.db(True) as db:
                if db.execute("SELECT status FROM sales WHERE oid=?",(oid,)).fetchone()[0]!=state:
                    return True
                if result=="closed" or (result=="absent" and self.now()>r["deadline"]+60):
                    self.move(db,oid,"expired")
                elif self.now()>r["deadline"]+600:
                    self.move(db,oid,"review",note="付款状态不确定，需查商户原单，禁止重复下单")
                else:
                    next_state = "waiting" if r["pay_data"] and self.now()<r["deadline"] else "checking"
                    db.execute("UPDATE sales SET status=?,due=? WHERE oid=?", (next_state,self.now()+20,oid))
            return True
        try:
            result,data = self.vendor.deliver(r, submit=state=="paid")
        except Exception:
            result,data = "unknown",{}
        with self.db(True) as db:
            status=db.execute("SELECT status FROM sales WHERE oid=?",(oid,)).fetchone()[0]
            if status not in {"issuing","ready"}:
                return True
            if result=="active":
                db.execute("UPDATE sales SET delivery=? WHERE oid=?", (self.pack(data),oid))
                self.move(db,oid,"active")
            elif result=="rejected" or self.now()-r["paid"]>(86400 if status=="ready" else 600):
                self.move(db,oid,"review",note="已付款，请核对交付原单并安排售后，禁止二次采购")
            elif result=="ready":
                db.execute("UPDATE sales SET delivery=? WHERE oid=?", (self.pack(data),oid))
                if status!="ready":
                    self.move(db,oid,"ready",20)
                else:
                    db.execute("UPDATE sales SET due=? WHERE oid=?", (self.now()+60,oid))
            else:
                db.execute("UPDATE sales SET due=? WHERE oid=?", (self.now()+min(60,5+5*r["attempts"]),oid))
        return True
