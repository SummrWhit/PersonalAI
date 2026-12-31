"""Run with python -m unittest -v test_p0. No real network or personal data."""
import os
import secrets
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
origin = "https://testserver"
user, token = secrets.token_urlsafe(36), secrets.token_urlsafe(36)
os.environ.update(PERSONALAI_DB=str(Path(tmp.name)/"test.db"), PERSONALAI_ORIGIN=origin,
                  PERSONALAI_USER_TOKEN=user, PERSONALAI_WORKER_TOKEN=token, PERSONALAI_URL=origin)
import server
import database
import manage
import worker


def client():
    return TestClient(server.app, base_url=origin, headers={"origin": origin})


class Contract(unittest.TestCase):
    def setUp(self):
        with database.db(True) as c:
            for table in ("tasks", "node", "records", "requests", "revisions"):
                c.execute("DELETE FROM " + table)
        self.web = client()
        self.agent = client()
        self.agent.headers["Authorization"] = "Bearer " + token
        self.assertTrue(self.web.post("/login", json={"token":user}).is_success)
        self.note = {"title":"计划", "body":"因维护时间不足，暂缓做游戏。", "prompt":"为什么暂缓？",
                     "key":str(uuid.uuid4())}
        r = self.web.post("/records", json=self.note)
        self.assertEqual(r.status_code, 200, r.text)
        self.tid, self.rid = r.json()["id"], r.json()["record_id"]
        self.finish = f"/worker/{self.tid}/complete"

    def get(self):
        return self.web.get("/tasks/"+self.tid).json()

    def claim(self):
        self.agent.post("/worker/heartbeat", json={"state":"ready","model":"fake"})
        return self.agent.post("/worker/claim").json()

    def test_restart_search_and_other_browser(self):
        database.migrate()
        self.assertEqual(self.web.post("/search",json={"q":"维护"}).json()["records"][0]["id"],self.rid)
        self.assertIsNone(self.agent.post("/worker/claim").json())
        job = self.claim()
        self.assertIsNone(self.claim())
        with patch.object(worker, "local", return_value={"response":'{"answer":"缺时间","quote":"维护时间不足"}'}):
            result = worker.generate(job)
        result["claim"] = job["claim"]
        for _ in range(2):
            self.assertEqual(self.agent.post(self.finish, json=result).status_code,200)
        phone = client()
        phone.post("/login",json={"token":user})
        tasks = phone.get("/records/"+self.rid).json()["tasks"]
        self.assertEqual(len(tasks),1)
        self.assertEqual(tasks[0]["quote"],"维护时间不足")
        self.assertEqual(tasks[0]["status"],"done")

    def test_unknown_evidence(self):
        self.agent.post(self.finish, json={"claim":self.claim()["claim"],"result":"900","quote":"预算900"})
        self.assertIn("未说明",self.get()["result"])
        self.assertIsNone(self.get()["quote"])

    def test_duplicate_and_conflict(self):
        self.assertEqual(self.web.post("/records",json=self.note).json()["id"],self.tid)
        self.assertEqual(self.web.post("/records",json={**self.note,"body":"改"}).status_code,409)
        self.assertEqual(len(self.web.post("/search",json={}).json()["records"]),1)

    def test_late_result(self):
        job = self.claim()
        self.assertTrue(self.agent.post(f"/worker/{self.tid}/renew",json={"claim":job["claim"]}).is_success)
        with database.db(True) as c:
            c.execute("UPDATE tasks SET lease=0")
        new = self.claim()
        for j, code in [(job,409),(new,200)]:
            r = self.agent.post(self.finish,json={"claim":j["claim"],"result":"x","quote":"维护"})
            self.assertEqual(r.status_code,code)

    def test_cancel(self):
        job = self.claim()
        self.web.post(f"/tasks/{self.tid}/cancel")
        self.assertEqual(self.agent.post(self.finish,json={"claim":job["claim"],"result":"x"}).status_code,409)
        self.assertEqual(self.get()["status"], "cancelled")

    def test_replace_and_ask(self):
        old = self.claim()
        new = dict(self.note,record_id=self.rid,version=1,key=str(uuid.uuid4()),body="新版本",prompt="")
        self.assertTrue(self.web.post("/records/replace",json=new).is_success)
        self.assertEqual(self.agent.post(self.finish,json={"claim":old["claim"],"result":"x"}).status_code,409)
        history = self.web.get("/records/"+self.rid+"/versions/1").json()
        self.assertEqual(history["body"], self.note["body"])
        self.assertEqual(history["tasks"][0]["status"],"cancelled")
        ask = dict(record_id=self.rid,version=1,key=str(uuid.uuid4()),prompt="内容？")
        self.assertEqual(self.web.post("/tasks",json=ask).status_code,409)
        self.assertTrue(self.web.post("/tasks",json=dict(ask,version=2)).is_success)
        self.assertEqual(self.claim()["body"],"新版本")

    def test_permissions(self):
        self.assertEqual(self.agent.get("/records/"+self.rid).status_code,401)
        self.assertEqual(self.web.post("/worker/claim").status_code,401)
        self.assertEqual(self.web.post("/logout",headers={"origin":"https://other.invalid"}).status_code,403)
        self.web.post("/logout")
        self.assertEqual(self.web.get("/records/"+self.rid).status_code,401)

    def test_restore_deletions(self):
        with tempfile.TemporaryDirectory() as d:
            src, dest = Path(d)/"snap.db", Path(d)/"restore.db"
            keep = self.web.post("/records",json=dict(self.note,key=str(uuid.uuid4()))).json()["record_id"]
            manage.backup(src)
            self.assertTrue(self.web.delete("/records/"+self.rid+"?version=1").is_success)
            manage.restore(src,database.JOURNAL,dest)
            with database.db(path=dest) as c:
                self.assertEqual([r[0] for r in c.execute("SELECT id FROM records")],[keep])
                self.assertIsNone(c.execute("SELECT id FROM tasks WHERE id=?",(self.tid,)).fetchone())

    def test_retries_bounded(self):
        for _ in range(database.MAX_TRIES):
            job = self.claim()
            self.agent.post(self.finish,json={"claim":job["claim"],"success":False})
            with database.db(True) as c:
                c.execute("UPDATE tasks SET available=0")
        self.assertIsNone(self.claim())
        self.assertEqual(self.get()["status"],"failed")

    def test_pause_and_missing_model(self):
        for state in ["paused","unavailable","busy"]:
            self.agent.post("/worker/heartbeat", json={"state":state,"model":"fake"})
            self.assertIsNone(self.agent.post("/worker/claim").json())
        self.assertEqual(self.get()["attempts"],0)

    def test_concurrent_claims(self):
        from concurrent.futures import ThreadPoolExecutor
        self.agent.post("/worker/heartbeat", json={"state":"ready","model":"fake"})
        def grab(_):
            return client().post("/worker/claim",headers={"Authorization":"Bearer "+token}).json()
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(grab,range(4)))
        self.assertEqual([r["id"] for r in results if r],[self.tid])

    def test_original_schema(self):
        path = Path(tmp.name)/"old.db"
        with database.db(True,path) as c:
            c.execute("""CREATE TABLE tasks (id TEXT PRIMARY KEY,prompt TEXT NOT NULL,
                       status TEXT NOT NULL,created REAL NOT NULL,lease REAL,claim TEXT,result TEXT)""")
            c.execute("INSERT INTO tasks VALUES('old','hello','done',0,NULL,NULL,'world')")
        with patch.object(database, "DB", path):
            database.migrate()
            self.assertEqual(self.web.get("/legacy").json()[0]["result"], "world")
