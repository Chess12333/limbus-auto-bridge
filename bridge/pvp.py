#!/usr/bin/env python3
"""PvP 单机对局生成器：把 B 队（抽到的人格）写成 Lethe 自定义遭遇。

    python pvp.py --enemies 10101,10202          B 队 = 这几个人格
    python pvp.py --enemies 10101 --title "第 3 场"
    python pvp.py --list                        看可选人格（前 30 个）

底层调的是 LimbusLoadEncounter 的 CLI（路径在 config.json 的 pvp.tool 里配）。
产物落在 Lethe 的 mods/edit-your-bettles-more-easily-beta/custom_encounters/。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, "config.json")


def load_cfg():
    with open(CFG, encoding="utf-8") as f:
        return json.load(f)


def tool_cfg(cfg):
    p = cfg.get("pvp", {}) or {}
    return {
        "tool": p.get("tool") or os.environ.get("LIMBUS_LLE_TOOL", ""),
        "letheRoot": p.get("letheRoot") or os.environ.get("LIMBUS_LETHE_ROOT", ""),
        "encounterId": int(p.get("encounterId", 91000001)),
        "stageDir": p.get("stageDir", "pvp-arena"),
        "title": p.get("title", "PvP Arena"),
        "chapterText": p.get("chapterText", "PVP"),
        "chapterId": int(p.get("chapterId", 2)),
        "participantMax": int(p.get("participantMax", 7)),
        "level": int(p.get("level", 60)),
        "turnLimit": int(p.get("turnLimit", 99)),
    }


def cfg_lethe_root(t):
    return t["letheRoot"]


def run_cli(tool, args, timeout=180):
    env = dict(os.environ, LLE_PROJECT_ROOT=tool)
    exe = os.path.join(tool, "limbus-load-encounter.exe")
    if not os.path.exists(exe):
        raise RuntimeError("找不到 CLI：%s" % exe)
    p = subprocess.run([exe] + args, cwd=tool, env=env,
                       capture_output=True, text=True, timeout=timeout)
    out = (p.stdout or "").strip()
    try:
        return json.loads(out)
    except Exception:
        return {"ok": False, "raw": out, "err": (p.stderr or "").strip()}


def catalog(tool):
    path = os.path.join(
        tool, "artifacts", "default", "Lethe", "mods",
        "edit-your-bettles-more-easily-beta", "_generator", "catalogs", "personalities.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def build_request(t: dict, enemy_ids, seed=9101000):
    slots = []
    for pid in enemy_ids:
        slots.append({
            "sourceKind": "personality",
            "sourceId": int(pid),
            "level": t["level"],
            "egoLoadout": {"ZAYIN": "none", "TETH": "none", "HE": "none", "WAW": "none"},
            "specialSettings": {
                "sanityLock": {"enabled": False, "minimum": -45, "maximum": 45},
                "actionSlots": {"enabled": False, "initial": 1, "maximum": 1},
            },
        })
    return {
        "profile": "default",
        "seed": seed,
        "outputMode": "live",
        "enemyMode": "configuredSlots",
        "fixedEnemyIds": [],
        "enemySlots": slots,
        "enemyCount": len(slots),
        "enemyLevel": t["level"],
        "participantMax": t["participantMax"],
        "turnLimit": t["turnLimit"],
        "isBatonPassOn": False,
        "mapId": "",
        "bgmId": "",
        "egoLoadout": {"ZAYIN": "none", "TETH": "none", "HE": "none", "WAW": "none"},
        "runtimeFeatures": {
            "battleIds": [t["encounterId"]],
            "playerSlotLimitEnabled": False,
            "maxSlotsPerSinner": 1,
            "undeployedSupportPassivesEnabled": False,
            "enemyActionConfiguratorEnabled": True,
            "playerSanityLock": {"enabled": False, "minimum": -45, "maximum": 45},
            "enemySanityLock": {"enabled": False, "minimum": -45, "maximum": 45},
        },
        "stage": {
            "directoryName": t["stageDir"],
            "title": t["title"],
            "customChapterText": t["chapterText"],
            "chapterId": t["chapterId"],
            "timeline": "PLAYGROUND",
            "illustrationId": "story-id_E041X",
        },
        "encounterId": t["encounterId"],
        "enemyIdBase": None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--enemies", help="B 队人格 id，逗号分隔")
    ap.add_argument("--title", default=None)
    ap.add_argument("--seed", type=int, default=9101000)
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    cfg = load_cfg()
    t = tool_cfg(cfg)
    if args.title:
        t["title"] = args.title

    if args.list:
        items = catalog(t["tool"])
        if not items:
            print("没有 catalog，先跑一次 scan：%s" % t["tool"])
            return 1
        print("共 %d 个人格（前 30）：" % len(items))
        for it in items[:30]:
            print("  %-6s %-12s %-28s rank=%s" % (
                it.get("id"), it.get("sinnerName", ""), (it.get("title") or "")[:28], it.get("rank")))
        return 0

    if not args.enemies:
        print("要给 --enemies，例如 --enemies 10101,10202")
        return 2

    ids = [x.strip() for x in args.enemies.split(",") if x.strip()]
    known = {str(i.get("id")) for i in catalog(t["tool"])}
    unknown = [i for i in ids if known and i not in known]
    if unknown:
        print("这些人格 id 不在 catalog 里：%s" % ",".join(unknown))
        return 3

    req = build_request(t, ids, args.seed)
    req_path = os.path.join(t["tool"], "config", "req_%s.json" % t["stageDir"])
    os.makedirs(os.path.dirname(req_path), exist_ok=True)
    with open(req_path, "w", encoding="utf-8") as f:
        json.dump(req, f, ensure_ascii=False, indent=2)

    res = run_cli(t["tool"], ["generate", "--request", req_path, "--output-mode", "live"])

    # 生成器不一定同步 EnemyActionConfigurator，这里直接对齐 battleIds
    try:
        eac_path = os.path.join(cfg_lethe_root(t), "..", "..", "EnemyActionConfigurator.json")
        eac_path = os.path.normpath(eac_path)
        if os.path.exists(eac_path):
            import json as _j
            with open(eac_path, encoding="utf-8") as f:
                eac = _j.load(f)
            eac["battleIds"] = [t["encounterId"]]
            with open(eac_path, "w", encoding="utf-8") as f:
                _j.dump(eac, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("  警告：同步 EnemyActionConfigurator 失败：%s" % e)
    if not res.get("ok"):
        print("生成失败：%s" % json.dumps(res, ensure_ascii=False)[:600])
        return 4

    print("已生成：%s" % res.get("encounterPath"))
    print("  encounterId = %s" % res.get("encounterId"))
    print("  B 队 = %s" % ", ".join(ids))
    print("  地图 = %s  BGM = %s" % (res.get("mapId"), res.get("bgmId")))
    print("  runtime battleIds = %s" % res.get("runtimeFeatures", {}).get("battleIds"))
    print("提示：改完静态单位要重启游戏才会加载。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
