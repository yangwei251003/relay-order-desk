"""Local-only fulfillment lab. All identifiers and monetary events are simulated."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from secrets import token_bytes, token_hex
import hmac
import json
import sqlite3
import time

PRODUCTS = [
    {"id": "seat", "name": "Codex 订阅", "unit": "天", "values": [30, 90, 180], "price": 5},
    {"id": "credit", "name": "API 额度", "unit": "点", "values": [10, 30, 50], "price": 10},
]
TARGETS = {"seat":{"person-a":"林风 · 个人 A","person-b":"晓雨 · 个人 B"},
           "credit":{"org-a":"松林工作室 · 组织 A","org-b":"云杉工作室 · 组织 B"}}
MODES = {"normal", "timeout", "reject","mismatch"}
STATUS = {"pending": "待付款", "paid": "已付款", "buying": "采购中", "unknown": "查单中",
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
                CREATE TABLE IF NOT EXISTS notices(id TEXT PRIMARY KEY, fingerprint TEXT, oid TEXT REFERENCES orders(id));
                CREATE TABLE IF NOT EXISTS upstream(oid TEXT PRIMARY KEY REFERENCES orders(id),
                  sku TEXT, qty INTEGER, receipt TEXT UNIQUE, state TEXT, target TEXT);
                CREATE TABLE IF NOT EXISTS grants(oid TEXT PRIMARY KEY REFERENCES orders(id), owner TEXT,
                  target TEXT, sku TEXT, qty INTEGER, applied REAL, balance INTEGER, expires REAL);
                CREATE TABLE IF NOT EXISTS history(seq INTEGER PRIMARY KEY, oid TEXT REFERENCES orders(id),
                  timestamp REAL, status TEXT, note TEXT);
                CREATE INDEX IF NOT EXISTS idx_history ON history(oid,seq);
            """)
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO settings VALUES(1,?)", (token_bytes(32),))
            self._secret = db.execute("SELECT secret FROM settings WHERE id=1").fetchone()[0]

    @contextmanager
    def tx(self, write=True):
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
            oid = "RD" + token_hex(6).upper()
            db.execute("""INSERT INTO orders(id,owner,nonce,sku,qty,cents,mode,status,created,target)
                          VALUES(?,?,?,?,?,?,?,'pending',?,?)""",
                       (oid, owner, nonce, sku, qty, product["price"] * qty, mode, self.now(),target))
            self._log(db, oid, "pending", "已锁定商品和测试价格，等待付款。")
            return oid

    def _signature(self, timestamp, raw):
        return hmac.new(self._secret, b"lab-pay/v1/" + str(timestamp).encode() + b"." + raw, sha256).hexdigest()

    def _fixture(self, row, event=None):
        # Only the simulator knows the signing secret. No general purpose signing route.
        body = dict(merchant="relay-local", oid=row["id"], payment="PAY-" + row["id"],
                    status="paid", cents=row["cents"], currency="CNY", event=event or "EV-" + row["id"])
        raw = json.dumps(body, separators=(",", ":")).encode()
        ts = int(self.now())
        return raw, ts, self._signature(ts, raw)

    def pay(self, owner, oid):
        with self.tx(False) as db:
            row = self._owned(db, oid, owner)
            require(row["status"] == "pending" or row["payment"])
            notice = self._fixture(row)
        return self.payment_notice(*notice)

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
                and (obj["merchant"],obj["currency"],obj["status"]) == ("relay-local","CNY","paid"),
                "交易身份、状态或币种错误", 400)
        oid, ref = obj["oid"], obj["payment"]
        fingerprint = sha(json.dumps(obj, sort_keys=True))
        with self.tx() as db:
            r = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            require(r and r["cents"] == obj["cents"], "交易与订单不符")
            seen = db.execute("SELECT fingerprint FROM notices WHERE id=?", (obj["event"],)).fetchone()
            if seen:
                require(seen[0] == fingerprint, "通知编号冲突")
                return "duplicate"
            require(r["payment"] in (None,ref) and not db.execute(
                "SELECT 1 FROM orders WHERE payment=? AND id<>?", (ref,oid)).fetchone(), "交易号冲突")
            db.execute("INSERT INTO notices VALUES(?,?,?)", (obj["event"],fingerprint,oid))
            if r["payment"]:
                return "duplicate"
            db.execute("UPDATE orders SET payment=? WHERE id=?", (ref,oid))
            if r["status"] == "cancelled":
                self._move(db, oid, "refunding", "订单已取消后收到付款，原路退回测试款。", 0.8)
            else:
                require(r["status"] == "pending")
                self._move(db, oid, "paid", "支付通知已验签，金额与订单一致。", 0.65)
            return "accepted"

    def tick(self):
        """Advance persisted work. In this simulator the supplier is a local ledger."""
        with self.tx() as db:
            rows = db.execute("SELECT * FROM orders WHERE due<=? ORDER BY due LIMIT 24",
                              (self.now(),)).fetchall()
            for r in rows:
                oid, state = r["id"], r["status"]
                if state == "paid":
                    self._move(db, oid, "buying", "已提交一次测试采购，订单号作为幂等键。", 1.0)
                elif state == "buying":
                    receipt = "SIM-" + token_hex(6).upper()
                    dest = "wrong-subject" if r["mode"]=="mismatch" else r["target"]
                    db.execute("INSERT OR IGNORE INTO upstream VALUES(?,?,?,?,?,?)",
                               (oid, r["sku"], r["qty"], receipt, "rejected" if r["mode"]=="reject" else "issued", dest))
                    if r["mode"] == "timeout":
                        self._move(db, oid, "unknown", "供应商响应超时，保留原单，稍后只查状态。", 2.3)
                    else:
                        self._reconcile(db, r)
                elif state == "unknown":
                    self._reconcile(db, r)
                elif state == "refunding":
                    db.execute("UPDATE upstream SET state='void' WHERE oid=? AND state='issued'", (oid,))
                    db.execute("UPDATE orders SET refund=? WHERE id=?", ("RF-"+oid, oid))
                    self._move(db, oid, "refunded", "测试款已全额退回，没有可领取的凭证。")
            return len(rows)

    def _reconcile(self, db, r):
        oid = r["id"]
        po = db.execute("SELECT * FROM upstream WHERE oid=?", (oid,)).fetchone()
        if not po or po["sku"] != r["sku"] or po["qty"] != r["qty"] or not po["receipt"] or po["target"] != r["target"]:
            self._move(db, oid, "review", "采购回执缺失或与订单不符，停止发货并等待人工复核。")
        elif po["state"] == "rejected":
            self._move(db, oid, "refunding", "上游明确拒单，已申请全额模拟退款。", 1)
        elif po["state"] == "issued":
            db.execute("UPDATE orders SET receipt=? WHERE id=?", (po["receipt"],oid))
            if r["target"]!="voucher":
                self._apply(db, r, r["target"])
                self._move(db, oid, "applied", "目标、规格与模拟回执一致，已自动写入测试权益。")
                return
            self._move(db, oid, "ready", "查单确认原单成功，已生成一份测试凭证。" if r["status"]=="unknown"
                       else "已核对上游回执，测试凭证已送达。")
        else:
            self._move(db, oid, "review", "未能确认采购状态，停止发货。")

    def _apply(self, db, row, target):
        now = self.now()
        last = db.execute("""SELECT * FROM grants WHERE owner=? AND target=? AND sku=?
                           ORDER BY rowid DESC LIMIT 1""",(row["owner"],target,row["sku"])).fetchone()
        expiry = balance = None
        if row["sku"] == "credit":
            balance = (last["balance"] if last else 0) + row["qty"]
        else:
            expiry = max(now,last["expires"] if last else now) + row["qty"]*86400
        db.execute("INSERT INTO grants VALUES(?,?,?,?,?,?,?,?)",
                   (row["id"],row["owner"],target,row["sku"],row["qty"],now,balance,expiry))

    def accounts(self,owner):
        with self.tx(False) as db:
            rows = db.execute("""SELECT target,sku,expires,balance,oid FROM grants WHERE rowid IN
                (SELECT MAX(rowid) FROM grants WHERE owner=? GROUP BY target,sku)""",(owner,))
            return {r["target"]:dict(r) for r in rows}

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
            if r["status"] == "pending":
                self._move(db, oid, "cancelled", "买家取消付款。")
            elif r["status"] == "ready":
                self._move(db, oid, "refunding", "未领取凭证已冻结，开始模拟退款。", 1)
            else:
                raise Problem("仅支持取消待付款订单或退回未领取凭证")

    @staticmethod
    def summary(row):
        return {k: row[k] for k in ("id","sku","qty","mode","status","created","cents","target")}

    def detail(self, owner, oid):
        with self.tx(False) as db:
            r = self._owned(db, oid, owner)
            data = dict(self.summary(r), payment=r["payment"], receipt=r["receipt"], refund=r["refund"])
            grant = db.execute("SELECT target,balance,expires,applied FROM grants WHERE oid=?", (oid,)).fetchone()
            if grant:
                data["grant"]=dict(grant)
            if r["status"] == "ready":
                data["code"] = self._code(r)
            data["timeline"] = [dict(e) for e in db.execute(
                "SELECT timestamp,status,note FROM history WHERE oid=? ORDER BY seq", (oid,))]
            return data

    def recent(self, owner):
        with self.tx(False) as db:
            return [self.summary(r) for r in db.execute(
                "SELECT * FROM orders WHERE owner=? ORDER BY created DESC, rowid DESC LIMIT 100", (owner,))]
