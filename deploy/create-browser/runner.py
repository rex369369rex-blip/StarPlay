import base64
import ctypes
import json
import os
import select
import signal
import socket
import subprocess
import sys
from pathlib import Path
from socketserver import BaseRequestHandler, UnixStreamServer
from time import monotonic

from playwright.sync_api import Error, sync_playwright


POLICY = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; "
    "font-src data:; base-uri 'none'; form-action 'none'"
)
ORIGIN = "http://game.test/"


def reap_browser_children():
    """测试服务逐个执行请求，回收超时后脱离工作进程组的浏览器子进程。"""
    children_path = Path(f"/proc/self/task/{os.getpid()}/children")
    while children := children_path.read_text().split():
        for child in map(int, children):
            try:
                os.kill(child, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for child in map(int, children):
            try:
                os.waitpid(child, 0)
            except ChildProcessError:
                pass


def test_game(html, steps):
    errors = []
    results = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path="/usr/bin/chromium")
        try:
            context = browser.new_context(viewport={"width": 900, "height": 600}, service_workers="block")
            page = context.new_page()
            page.set_default_timeout(2000)

            def route_request(route):
                if route.request.url == ORIGIN:
                    route.fulfill(
                        body=html.encode(), content_type="text/html; charset=utf-8",
                        headers={"Content-Security-Policy": POLICY},
                    )
                else:
                    route.abort()

            context.route("**/*", route_request)
            def record_error(error):
                if len(errors) < 20:
                    errors.append(str(error)[:500])
            page.on("pageerror", record_error)
            try:
                page.goto(ORIGIN, wait_until="load", timeout=3500)
                if not page.locator("body").inner_text().strip() and not page.locator("canvas").count():
                    errors.append("页面没有可见文字或游戏画布。")
                for step in steps:
                    action, target = step["action"], step["target"]
                    if action == "press":
                        page.keyboard.press(target)
                    else:
                        if not target.startswith("#") or not target[1:].replace("-", "").replace("_", "").isalnum():
                            raise ValueError("测试目标须为 CSS ID。")
                        element = page.locator(target)
                        if action == "click":
                            element.click()
                        elif not element.is_visible() or step["text"] not in element.inner_text():
                            raise ValueError(f"{target} 中未显示 {step['text']}。")
                    results.append(step)
            except (Error, ValueError) as error:
                errors.append(str(error)[:1000])
            try:
                screenshot = base64.b64encode(page.screenshot(timeout=3000)).decode()
            except Error:
                screenshot = None
            return {"ok": not errors, "errors": errors, "steps": results, "screenshot": screenshot}
        finally:
            browser.close()


class TestRequest(BaseRequestHandler):
    def handle(self):
        with self.request.makefile("rwb") as stream:
            try:
                output = self.execute(stream.readline(5_000_000))
                if output is not None:
                    stream.write(output.rstrip(b"\n") + b"\n")
            except OSError:
                return

    def execute(self, payload):
        deadline = monotonic() + 180
        with subprocess.Popen(
            [sys.executable, __file__, "--worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            start_new_session=True,
        ) as worker:
            data = payload
            while True:
                try:
                    remaining = deadline - monotonic()
                    output, _ = worker.communicate(data, timeout=max(0.01, min(0.25, remaining)))
                    reap_browser_children()
                    return output if worker.returncode == 0 else b'{"infrastructure_error":true}'
                except subprocess.TimeoutExpired:
                    data = None
                    ready, _, _ = select.select([self.request], [], [], 0)
                    disconnected = bool(ready) and not self.request.recv(1, socket.MSG_PEEK)
                    if disconnected or monotonic() >= deadline:
                        try:
                            os.killpg(worker.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        worker.communicate()
                        reap_browser_children()
                        return None if disconnected else b'{"timeout":true}'


if __name__ == "__main__":
    if "--worker" in sys.argv:
        try:
            data = json.load(sys.stdin)
            result = test_game(data["html"], data["steps"][:5])
        except (Error, ValueError, KeyError, OSError):
            result = {"infrastructure_error": True}
        print(json.dumps(result))
        raise SystemExit
    address = Path("/create-browser/browser.sock")
    if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) != 0:
        raise RuntimeError("Unable to configure browser child process cleanup")
    address.unlink(missing_ok=True)
    with UnixStreamServer(str(address), TestRequest) as server:
        os.chmod(address, 0o666)
        server.serve_forever()
