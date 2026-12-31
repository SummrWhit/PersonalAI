"""PersonalAI P0. Run a single ASGI process behind a trusted HTTPS proxy."""
import hashlib
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from database import db, erase, expire, info, migrate, LEASE, MAX_TRIES

ORIGIN = os.environ["PERSONALAI_ORIGIN"].rstrip("/")
parsed = urlsplit(ORIGIN)
if not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username:
    raise RuntimeError("Expected canonical origin without a path")
SECURE = parsed.scheme == "https"
if not SECURE and not (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1")):
    raise RuntimeError("HTTPS required outside loopback")
USER = os.environ["PERSONALAI_USER_TOKEN"]
WORKER = os.environ["PERSONALAI_WORKER_TOKEN"]
if USER == WORKER or any(len(v)<32 or not v.isascii() or v.startswith("replace-") for v in (USER, WORKER)):
    raise RuntimeError("Two independent random ASCII secrets of at least 32 characters required")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
static = Path(__file__).with_name("static")
app.mount("/static", StaticFiles(directory=static), name="static")
migrate()
sessions = {}
failures = []
lock = threading.Lock()
COOKIE = "__Host-personai" if SECURE else "personai"
TTL = 12 * 3600


@app.middleware("http")
async def protect(request: Request, call_next):
    response = await call_next(request)
    response.headers.update({
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    })
    return response


def same_origin(request: Request):
    if request.method != "GET" and request.headers.get("origin") != ORIGIN:
        raise HTTPException(403, "Invalid origin")


def owner(request: Request):
    same_origin(request)
    with lock:
        if sessions.get(request.cookies.get(COOKIE), 0) <= time.time():
            raise HTTPException(401)


def worker(request: Request):
    auth = request.headers.get("authorization", "")
    if not secrets.compare_digest(auth.encode(), ("Bearer " + WORKER).encode()):
        raise HTTPException(401)


class Login(BaseModel):
    token: str = Field(max_length=512)


@app.get("/")
def home():
    return FileResponse(static / "index.html")


@app.get("/health")
def health():
    with db() as c:
        c.execute("SELECT 1 FROM tasks LIMIT 1")
    return {"ok": True}


@app.post("/login")
def login(data: Login, request: Request, response: Response):
    same_origin(request)
    now = time.time()
    with lock:
        failures[:] = [t for t in failures if now - t < 60]
        if len(failures) >= 10:
            raise HTTPException(429)
        if not secrets.compare_digest(data.token.encode(), USER.encode()):
            failures.append(now)
            raise HTTPException(401)
        for key in list(sessions):
            if sessions[key] <= now:
                sessions.pop(key)
        key = secrets.token_urlsafe(32)
        sessions[key] = now + TTL
    response.set_cookie(COOKIE, key, max_age=TTL, secure=SECURE, httponly=True, samesite="strict")
    return {"ok": True}


@app.post("/logout", dependencies=[Depends(owner)])
def logout(request: Request, response: Response):
    with lock:
        sessions.pop(request.cookies.get(COOKIE), None)
    response.delete_cookie(COOKIE, secure=SECURE, httponly=True, samesite="strict")
    return {"ok": True}


class Record(BaseModel):
    key: uuid.UUID
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=6000)
    url: str = Field("", max_length=2000)
    prompt: str = Field("", max_length=1000)


class Question(BaseModel):
    key: uuid.UUID
    record_id: uuid.UUID
    version: int = Field(ge=1)
    prompt: str = Field(min_length=1, max_length=1000)


class Revision(Record):
    record_id: uuid.UUID
    version: int = Field(ge=1)


def current(c, rid, version=None):
    row = c.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
    if not row:
        raise HTTPException(404)
    if version is not None and row["version"] != version:
        raise HTTPException(409, "Source changed")
    return row


