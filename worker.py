import os, time
import requests

BASE = os.environ["PERSONALAI_URL"].rstrip("/")
TOKEN = os.environ["PERSONALAI_TOKEN"]
MODEL = os.getenv("PERSONALAI_MODEL", "qwen2.5:7b")
OLLAMA = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
session = requests.Session()
session.headers["Authorization"] = "Bearer " + TOKEN

def post(path, payload=None):
    r = session.post(BASE + path, json=payload, timeout=15)
    r.raise_for_status()
    return r.json()

while True:
    try:
        task = post("/worker/claim")
        if task is None:
            time.sleep(5)
            continue
        try:
            r = requests.post(OLLAMA + "/api/generate",
                json={"model": MODEL, "prompt": task["prompt"], "stream": False}, timeout=600)
            r.raise_for_status()
            result, success = r.json()["response"], True
        except (requests.RequestException, KeyError, ValueError):
            result, success = "Local inference failed", False
        post("/worker/" + task["id"] + "/complete",
             {"claim": task["claim"], "result": result, "success": success})
    except requests.RequestException:
        time.sleep(10)
