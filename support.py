"""Private after-sales queue. Proofs and contact details are encrypted at rest."""
from email.message import EmailMessage
from io import BytesIO
import os
import re
import secrets
import smtplib
import ssl

from email_validator import validate_email, EmailNotValidError
from fastapi import Request
from fastapi.responses import Response
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from store import need, Reject, digest

MAX_IMAGE = 5 * 1024 * 1024
STATES = {"new":"待处理","handling":"处理中","sending":"发送中","unknown":"发送待确认",
          "replied":"已回复","closed":"已办结"}
MIMES = {"JPEG":"image/jpeg","PNG":"image/png","WEBP":"image/webp"}


def mailbox(value):
    try:
        need(isinstance(value,str) and len(value)<=254 and "\n" not in value and "\r" not in value,
             "请填写完整有效的邮箱地址",422)
        return validate_email(value.strip(),check_deliverability=False,allow_smtputf8=False).ascii_email
    except EmailNotValidError:
        raise Reject("请填写完整有效的邮箱地址",422)


def normalize_proof(raw, mime):
    need(0<len(raw)<=MAX_IMAGE,"图片不能为空，且不能超过 5 MB",422)
    try:
        with Image.open(BytesIO(raw),formats=list(MIMES)) as image:
            w,h=image.size
            need(MIMES[image.format]==mime and getattr(image,"n_frames",1)==1,
                 "仅支持单张 JPG、PNG 或 WebP 静态图片",422)
            need(1<=w<=12000 and 1<=h<=12000 and w*h<=20000000,"图片分辨率过大，请适当裁剪",422)
            image.verify()
        with Image.open(BytesIO(raw),formats=list(MIMES)) as image:
            image.thumbnail((2200,2200))
            view=ImageOps.exif_transpose(image).convert("RGBA")
            clean=Image.new("RGB",view.size,"white")
            clean.paste(view,mask=view.getchannel("A"))
            out=BytesIO()
            clean.save(out,format="JPEG",quality=90,subsampling=0)
            need(out.tell()<=MAX_IMAGE,"处理后的图片过大，请裁剪后重新上传",422)
            return out.getvalue()
    except Reject:
        raise
    except Exception:
        raise Reject("图片无法读取，请使用有效的 JPG、PNG 或 WebP 文件",422)


class Mail:
    def __init__(self,env):
        self.enabled=False
        self.host=env.get("SMTP_HOST","")
        self.login=env.get("SMTP_USER","")
        self.password=env.get("SMTP_PASSWORD","")
        if self.host and self.login and self.password:
            try:
                self.sender=mailbox(env.get("SMTP_FROM",self.login))
                self.port=int(env.get("SMTP_PORT","465"))
                self.enabled=self.port in (465,587)
            except (ValueError,Reject):
                pass

    def send(self, to, number, message):
        letter=EmailMessage()
        letter["From"],letter["To"]=self.sender,to
        letter["Subject"]="序单 · 售后回复 "+number
        letter.set_content(message)
        context=ssl.create_default_context()
        if self.port==465:
            client=smtplib.SMTP_SSL(self.host,465,timeout=12,context=context)
        else:
            client=smtplib.SMTP(self.host,587,timeout=12)
        with client:
            if self.port==587:
                client.starttls(context=context)
            client.login(self.login,self.password)
            client.send_message(letter)


