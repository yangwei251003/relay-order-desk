"""Loopback-only web application. There is no switch for real transactions."""
import asyncio
import contextlib
from pathlib import Path
from secrets import token_urlsafe
from typing import Literal
import re
import hmac
import time
import hashlib
import channels
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from desk import Desk, PRODUCTS, STATUS, TARGETS, Problem, sha, require

BASE = Path(__file__).resolve().parent
WEB = BASE / "web"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Order(Input):
    sku: Literal["api","go","plus","pro100","pro200","pro500"]
    qty: int = Field(gt=0,le=180)
    nonce: str = Field(pattern="^[A-Za-z0-9-]{12,64}$")
    mode: Literal["normal","timeout","reject","mismatch","ineligible","revoked","capturefail","signature","declined"]
    target: str = Field(max_length=16)


class Admin(Input):
    code: str = Field(min_length=30,max_length=80)


class Switch(Input):
    enabled: bool


class Demo(Input):
    nonce: str = Field(pattern="^[a-zA-Z0-9-]{12,48}$")
    confirm: bool
    total: int
    org: Literal["org-a","org-b"]
    person: Literal["person-a","person-b","person-c","person-d","person-e"]
    tier: Literal["go","plus","pro100","pro200","pro500"]


class Verify(Input):
    subject: str = Field(max_length=16)
    entry: str = Field(default="",max_length=22,pattern=r"^(ENTRY-[0-9A-F]{16})?$")


class Consent(Input):
    proof: str = Field(pattern="^[a-f0-9]{64}$")
    subject: str = Field(max_length=16)
    cents: int = Field(gt=0)
    accepted: bool


class Claim(Input):
    target: str = Field(max_length=16)
    code: str = Field(pattern="^TEST-([A-F0-9]{8}-){3}[A-F0-9]{8}$")


