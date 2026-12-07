"""OBS WebSocket v5 最小客户端（标准库实现，不依赖 obs-websocket-py）。

用途：拿游戏源截图（后台/被遮挡也能拿）、切场景（抽人 / 战斗 / 结算）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time


class OBSError(RuntimeError):
    pass


class OBSClient:
    def __init__(self, host="127.0.0.1", port=4455, password="", timeout=5.0):
        self.host = host
        self.port = int(port)
        self.password = password or ""
        self.timeout = timeout
        self.sock = None
        self._buf = b""

    # ---------- 底层 WebSocket ----------
    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            "GET / HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())

        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OBSError("握手时连接被关闭（OBS WebSocket 没启用？）")
            head += chunk
        if b"101" not in head.split(b"\r\n", 1)[0]:
            raise OBSError("WebSocket 握手失败：" + head.split(b"\r\n", 1)[0].decode("latin1"))
        self._buf = head.split(b"\r\n\r\n", 1)[1]
        self._hello()
        return self

    def _raw_send(self, payload: bytes, opcode=0x1):
        mask = os.urandom(4)
        n = len(payload)
        header = bytearray([0x80 | opcode])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _read_exact(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OBSError("连接被关闭")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _recv_frame(self):
        b1, b2 = self._read_exact(2)
        opcode = b1 & 0x0F
        masked = b2 & 0x80
        ln = b2 & 0x7F
        if ln == 126:
            ln = struct.unpack(">H", self._read_exact(2))[0]
        elif ln == 127:
            ln = struct.unpack(">Q", self._read_exact(8))[0]
        mkey = self._read_exact(4) if masked else None
        data = self._read_exact(ln) if ln else b""
        if mkey:
            data = bytes(b ^ mkey[i % 4] for i, b in enumerate(data))
        return opcode, data

    def _recv_json(self):
        while True:
            opcode, data = self._recv_frame()
            if opcode == 0x8:
                raise OBSError("OBS 关闭了连接")
            if opcode == 0x9:
                self._raw_send(data, opcode=0xA)
                continue
            if opcode in (0x1, 0x2):
                return json.loads(data.decode("utf-8"))

    def _send_json(self, obj):
        self._raw_send(json.dumps(obj).encode("utf-8"))

    # ---------- 协议 ----------
    def _hello(self):
        msg = self._recv_json()
        if msg.get("op") != 0:
            raise OBSError("期望 Hello，收到 %r" % (msg.get("op"),))
        d = msg.get("d", {})
        auth = d.get("authentication")
        identify = {"rpcVersion": d.get("rpcVersion", 1), "eventSubscriptions": 0}
        if auth:
            if not self.password:
                raise OBSError("OBS 需要密码，但 config.json 里 obs.password 是空的")
            secret = base64.b64encode(
                hashlib.sha256((self.password + auth["salt"]).encode()).digest()
            ).decode()
            identify["authentication"] = base64.b64encode(
                hashlib.sha256((secret + auth["challenge"]).encode()).digest()
            ).decode()
        self._send_json({"op": 1, "d": identify})
        while True:
            msg = self._recv_json()
            if msg.get("op") == 2:
                return
            if msg.get("op") == 9:
                raise OBSError("OBS 拒绝认证：" + str(msg.get("d")))

    def request(self, request_type, request_data=None):
        rid = str(int(time.time() * 1000))
        self._send_json({"op": 6, "d": {"requestType": request_type,
                                        "requestId": rid,
                                        "requestData": request_data or {}}})
        while True:
            msg = self._recv_json()
            if msg.get("op") != 7:
                continue
            d = msg.get("d", {})
            if d.get("requestId") != rid:
                continue
            st = d.get("requestStatus", {})
            if not st.get("result"):
                raise OBSError("%s 失败：%s" % (request_type, st.get("comment") or st.get("code")))
            return d.get("responseData", {})

    # ---------- 常用 ----------
    def get_scene_list(self):
        return self.request("GetSceneList")

    def set_scene(self, name):
        return self.request("SetCurrentProgramScene", {"sceneName": name})

    def screenshot(self, source, width=0, height=0, fmt="png"):
        """返回 PIL.Image（需要 Pillow）。"""
        data = {"sourceName": source, "imageFormat": fmt}
        if width:
            data["imageWidth"] = int(width)
        if height:
            data["imageHeight"] = int(height)
        resp = self.request("GetSourceScreenshot", data)
        raw = base64.b64decode(resp["imageData"].split(",", 1)[-1])
        from io import BytesIO
        from PIL import Image
        return Image.open(BytesIO(raw)).convert("RGB")

    def sources(self):
        return self.request("GetInputList").get("inputs", [])

    def close(self):
        try:
            if self.sock:
                self._raw_send(b"", opcode=0x8)
                self.sock.close()
        except Exception:
            pass
        self.sock = None


def probe(host="127.0.0.1", port=4455, password=""):
    """能不能连上，返回 (ok, 信息)。"""
    c = OBSClient(host, port, password)
    try:
        c.connect()
        try:
            v = c.request("GetVersion")
            return True, "OBS %s / ws %s" % (v.get("obsVersion"), v.get("obsWebSocketVersion"))
        except Exception as e:
            return True, "已连接（%s）" % e
        finally:
            c.close()
    except Exception as e:
        return False, str(e)
