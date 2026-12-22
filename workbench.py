"""Full-access operators and their independent, durable notification inboxes."""
import hmac
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from store import digest, local_secret, need

PEOPLE = {"teacher": "老师 · 店主", "merchant": "商家管理员"}
SESSION_SECONDS = 3600


def new_key():
    return secrets.token_urlsafe(32).encode("ascii")


def rotate_key(folder, user):
    """Replace a single existing passcode atomically without printing it."""
    if user not in PEOPLE:
        raise ValueError("Unknown operator")
    folder = Path(folder)
    target = folder / (user + ".key")
    if not target.is_file():
        raise FileNotFoundError("Start the application first")
    tmp = tempfile.NamedTemporaryFile(dir=folder, prefix=".rotate-", delete=False)
    try:
        with tmp:
            tmp.write(new_key())
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, target)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class Operators:
    """Both roles have the same capabilities. Rotating a key revokes only its sessions."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.sessions = {}
        self.lock = threading.Lock()
        for name in PEOPLE:
            local_secret(self.folder, name + ".key", new_key)
        self._credentials()

    def _credentials(self):
        values = {}
        for name in PEOPLE:
            raw = (self.folder / (name + ".key")).read_bytes().strip()
            if not (30 <= len(raw) <= 100 and raw.isascii()):
                raise RuntimeError("Invalid operator credentials")
            values[name] = digest(raw.decode("ascii"))
        if len(set(values.values())) != len(PEOPLE):
            raise RuntimeError("Use distinct operator credentials")
        return values

    def login(self, password):
        key = digest(password)
        matches = [user for user, saved in self._credentials().items() if hmac.compare_digest(saved, key)]
        need(len(matches) == 1, "登录口令不正确", 403)
        user = matches[0]
        now = time.monotonic()
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions = {k: v for k, v in self.sessions.items() if v[2] > now}
            self.sessions[digest("Bearer " + token)] = (user, key, now + SESSION_SECONDS)
        return {"access": token, "user": user, "label": PEOPLE[user], "expiresIn": SESSION_SECONDS}

    def authenticate(self, request, logout=False):
        key = digest(request.headers.get("Authorization", ""))
        with self.lock:
            record = self.sessions.get(key)
            if record is None or record[2] <= time.monotonic():
                self.sessions.pop(key, None)
                need(False, "登录已过期，请重新登录", 401)
            name, password_hash, _ = record
            try:
                active = hmac.compare_digest(self._credentials()[name], password_hash)
            except (OSError, RuntimeError):
                active = False
            if logout or not active:
                self.sessions.pop(key, None)
            need(active, "口令已变更，请重新登录", 401)
            return name


class ReadReceipt(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    area: Literal["orders", "tickets"]
    through: int = Field(gt=0, le=9223372036854775807)
    all: bool = False


class Inbox:
    """One current notice per work item. Triggers run in the source transaction."""

    def __init__(self, store):
        self.store = store
        with store.db(True) as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS desk_notices(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, area TEXT NOT NULL,
                  ref TEXT NOT NULL, kind TEXT NOT NULL, UNIQUE(area,ref));
                CREATE TABLE IF NOT EXISTS desk_reads(
                  person TEXT NOT NULL, notice INTEGER NOT NULL REFERENCES desk_notices(id) ON DELETE CASCADE,
                  PRIMARY KEY(person,notice));
                CREATE TRIGGER IF NOT EXISTS desk_order AFTER INSERT ON sales BEGIN
                  INSERT INTO desk_notices(area,ref,kind) VALUES('orders',NEW.oid,'created');
                END;
                CREATE TRIGGER IF NOT EXISTS desk_paid AFTER UPDATE OF paid ON sales
                  WHEN OLD.paid IS NULL AND NEW.paid IS NOT NULL BEGIN
                  INSERT OR REPLACE INTO desk_notices(area,ref,kind) VALUES('orders',NEW.oid,
                      CASE WHEN NEW.status='review' THEN 'review' ELSE 'paid' END);
                END;
                CREATE TRIGGER IF NOT EXISTS desk_review AFTER UPDATE OF status ON sales
                  WHEN OLD.status!='review' AND NEW.status='review' BEGIN
                  INSERT OR REPLACE INTO desk_notices(area,ref,kind) VALUES('orders',NEW.oid,'review');
                END;
                CREATE TRIGGER IF NOT EXISTS desk_ticket AFTER INSERT ON tickets BEGIN
                  INSERT INTO desk_notices(area,ref,kind) VALUES('tickets',NEW.number,'new');
                END;
                INSERT INTO desk_notices(area,ref,kind)
                  SELECT 'orders',s.oid,CASE WHEN status='review' THEN 'review'
                    WHEN paid IS NOT NULL THEN 'paid' ELSE 'created' END FROM sales s
                  WHERE NOT EXISTS (SELECT 1 FROM desk_notices WHERE area='orders' AND ref=s.oid)
                  ORDER BY s.rowid;
                INSERT INTO desk_notices(area,ref,kind)
                  SELECT 'tickets',t.number,'new' FROM tickets t
                  WHERE NOT EXISTS (SELECT 1 FROM desk_notices WHERE area='tickets' AND ref=t.number)
                  ORDER BY t.rowid;
                COMMIT;
            """)

    def counts(self, person):
        result = {}
        with self.store.db() as db:
            for area in ("orders", "tickets"):
                row = db.execute("""SELECT count(*) unseen,coalesce(max(n.id),0) latest
                         FROM desk_notices n LEFT JOIN desk_reads r
                         ON n.id=r.notice AND r.person=?
                         WHERE n.area=? AND r.notice IS NULL""", (person, area)).fetchone()
                last = db.execute("SELECT id,kind FROM desk_notices WHERE area=? ORDER BY id DESC LIMIT 1",
                                  (area,)).fetchone()
                result[area] = dict(row, cursor=last["id"] if last else 0, kind=last["kind"] if last else "")
            result["orders"]["pending"] = db.execute(
                "SELECT count(*) FROM sales WHERE status='review'").fetchone()[0]
            result["tickets"]["pending"] = db.execute(
                "SELECT count(*) FROM tickets WHERE status IN ('new','handling','unknown','sending')").fetchone()[0]
        return result

    @staticmethod
    def label(db, person, area, rows, field):
        if not rows:
            return
        marks = ",".join("?" for _ in rows)
        unread = db.execute("""SELECT n.ref,n.id,n.kind FROM desk_notices n
                LEFT JOIN desk_reads r ON n.id=r.notice AND r.person=?
                WHERE r.notice IS NULL AND n.area=? AND n.ref IN (""" + marks + ")",
                (person, area, *(row[field] for row in rows))).fetchall()
        lookup = {r["ref"]: {"id": r["id"], "kind": r["kind"]} for r in unread}
        for row in rows:
            row["notice"] = lookup.get(row[field])

    def read(self, person, receipt):
        # The client's cursor is an upper bound. Newer notifications always survive.
        comparison = "<=" if receipt.all else "="
        with self.store.db(True) as db:
            db.execute("""INSERT OR IGNORE INTO desk_reads(person,notice)
                SELECT ?,id FROM desk_notices WHERE area=? AND id """ + comparison + " ?",
                (person, receipt.area, receipt.through))
        return self.counts(person)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Rotate one merchant login passcode")
    parser.add_argument("--rotate", choices=tuple(PEOPLE), required=True)
    args = parser.parse_args()
    rotate_key(Path(__file__).resolve().parent / "private", args.rotate)
    print(f"Updated private/{args.rotate}.key")
