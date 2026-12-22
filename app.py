"""Two separate ASGI applications. Each listener uses its own origin and reverse proxy."""
import asyncio
from collections import defaultdict, deque
from contextlib import asynccontextmanager
import os
import logging
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Literal
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from store import Store, Reject, digest, need
from payments import https_origin
from workbench import Inbox, Operators, ReadReceipt
from supplier import CODE
from support import Support, mount_shop, mount_admin, MAX_IMAGE

BASE = Path(__file__).resolve().parent
DATA = BASE / "private"
LOCAL = ("127.0.0.1", "localhost")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Exchange(Input):
    code: str = Field(pattern="^"+CODE+"$",max_length=34)
    revision: int


class Checkout(Input):
    ref: str = Field(pattern="^[a-f0-9]{32}$")
    revision: int
    fen: int
    method: Literal["wechat", "alipay"]
    confirmed: bool
    mobile: bool = False


class Settings(Input):
    revision: int
    prices: dict[str,int|None]
    paused: bool


class Login(Input):
    password: str = Field(min_length=30, max_length=100)


def base_app(store, merchant=False, lifespan=None, admin_origin=""):
    app=FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    hosts=list(LOCAL)
    if store.origin and not merchant:
        hosts.append(urlsplit(store.origin).hostname)
    if merchant and admin_origin:
        hosts.append(urlsplit(admin_origin).hostname)
    calls=defaultdict(deque)

    @app.exception_handler(Reject)
    async def reject(req, exc):
        return JSONResponse({"error":str(exc)},status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        return JSONResponse({"error":"提交格式不正确，请检查后重试。"},status_code=422)

    @app.middleware("http")
    async def guards(req:Request, next_handler):
        path=req.url.path
        callback=not merchant and path in {"/notify/wechat","/notify/alipay"}
        upload=not merchant and path=="/api/support"
        limit=(MAX_IMAGE+16384) if upload else (65536 if callback else (32768 if path.startswith("/manage/tickets/") else 2048))
        if req.method=="POST":
            size=req.headers.get("content-length","")
            if not size.isdigit() or len(size)>len(str(limit)) or int(size)>limit or req.headers.get("transfer-encoding"):
                return JSONResponse({"error":"上传内容过大，请压缩后再提交。"},status_code=413)
            if not callback:
                expected=(admin_origin if merchant else store.origin) or "http://"+req.headers["host"]
                if merchant and admin_origin and req.headers["host"].lower()!=urlsplit(admin_origin).netloc.lower():
                    return JSONResponse({"error":"请从工作台域名登录。"},status_code=403)
                if (req.headers.get("origin")!=expected or req.headers.get("x-relay")!="1"
                    or req.headers.get("content-type","").split(";")[0].lower()!=("multipart/form-data" if upload else "application/json")):
                    return JSONResponse({"error":"请从本站页面操作。"},status_code=403)
                key=(path if path in ("/api/reserve","/api/checkout","/manage/login","/api/support") else "other",
                     req.client.host if req.client else "")
                log=calls[key]
                now=time.monotonic()
                while log and log[0]<now-60:
                    log.popleft()
                if len(log)>=(8 if path in ("/manage/login","/api/support") else 35):
                    return JSONResponse({"error":"请求较多，请稍后再试。"},status_code=429)
                log.append(now)
        cookie=req.cookies.get("sd_buyer","")
        new=not re.fullmatch(r"[A-Za-z0-9_-]{43}",cookie)
        if new:
            cookie=secrets.token_urlsafe(32)
        req.state.owner=digest(cookie)
        res=await next_handler(req)
        if not merchant and path in ("/","/api/catalog","/support.html","/api/support") and new:
            res.set_cookie("sd_buyer",cookie,httponly=True,secure=bool(store.origin),
                           max_age=604800,samesite="lax",path="/")
        res.headers.update({"Cache-Control":"no-store","Referrer-Policy":"no-referrer",
           "X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY",
           "Content-Security-Policy":"default-src 'self'; img-src 'self' data: blob:; object-src 'none'; "
              "frame-ancestors 'none'; base-uri 'none'; form-action "+("'none'" if merchant else "https://openapi.alipay.com")})
        return res

    app.add_middleware(TrustedHostMiddleware,allowed_hosts=hosts)
    return app


def create_shop(store=None, worker=True):
    store=store or Store(DATA)
    stop=threading.Event()

    def work():
        while not stop.is_set():
            try:
                if not store.tick():
                    stop.wait(1)
            except Exception:
                logging.error("Order processing interrupted. Check the local ledger.")
                stop.wait(3)

    @asynccontextmanager
    async def lifespan(app):
        stop.clear()
        if worker:
            jobs=[threading.Thread(target=work,daemon=True) for _ in range(2)]
            for job in jobs:
                job.start()
        try:
            yield
        finally:
            stop.set()
            if worker:
                for job in jobs:
                    await asyncio.to_thread(job.join,10)

    shop=base_app(store,lifespan=lifespan)

    @shop.get("/")
    def home():
        return FileResponse(BASE/"index.html")

    @shop.get("/site/{name}")
    def asset(name:str):
        need(name in {"storefront.css","storefront.js","ticket.svg","brand.svg","wechat.svg","alipay.svg",
                      "support.js","support.css","cloud.webp","duo.webp","glass.webp","onyx.webp",
                      "outline.webp","sky.webp","solid.webp","sun.webp"},
             "页面不存在",404)
        return FileResponse(BASE/"site"/name,media_type="image/webp" if name.endswith(".webp") else None)

    @shop.get("/api/catalog")
    def catalog():
        return store.catalog()

    @shop.post("/api/reserve")
    def reserve(req:Request, data:Exchange):
        return store.reserve(req.state.owner,data.code,data.revision)

    @shop.post("/api/checkout")
    def checkout(req:Request, data:Checkout):
        return store.checkout(req.state.owner,**data.model_dump())

    @shop.get("/api/current")
    def current(req:Request):
        return {"order":store.current(req.state.owner)}

    @shop.get("/payment-return")
    def redirect():
        # Never trust a browser return URL for confirmation of payment.
        return RedirectResponse("/",303)

    @shop.post("/notify/{method}")
    async def notify(method:Literal["wechat","alipay"],req:Request):
        channel=store.channels.get(method)
        if not channel:
            return Response(status_code=503)
        try:
            raw=await req.body()
            data=await run_in_threadpool(channel.notice,req.headers,raw)
            if data:
                await run_in_threadpool(store.accept,**data)
        except Exception:
            return PlainTextResponse("failure",status_code=400)
        return PlainTextResponse("success") if method=="alipay" else Response(status_code=204)
    mount_shop(shop, Support(store,{}))
    return shop


def create_admin(store=None, *, origin=""):
    store=store or Store(DATA)
    origin=https_origin(origin) if origin else ""
    if origin and urlsplit(origin).hostname==urlsplit(store.origin).hostname:
        raise ValueError("The console and storefront must use different hosts")
    app=base_app(store, merchant=True, admin_origin=origin)
    access=Operators(store.path.parent)
    support=Support(store)
    inbox=Inbox(store)

    @app.get("/")
    def login_page():
        return FileResponse(BASE/"admin"/"index.html")

    @app.get("/console/{name}")
    def static_file(name:str):
        if name in {"brand.svg","ticket.svg","glass.webp","outline.webp","sky.webp","duo.webp",
                    "solid.webp","onyx.webp","cloud.webp"}:
            return FileResponse(BASE/"site"/name,media_type="image/webp" if name.endswith(".webp") else None)
        need(name in {"admin.css","admin.js","tickets.js","alerts.js"},"页面不存在",404)
        return FileResponse(BASE/"admin"/name)

    @app.post("/manage/login")
    def login(data:Login):
        return access.login(data.password)

    @app.post("/manage/logout")
    def logout(req:Request):
        access.authenticate(req,logout=True)
        return {"ok":True}

    @app.get("/manage/alerts")
    def alerts(req:Request):
        return inbox.counts(access.authenticate(req))

    @app.post("/manage/seen")
    def seen(req:Request,data:ReadReceipt):
        return inbox.read(access.authenticate(req),data)

    @app.get("/manage/overview")
    def overview(req:Request,q:str="",state:str="",before:int|None=None,unread:bool=False):
        person=access.authenticate(req)
        need(bool(re.fullmatch("[a-fA-FsSdD0-9]{0,26}",q)),"请输入订单编号",400)
        need(before is None or 0<before<2**63,"页码无效",400)
        data=store.summary(q,state,before,inbox=inbox,person=person,unread=unread)
        return dict(data,shopUrl=store.origin or ("" if origin else "http://127.0.0.1:8764"))

    @app.post("/manage/settings")
    def save(req:Request,data:Settings):
        access.authenticate(req)
        return store.update(**data.model_dump())

    mount_admin(app,support,access.authenticate,inbox)
    return app


if __name__=="__main__":
    store=Store(DATA)
    admin_origin=os.environ.get("ADMIN_ORIGIN","").strip()
    admin=create_admin(store,origin=admin_origin)
    thread=threading.Thread(target=uvicorn.run,args=(admin,),kwargs={
        "host":"127.0.0.1","port":8766,"proxy_headers":bool(admin_origin),
        "forwarded_allow_ips":"127.0.0.1","access_log":False},daemon=True)
    thread.start()
    uvicorn.run(create_shop(store),host="127.0.0.1",port=8764,proxy_headers=bool(store.origin),
                forwarded_allow_ips="127.0.0.1",access_log=False)
