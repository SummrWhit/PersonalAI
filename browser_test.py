"""Browser + real worker against the test NAS process. Stub only the model."""
import os
import secrets
import shutil
import socket
import tempfile
import threading
import time

import uvicorn
from playwright.sync_api import sync_playwright, expect


def main():
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
        secret = secrets.token_urlsafe(40)
        os.environ.update(PERSONALAI_DB=tmp+"/browser.db", PERSONALAI_ORIGIN=origin,
                          PERSONALAI_URL=origin, PERSONALAI_USER_TOKEN=secret,
                          PERSONALAI_WORKER_TOKEN=secrets.token_urlsafe(40))
        import worker
        from server import app
        svc = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=svc.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        for _ in range(100):
            if svc.started:
                break
            time.sleep(.05)
        assert svc.started
        with sync_playwright() as pw:
            chrome = pw.chromium.launch(executable_path=shutil.which("google-chrome"))
            errors = []
            def login(width):
                page = chrome.new_page(viewport={"width":width, "height":840})
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(origin)
                page.fill("#secret",secret)
                page.click("#login button")
                expect(page.locator("#desk")).to_be_visible()
                return page
            p = login(1280)
            p.fill("#title","示例笔记")
            p.fill("#body","因维护时间不足，暂缓做游戏。")
            p.fill("#prompt","为什么暂缓？")
            p.click("#save")
            expect(p.locator("#answers")).to_contain_text("排队中")
            p.close()
            worker.heartbeat("ready")
            task = worker.post("claim")
            def fake(path, data):
                assert path == "/api/generate"
                assert "维护时间不足" in data["prompt"]
                return {"response":'{"answer":"没有足够的维护时间。","quote":"维护时间不足"}'}
            worker.local = fake
            worker.process(task)
            phone = login(390)
            phone.fill("#query","找不到的词语")
            expect(phone.locator("#notes")).to_contain_text("没有匹配")
            phone.fill("#query","维护")
            phone.click(".entry")
            expect(phone.locator("#answers")).to_contain_text("没有足够的维护时间")
            phone.click(".citation")
            expect(phone.locator("#source mark")).to_have_text("维护时间不足")
            assert phone.evaluate("document.documentElement.scrollWidth <= innerWidth")
            phone.fill("#question","第二个问题")
            phone.click("#ask button")
            phone.get_by_text("取消任务",exact=True).click()
            expect(phone.locator("#answers")).to_contain_text("已取消")
            phone.on("dialog", lambda dialog: dialog.accept())
            phone.click("#edit")
            phone.fill("#body","更新后的原文")
            phone.click("#save")
            expect(phone.locator("#source")).to_have_text("更新后的原文")
            phone.click("#versions summary")
            expect(phone.locator("#archive")).to_contain_text("没有足够的维护时间")
            phone.click("#remove")
            expect(phone.locator("#notes")).to_contain_text("保存的笔记会出现在这里")
            phone.click("#logout")
            expect(phone.locator("#gate")).to_be_visible()
            assert not errors, errors
            chrome.close()
        svc.should_exit = True
        thread.join(5)
        print("PASS: desktop to mobile, worker transport, Chinese search, citation, cancel, logout")


if __name__ == "__main__":
    main()
