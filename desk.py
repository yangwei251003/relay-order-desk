"""Local-only fulfillment lab. All identifiers and monetary events are simulated."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from secrets import token_bytes, token_hex
import hmac
import json
import sqlite3
import time
from threading import local

import channels
from channels import PRODUCTS,TARGETS,vendor
MODES = {"normal", "timeout", "reject","mismatch","ineligible","revoked","capturefail","signature","declined"}
STATUS = {"voided":"已撤销","waived":"已记损","requested":"待审退款","binding":"待核验","verified":"待确认","held":"已预授权","blocked":"预检未通过",
          "released":"已解冻","expired":"已过期","settling":"到账待收款","collection":"收款异常","pending": "待付款", "paid": "已付款", "buying": "采购中", "unknown": "查单中",
          "refunding": "退款中", "ready": "待领取", "claimed": "已领取",
          "refunded": "已退款", "cancelled": "已取消", "review": "需复核", "applied":"已到账"}


class Problem(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def require(ok, message="订单状态不允许此操作", status=409):
    if not ok:
        raise Problem(message, status)


def sha(s):
    return sha256(s.encode()).hexdigest()


def mac(key, text):
    return hmac.new(key, text.encode(), sha256).hexdigest()


class Desk:
    def __init__(self, path, clock=time.time):
        self.context=local()
        self.path, self.now = Path(path), clock
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with self.tx() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, secret BLOB);
                CREATE TABLE IF NOT EXISTS orders(
                  id TEXT PRIMARY KEY, owner TEXT NOT NULL, nonce TEXT NOT NULL, sku TEXT NOT NULL,
                  qty INTEGER NOT NULL, cents INTEGER NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
                  created REAL NOT NULL, due REAL, payment TEXT UNIQUE, receipt TEXT UNIQUE, refund TEXT UNIQUE,
                  target TEXT NOT NULL,
                  UNIQUE(owner,nonce));
                CREATE INDEX IF NOT EXISTS idx_orders_due ON orders(due);
                CREATE INDEX IF NOT EXISTS idx_orders_owner ON orders(owner,created DESC);
                CREATE TABLE IF NOT EXISTS checks(
                  oid TEXT PRIMARY KEY REFERENCES orders(id), subject TEXT, proof TEXT, until REAL NOT NULL,
                  consent INTEGER NOT NULL DEFAULT 0, funds TEXT NOT NULL DEFAULT 'none', hold_until REAL,
                  supplier TEXT NOT NULL DEFAULT 'none');
                CREATE TABLE IF NOT EXISTS notices(id TEXT PRIMARY KEY, fingerprint TEXT, oid TEXT REFERENCES orders(id));
                CREATE TABLE IF NOT EXISTS upstream(oid TEXT PRIMARY KEY REFERENCES orders(id),
                  sku TEXT, qty INTEGER, receipt TEXT UNIQUE, state TEXT, target TEXT);
                CREATE TABLE IF NOT EXISTS grants(oid TEXT PRIMARY KEY REFERENCES orders(id), owner TEXT,
                  target TEXT, sku TEXT, qty INTEGER, applied REAL, balance INTEGER, expires REAL);
                CREATE TABLE IF NOT EXISTS history(seq INTEGER PRIMARY KEY, oid TEXT REFERENCES orders(id),
                  timestamp REAL, status TEXT, note TEXT);
                CREATE INDEX IF NOT EXISTS idx_history ON history(oid,seq);
            """)
            db.executescript(channels.SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO settings VALUES(1,?)", (token_bytes(32),))
            self._secret = db.execute("SELECT secret FROM settings WHERE id=1").fetchone()[0]

    @contextmanager
    def tx(self, write=True):
        if getattr(self.context,"db",None) is not None:
            yield self.context.db
            return
        db = sqlite3.connect(self.path, timeout=6)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self.context.db=db
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            self.context.db=None
            db.close()

    def _log(self, db, oid, status, note):
        db.execute("INSERT INTO history(oid,timestamp,status,note) VALUES(?,?,?,?)",
                   (oid, self.now(), status, note))

    def _move(self, db, oid, status, note, delay=None):
        due = None if delay is None else self.now() + delay
        db.execute("UPDATE orders SET status=?,due=? WHERE id=?", (status, due, oid))
        self._log(db, oid, status, note)

    @staticmethod
    def _owned(db, oid, owner):
        row = db.execute("SELECT * FROM orders WHERE id=? AND owner=?", (oid, owner)).fetchone()
        require(row, "找不到该订单或没有访问权限", 404)
        return row

    def start(self, owner, nonce, sku, qty, mode, target="voucher"):
        product = next((p for p in PRODUCTS if p["id"] == sku), None)
        require(owner and product and type(qty) is int and qty in product["values"] and mode in MODES,
                "商品或规格无效", 400)
        require(target=="voucher" or target in TARGETS[sku], "测试对象与商品类型不符",400)
        with self.tx() as db:
            old = db.execute("SELECT * FROM orders WHERE owner=? AND nonce=?", (owner, nonce)).fetchone()
            if old:
                require((old["sku"], old["qty"], old["mode"],old["target"]) == (sku, qty, mode,target), "重复请求的商品不一致")
                return old["id"]
            require(self.enabled(db,sku),"该测试渠道已暂停，请稍后再试",503)
            oid = "RD" + token_hex(6).upper()
            db.execute("""INSERT INTO orders(id,owner,nonce,sku,qty,cents,mode,status,created,target)
                          VALUES(?,?,?,?,?,?,?,'binding',?,?)""",
                       (oid, owner, nonce, sku, qty, product["price"] * qty, mode, self.now(),target))
            db.execute("INSERT INTO checks(oid,until) VALUES(?,?)", (oid,self.now()+600))
            channel=vendor(sku)
            item,cost=channel.quote(sku,qty)
            db.execute("INSERT INTO routes(oid,channel,item,quote) VALUES(?,?,?,?)",(oid,channel.ref,item,cost))
            self._move(db,oid,"binding","已锁定商品规格。请先模拟授权并核对目标，暂不发生交易。",600)
            return oid

    @staticmethod
    def enabled(db,sku):
        row=db.execute("SELECT enabled FROM switches WHERE channel=?",(vendor(sku).ref,)).fetchone()
        return row is None or bool(row[0])

    def conflict(self,db,r,subject):
        if r["sku"]=="api":
            return bool(db.execute("""SELECT 1 FROM orders o JOIN checks c ON o.id=c.oid
               WHERE o.owner=? AND c.subject=? AND o.id<>? AND o.sku='api'
               AND (o.status IN ('unknown','review','collection') OR
                    (o.qty=? AND o.status IN ('held','buying','settling'))) LIMIT 1""",
               (r["owner"],subject,r["id"],r["qty"])).fetchone())
        if r["sku"] not in channels.PLANS:
            return False
        # Don't allow two incompatible plans on the same test account.
        return bool(db.execute("""SELECT 1 FROM orders o JOIN checks c ON o.id=c.oid
             LEFT JOIN grants g ON o.id=g.oid WHERE o.owner=? AND c.subject=? AND o.id<>?
             AND o.sku NOT IN ('credit','seat','api') AND o.status!='refunded' AND
             (g.expires>? OR o.status IN ('held','buying','unknown','review','settling','requested')) LIMIT 1""",
             (r["owner"],subject,r["id"],self.now())).fetchone())

    def _proof(self, r, flow):
        # Private simulated provider check. A real provider must authenticate the buyer itself.
        data = [r[k] for k in ("owner","id","sku","qty","cents","target","mode")]
        data.extend([flow["subject"], flow["until"]])
        return mac(self._secret, "scope/" + json.dumps(data))

    def _entry(self, row):
        return "ENTRY-" + mac(self._secret, "entry/" + row["owner"] + row["id"])[:16].upper()

    @staticmethod
    def _flow(db, oid):
        return db.execute("SELECT * FROM checks WHERE oid=?", (oid,)).fetchone()

    def verify(self, owner, oid, subject, entry=""):
        with self.tx() as db:
            r = self._owned(db,oid,owner)
            f = self._flow(db,oid)
            require(f and r["status"]=="binding", "此订单不在绑定阶段")
            require(self.now() < f["until"], "确认入口已过期，请重新下单")
            require(subject in TARGETS[r["sku"]], "对象类型错误，请确认个人账号或组织",400)
            if r["target"] == "voucher":
                require(entry.isascii() and hmac.compare_digest(self._entry(r),entry), "本单确认码不匹配")
            else:
                require(subject == r["target"], "授权对象和原订单不符，未预授权、未采购。请重选或取消。")
            if not self.enabled(db,r["sku"]):
                self._move(db,oid,"blocked","测试渠道已暂停，未冻结、未采购。")
                return
            if self.conflict(db,r,subject):
                self._move(db,oid,"blocked","当前对象有待处理的订单或生效订阅，请先核对原单。未发起付款。")
                return
            if r["mode"] == "ineligible":
                self._move(db,oid,"blocked","模拟服务商判定该对象无资格。未冻结、未采购。")
                return
            db.execute("UPDATE checks SET subject=? WHERE oid=?", (subject,oid))
            f = self._flow(db,oid)
            db.execute("UPDATE checks SET proof=? WHERE oid=?", (self._proof(r,f),oid))
            self._move(db,oid,"verified","模拟服务商已校验对象和资格，等待买家确认。",f["until"]-self.now())

    def _valid(self, r, f):
        return bool(f and f["subject"] in TARGETS[r["sku"]] and
                    r["target"] in ("voucher", f["subject"]) and self.now()<f["until"]
                    and hmac.compare_digest(self._proof(r,f),f["proof"] or ""))

    def _signature(self, timestamp, raw):
        return hmac.new(self._secret, b"lab-hold/v2/" + str(timestamp).encode() + b"." + raw, sha256).hexdigest()

    def _fixture(self, row, event=None):
        body = dict(merchant="relay-local", oid=row["id"], payment="HOLD-" + row["id"],
                    status="authorized", cents=row["cents"], currency=channels.currency(row["sku"]), event=event or "EV-" + row["id"])
        raw = json.dumps(body, separators=(",", ":")).encode()
        ts = int(self.now())
        return raw, ts, self._signature(ts, raw)

    def pay(self, owner, oid, proof, subject, cents, accepted):
        with self.tx() as db:
            row = self._owned(db, oid, owner)
            f = self._flow(db,oid)
            require(f and accepted is True and subject==f["subject"] and cents==row["cents"]
                    and proof.isascii() and proof and hmac.compare_digest(f["proof"] or "",proof),
                    "确认信息不一致，请重新核对目标和金额")
            if row["payment"]:
                return "duplicate"
            require(row["status"]=="verified" and self._valid(row,f),"目标未核验或已过期")
            require(self.enabled(db,row["sku"]) and not self.conflict(db,row,subject),
                    "渠道已暂停或已有冲突订单，未冻结、未采购")
            # Persist buyer consent before the simulated provider can send its signed hold event.
            db.execute("UPDATE checks SET consent=1 WHERE oid=?", (oid,))
            if row["mode"]=="declined":
                self._move(db,oid,"blocked","模拟付款预授权被拒。没有冻结或采购。")
                return "declined"
            return self.payment_notice(*self._fixture(row))

    def payment_notice(self, raw, timestamp, signature):
        require(type(timestamp) is int and abs(timestamp - self.now()) <= 300 and signature.isascii()
                and hmac.compare_digest(self._signature(timestamp, raw), signature), "通知签名或时间无效", 403)
        try:
            obj = json.loads(raw)
        except ValueError:
            raise Problem("通知格式错误", 400)
        fields = {"merchant","oid","payment","status","cents","currency","event"}
        require(type(obj) is dict and set(obj) == fields and type(obj["cents"]) is int
                and all(isinstance(obj[k],str) and 1 <= len(obj[k]) <= 100 for k in fields-{"cents"})
                and (obj["merchant"],obj["status"]) == ("relay-local","authorized"),
                "交易身份、状态或币种错误", 400)
        oid, ref = obj["oid"], obj["payment"]
        fingerprint = sha(json.dumps(obj, sort_keys=True))
        with self.tx() as db:
            r = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            require(r and obj["currency"]==channels.currency(r["sku"]) and r["cents"] == obj["cents"], "交易与订单不符")
            seen = db.execute("SELECT fingerprint FROM notices WHERE id=?", (obj["event"],)).fetchone()
            if seen:
                require(seen[0] == fingerprint, "通知编号冲突")
                return "duplicate"
            require(r["payment"] in (None,ref) and not db.execute(
                "SELECT 1 FROM orders WHERE payment=? AND id<>?", (ref,oid)).fetchone(), "交易号冲突")
            db.execute("INSERT INTO notices VALUES(?,?,?)", (obj["event"],fingerprint,oid))
            if r["payment"]:
                return "duplicate"
            require(self._flow(db,oid), "旧订单不能进入新支付流程")
            db.execute("UPDATE orders SET payment=? WHERE id=?", (ref,oid))
            f = self._flow(db,oid)
            if (r["status"]!="verified" or not f["consent"] or not self._valid(r,f)
                or not self.enabled(db,r["sku"]) or self.conflict(db,r,f["subject"])):
                self._release(db, oid, "授权已失效或订单未确认，已释放模拟冻结，未采购。")
            else:
                db.execute("UPDATE checks SET funds='held',hold_until=? WHERE oid=?", (self.now()+120,oid))
                self._move(db,oid,"held","已模拟冻结，尚未扣款。采购前可以取消。",6)
            return "accepted"

    def _release(self,db,oid,note):
        db.execute("UPDATE checks SET funds='released' WHERE oid=? AND funds!='captured'",(oid,))
        self._move(db,oid,"released",note)

    def tick(self):
        with self.tx() as db:
            rows = db.execute("SELECT * FROM orders WHERE due<=? ORDER BY due LIMIT 24",
                              (self.now(),)).fetchall()
            for r in rows:
                oid, state = r["id"], r["status"]
                f = self._flow(db,oid)
                if state=="refunding" and not f:
                    db.execute("UPDATE upstream SET state='void' WHERE oid=? AND state='issued'", (oid,))
                    db.execute("UPDATE orders SET refund=? WHERE id=?", ("RF-"+oid, oid))
                    self._move(db,oid,"refunded","旧版测试款已退回。")
                elif not f:
                    self._move(db,oid,"review","旧版未结订单单独保留，禁止自动采购。")
                elif state in ("binding","verified"):
                    self._move(db,oid,"expired","未在有效期内完成确认。无采购、无扣款。")
                elif state=="held":
                    if not self.enabled(db,r["sku"]) or self.conflict(db,r,f["subject"]):
                        self._release(db,oid,"渠道暂停或套餐冲突，已解除冻结，没有采购。")
                        continue
                    if not self._valid(r,f) or not f["consent"] or f["funds"]!="held" or f["hold_until"]<=self.now()+15 or r["mode"]=="revoked":
                        self._release(db,oid,"采购前复查未通过，已释放模拟冻结，未采购。")
                        continue
                    db.execute("UPDATE checks SET supplier='pending' WHERE oid=?", (oid,))
                    self._move(db, oid, "buying", "已向"+vendor(r["sku"]).name+"提交唯一模拟采购单。", 1)
                    channels.provision(db,r,f,self._secret)
                elif state=="buying" and r["mode"]=="timeout":
                    self._move(db,oid,"unknown","响应超时，只查询原采购单，不再购买。",2)
                elif state in ("buying","unknown"):
                    self._reconcile(db,r,f)
                elif state=="settling":
                    grant=db.execute("SELECT * FROM grants WHERE oid=?", (oid,)).fetchone()
                    if (not grant or grant["target"]!=f["subject"] or grant["qty"]!=r["qty"]
                        or grant["sku"]!=r["sku"] or grant["owner"]!=r["owner"] or f["supplier"]!="confirmed"
                        or not hmac.compare_digest(self._proof(r,f),f["proof"] or "")
                        or not db.execute("SELECT 1 FROM upstream WHERE oid=? AND receipt=? AND state=\'issued\'",(oid,r["receipt"])).fetchone()
                        or not r["receipt"] or f["funds"]!="held" or f["hold_until"]<=self.now()
                        or r["mode"]=="capturefail"):
                        db.execute("UPDATE checks SET funds='failed' WHERE oid=?",(oid,))
                        self._move(db,oid,"collection","模拟权益已交付，但收款未成功。商家有垫资风险，禁止再次采购。")
                    else:
                        db.execute("UPDATE checks SET funds='captured' WHERE oid=?",(oid,))
                        self._move(db,oid,"applied","已核实模拟到账，完成本单唯一一次模拟扣款。")
                elif state=="review":
                    db.execute("UPDATE checks SET funds='released' WHERE oid=? AND funds='held'",(oid,))
                    self._move(db,oid,"review","预授权到期已释放。供应商结果仍需核实，不再自动处理。")
            return len(rows)

    def _reconcile(self,db,r,f):
        oid = r["id"]
        po = db.execute("SELECT * FROM upstream WHERE oid=?", (oid,)).fetchone()
        if (not po or po["sku"]!=r["sku"] or po["qty"]!=r["qty"] or not po["receipt"]
            or po["target"]!=f["subject"] or po["state"] not in ("issued","rejected")
            or not channels.authentic(db,r,f,po,self._secret)
            or not hmac.compare_digest(self._proof(r,f),f["proof"] or "")):
            db.execute("UPDATE checks SET supplier='uncertain' WHERE oid=?",(oid,))
            self._move(db,oid,"review","回执不符。未确认扣款，上游支出未知，须人工核对。",max(0,f["hold_until"]-self.now()))
        elif po["state"]=="rejected":
            db.execute("UPDATE checks SET supplier='declined' WHERE oid=?",(oid,))
            self._release(db,oid,"模拟供货方拒单。冻结已释放，未扣款。")
        else:
            db.execute("UPDATE orders SET receipt=? WHERE id=?", (po["receipt"],oid))
            db.execute("UPDATE checks SET supplier='confirmed' WHERE oid=?",(oid,))
            self._apply(db,r,f["subject"])
            self._move(db,oid,"settling","已验证模拟签名和"+("组织额度" if vendor(r["sku"])==channels.CREDIT else "账号套餐及期限")+"，准备收款。",0.8)

    def _apply(self, db, row, target):
        now = self.now()
        last = db.execute("""SELECT * FROM grants WHERE owner=? AND target=? AND sku=?
                           ORDER BY rowid DESC LIMIT 1""",(row["owner"],target,row["sku"])).fetchone()
        if row["sku"]=="api":
            last={"balance":self.api_balance(db,row["owner"],target)}
        elif row["sku"] in channels.PLANS:
            last=None
        balance,expiry=vendor(row["sku"]).apply(row,last,now)
        db.execute("INSERT INTO grants VALUES(?,?,?,?,?,?,?,?)",
                   (row["id"],row["owner"],target,row["sku"],row["qty"],now,balance,expiry))

        db.execute("INSERT INTO deliveries(oid,issued) VALUES(?,?)",(row["id"],now))

    def api_balance(self,db,owner,target):
        return db.execute("""SELECT coalesce(sum(g.qty),0) FROM grants g JOIN orders o ON g.oid=o.id
             WHERE g.owner=? AND g.target=? AND g.sku='api' AND o.status!='refunded' AND g.expires>?""",
             (owner,target,self.now())).fetchone()[0]

    def service(self,oid,action,owner=None):
        with self.tx() as db:
            r=db.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone()
            require(r and (owner is None or owner==r["owner"]) and channels.currency(r["sku"])=="USD",
                    "找不到对应的新订单",404)
            require((action=="request")== (owner is not None),"仅限对应角色操作",403)
            case=db.execute("SELECT state FROM service_cases WHERE oid=?",(oid,)).fetchone()
            if case and case[0]==action:
                return {"ok":True,"repeat":True}
            expected={"request":"applied","approve":"requested","deny":"requested",
                      "void":"review","waive":"collection"}
            require(expected.get(action)==r["status"],"订单状态已改变，请刷新后核对")
            if action=="request":
                require(not case,"每单只支持一次模拟申请")
                grant=db.execute("SELECT * FROM grants WHERE oid=?",(oid,)).fetchone()
                require(grant and grant["expires"]>self.now(),"该权益已过期")
                self._move(db,oid,"requested","已提交整单模拟退款，等待商家审核。核准前保留原入账。")
            elif action=="approve":
                require(db.execute("SELECT 1 FROM grants WHERE oid=?",(oid,)).fetchone())
                # The simulator has no consumption. Undo both sides of the *same* local transaction.
                require(db.execute("UPDATE upstream SET state='reversed' WHERE oid=? AND state='issued'",(oid,)).rowcount)
                db.execute("UPDATE orders SET refund=? WHERE id=?",("RF-"+oid,oid))
                db.execute("UPDATE checks SET funds='refunded',supplier='reversed' WHERE oid=?",(oid,))
                self._move(db,oid,"refunded","模拟上游已撤回本单权益，退还采购款。已原路全额模拟退款。")
            elif action=="deny":
                self._move(db,oid,"applied","模拟退款审核未通过。保留原交付与扣款，不重复发货。")
            elif action=="void":
                require(not db.execute("SELECT 1 FROM grants WHERE oid=?",(oid,)).fetchone())
                require(db.execute("UPDATE upstream SET state='void' WHERE oid=? AND state='issued'",(oid,)).rowcount,
                        "没有可撤销的原始测试采购单")
                db.execute("UPDATE checks SET funds='released',supplier='void' WHERE oid=?",(oid,))
                self._move(db,oid,"voided","已模拟取得上游撤销确认。确认支出为零，解除冻结。")
            else:
                require(db.execute("SELECT 1 FROM grants WHERE oid=?",(oid,)).fetchone())
                self._move(db,oid,"waived","商家模拟记损，保留交付和采购成本。买家不再扣款。")
            db.execute("INSERT OR REPLACE INTO service_cases VALUES(?,?,?)",(oid,action,self.now()))
            return {"ok":True}

    def acknowledge(self,owner,oid):
        with self.tx() as db:
            self._owned(db,oid,owner)
            require(db.execute("UPDATE deliveries SET viewed=coalesce(viewed,?) WHERE oid=?",
                               (self.now(),oid)).rowcount,"本单尚未发放")
        return {"ok":True}

    def report(self,owner):
        with self.tx(False) as db:
            return channels.dashboard(db,owner)

    def switch(self,ref,enabled):
        require(ref in channels.VENDORS and type(enabled) is bool,"未知渠道",400)
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO switches VALUES(?,?)",(ref,int(enabled)))
            if not enabled:
                holds=db.execute("""SELECT o.id FROM orders o JOIN routes r ON o.id=r.oid
                           WHERE r.channel=? AND o.status='held'""",(ref,)).fetchall()
                for hold in holds:
                    self._release(db,hold["id"],"商家暂停渠道，采购前已释放模拟冻结。")
        return {"enabled":enabled}

    def accounts(self,owner):
        with self.tx(False) as db:
            rows = db.execute("""SELECT g.target,g.sku,g.expires,g.balance,g.oid FROM grants g
                JOIN orders o ON o.id=g.oid WHERE g.owner=? AND o.status!='refunded'
                AND g.sku NOT IN ('seat','credit') ORDER BY g.applied,g.rowid""",(owner,))
            result={r["target"]:dict(r) for r in rows}
            for target,account in result.items():
                if account["sku"]=="api":
                    account["balance"]=self.api_balance(db,owner,target)
            legacy={}
            for r in db.execute("""SELECT target,sku,expires,balance,oid FROM grants WHERE owner=?
                                AND sku IN ('seat','credit') ORDER BY applied,rowid""",(owner,)):
                legacy[r["target"]]=dict(r)
            for target,old in legacy.items():
                result.setdefault(target,old)
            return result

    def inbox(self,owner):
        with self.tx(False) as db:
            return [dict(r) for r in db.execute("""SELECT g.oid,g.target,g.sku,g.qty,g.applied,g.balance,
                     g.expires,o.status,o.receipt,d.issued,d.viewed FROM grants g JOIN orders o ON o.id=g.oid
                     LEFT JOIN deliveries d ON g.oid=d.oid WHERE g.owner=?
                     ORDER BY g.applied DESC,g.rowid DESC""",(owner,))]

    def availability(self):
        with self.tx(False) as db:
            return {p["id"]:self.enabled(db,p["id"]) for p in PRODUCTS}

    def _code(self, r):
        code = mac(self._secret, "test-voucher/" + r["id"] + "/" + r["receipt"])[:32].upper()
        return "TEST-" + "-".join(code[i:i+8] for i in range(0,32,8))

    def claim(self, owner, oid, code, target):
        with self.tx() as db:
            r = self._owned(db, oid, owner)
            require(target in TARGETS[r["sku"]], "请选择对应测试账号",400)
            require(r["status"] == "ready" and code.isascii() and hmac.compare_digest(self._code(r),code),
                    "测试凭证无效或已使用")
            changed = db.execute("UPDATE upstream SET state='used' WHERE oid=? AND state='issued'", (oid,))
            require(changed.rowcount == 1)
            self._apply(db, r, target)
            self._move(db, oid, "claimed", "本地领取成功，凭证已核销。未开通真实服务。")

    def cancel(self, owner, oid):
        with self.tx() as db:
            r = self._owned(db, oid, owner)
            if r["status"]=="held":
                self._release(db,oid,"买家已在采购前取消，已释放模拟冻结，未发生支出。")
            elif r["status"] in ("pending","binding","verified"):
                self._move(db, oid, "cancelled", "买家取消付款。")
            elif r["status"] == "ready":
                self._move(db, oid, "refunding", "未领取凭证已冻结，开始模拟退款。", 1)
            else:
                raise Problem("已进入采购或终态，不能取消，请核实原单")

    @staticmethod
    def summary(row):
        return dict({k: row[k] for k in ("id","sku","qty","mode","status","created","cents","target")},currency=channels.currency(row["sku"]))

    def detail(self, owner, oid):
        with self.tx(False) as db:
            r = self._owned(db, oid, owner)
            data = dict(self.summary(r), payment=r["payment"], receipt=r["receipt"], refund=r["refund"])
            grant = db.execute("SELECT target,balance,expires,applied FROM grants WHERE oid=?", (oid,)).fetchone()
            if grant:
                data["grant"]=dict(grant)
            f=self._flow(db,oid)
            if f:
                data.update(version=2, subject=f["subject"], valid_until=f["until"], hold_until=f["hold_until"],
                            funds=f["funds"],supplier=f["supplier"], next_at=r["due"],
                            captured=r["cents"] if f["funds"]=="captured" else 0,
                            held=r["cents"] if f["funds"]=="held" else 0)
                if r["status"]=="verified":
                    data["proof"]=f["proof"]
                if r["status"]=="binding" and r["target"]=="voucher":
                    data["entry"]=self._entry(r)
            route=db.execute("SELECT channel,item,checked FROM routes WHERE oid=?",(oid,)).fetchone()
            if route:
                data["route"]=dict(route)
            case=db.execute("SELECT state FROM service_cases WHERE oid=?",(oid,)).fetchone()
            data["service"]=case[0] if case else None
            if r["status"] == "ready":
                data["code"] = self._code(r)
            data["timeline"] = [dict(e) for e in db.execute(
                "SELECT timestamp,status,note FROM history WHERE oid=? ORDER BY seq", (oid,))]
            return data

    def recent(self, owner):
        with self.tx(False) as db:
            return [dict(self.summary(r),subject=r["subject"]) for r in db.execute(
                "SELECT o.*,c.subject FROM orders o LEFT JOIN checks c ON c.oid=o.id WHERE owner=? ORDER BY created DESC, o.rowid DESC LIMIT 100", (owner,))]