def save(data):
    key = str(data.key)
    digest = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    now = time.time()
    with db(True) as c:
        previous = c.execute("SELECT * FROM requests WHERE key=?", (key,)).fetchone()
        if previous:
            if previous["digest"] != digest:
                raise HTTPException(409, "Used request key")
            return {"record_id": previous["record_id"], "id": previous["task_id"]}
        rid = str(data.record_id) if hasattr(data, "record_id") else str(uuid.uuid4())
        version = getattr(data, "version", 1)
        if isinstance(data, (Question, Revision)):
            current(c, rid, version)
        if isinstance(data, Record):
            if not data.title.strip() or not data.body.strip():
                raise HTTPException(422, "Empty source")
            if data.url and not data.url.startswith(("https://", "http://")):
                raise HTTPException(422, "Invalid source URL")
            if isinstance(data, Revision):
                c.execute("""INSERT INTO revisions(id,title,body,url,version,updated)
                           SELECT id,title,body,url,version,updated FROM records WHERE id=?""", (rid,))
                c.execute("""UPDATE tasks SET status='cancelled',claim=NULL,lease=NULL
                           WHERE record_id=? AND status IN ('queued','running')""", (rid,))
                c.execute("DELETE FROM records WHERE id=?", (rid,))
                version += 1
            c.execute("INSERT INTO records VALUES (?,?,?,?,?,?)",
                      (rid, data.title.strip(), data.body.strip(), data.url, version, now))
        elif not data.prompt.strip():
            raise HTTPException(422, "Empty question")
        tid = None
        if data.prompt.strip():
            tid = str(uuid.uuid4())
            c.execute("""INSERT INTO tasks(id,prompt,status,created,record_id,version)
                       VALUES (?,?,'queued',?,?,?)""", (tid, data.prompt.strip(), now, rid, version))
        c.execute("INSERT INTO requests VALUES (?,?,?,?)", (key, digest, rid, tid))
        return {"record_id": rid, "id": tid}


@app.post("/records", dependencies=[Depends(owner)])
def create_record(data: Record):
    return save(data)


@app.post("/records/replace", dependencies=[Depends(owner)])
def replace_record(data: Revision):
    return save(data)


@app.post("/tasks", dependencies=[Depends(owner)])
def submit(data: Question):
    return save(data)


@app.delete("/records/{rid}", dependencies=[Depends(owner)])
def delete_record(rid: str, version: int):
    with db(True) as c:
        current(c, rid, version)
        erase(c, rid, version)
    return {"ok": True}


class Search(BaseModel):
    q: str = Field("", max_length=200)
    offset: int = Field(0, ge=0)


@app.post("/search", dependencies=[Depends(owner)])
def search(data: Search):
    # POST keeps personal search terms out of access logs.
    with db() as c:
        rows = c.execute("""SELECT id,title,substr(body,1,88) AS preview,updated,
            (SELECT count(*) FROM tasks t WHERE t.record_id=r.id
             AND t.status IN ('queued','running')) AS pending
            FROM records r WHERE instr(lower(title),lower(?)) OR instr(lower(body),lower(?))
            ORDER BY updated DESC,id LIMIT 51 OFFSET ?""", (data.q, data.q, data.offset)).fetchall()
        return {"records": [dict(r) for r in rows[:50]], "more": len(rows)>50, "node": info(c)}


PUBLIC = "id,prompt,status,created,record_id,version,result,quote,attempts,model"


@app.get("/records/{rid}", dependencies=[Depends(owner)])
def read_record(rid: str):
    with db() as c:
        c.execute("BEGIN")
        record = dict(current(c, rid))
        record["tasks"] = [dict(r) for r in c.execute(
            f"SELECT {PUBLIC} FROM tasks WHERE record_id=? AND version=? ORDER BY created DESC",
            (rid, record["version"]))]
        return record


@app.get("/records/{rid}/versions/{version}", dependencies=[Depends(owner)])
def history(rid: str, version: int):
    with db() as c:
        c.execute("BEGIN")
        row = c.execute("SELECT * FROM revisions WHERE id=? AND version=?", (rid,version)).fetchone()
        if not row:
            raise HTTPException(404)
        return {**dict(row), "tasks": [dict(r) for r in c.execute(
            f"SELECT {PUBLIC} FROM tasks WHERE record_id=? AND version=? ORDER BY created DESC",
            (rid,version))]}


