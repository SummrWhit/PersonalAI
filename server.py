import os, sqlite3, time, uuid, secrets
from contextlib import contextmanager
from fastapi import FastAPI, Header, HTTPException, Depends
from pydantic import BaseModel, Field

TOKEN = os.environ["PERSONALAI_TOKEN"]
if len(TOKEN) < 24 or TOKEN.startswith("replace-"):
    raise RuntimeError("Configure a strong PERSONALAI_TOKEN")
DB = os.getenv("PERSONALAI_DB", "tasks.db")
app = FastAPI()

@contextmanager
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()

with db() as c:
    c.execute("""CREATE TABLE IF NOT EXISTS tasks (
        id TEXT PRIMARY KEY, prompt TEXT NOT NULL, status TEXT NOT NULL,
        created REAL NOT NULL, lease REAL, claim TEXT, result TEXT
    )""")

def auth(authorization: str = Header(default="")):
    if not secrets.compare_digest(authorization.encode(), ("Bearer " + TOKEN).encode()):
        raise HTTPException(401)

class Task(BaseModel):
    prompt: str = Field(min_length=1, max_length=50000)

class Completion(BaseModel):
    claim: str
    result: str = Field(max_length=500000)
    success: bool = True

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/tasks", dependencies=[Depends(auth)])
def submit(task: Task):
    ident = str(uuid.uuid4())
    with db() as c:
        c.execute("INSERT INTO tasks(id,prompt,status,created) VALUES(?,?,?,?)",
                  (ident, task.prompt, "queued", time.time()))
    return {"id": ident, "status": "queued"}

@app.get("/tasks/{ident}", dependencies=[Depends(auth)])
def get_task(ident: str):
    with db() as c:
        row = c.execute("SELECT id,prompt,status,created,result FROM tasks WHERE id=?", (ident,)).fetchone()
    if row is None:
        raise HTTPException(404)
    return dict(row)

@app.post("/worker/claim", dependencies=[Depends(auth)])
def claim():
    now = time.time()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT id,prompt FROM tasks WHERE status='queued' OR (status='running' AND lease<?) ORDER BY created LIMIT 1", (now,)).fetchone()
        if row is None:
            return None
        key = str(uuid.uuid4())
        c.execute("UPDATE tasks SET status='running',lease=?,claim=? WHERE id=?", (now+900,key,row["id"]))
        return {**dict(row), "claim": key}

@app.post("/worker/{ident}/complete", dependencies=[Depends(auth)])
def complete(ident: str, data: Completion):
    with db() as c:
        cur = c.execute("UPDATE tasks SET status=?,result=?,claim=NULL,lease=NULL WHERE id=? AND claim=? AND status='running' AND lease>=?",
                        ("done" if data.success else "failed",data.result,ident,data.claim,time.time()))
        if cur.rowcount != 1:
            raise HTTPException(409, "Claim expired or invalid")
    return {"ok": True}
