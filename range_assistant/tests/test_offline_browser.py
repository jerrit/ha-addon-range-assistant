"""Range Mode offline end to end, in a real (headless) Chrome.

Needs google-chrome or chromium on PATH and the websocket-client package; it is
skipped otherwise (`pip install websocket-client` to run it). Network loss is
simulated with CDP request interception: every /api/ request is aborted, the
same as pulling the connection, while the page itself stays loaded. Set
RA_SHOTS=/some/dir to also save screenshots of the status states.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import pytest

websocket = pytest.importorskip("websocket")
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
pytestmark = pytest.mark.skipif(CHROME is None, reason="Chrome is not installed")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Server:
    def __init__(self, tmp):
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}/"
        env = {**os.environ, "DATA_DIR": str(tmp / "data"), "MQTT_ENABLED": "false", "RECALL_WATCH": "false"}
        env.pop("OPTIONS_PATH", None)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--port", str(self.port), "--log-level", "warning"],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            try:
                urllib.request.urlopen(self.base + "api/health", timeout=1)
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("server did not start")

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as reply:
            raw = reply.read()
            return json.loads(raw) if raw else None

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except Exception:
            self.proc.kill()


class Browser:
    """A tiny CDP client: one reader thread, request interception with a switchable network mode."""

    def __init__(self):
        self.port = _free_port()
        self.profile = tempfile.mkdtemp(prefix="ra-e2e-")
        self.proc = subprocess.Popen(
            [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--user-data-dir={self.profile}",
             f"--remote-debugging-port={self.port}", "--window-size=390,844", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        tabs = None
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=1))
                break
            except Exception:
                time.sleep(0.1)
        tab = next(t for t in tabs if t["type"] == "page")
        self.ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=30)
        self.n = 0
        self.waiting: dict[int, dict] = {}
        self.cond = threading.Condition()
        self.mode = "pass"  # pass | abort | slow
        self.delay = 2.0
        self.blocked = 0
        self.alive = True
        threading.Thread(target=self._read, daemon=True).start()
        self.call("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=2, mobile=True)
        self.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "dark"}])
        self.call("Page.enable")
        self.call("Fetch.enable", patterns=[{"urlPattern": "*/api/*"}])

    def _send(self, method, params):
        with self.cond:
            self.n += 1
            ident = self.n
        self.ws.send(json.dumps({"id": ident, "method": method, "params": params}))
        return ident

    def _read(self):
        while self.alive:
            try:
                message = json.loads(self.ws.recv())
            except Exception:
                return
            if "id" in message:
                with self.cond:
                    self.waiting[message["id"]] = message
                    self.cond.notify_all()
            elif message.get("method") == "Fetch.requestPaused":
                request_id = message["params"]["requestId"]
                if self.mode == "abort":
                    self.blocked += 1
                    self._send("Fetch.failRequest", {"requestId": request_id, "errorReason": "InternetDisconnected"})
                elif self.mode == "slow":
                    threading.Timer(self.delay, lambda rid=request_id: self._send("Fetch.continueRequest", {"requestId": rid})).start()
                else:
                    self._send("Fetch.continueRequest", {"requestId": request_id})

    def call(self, method, **params):
        ident = self._send(method, params)
        deadline = time.time() + 30
        with self.cond:
            while ident not in self.waiting:
                if time.time() > deadline:
                    raise TimeoutError(method)
                self.cond.wait(0.5)
            return self.waiting.pop(ident).get("result", {})

    def js(self, expression):
        out = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        return out.get("result", {}).get("value")

    def wait_for(self, expression, timeout=30, label=""):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.js(expression):
                return
            time.sleep(0.15)
        raise AssertionError(f"timed out waiting for {label or expression}")

    def shot(self, path):
        time.sleep(1.0)  # let the counters finish rolling
        data = self.call("Page.captureScreenshot", format="png")["data"]
        with open(path, "wb") as handle:
            handle.write(base64.b64decode(data))

    def close(self):
        self.alive = False
        with contextlib.suppress(Exception):
            self.ws.close()
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except Exception:
            self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)


@pytest.fixture
def stack(tmp_path):
    server = Server(tmp_path)
    browser = Browser()
    try:
        yield server, browser
    finally:
        browser.close()
        server.stop()


def _status(browser):
    return browser.js("(document.querySelector('#sync-status span')||{}).textContent")


def _click(browser, selector):
    assert browser.js(f"(()=>{{const b=document.querySelector({json.dumps(selector)});if(!b)return false;b.click();return true}})()"), selector


def test_taps_survive_losing_the_connection_a_reload_and_a_pending_end(stack):
    server, browser = stack
    shots = os.environ.get("RA_SHOTS")
    if shots:
        os.makedirs(shots, exist_ok=True)
    gun = server.call("POST", "api/firearms", {"make": "Demo", "model": "Pistol 9", "caliber": "9mm", "serial": "DEMO-0001"})
    server.call("POST", f"api/firearms/{gun['id']}/magazines", {"capacity": 15, "count": 4, "label": "Demo mag"})
    session = server.call("POST", "api/sessions", {"guns": [gun["id"]], "location": "Demo Range"})
    sid = session["id"]

    def server_view():
        return server.call("GET", f"api/sessions/{sid}")

    def wait_server(total, timeout=45):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if server_view()["total_rounds"] == total:
                return
            time.sleep(0.2)
        raise AssertionError(f"server never reached {total}, has {server_view()['total_rounds']}")

    browser.call("Page.navigate", url=server.base + "#/session")
    browser.wait_for("!!document.querySelector('[data-action=mag]')", label="Range Mode to draw")
    browser.wait_for("document.querySelector('#sync-status span').textContent==='Saved'")
    assert browser.js("window.confirm = () => true; true")

    # 1. Online: three mags land on the server and the status stays calm.
    for _ in range(3):
        _click(browser, "[data-action=mag]")
    browser.wait_for("document.querySelector('#session-total').dataset.value==='45'")
    wait_server(45)
    browser.wait_for("document.querySelector('#sync-status span').textContent==='Saved'")
    if shots:
        browser.shot(os.path.join(shots, "range-mode-saved.png"))

    # 2. Slow network: the pill says Saving….
    browser.mode = "slow"
    browser.delay = 4.0
    _click(browser, "[data-action=mag]")
    browser.wait_for("document.querySelector('#session-total').dataset.value==='60'", label="instant local update")
    browser.wait_for("document.querySelector('#sync-status span').textContent==='Saving…'", timeout=5)
    if shots:
        browser.shot(os.path.join(shots, "range-mode-saving.png"))
    wait_server(60)
    browser.wait_for("document.querySelector('#sync-status span').textContent==='Saved'", timeout=20)

    # 3. The connection drops: taps still count instantly, the server hears nothing.
    browser.mode = "abort"
    for _ in range(4):
        _click(browser, "[data-action=mag]")          # +60
    _click(browser, "[data-action=quick][data-n='5']")  # +5
    _click(browser, "[data-action=quick][data-n='-1']")  # -1
    browser.wait_for("document.querySelector('#session-total').dataset.value==='124'")
    browser.wait_for("/^Offline: 6 taps waiting$/.test(document.querySelector('#sync-status span').textContent)", timeout=10)
    assert server_view()["total_rounds"] == 60
    # Undo one tap while offline (the -1 quick tap).
    _click(browser, "[data-action=session-undo]")
    browser.wait_for("document.querySelector('#session-total').dataset.value==='125'")
    browser.wait_for("document.querySelector('#sync-status span').textContent==='Offline: 5 taps waiting'", timeout=5)
    if shots:
        browser.shot(os.path.join(shots, "range-mode-offline.png"))
    assert server_view()["total_rounds"] == 60

    # 4. The app is closed and reopened while still offline: the local session comes back.
    browser.call("Page.navigate", url=server.base + "#/session")
    browser.call("Page.reload")
    browser.wait_for("!!document.querySelector('#session-total')", label="reopened Range Mode")
    browser.wait_for("document.querySelector('#session-total').dataset.value==='125'", label="restored local totals")
    browser.wait_for("/^Offline: \\d+ taps? waiting$/.test(document.querySelector('#sync-status span').textContent)", timeout=10)
    assert server_view()["total_rounds"] == 60

    # 5. Signal returns: the queue flushes by itself, and the count is exact.
    browser.mode = "pass"
    browser.wait_for("!Live.hasPending()", timeout=45, label="queue to flush")
    wait_server(125, timeout=5)
    browser.wait_for("document.querySelector('#sync-status span').textContent==='Saved'", timeout=5)
    final = server_view()
    assert final["total_rounds"] == 125
    assert final["tap_count"] == 3 + 1 + 4 + 1  # the +5 stays, the -1 and its undo never reached the server as taps that count
    assert browser.js("document.querySelector('#session-total').dataset.value") == "125"

    # 6. Cease fire while offline becomes a pending end, then completes when back online.
    assert browser.js("window.confirm = () => true; true")  # the reload reset it
    browser.mode = "abort"
    _click(browser, "[data-action=quick][data-n='10']")
    browser.wait_for("document.querySelector('#session-total').dataset.value==='135'")
    _click(browser, "[data-action=session-end]")
    browser.wait_for("/Offline/.test(document.querySelector('#sync-status span').textContent)", timeout=10)
    browser.wait_for("!document.querySelector('#sync-hint').hidden", timeout=10)
    assert server_view()["status"] == "active"
    if shots:
        browser.shot(os.path.join(shots, "range-mode-ending-offline.png"))
    browser.mode = "pass"
    browser.wait_for("location.hash.indexOf('#/range/')===0", timeout=45, label="range day to be created")
    days = server.call("GET", "api/range-days")
    assert len(days) == 1
    assert days[0]["total_rounds"] == 135
    assert server_view()["status"] == "ended"
    assert browser.js("localStorage.getItem('ra-live-session-v1')") is None
