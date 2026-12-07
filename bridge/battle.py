"""战斗驱动：键盘优先（P + Enter），需要时切到守备。

参考 AALC（KIYI671/AhabAssistantLimbusCompany）的做法：
  * 常规回合：按 p → 按 enter，就是一回合。不依赖图像识别，最稳。
  * 策略需要时：逐个罪人点开技能栏、选守备，再开始战斗。
  * 敌方行动方式由 EnemyActionConfigurator 的面板在游戏里调（后台），
    这里只负责"我方怎么打"。

所有动作都往游戏窗口发，发之前会把窗口拉到前台。
"""
from __future__ import annotations

import time

import input as inject

VK_P = 0x50
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_SPACE = 0x20


class BattleDriver:
    def __init__(self, engine):
        self.e = engine
        self.cfg = engine.cfg
        self.turn = 0
        self.mode = "auto"          # auto | defend | defendAll
        self.last_action_ts = 0.0

    # ---------------- 基础动作 ----------------
    def _focus(self):
        win = self.e.win
        if not win:
            return False
        try:
            inject.bring_to_front(win.hwnd)
            time.sleep(0.05)
            return True
        except Exception:
            return False

    def key(self, vk, hold_ms=30):
        if self.cfg.get("loop", {}).get("dryRun"):
            self.e.bus.publish("log", {"level": "info", "msg": "[dryRun] 按键 vk=0x%02X" % vk})
            return
        inject.key(vk, hold_ms)

    def click_frac(self, fx, fy):
        """按窗口客户区比例点击。"""
        if self.cfg.get("loop", {}).get("dryRun"):
            self.e.bus.publish("log", {"level": "info", "msg": "[dryRun] 点击 (%.3f, %.3f)" % (fx, fy)})
            return
        win = self.e.win
        x, y, w, h = win.client_rect()
        sx, sy = win.client_to_screen(int(fx * w), int(fy * h))
        inject.click(sx, sy)

    # ---------------- P + Enter ----------------
    def p_enter(self):
        """一回合：p → enter。"""
        self._focus()
        self.key(VK_P)
        time.sleep(0.12)
        self.key(VK_RETURN)
        self.turn += 1
        self.e.bus.publish("log", {"level": "act", "msg": "[战斗] 第 %d 回合：P + Enter" % self.turn})

    # ---------------- 守备 ----------------
    def defend(self, all_slots=True):
        """逐个罪人选守备，然后开始战斗。"""
        cfg = self.cfg.get("defend", {})
        slots = cfg.get("slots", 7)
        x0 = cfg.get("slotX0", 0.16)
        dx = cfg.get("slotDx", 0.098)
        y = cfg.get("slotY", 0.905)
        cx = cfg.get("defenseCardX", 0.5)
        cy = cfg.get("defenseCardY", 0.62)
        wait = cfg.get("settleMs", 350) / 1000.0

        self._focus()
        self.e.bus.publish("log", {"level": "act", "msg": "[战斗] 守备：%d 个位置" % slots})
        for i in range(slots):
            self.click_frac(x0 + i * dx, y)
            time.sleep(wait)
            self.click_frac(cx, cy)     # 技能栏里的守备卡
            time.sleep(wait)
        self.click_frac(cfg.get("blankX", 0.5), cfg.get("blankY", 0.35))
        time.sleep(wait)
        self.key(VK_P)
        time.sleep(0.12)
        self.key(VK_RETURN)
        self.turn += 1
        self.e.bus.publish("log", {"level": "act", "msg": "[战斗] 第 %d 回合：全员守备后开战" % self.turn})

    # ---------------- 策略 ----------------
    def mode_for_turn(self, turn):
        st = self.cfg.get("strategy", {})
        if self.mode == "defendAll":
            return "defend"
        if turn == 1 and st.get("firstTurnDefend"):
            return "defend"
        turns = st.get("defendTurns") or []
        if turn in turns:
            return "defend"
        n = st.get("defendEveryNTurns") or 0
        if n > 0 and turn % n == 0:
            return "defend"
        if self.mode == "defend":
            self.mode = "auto"          # 一次性，打完这回合回到自动
            return "defend"
        return "auto"

    def next_turn(self):
        """打一回合，按策略决定 P+Enter 还是守备。超过回合上限自动停。"""
        limit = self.cfg.get("loop", {}).get("maxTurns", 20)
        if limit and self.turn >= limit:
            self.e.battle_armed = False
            self.e.bus.publish("log", {
                "level": "warn",
                "msg": "[战斗] 已打满 %d 回合，自动停手（确认战斗结束后再点开打）" % limit,
            })
            return
        mode = self.mode_for_turn(self.turn + 1)
        if mode == "defend":
            self.defend()
        else:
            self.p_enter()
        self.last_action_ts = time.time()

    def reset(self):
        self.turn = 0
        self.mode = "auto"
        self.e.bus.publish("log", {"level": "info", "msg": "[战斗] 回合计数归零"})
