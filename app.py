"""Loopback-only web application. There is no switch for real transactions."""
import asyncio
import contextlib
from pathlib import Path
from secrets import token_urlsafe
from typing import Literal
import re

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
    sku: Literal["seat", "credit"]
    qty: int = Field(gt=0,le=180)
    nonce: str = Field(pattern="^[A-Za-z0-9-]{12,64}$")
    mode: Literal["normal","timeout","reject","mismatch","ineligible","revoked","capturefail"]
    target: str = Field(max_length=16)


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

    async def process():
        while True:
            await asyncio.to_thread(store.tick)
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
        require(name in {"app.js","styles.css","seal.svg"}, "未找到文件",404)
        return FileResponse(WEB/"assets"/name)

    @app.get("/api/shop")
    def shop(req: Request):
        return {"sandbox":True,"products":PRODUCTS,"status":STATUS,"orders":store.recent(req.state.owner),
                "targets":TARGETS,"accounts":store.accounts(req.state.owner)}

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