def create(path=BASE / "private" / "sandbox.sqlite3", desk=None, worker=True):
    store = desk or Desk(path)

    # Local-only control secret. Never expose it to the storefront or request logs.
    control=store.path.parent / "merchant.key"
    if not control.exists():
        with control.open("x",encoding="ascii") as fp:
            fp.write(token_urlsafe(32))
    password=control.read_text(encoding="ascii").strip()
    if len(password)<30:
        raise ValueError("Invalid local operator configuration")

    def admin_stamp(owner,stamp):
        return hmac.new(password.encode(),f"{owner}/{stamp}".encode(),hashlib.sha256).hexdigest()

    def admin(req):
        stamp,_,sig=req.cookies.get("relay_ops","").partition(".")
        return (stamp.isascii() and stamp.isdigit() and len(stamp)<=12 and int(stamp)>time.time()
                and sig.isascii() and hmac.compare_digest(admin_stamp(req.state.owner,stamp),sig))

    async def process():
        while True:
            try:
                await asyncio.to_thread(store.tick)
            except Exception:
                logging.exception("Local processing interrupted. Retrying original transactions.")
                await asyncio.sleep(2)
            await asyncio.sleep(0.2)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        job = asyncio.create_task(process()) if worker else None
        try:
            yield
        finally:
            if job:
                job.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await job

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.desk = store

    @app.exception_handler(Problem)
    async def reject(req, ex):
        return JSONResponse({"error":str(ex)}, status_code=ex.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(req, ex):
        return JSONResponse({"error":"请检查测试参数。不要提交真实密钥或账号信息。"}, status_code=422)

    @app.middleware("http")
    async def limit(req: Request, next_handler):
        if req.method not in {"GET","HEAD"}:
            if (req.headers.get("origin") != "http://" + req.headers.get("host","")
                or req.headers.get("x-relay-lab") != "1" or req.headers.get("transfer-encoding")):
                return JSONResponse({"error":"仅允许本机页面操作"},status_code=403)
            size = req.headers.get("content-length","0")
            if not size.isdigit() or len(size)>5 or int(size)>2048:
                return JSONResponse({"error":"请求过大"}, status_code=413)
        value = req.cookies.get("relay","")
        fresh = not re.fullmatch("[A-Za-z0-9_-]{43}",value)
        if fresh:
            value = token_urlsafe(32)
        req.state.owner = sha(value)
        res = await next_handler(req)
        if fresh:
            res.set_cookie("relay",value,httponly=True,samesite="strict",max_age=604800)
        res.headers.update({"Cache-Control":"no-store","Referrer-Policy":"no-referrer",
                            "X-Content-Type-Options":"nosniff",
                            "Content-Security-Policy":"default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        return res

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1","localhost"])

    @app.get("/")
    def home():
        return FileResponse(WEB/"index.html")

    @app.get("/assets/{name}")
    def asset(name: str):
        require(name in {"app.js","styles.css","seal.svg","ops.js","ops.css"}, "未找到文件",404)
        return FileResponse(WEB/"assets"/name)

    @app.get("/api/shop")
    def shop(req: Request):
        with store.tx(False):
            return {"sandbox":True,"pricing":channels.PRICING,"products":PRODUCTS,"status":STATUS,
                    "orders":store.recent(req.state.owner),"targets":TARGETS,"accounts":store.accounts(req.state.owner),
                    "inbox":store.inbox(req.state.owner),"available":store.availability()}

    @app.post("/api/ops/unlock")
    def unlock(req: Request, data: Admin):
        require(data.code.isascii() and hmac.compare_digest(data.code,password),"本机管理口令不正确",403)
        stamp=str(int(time.time())+3600)
        response=JSONResponse({"ok":True})
        response.set_cookie("relay_ops",stamp+"."+admin_stamp(req.state.owner,stamp),
                            httponly=True,samesite="strict",max_age=3600)
        return response

    @app.post("/api/ops/lock")
    def lock():
        response=JSONResponse({"ok":True})
        response.delete_cookie("relay_ops")
        return response

    @app.get("/api/ops")
    def dashboard(req: Request):
        with store.tx(False) as db:
            report=store.report(None if admin(req) else req.state.owner)
            report["unread"]=db.execute("""SELECT count(*) FROM deliveries d JOIN orders o ON d.oid=o.id
                WHERE d.viewed IS NULL AND o.owner=?""",(req.state.owner,)).fetchone()[0]
            return report

    @app.post("/api/ops/routes/{channel}")
    def switch(channel: str, req: Request, data: Switch):
        require(admin(req),"仅商家可暂停或启用渠道",403)
        return store.switch(channel,data.enabled)

    @app.post("/api/ops/demo")
    def demo(req: Request, data: Demo):
        # Authorizes two explicit lab fixtures only. No provider credentials or live requests.
        require(data.confirm,"请先核对两笔模拟订单",400)
        specs=[("api",10,data.org),(data.tier,1,data.person)]
        prices={p["id"]:p["price"] for p in PRODUCTS}
        require(data.total==sum(prices[k]*q for k,q,_ in specs),"测试价格已变化，需重新确认")
        owner=req.state.owner
        with store.tx() as db:
            previous=db.execute("SELECT ids FROM batches WHERE owner=? AND nonce=?",(owner,data.nonce)).fetchone()
            snapshot=f"{data.org}/{data.person}/{data.tier}/{data.total}"
            require(not previous or previous["ids"]==snapshot,"同一联调请求不可更换对象")
            if not previous:
                require(all(store.enabled(db,k) for k,_,_ in specs),"请先启用两个测试渠道")
                db.execute("INSERT INTO batches VALUES(?,?,?)",(owner,data.nonce,snapshot))
            ids=[]
            for sku,qty,subject in specs:
                oid=store.start(owner,"lab:"+data.nonce+":"+sku,sku,qty,"normal",subject)
                ids.append(oid)
                if previous:
                    continue
                store.verify(owner,oid,subject)
                item=store.detail(owner,oid)
                require(item["status"]=="verified","有生效订阅、同额订单处理中或异常待核。两笔均未冻结，请核对原单或更换对象。")
                store.pay(owner,oid,item["proof"],subject,item["cents"],True)
            return {"orders":ids}

    @app.post("/api/orders/{oid}/refund")
    def refund(oid: str,req: Request):
        store.service(oid,"request",req.state.owner)
        return store.detail(req.state.owner,oid)

    @app.post("/api/ops/cases/{oid}/{action}")
    def resolve(oid:str, action:Literal["approve","deny","void","waive"], req:Request):
        require(admin(req),"需本机商家权限",403)
        return store.service(oid,action)

    @app.post("/api/orders/{oid}/read")
    def read(oid: str,req: Request):
        return store.acknowledge(req.state.owner,oid)

    @app.post("/api/orders")
    def order(req: Request, data: Order):
        oid = store.start(req.state.owner, **data.model_dump())
        return store.detail(req.state.owner,oid)

    @app.get("/api/orders/{oid}")
    def detail(oid: str, req: Request):
        return store.detail(req.state.owner,oid)

    @app.post("/api/orders/{oid}/verify")
    def verify(oid: str, req: Request, data: Verify):
        store.verify(req.state.owner,oid,data.subject,data.entry)
        return store.detail(req.state.owner,oid)

    @app.post("/api/orders/{oid}/pay")
    def pay(oid: str, req: Request, data: Consent):
        result = store.pay(req.state.owner,oid,**data.model_dump())
        return dict(store.detail(req.state.owner,oid), notification=result)

    @app.post("/api/orders/{oid}/claim")
    def claim(oid: str, req: Request, data: Claim):
        store.claim(req.state.owner,oid,data.code,data.target)
        return store.detail(req.state.owner,oid)

    @app.post("/api/orders/{oid}/cancel")
    def cancel(oid: str, req: Request):
        store.cancel(req.state.owner,oid)
        return store.detail(req.state.owner,oid)

    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create(), host="127.0.0.1", port=8764, proxy_headers=False, access_log=False)
