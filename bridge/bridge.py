"""本地桥接服务：控制台 / 显示页 / 引擎 之间的命令总线。

  GET  /            自动化面板
  GET  /state       当前状态 JSON
  GET  /events      SSE 状态流（页面订阅）
  GET  /shot        当前帧 PNG（调试用）
  POST /cmd         {type, payload} 控制命令
  POST /result      战报回传
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs


class Bus:
    """极简发布订阅：状态 + 命令 + 事件日志。"""

    def __init__(self, history=200):
        self._lock = threading.Lock()
        self._subs = []
        self._history = history
        self.state = {"ts": 0, "phase": "idle", "round": 0, "detail": "", "running": False}
        self.pages = {}
        self.cmds = []
        self.cmd_seq = 0
        self.reports = {}
        self.events = []

    def subscribe(self):
        q = []
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def publish(self, kind, data=None):
        item = {"ts": time.time(), "kind": kind, "data": data}
        with self._lock:
            if kind == "cmd":
                self.cmd_seq += 1
                item = dict(item, id=self.cmd_seq)
                self.cmds.append({"id": self.cmd_seq, "ts": item["ts"], "data": data})
                if len(self.cmds) > 100:
                    del self.cmds[: len(self.cmds) - 100]
            self.events.append(item)
            if len(self.events) > self._history:
                del self.events[: len(self.events) - self._history]
            subs = list(self._subs)
        for q in subs:
            q.append(item)

    def set_state(self, **kw):
        with self._lock:
            self.state.update(kw)
            self.state["ts"] = time.time()
            snap = dict(self.state)
        self.publish("state", snap)
        return snap

    def hello(self, name):
        now = time.time()
        with self._lock:
            prev = self.pages.get(name)
            self.pages[name] = now
            fresh = prev is None or (now - prev) > 300
        # 只在「新接入 / 掉线后重新接入」时记一条，心跳不刷屏
        if fresh:
            self.publish("log", {"level": "info", "msg": "页面接入：%s" % name})
        return True

    def live_pages(self, ttl=90):
        now = time.time()
        return sorted(n for n, t in self.pages.items() if now - t < ttl)

    def report(self, page, data):
        with self._lock:
            self.reports[page] = {"ts": time.time(), "data": data}
        return True

    def poll_cmds(self, since):
        with self._lock:
            out = [c for c in self.cmds if c["id"] > since]
            return {"seq": self.cmd_seq, "cmds": out[-40:]}

    def snapshot(self):
        with self._lock:
            st = dict(self.state)
            st["subscribers"] = len(self._subs)
            now = time.time()
            st["pages"] = sorted(n for n, t in self.pages.items() if now - t < 90)
            st["reports"] = {k: v for k, v in self.reports.items() if now - v["ts"] < 120}
            return {"state": st, "events": self.events[-60:]}


def make_server(bus: Bus, engine, root_dir: str, host="127.0.0.1", port=8787):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _file(self, path, ctype="text/html; charset=utf-8"):
            if not os.path.exists(path):
                self._json({"error": "not found", "path": path}, 404)
                return
            with open(path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            p = u.path
            if p in ("/", "/index.html"):
                self._file(os.path.join(root_dir, "limbus-auto.html"))
            elif p == "/state":
                self._json(bus.snapshot())
            elif p == "/events":
                self._sse()
            elif p == "/shot":
                self._shot()
            elif p.startswith("/site/"):
                self._site(p[len("/site/"):])
            elif p == "/bridge-link.js":
                self._file(os.path.join(root_dir, "bridge-link.js"),
                           "application/javascript; charset=utf-8")
            elif p == "/overlay.js":
                self._file(os.path.join(root_dir, "overlay.js"),
                           "application/javascript; charset=utf-8")
            elif p == "/report":
                qs = parse_qs(u.query)
                page = (qs.get("page") or ["unknown"])[0]
                import json as _json
                try:
                    data = _json.loads((qs.get("d") or ["{}"])[0])
                except Exception:
                    data = {}
                bus.report(page, data)
                self._json({"ok": True})
            elif p == "/cmd/poll":
                qs = parse_qs(u.query)
                try:
                    since = int((qs.get("since") or ["0"])[0])
                except ValueError:
                    since = 0
                self._json(bus.poll_cmds(since))
            elif p == "/hello":
                qs = parse_qs(u.query)
                bus.hello((qs.get("page") or ["unknown"])[0])
                self._json({"ok": True})
            elif p == "/health":
                self._json({"ok": True, "ts": time.time()})
            else:
                self._json({"error": "unknown"}, 404)

        def _site(self, rel):
            """把 ../（limbus 工程根）当静态目录，显示页就能同源打开，不用 file://。"""
            from urllib.parse import unquote
            root = os.path.abspath(os.path.join(root_dir, ".."))
            path = os.path.abspath(os.path.join(root, unquote(rel)))
            if not path.startswith(root):
                self._json({"error": "forbidden"}, 403)
                return
            ext = os.path.splitext(path)[1].lower()
            ctype = {
                ".html": "text/html; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml",
                ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".wav": "audio/wav",
                ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf",
            }.get(ext, "application/octet-stream")
            self._file(path, ctype)

        def _shot(self):
            try:
                img = engine.snapshot_png()
                if img is None:
                    self._json({"error": "no frame"}, 503)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(img)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(img)
            except Exception as e:
                self._json({"error": str(e)}, 500)

        def _sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            q = bus.subscribe()
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                for item in bus.events[-20:]:
                    self._emit(item)
                last_ping = time.time()
                while True:
                    if q:
                        item = q.pop(0)
                        self._emit(item)
                    else:
                        if time.time() - last_ping > 15:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                            last_ping = time.time()
                        time.sleep(0.05)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                bus.unsubscribe(q)

        def _emit(self, item):
            payload = json.dumps(item, ensure_ascii=False)
            self.wfile.write(("data: " + payload + "\n\n").encode("utf-8"))
            self.wfile.flush()

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                body = {}
            p = urlparse(self.path).path
            if p == "/cmd":
                ok = engine.handle_cmd(body.get("type", ""), body.get("payload") or {})
                self._json({"ok": ok})
            elif p == "/hello":
                bus.hello(str(body.get("page") or "unknown"))
                self._json({"ok": True})
            elif p == "/result":
                bus.publish("result", body)
                self._json({"ok": True})
            else:
                self._json({"error": "unknown"}, 404)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv
