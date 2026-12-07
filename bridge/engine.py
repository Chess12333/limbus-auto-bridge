"""自动化引擎：感知（抓帧 + 模板匹配）→ 决策 → 动作（点击）。

设计原则：
  * 所有判定都来自这一帧的模板匹配分数，日志里带分数，不猜。
  * 信号（signal）和动作（action）都写在 config.json 里，改配置就能改行为。
  * 没识别到任何已知信号时只记录、不动手。
"""
from __future__ import annotations

import io
import json
import os
import threading
import time

from PIL import Image

import capture
import input as inject
import vision
from battle import BattleDriver
from gamestate import GameState


class Engine:
    def __init__(self, cfg: dict, bus, root: str):
        self.cfg = cfg
        self.bus = bus
        self.root = root
        self.win = None
        self.tpl = vision.TemplateSet(os.path.join(root, cfg.get("vision", {}).get("templatesDir", "templates")))
        self.running = False
        self.thread = None
        self._stop = threading.Event()
        self._last_action = {}
        self._frame = None
        self._frameobj = None
        self._frame_ts = 0
        self._lock = threading.Lock()
        self.obs = None
        self.stats = {"frames": 0, "actions": 0, "signals": {}}
        self.phase = "idle"
        self.cycle_phase = "idle"
        self.cycle_ts = 0.0
        self.cycle_round = 0
        self.last_execute_ts = 0.0
        self.battle = BattleDriver(self)
        self.battle_armed = False
        self._last_turn_ts = 0.0
        self._was_in_battle = False
        self._judged = False
        self._draw_pending = False
        self._draw_sent_ts = 0.0
        self._draw_tries = 0
        self._draw_ok = False
        self.overlay = cfg.get("overlay", {}).get("default", "show")
        gs = cfg.get("gamestate", {})
        self.game = GameState(gs.get("host", "127.0.0.1"), gs.get("port", 8790))

    # ---------------- 窗口 ----------------
    def locate(self):
        g = self.cfg.get("game", {})
        self.win = capture.GameWindow.locate_best(
            g.get("windowProcess"),
            g.get("windowMatch"),
            g.get("windowMatchFallback"),
        )
        return self.win

    # ---------------- 感知 ----------------
    def frame(self, max_age=0.35):
        now = time.time()
        if self._frame is not None and now - self._frame_ts < max_age:
            return self._frame
        img = self._grab()
        with self._lock:
            self._frame = img
            self._frame_ts = time.time()
            self.stats["frames"] += 1
        return img

    def _grab(self):
        obs_cfg = self.cfg.get("obs", {})
        if obs_cfg.get("useForCapture") and obs_cfg.get("source"):
            try:
                if self.obs is None:
                    from obs import OBSClient
                    self.obs = OBSClient(obs_cfg["host"], obs_cfg["port"], obs_cfg.get("password", ""))
                    self.obs.connect()
                return self.obs.screenshot(obs_cfg["source"])
            except Exception as e:
                self.bus.publish("log", {"level": "warn", "msg": "OBS 截图失败，回退窗口抓帧：%s" % e})
                self.obs = None
        if self.win is None and not self.locate():
            raise RuntimeError("找不到游戏窗口")
        return self.win.grab()

    def frame_obj(self):
        """带缓存的一帧：同一帧上匹配多个模板只算一次 FFT。"""
        now = time.time()
        scale = self.cfg.get("vision", {}).get("downscale", 0.4)
        if self._frameobj is None or now - self._frame_ts > 0.35:
            img = self.frame(max_age=0.35)
            self._frameobj = vision.Frame(img, scale)
        return self._frameobj

    def snapshot_png(self):
        try:
            img = self.frame(max_age=0)
        except Exception:
            return None
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

    def detect(self, name, threshold=None):
        t = threshold if threshold is not None else self.cfg.get("vision", {}).get("matchThreshold", 0.86)
        return self.tpl.find(self.frame_obj(), name, t)

    # ---------------- 信号 ----------------
    def signals(self):
        """返回 {signalId: [(name, score, box)]} 命中的模板。"""
        out = {}
        thr_default = self.cfg.get("vision", {}).get("matchThreshold", 0.86)
        for sig in self.cfg.get("signals", []):
            sid = sig.get("id")
            thr = sig.get("threshold", thr_default)
            hits = []
            for name in sig.get("templates", []):
                try:
                    score, box = self.tpl.find(self.frame_obj(), name, thr)
                except Exception as e:
                    self.bus.publish("log", {"level": "error", "msg": "匹配 %s 失败：%s" % (name, e)})
                    continue
                if box:
                    hits.append((name, score, box))
            out[sid] = hits
            self.stats["signals"][sid] = len(hits)
        return out

    # ---------------- 动作 ----------------
    def click_box(self, box, jitter=0.5):
        if self.cfg.get("loop", {}).get("dryRun"):
            self.bus.publish("log", {"level": "info", "msg": "[dryRun] 本该点 %s" % (box,)})
            return
        x, y, w, h = box
        sx, sy = self.win.client_to_screen(x + w // 2, y + h // 2)
        inject.click(sx, sy)
        self.stats["actions"] += 1

    def cooldown_ok(self, key, ms):
        now = time.time()
        last = self._last_action.get(key, 0)
        if (now - last) * 1000 < ms:
            return False
        self._last_action[key] = now
        return True

    # ---------------- 主循环 ----------------
    def tick(self):
        if self.win is None and not self.locate():
            self.set_phase("waiting_game", "找不到游戏窗口")
            return
        try:
            hits = self.signals()
        except Exception as e:
            self.set_phase("error", str(e))
            return

        acted = False
        for sig in self.cfg.get("signals", []):
            sid = sig.get("id")
            found = hits.get(sid) or []
            if not found:
                continue
            name, score, box = found[0]
            action = sig.get("action")
            if not action:
                self.set_phase(sig.get("phase", sid), "%s %.2f" % (name, score))
                continue
            if action.get("do") == "click" and self.cooldown_ok(sid, action.get("cooldownMs", 1200)):
                self.click_box(box)
                self.bus.publish("log", {"level": "act", "msg": "点 %s（%s %.2f）" % (action.get("label", sid), name, score)})
                acted = True
                break
            if action.get("do") == "scene" and self.cooldown_ok(sid, action.get("cooldownMs", 3000)):
                self.switch_scene(action.get("scene"))
                acted = True
                break
        try:
            self.game.poll(0.0)
        except Exception:
            pass

        try:
            self.battle_tick()
        except Exception as e:
            self.bus.publish("log", {"level": "error", "msg": "战斗驱动异常：%s" % e})

        try:
            self._check_draw_ack()
        except Exception:
            pass

        try:
            self.overlay_tick()
        except Exception as e:
            self.bus.publish("log", {"level": "error", "msg": "叠层异常：%s" % e})

        try:
            self.settle_tick()
        except Exception as e:
            self.bus.publish("log", {"level": "error", "msg": "结算异常：%s" % e})

        try:
            self.cycle_tick(hits)
        except Exception as e:
            self.bus.publish("log", {"level": "error", "msg": "循环异常：%s" % e})

        if not acted:
            if self.game.available and self.game.in_battle():
                rnd = self.game.round_no()
                self.set_phase("battle", "内存态：第 %s 回合" % (rnd if rnd else "?"))
                self.bus.set_state(game=self.game.summary())
                return
            detected, detail = "watching", ""
            for sig in self.cfg.get("signals", []):
                found = hits.get(sig.get("id"))
                if found:
                    name, score, _box = found[0]
                    detected = sig.get("phase", sig.get("id"))
                    detail = "%s %.2f" % (name, score)
                    break
            self.set_phase(detected, detail)

    # ---------------- 整轮循环 ----------------
    def cycle_tick(self, hits):
        """抽人 → 开战 → 结算 → 抽人。

        只在 loop.cycle=true 时跑。所有判断都写在日志里：
        什么时候切阶段、为什么切、等了多久。
        """
        loop = self.cfg.get("loop", {})
        if not loop.get("cycle"):
            return
        now = time.time()
        p = self.cycle_phase
        execute = bool(hits.get("execute"))
        settle = bool(hits.get("settle"))

        if execute:
            self.last_execute_ts = now

        if p in ("idle", "settle_done"):
            self._cycle_enter("draw", "开始新一轮")

        elif p == "draw":
            # 只有确认抽起来了才往下走；没抽起来就重试，绝不盲目推进
            if self._draw_ok:
                if now - self.cycle_ts > loop.get("drawWaitMs", 12000) / 1000.0:
                    self._cycle_enter("battle", "抽签完成，进战斗")
            elif self._draw_tries and (now - self._draw_sent_ts) > loop.get("drawRetryMs", 4000) / 1000.0:
                if self._draw_tries >= loop.get("drawMaxTries", 4):
                    self.bus.publish("log", {
                        "level": "error",
                        "msg": "[循环] 抽人重试 %d 次都没成功，停在这里等人工处理" % self._draw_tries,
                    })
                    self.cycle_phase = "draw_stuck"
                else:
                    self._send_draw("重试第 %d 次" % (self._draw_tries + 1))

        elif p == "battle":
            idle_ms = (now - self.last_execute_ts) * 1000 if self.last_execute_ts else (now - self.cycle_ts) * 1000
            if settle:
                self._cycle_enter("settle", "检测到结算画面")
            elif idle_ms > loop.get("battleIdleMs", 25000):
                self._cycle_enter("settle", "%.0fs 没有开战按钮，认为已结束" % (idle_ms / 1000))

        elif p == "settle":
            if settle:
                self.set_overlay("show", "胜负已出")
            if now - self.cycle_ts > loop.get("settleWaitMs", 8000) / 1000.0:
                self.cycle_round += 1
                self.bus.publish("result", {"round": self.cycle_round, "at": now})
                self.bus.set_state(round=self.cycle_round)
                self._cycle_enter("draw", "第 %d 轮结束，回到抽人" % self.cycle_round)

    # Windows 虚拟键码表（只收常用的）
    VK = {
        "esc": 0x1B, "escape": 0x1B, "enter": 0x0D, "return": 0x0D, "space": 0x20,
        "tab": 0x09, "backspace": 0x08, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
        "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    }

    def send_key(self, payload):
        """发一个按键：{"key": "p"} 或 {"key": "F7"}。策略需要时用来开 mod 面板。"""
        name = str((payload or {}).get("key", "")).strip()
        if not name:
            self.bus.publish("log", {"level": "warn", "msg": "key 命令缺少 key 参数"})
            return False
        low = name.lower()
        if low in self.VK:
            vk = self.VK[low]
        elif low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
            vk = 0x6F + int(low[1:])          # F1 = 0x70
        elif len(name) == 1 and name.isalnum():
            vk = ord(name.upper())
        else:
            self.bus.publish("log", {"level": "warn", "msg": "不认识的键名 %s" % name})
            return False
        if self.win:
            try:
                inject.bring_to_front(self.win.hwnd)
                import time as _t
                _t.sleep(0.05)
            except Exception:
                pass
        inject.key(vk)
        self.stats["actions"] += 1
        self.bus.publish("log", {"level": "act", "msg": "按键 %s (vk=0x%02X)" % (name, vk)})
        return True

    def set_config(self, payload):
        """按 "a.b.c" 路径改配置并落盘。只改已知字段，值类型跟着原值走。"""
        if not isinstance(payload, dict) or not payload:
            return False
        changed = []
        for path, value in payload.items():
            parts = str(path).split(".")
            node = self.cfg
            ok = True
            for k in parts[:-1]:
                if not isinstance(node, dict) or k not in node:
                    ok = False
                    break
                node = node[k]
            if not ok or not isinstance(node, dict) or parts[-1] not in node:
                self.bus.publish("log", {"level": "warn", "msg": "未知配置项 %s" % path})
                continue
            old = node[parts[-1]]
            try:
                if isinstance(old, bool):
                    value = bool(value)
                elif isinstance(old, int) and not isinstance(old, bool):
                    value = int(value)
                elif isinstance(old, float):
                    value = float(value)
            except (TypeError, ValueError):
                self.bus.publish("log", {"level": "warn", "msg": "配置 %s 的值不合法：%r" % (path, value)})
                continue
            node[parts[-1]] = value
            changed.append("%s=%r" % (path, value))
        if changed:
            try:
                cfg_path = os.path.join(self.root, "config.json")
                with open(cfg_path, "w", encoding="utf-8") as f:
                    json.dump(self.cfg, f, ensure_ascii=False, indent=2)
                self.bus.publish("log", {"level": "act", "msg": "配置已保存：" + "，".join(changed)})
                return True
            except Exception as e:
                self.bus.publish("log", {"level": "error", "msg": "写 config.json 失败：%s" % e})
                return False
        return False

    def battle_tick(self):
        """战斗驱动：按固定节奏打回合。只有明确 armed 且确实在战斗里才动键盘。"""
        if not self.battle_armed:
            return

        # 内存态可用时，必须确认真的在战斗里，否则一个键都不按
        # （在主菜单按 P/Enter 会去点菜单，很危险）
        if self.game.available:
            if not self.game.in_battle():
                if self.battle.turn > 0:
                    self.bus.publish("log", {
                        "level": "warn",
                        "msg": "[战斗] 已经不在战斗里了（内存态），停止按键",
                    })
                self.battle_armed = False
                return
        elif not self.cfg.get("loop", {}).get("allowBlindBattle"):
            self.bus.publish("log", {
                "level": "warn",
                "msg": "[战斗] 内存态插件不可用，为了不在菜单里乱按，已拒绝自动出招"
                       "（确实要盲打就把 loop.allowBlindBattle 设为 true）",
            })
            self.battle_armed = False
            return
        interval = self.cfg.get("loop", {}).get("turnIntervalMs", 2500) / 1000.0
        now = time.time()
        if self._last_turn_ts and (now - self._last_turn_ts) < interval:
            return
        self._last_turn_ts = now
        self.battle.next_turn()
        self.bus.set_state(phase="battle", detail="第 %d 回合" % self.battle.turn,
                           actions=self.stats["actions"], frames=self.stats["frames"],
                           turn=self.battle.turn, running=self.running)

    # ---------------- 流程脚本 ----------------
    def run_flow(self, name):
        """按 config.json 的 flow.<name> 顺序执行一串步骤。

        支持：key / click / wait / overlay / log / until
          {"key":"Q"}                         按键
          {"click":[0.92,0.36]}               按客户区比例点击
          {"wait":800}                        等毫秒
          {"overlay":"hide"}                  叠层显隐
          {"log":"..."}                       写日志
          {"until":{"phase":"WAIT_COMMAND"},"timeout":30000}
                                              等游戏阶段变成指定值
        """
        steps = (self.cfg.get("flow", {}) or {}).get(name)
        if not steps:
            self.bus.publish("log", {"level": "warn", "msg": "没有 flow.%s 这段流程" % name})
            return False
        self.bus.publish("log", {"level": "act", "msg": "[流程] 开始 %s（%d 步）" % (name, len(steps))})

        def worker():
            for i, step in enumerate(steps, 1):
                if self._stop.is_set():
                    break
                try:
                    if "wait" in step:
                        time.sleep(float(step["wait"]) / 1000.0)
                    elif "key" in step:
                        self.send_key({"key": step["key"]})
                    elif "click" in step:
                        fx, fy = step["click"]
                        if self.win:
                            cx, cy, cw, ch = self.win.client_rect()
                            sx, sy = self.win.client_to_screen(int(fx * cw), int(fy * ch))
                            if not self.cfg.get("loop", {}).get("dryRun"):
                                inject.click(sx, sy)
                            self.bus.publish("log", {"level": "act",
                                                     "msg": "[流程] 点击 (%.2f, %.2f)" % (fx, fy)})
                    elif "overlay" in step:
                        self.set_overlay(step["overlay"], "流程 %s" % name)
                    elif "log" in step:
                        self.bus.publish("log", {"level": "info", "msg": "[流程] %s" % step["log"]})
                    elif "until" in step:
                        cond = step["until"]
                        timeout = float(step.get("timeout", 30000)) / 1000.0
                        t0 = time.time()
                        while time.time() - t0 < timeout and not self._stop.is_set():
                            d = self.game.poll(0)
                            if d and str(d.get("phase")) == str(cond.get("phase")):
                                break
                            time.sleep(0.25)
                        else:
                            self.bus.publish("log", {
                                "level": "warn",
                                "msg": "[流程] 第 %d 步等 %s 超时" % (i, cond),
                            })
                    self.bus.publish("log", {"level": "info", "msg": "[流程] %s 第 %d 步完成" % (name, i)})
                except Exception as e:
                    self.bus.publish("log", {"level": "error",
                                             "msg": "[流程] %s 第 %d 步失败：%s" % (name, i, e)})
                    return
            self.bus.publish("log", {"level": "act", "msg": "[流程] %s 结束" % name})

        threading.Thread(target=worker, name="flow-%s" % name, daemon=True).start()
        return True

    # ---------------- 叠层（按游戏阶段） ----------------
    def overlay_tick(self):
        """按 STAGE_PHASE 决定 HTML 显隐。

        加载/VS 界面、选人、结算界面 → 显示（实心背景）
        真正打起来（选技能、拼点、回合结算）→ 透明，只剩游戏画面
        """
        cfg = self.cfg.get("overlay", {}) or {}
        if not cfg.get("enabled", True):
            return
        if not self.game.available:
            return
        d = self.game.poll(0)
        if not d:
            return
        phase = str(d.get("phase") or "NONE")
        show_phases = set(cfg.get("showPhases") or [])
        hide_phases = set(cfg.get("hidePhases") or [])
        if phase in hide_phases:
            self.set_overlay("hide", "phase=%s" % phase)
        elif phase in show_phases:
            self.set_overlay("show", "phase=%s" % phase)

    # ---------------- 自动结算 ----------------
    def settle_tick(self):
        """战斗结束时自动判定胜负，交给控制台点「A 胜 / B 胜」。

        判据只认内存插件：
          * 战斗中 isWin 变 true → 我方赢
          * 战斗结束（in_battle 由 true 变 false）却没等到 isWin → 我方输
        内存不可用时什么都不做（不去猜）。
        """
        cfg = self.cfg.get("settle", {}) or {}
        if not cfg.get("autoJudge", True):
            return
        if not self.game.available:
            return

        in_battle = self.game.in_battle()

        if in_battle:
            if not self._was_in_battle:
                self._was_in_battle = True
                self._judged = False
                self.bus.publish("log", {"level": "info", "msg": "[结算] 进入战斗，等胜负"})
            data = self.game.poll(0)
            if data and data.get("isWin") is True and not self._judged:
                self._judged = True
                self._do_judge(cfg.get("playerWinSide", "A"), "内存态 isWin=true")
            return

        if self._was_in_battle:
            self._was_in_battle = False
            if not self._judged:
                if cfg.get("autoJudgeLoss", True):
                    self._judged = True
                    self._do_judge(cfg.get("playerLoseSide", "B"), "战斗结束但没赢")
                else:
                    self.bus.publish("log", {
                        "level": "warn",
                        "msg": "[结算] 战斗结束但没拿到 isWin，按配置不自动判定，请手动点",
                    })

    def _do_judge(self, side, why):
        side = "D" if side in ("D", "draw", "平局") else ("B" if str(side).upper() == "B" else "A")
        self.bus.publish("log", {"level": "act", "msg": "[结算] 判定 %s 胜（%s）" % (side, why)})
        self.bus.publish("cmd", {"type": "judge", "payload": {"side": side}})
        self.bus.set_state(phase="settle", detail="判定 %s 胜" % side)
        self.set_overlay("show", "胜负已出")

    def draw_payload(self):
        """抽人参数：默认 1v1（成对抽 1 对），多人战随机开着。"""
        d = self.cfg.get("draw", {}) or {}
        p = {"mode": d.get("mode", "pair"), "count": int(d.get("count", 1))}
        if d.get("tier"):
            p["tier"] = d["tier"]
        if d.get("toggles"):
            p["toggles"] = d["toggles"]
        return p

    def _send_draw(self, why=""):
        self._draw_tries += 1
        self._draw_sent_ts = time.time()
        self._draw_ok = False
        self.bus.publish("cmd", {"type": "draw", "payload": self.draw_payload()})
        self.bus.publish("log", {"level": "act", "msg": "[抽人] 发出抽签命令%s" % (("（%s）" % why) if why else "")})

    def _check_draw_ack(self):
        """读控制台回报，判断抽签到底有没有真的开始。"""
        rep = None
        try:
            rep = (self.bus.snapshot().get("state") or {}).get("reports", {}).get("control")
        except Exception:
            pass
        if not rep:
            return
        data = rep.get("data") or {}
        if rep.get("ts", 0) < self._draw_sent_ts:
            return
        if data.get("last") != "draw":
            return
        if data.get("lastOk"):
            if not self._draw_ok:
                self._draw_ok = True
                self.bus.publish("log", {"level": "act", "msg": "[抽人] 控制台已执行抽签"})
        else:
            why = []
            if data.get("drawDisabled"):
                why.append("抽签按钮不可用")
            if data.get("spinning"):
                why.append("轮盘还在转")
            if not data.get("personas"):
                why.append("人格库为空（显示页没拿到数据）")
            self.bus.publish("log", {
                "level": "warn",
                "msg": "[抽人] 控制台点了但没抽起来：%s" % ("、".join(why) if why else "原因未知"),
            })

    def _cycle_enter(self, phase, why):
        self.cycle_phase = phase
        self.cycle_ts = time.time()
        self.bus.publish("log", {"level": "act", "msg": "[循环] → %s：%s" % (phase, why)})
        self.bus.set_state(cycle="%s（第 %d 轮）" % (phase, self.cycle_round))
        if phase == "draw" and self.cfg.get("loop", {}).get("autoDraw"):
            pages = []
            try:
                pages = self.bus.live_pages()
            except Exception:
                pass
            executor = (self.cfg.get("exec", {}) or {}).get("executor", "control")
            self._draw_tries = 0
            self._send_draw("开始新一轮")
            if executor not in pages:
                self.bus.publish("log", {
                    "level": "warn",
                    "msg": "抽人命令已发出，但执行页（%s）没接入，当前页面：%s。"
                           "打开 limbus-control.html 并刷新（Ctrl+F5）。"
                           % (executor, ", ".join(pages) if pages else "无"),
                })
        if phase == "battle":
            scene = self.cfg.get("obs", {}).get("scenes", {}).get("battle")
            self.switch_scene(scene)
            if self.cfg.get("loop", {}).get("autoBattle", True):
                if self.game.available and self.game.in_battle():
                    self.battle.reset()
                    self.battle_armed = True
                    self._last_turn_ts = 0.0
                else:
                    self.bus.publish("log", {
                        "level": "info",
                        "msg": "[循环] 还没进战斗（内存态），先不启用战斗驱动",
                    })
        if phase == "draw":
            self.battle_armed = False

    # ---------------- 叠层显隐 ----------------
    def set_overlay(self, mode, why=""):
        """让所有连着桥的页面淡入/淡出（OBS 浏览器源用）。"""
        ov = self.cfg.get("overlay", {})
        if not ov.get("enabled", True):
            return False
        if mode not in ("show", "hide"):
            self.bus.publish("log", {"level": "warn", "msg": "overlay 只接受 show / hide"})
            return False
        if mode == self.overlay:
            return True
        self.overlay = mode
        self.bus.publish("overlay", {"mode": mode, "why": why})
        self.bus.set_state(overlay=mode)
        self.bus.publish("log", {
            "level": "act",
            "msg": "[叠层] %s%s" % ("淡出（透明）" if mode == "hide" else "淡入（显示）",
                                    ("：" + why) if why else ""),
        })
        return True

    def switch_scene(self, scene):
        if not scene:
            return
        cfg = self.cfg.get("obs", {})
        if not cfg.get("switchScenes"):
            self.bus.publish("log", {"level": "info", "msg": "[OBS] 切场景 %s（未启用，跳过）" % scene})
            return
        try:
            from obs import OBSClient
            if self.obs is None:
                self.obs = OBSClient(cfg["host"], cfg["port"], cfg.get("password", ""))
                self.obs.connect()
            self.obs.set_scene(scene)
            self.bus.publish("log", {"level": "info", "msg": "[OBS] 切到场景 %s" % scene})
        except Exception as e:
            self.bus.publish("log", {"level": "warn", "msg": "[OBS] 切场景失败：%s" % e})

    def set_phase(self, phase, detail=""):
        changed = (phase != self.phase) or bool(detail)
        self.phase = phase
        self.bus.set_state(phase=phase, detail=detail, running=self.running,
                           actions=self.stats["actions"], frames=self.stats["frames"],
                           changed=changed)

    # ---------------- 启停 ----------------
    def start(self):
        if self.running:
            return False
        self.running = True
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self.thread.start()
        self.bus.publish("log", {"level": "info", "msg": "引擎启动"})
        self.set_phase("starting", "引擎启动")

        # 启动即开抽：不用等 cycle 里的超时
        if self.cfg.get("loop", {}).get("autoDraw"):
            self.cycle_round = 0
            self._cycle_enter("draw", "启动引擎")
        return True

    def stop(self):
        self.running = False
        self._stop.set()
        # 停了就把叠层放回来，否则页面会一直透明
        try:
            self.set_overlay("show", "引擎停止")
        except Exception:
            pass
        self.set_phase("idle", "已停止")
        self.bus.publish("log", {"level": "info", "msg": "引擎停止"})
        return True

    def _run(self):
        poll = self.cfg.get("loop", {}).get("pollMs", 400) / 1000.0
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:
                self.bus.publish("log", {"level": "error", "msg": "tick 异常：%s" % e})
                time.sleep(1.0)
            self._stop.wait(poll)

    # ---------------- 命令 ----------------
    def handle_cmd(self, type_, payload):
        self.bus.publish("log", {"level": "cmd", "msg": "收到命令 %s %s" % (type_, json.dumps(payload, ensure_ascii=False)[:200])})
        if type_ == "start":
            return self.start()
        if type_ == "stop":
            return self.stop()
        if type_ == "status":
            self.bus.publish("state", self.bus.snapshot()["state"])
            return True
        if type_ == "detect":
            name = payload.get("template")
            score, box = self.detect(name)
            self.bus.publish("detect", {"template": name, "score": score, "box": box})
            return True
        if type_ == "detectAll":
            self.detect_all()
            return True
        if type_ == "click":
            if payload.get("box"):
                self.click_box(tuple(payload["box"]))
                return True
            return False
        if type_ == "scene":
            self.switch_scene(payload.get("scene"))
            return True
        if type_ == "reload":
            self.reload_config()
            return True
        if type_ == "battleStart":
            self.battle.reset()
            self.battle_armed = True
            self._last_turn_ts = 0.0
            self.bus.publish("log", {"level": "act", "msg": "进入战斗驱动（P+Enter）"})
            return True
        if type_ == "battleStop":
            self.battle_armed = False
            self.set_overlay("show", "战斗结束")
            self.bus.publish("log", {"level": "info", "msg": "战斗驱动已停"})
            return True
        if type_ == "defend":
            self.battle.mode = "defend"
            self.bus.publish("log", {"level": "act", "msg": "下一回合：全员守备"})
            return True
        if type_ == "defendAll":
            self.battle.mode = "auto" if self.battle.mode == "defendAll" else "defendAll"
            self.bus.publish("log", {"level": "act", "msg": "守备模式：%s" % self.battle.mode})
            return True
        if type_ == "setConfig":
            return self.set_config(payload)
        if type_ == "overlay":
            return self.set_overlay((payload or {}).get("mode", ""), "手动")
        if type_ == "key":
            return self.send_key(payload)
        if type_ == "flow":
            return self.run_flow((payload or {}).get("name", ""))
        # 其余命令转发给页面（抽人 / 判定 / 切场景等）
        self.bus.publish("cmd", {"type": type_, "payload": payload})
        return True

    def detect_all(self):
        """把 templates/ 里每个模板在当前画面对一遍，结果推到日志。"""
        try:
            img = self.frame(max_age=0)
        except Exception as e:
            self.bus.publish("log", {"level": "error", "msg": "抓帧失败：%s" % e})
            return
        fr = vision.Frame(img, self.cfg.get("vision", {}).get("downscale", 0.4))
        for name in self.tpl.names():
            score, box = self.tpl.find(fr, name, 0.0)
            self.bus.publish("detect", {"template": name, "score": score, "box": box})

    def reload_config(self):
        path = os.path.join(self.root, "config.json")
        with open(path, "r", encoding="utf-8") as f:
            self.cfg = json.load(f)
        self.tpl = vision.TemplateSet(os.path.join(self.root, self.cfg.get("vision", {}).get("templatesDir", "templates")))
        self.bus.publish("log", {"level": "info", "msg": "配置已重载"})
