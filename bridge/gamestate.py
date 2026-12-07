"""游戏状态源：从 BepInEx 插件 LimbusAutoBridge 直接读内存里的战斗数据。

插件在游戏进程里（BepInEx/plugins/LimbusAutoBridge.dll），
把 StageController / BattleObjectManager 的数据每 250ms 序列化一次，
本地 127.0.0.1:8790/state 直接取。

这比模板匹配可靠得多：不用认图，直接拿回合数、血量、每个技能槽用什么技能。
"""
from __future__ import annotations

import json
import time
import urllib.request

DEFAULT_PORT = 8790


class GameState:
    def __init__(self, host="127.0.0.1", port=DEFAULT_PORT, timeout=0.8):
        self.url = "http://%s:%d/state" % (host, port)
        self.timeout = timeout
        self.last = None
        self.last_ts = 0.0
        self.available = False
        self.error = ""

    def poll(self, max_age=0.0):
        """取一次状态。max_age>0 时复用缓存。失败返回 None。"""
        now = time.time()
        if self.last is not None and max_age and now - self.last_ts < max_age:
            return self.last
        try:
            with urllib.request.urlopen(self.url, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            if not data.get("ok"):
                self.error = str(data.get("error") or "not ok")
                self.available = False
                return None
            self.last = data
            self.last_ts = time.time()
            self.available = True
            self.error = ""
            return data
        except Exception as e:
            self.error = str(e)
            self.available = False
            return None

    # ---------- 语义 ----------
    def phase(self):
        d = self.poll(1.0)
        return (d or {}).get("phase", "")

    def in_battle(self):
        d = self.poll(0.5)
        if not d:
            return False
        return bool(d.get("hasBattle")) and d.get("phase") not in ("", "NONE", None)

    def round_no(self):
        d = self.poll(0.5)
        if not d:
            return None
        r = d.get("round")
        return r if isinstance(r, int) and r > 0 else None

    def units(self, side=None):
        d = self.poll(0.5) or {}
        us = d.get("units") or []
        if side:
            return [u for u in us if u.get("side") == side]
        return us

    def is_over(self):
        d = self.poll(0.5) or {}
        return d.get("isWin") is not None and not d.get("running")

    def summary(self):
        d = self.poll(1.0)
        if not d:
            return {"available": False, "error": self.error}
        return {
            "available": True,
            "inStage": d.get("inStage"),
            "hasBattle": d.get("hasBattle"),
            "phase": d.get("phase"),
            "round": d.get("round"),
            "running": d.get("running"),
            "isWin": d.get("isWin"),
            "units": len(d.get("units") or []),
        }

    def dump_object(self, type_name):
        """读某个单例对象的属性值（调试用）。"""
        url = self.url.rsplit("/", 1)[0] + "/dumpobj?type=" + urllib.parse.quote(type_name)
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            return {"error": str(e)}