class Action(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    operation:str=Field(pattern="^(handling|closed|reply)$")
    version:int=Field(gt=0)
    text:str=Field(default="",max_length=4000)


class Support:
    def __init__(self,store,env=None):
        self.store=store
        self.mail=Mail(os.environ if env is None else env)
        with store.db(True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS tickets(
                number TEXT PRIMARY KEY, created INTEGER NOT NULL, updated INTEGER NOT NULL,
                version INTEGER NOT NULL, status TEXT NOT NULL,
                fingerprint TEXT UNIQUE NOT NULL, details BLOB NOT NULL, photo BLOB NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS tickets_state ON tickets(status,created DESC)")

    def create(self, owner, issue, address, proof, mime, nonce):
        need(isinstance(issue,str) and 1<=len(issue.strip())<=2000 and
             re.search(r"\S",issue) and not re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]",issue),
             "请填写遇到的问题，最多 2000 字",422)
        need(not re.search(r"access[_-]?token|session[_-]?token|authorization:\s*bearer|eyJ[\w-]{15,}\.",issue,re.I),
             "描述中可能含有登录凭据，请删除后再提交",422)
        need(re.fullmatch(r"[a-fA-F0-9-]{32,40}",nonce),"请刷新页面后重试",422)
        email=mailbox(address)
        fingerprint=digest(owner+"/"+nonce)
        clean=normalize_proof(proof,mime)
        now=self.store.now()
        with self.store.db(True) as db:
            existing=db.execute("SELECT number FROM tickets WHERE fingerprint=?",(fingerprint,)).fetchone()
            if existing:
                return {"number":existing[0]}
            number="AS"+secrets.token_hex(7).upper()
            data=self.store.pack(dict(email=email,issue=issue.strip(),answer=""))
            db.execute("INSERT INTO tickets VALUES(?,?,?,1,'new',?,?,?)",
                       (number,now,now,fingerprint,data,self.store.box.encrypt(clean)))
        return {"number":number}

    def overview(self, before=None, state="", *, inbox=None, person="", unread=False):
        need(not state or state in STATES,"无效状态",400)
        # After an interrupted SMTP call the server may have accepted the mail.
        # Surface the uncertainty to staff without automatically resending it.
        with self.store.db(True) as db:
            db.execute("""UPDATE tickets SET status='unknown',version=version+1,updated=?
                WHERE status='sending' AND updated<=?""",(self.store.now(),self.store.now()-300))
            count=db.execute("SELECT count(*) FROM tickets WHERE status IN ('new','handling','unknown','sending')").fetchone()[0]
            condition = """AND number IN (SELECT n.ref FROM desk_notices n LEFT JOIN desk_reads r
                  ON n.id=r.notice AND r.person=? WHERE n.area='tickets' AND r.notice IS NULL)""" if unread else ""
            args=(before,before,state,state) + ((person,) if unread else ())
            rows=db.execute("""SELECT rowid seq,number,created,updated,status FROM tickets
                WHERE (? IS NULL OR rowid<?) AND (?='' OR status=?) """
                + condition + " ORDER BY rowid DESC LIMIT 31",args).fetchall()
            tickets=[dict(r) for r in rows[:30]]
            if inbox:
                inbox.label(db, person, "tickets", tickets, "number")
            return {"tickets":tickets,"next":rows[29]["seq"] if len(rows)>30 else None,
                    "count":count,"states":STATES,"mail":self.mail.enabled}

    def detail(self, number, photo=False):
        with self.store.db() as db:
            row=db.execute("SELECT * FROM tickets WHERE number=?",(number,)).fetchone()
            need(row,"未找到工单",404)
            if photo:
                return self.store.box.decrypt(row["photo"])
            return dict(self.store.unpack(row["details"]),status=row["status"],version=row["version"],
                        created=row["created"],number=number)

    def act(self, number, action):
        sending=action.operation=="reply"
        with self.store.db(True) as db:
            row=db.execute("SELECT version,details,status FROM tickets WHERE number=?",(number,)).fetchone()
            need(row,"未找到工单",404)
            need(row["version"]==action.version,"工单状态已更新，请重新打开核对")
            need(row["status"]!="sending","正在发送，请勿重复操作")
            data=self.store.unpack(row["details"])
            if sending:
                need(self.mail.enabled,"未配置邮件服务，请使用本机邮箱回复",503)
                need(row["status"] in ("new","handling") and action.text.strip(),"请确认工单状态与回复内容")
                data["answer"]=action.text.strip()
            db.execute("UPDATE tickets SET status=?,version=version+1,updated=?,details=? WHERE number=?",
                       ("sending" if sending else action.operation,self.store.now(),self.store.pack(data),number))
        if sending:
            try:
                self.mail.send(data["email"],number,data["answer"])
                status="replied"
            except Exception:
                status="unknown"
            with self.store.db(True) as db:
                updated=db.execute("""UPDATE tickets SET status=?,updated=?,version=version+1
                    WHERE number=? AND status='sending' AND version=?""",
                    (status,self.store.now(),number,action.version+1)).rowcount
                need(updated,"工单已更新，请先核查发件记录。")
            need(status=="replied","发送结果不确定。请先核查发件记录，系统不会自动重发。",502)
        return self.detail(number)


def mount_shop(app, support):
    @app.get("/support.html")
    def support_page():
        from fastapi.responses import FileResponse
        from pathlib import Path
        return FileResponse(Path(__file__).with_name("support.html"))

    @app.post("/api/support")
    async def post(req:Request):
        async with req.form(max_files=1,max_fields=2) as form:
            need(len(form.multi_items())==3 and set(form.keys())=={"issue","email","proof"},
                 "请填写问题、联系邮箱并上传一张凭证",422)
            doc=form["proof"]
            need(isinstance(doc,UploadFile) and doc.content_type in MIMES.values(),"请上传 JPG、PNG 或 WebP 图片",422)
            raw=await doc.read(MAX_IMAGE+1)
            return await run_in_threadpool(support.create,req.state.owner,form["issue"],form["email"],
                                            raw,doc.content_type,req.headers.get("x-request-id",""))


def mount_admin(app, support, authorize, inbox):
    @app.get("/manage/tickets")
    def tickets(req:Request,before:int|None=None,state:str="",unread:bool=False):
        person=authorize(req)
        need(before is None or 0<before<2**63,"页码无效",400)
        return support.overview(before,state,inbox=inbox,person=person,unread=unread)

    @app.get("/manage/tickets/{number}")
    def view(number:str,req:Request):
        authorize(req)
        return support.detail(number)

    @app.get("/manage/tickets/{number}/photo")
    def photo(number:str,req:Request):
        authorize(req)
        return Response(support.detail(number,True),media_type="image/jpeg")

    @app.post("/manage/tickets/{number}")
    def act(number:str,req:Request,data:Action):
        authorize(req)
        return support.act(number,data)