@app.get("/legacy", dependencies=[Depends(owner)])
def legacy(offset: int = 0):
    with db() as c:
        return [dict(r) for r in c.execute(
            f"SELECT {PUBLIC} FROM tasks WHERE record_id IS NULL ORDER BY created DESC LIMIT 50 OFFSET ?",
            (max(0, offset),))]


@app.get("/tasks/{tid}", dependencies=[Depends(owner)])
def task(tid: str):
    with db() as c:
        row = c.execute(f"SELECT {PUBLIC} FROM tasks WHERE id=?", (tid,)).fetchone()
        if not row:
            raise HTTPException(404)
        return dict(row)


@app.post("/tasks/{tid}/cancel", dependencies=[Depends(owner)])
def cancel(tid: str):
    with db(True) as c:
        if not c.execute("""UPDATE tasks SET status='cancelled',claim=NULL,lease=NULL WHERE id=?
                          AND status IN ('queued','running')""", (tid,)).rowcount:
            raise HTTPException(409)
    return {"ok": True}


class Heartbeat(BaseModel):
    model: str = Field(min_length=1, max_length=160)
    state: Literal["ready", "busy", "paused", "unavailable"]


@app.post("/worker/heartbeat", dependencies=[Depends(worker)])
def heartbeat(data: Heartbeat):
    with db(True) as c:
        c.execute("INSERT OR REPLACE INTO node VALUES (1,?,?,?)",
                  (data.model, data.state, time.time()))
    return {"ok": True}


@app.post("/worker/claim", dependencies=[Depends(worker)])
def claim():
    with db(True) as c:
        now = time.time()
        expire(c, now)
        node = info(c)
        if node["state"] != "ready":
            return None
        row = c.execute("""SELECT t.id,t.prompt,r.body FROM tasks t
                 LEFT JOIN records r ON r.id=t.record_id AND r.version=t.version
                 WHERE t.status='queued' AND t.available<=?
                 AND (t.record_id IS NULL OR r.id IS NOT NULL)
                 ORDER BY t.created LIMIT 1""", (now,)).fetchone()
        if not row:
            return None
        key = secrets.token_urlsafe(32)
        c.execute("""UPDATE tasks SET status='running',claim=?,lease=?,attempts=attempts+1,
                   model=? WHERE id=?""", (key, now+LEASE, node["model"], row["id"]))
        return {**dict(row), "claim": key, "lease_seconds": LEASE}


class Lease(BaseModel):
    claim: str = Field(min_length=1, max_length=128)


@app.post("/worker/{tid}/renew", dependencies=[Depends(worker)])
def renew(tid: str, data: Lease):
    with db(True) as c:
        now = time.time()
        if not c.execute("""UPDATE tasks SET lease=? WHERE id=? AND claim=?
                         AND status='running' AND lease>?""",
                         (now+LEASE, tid, data.claim, now)).rowcount:
            raise HTTPException(409)
    return {"ok": True}


class Completion(Lease):
    result: str = Field("", max_length=50000)
    quote: str = Field("", max_length=6000)
    success: bool = True


@app.post("/worker/{tid}/complete", dependencies=[Depends(worker)])
def complete(tid: str, data: Completion):
    receipt = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    with db(True) as c:
        now = time.time()
        row = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if row and row["receipt"] == receipt:
            return {"ok": True}
        if (not row or row["status"] != "running" or row["lease"] <= now
                or row["claim"] != data.claim):
            raise HTTPException(409, "Claim expired or invalid")
        result, quote = data.result.strip(), data.quote.strip()
        status = "done"
        if not data.success or not result:
            status = "failed" if row["attempts"] >= MAX_TRIES else "queued"
            result, quote = None, None
        elif row["record_id"]:
            body = current(c, row["record_id"], row["version"])["body"]
            if not quote or quote not in body:
                result, quote = "现有资料未说明，或模型未提供可核对的原文。", None
        c.execute("""UPDATE tasks SET status=?,result=?,quote=?,receipt=?,claim=NULL,
                 lease=NULL,available=? WHERE id=?""",
                  (status, result, quote, receipt, now+5*row["attempts"], tid))
    return {"ok": True}
