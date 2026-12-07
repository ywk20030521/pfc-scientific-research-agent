#!/usr/bin/env python3
"""Executable pre-question dedup check (BUG-001 + BUG-006 fix).

Spec 03 section 7.4 ("one valid interaction per item") and spec 05 section 8
(boundary check: user decision right -> deduplicate -> ...) require that any
decision already supplied by the user is NOT asked again. This used to be
prose-only, so an IT re-asked the P3 HL-launch-path card even though the user
had said "PFC3D GUI" (BUG-001). BUG-001's first fix was too narrow: it only
recognised 1-2 hard-coded topics, so 10/11 realistic "user already gave partial
info" cases still re-asked, and a loose substring match on CONFIRMED topics
mis-flagged distinct items as the same (a *worse* silent under-ask).

This module is now a data-driven, general dedup engine:
  - Recognises all 16 P1/P2 readiness topics plus P3/P4 gate topics.
  - Matches by normalised topic key (exact), not substring.
  - Derives a value from raw USER_INPUT via per-topic keyword groups; keeps
    ambiguity => ASK; never fabricates a decision; returned value is only a
    suggestion that IT must relay through workflow_decide or decision_cli.py.

API:
    check(topic, user_input, confirmed_topics) -> single verdict
    check_pending(user_input, topics, confirmed_topics) -> batch verdicts
CLI:
    python dedup_check.py '{"topic":"P1.实验类型",
        "user_input":"冻融循环加单轴压缩", "confirmed_topics":[]}'
    python dedup_check.py '{"topics":[...], "user_input":"...", ...}'  # batch
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Dict, List, Optional, Set

# ---------------------------------------------------------------------------
# General keyword catalogue. Each matcher: topic-key -> list of groups.
# A group is {"any":[...], "all":[...], "value": "..."}. A value is derived if
# ANY group matches (all tokens in "all" present AND at least one in "any",
# or simply all present for an "all"-only group). Distinct values matching at
# once => ambiguity => ask. Keywords are conservative: only include tokens a
# user would actually use to settle that topic.
# ---------------------------------------------------------------------------
TOPIC_MATCHERS: Dict[str, List[Dict[str, Any]]] = {
    # --- P3 launch path (structured: two independent dimensions) ---
    "HL启动路径": [
        {"all": ["gui"], "value": "gui"},
        {"all": ["console"], "value": "console"},
    ],
    "引擎维度": [
        {"all": ["pfc3d"], "value": "pfc3d"},
        {"all": ["3d"], "value": "pfc3d"},
        {"all": ["pfc2d"], "value": "pfc2d"},
        {"all": ["2d"], "value": "pfc2d"},
    ],
    # --- P1 readiness topics ---
    "材料对象": [
        {"any": ["岩石试样", "岩样", "花岗岩", "砂岩", "玄武岩"], "value": "岩石试样"},
        {"any": ["冻土", "含冰土"], "value": "冻土"},
        {"any": ["边坡", "台阶"], "value": "边坡"},
    ],
    "研究对象": [  # alias used by driver
        {"any": ["岩石试样", "岩样", "花岗岩", "砂岩", "玄武岩"], "value": "岩石试样"},
        {"any": ["冻土", "含冰土"], "value": "冻土"},
        {"any": ["边坡", "台阶"], "value": "边坡"},
    ],
    "科学问题": [
        {"any": ["强度劣化", "劣化规律", "强度退化"], "value": "强度劣化"},
        {"any": ["裂纹", "损伤演化"], "value": "裂纹损伤"},
        {"any": ["冻胀", "融沉", "变形"], "value": "冻胀融沉"},
    ],
    "可证伪假设": [
        {"any": ["强度劣化", "劣化规律", "强度退化"], "value": "强度劣化"},
        {"any": ["裂纹", "损伤演化"], "value": "裂纹损伤"},
    ],
    "验证基准": [
        {"any": ["数值可复现", "可复现性", "重复运行"], "value": "数值可复现"},
        {"any": ["室内试验", "实验数据", "试验数据"], "value": "实验数据"},
    ],
    "实验类型": [
        {"any": ["单轴压缩", "单轴"], "value": "单轴压缩"},
        {"any": ["三轴压缩", "三轴"], "value": "三轴压缩"},
        {"any": ["巴西劈裂", "劈裂"], "value": "巴西劈裂"},
        {"any": ["纯冻融", "温度循环"], "value": "纯冻融"},
    ],
    "观测通道": [
        {"any": ["全通道"], "value": "全通道"},
        {"any": ["应力应变", "宏观曲线"], "value": "宏观曲线"},
        {"any": ["位移场", "裂纹"], "value": "位移场+裂纹"},
    ],
    "对照与反证": [
        {"any": ["反证", "证伪", "对照"], "value": "有反证判据"},
    ],
    "几何量级": [
        {"any": ["标准圆柱", "φ50", "直径50", "高径比"], "value": "标准圆柱φ50x100"},
        {"any": ["立方体"], "value": "立方体"},
        {"any": ["缩比", "1:10"], "value": "缩比"},
    ],
    "循环分组": [
        {"any": ["0/5/10", "0,5,10", "循环次数"], "value": "0/5/10/20/30"},
        {"any": ["0/10/20", "0,10,20"], "value": "0/10/20/40"},
        {"any": ["仅0", "两端点"], "value": "两端点"},
    ],
    "自变量": [
        {"any": ["0/5/10", "0,5,10", "循环次数"], "value": "循环次数"},
    ],
    # --- P2 readiness topics ---
    "强度目标": [
        {"any": ["无实验靶值", "无靶值", "仅可复现"], "value": "无实验靶值"},
        {"any": ["参考强度", "强度区间", "靶值"], "value": "有靶值"},
    ],
    "几何尺寸": [
        {"any": ["φ50", "直径50", "高径比2"], "value": "φ50x100"},
        {"any": ["φ40", "φ100"], "value": "其他尺寸"},
    ],
    "粘结模型": [
        {"any": ["parallel bond", "linearpbond", "平行粘结"], "value": "linearpbond"},
        {"any": ["flat-joint", "平节理"], "value": "flat-joint"},
        {"any": ["linear contact", "线性接触"], "value": "linear contact"},
    ],
    "标定参数": [
        {"any": ["nominal", "名义值", "冻结"], "value": "nominal冻结"},
        {"any": ["反演", "标定"], "value": "反演标定"},
    ],
    "参数策略": [
        {"any": ["nominal", "名义值", "冻结"], "value": "nominal冻结"},
        {"any": ["反演", "标定"], "value": "反演标定"},
    ],
    "参数方案批准": [
        {"any": ["nominal", "名义值", "冻结"], "value": "nominal冻结"},
    ],
    "成模工艺": [
        {"any": ["规则堆积", "压缩成型", "压缩固化"], "value": "规则堆积+压缩"},
        {"any": ["ball distribute", "沉降"], "value": "沉降"},
        {"any": ["generate", "接触检测"], "value": "generate"},
    ],
    "接触与粘结时序": [
        {"any": ["稳定后装", "成模稳定", "压缩固化"], "value": "稳定后装粘结"},
        {"any": ["生成时即装", "立即装"], "value": "生成时装"},
    ],
    "颗粒尺度匹配": [
        {"any": ["粗颗粒", "快速试算"], "value": "粗颗粒"},
        {"any": ["中等颗粒"], "value": "中等颗粒"},
        {"any": ["细颗粒", "高保真"], "value": "细颗粒"},
    ],
    "模型量级": [
        {"any": ["粗颗粒", "快速试算"], "value": "粗颗粒"},
    ],
    "稳定性判据": [
        {"any": ["不平衡力", "rms", "r m s"], "value": "不平衡力+RMS"},
        {"any": ["固定循环"], "value": "固定循环数"},
    ],
    "失稳判据": [
        {"any": ["不平衡力", "rms", "r m s"], "value": "不平衡力+RMS"},
    ],
    # --- P3/P4 gate topics (keywords only; auth still requires explicit card) ---
    "绘图范围": [
        {"any": ["不绘图", "只出文本", "文本报告"], "value": "不绘图"},
        {"any": ["草图"], "value": "草图"},
    ],
}

# Topics where a keyword hit is NOT enough to skip the formal card (execution
# authorizations must always be an explicit, separate confirmation).
AUTH_TOPIC_HINTS = ("执行授权", "停止授权", "恢复授权", "绘图授权")

# The P1 gate calls the topic 仿真维度 while the P3 launch gate calls the same
# fact 引擎维度. Treat them as one key so a user answer such as "console3D"
# satisfies both instead of being asked twice (BUG-06).
TOPIC_ALIASES = {
    "仿真维度": "引擎维度",
    "模拟维度": "引擎维度",
    "引擎维数": "引擎维度",
    "P3.HL启动路径": "HL启动路径",
}


def normalize_topic(topic: str) -> str:
    """Strip stage prefix and parenthetical suffix to get the topic key."""
    t = str(topic or "").strip()
    t = re.sub(r"^P\d+\.", "", t)          # P1. / P2. / P3. / P4.
    t = re.sub(r"[（(].*?[）)]", "", t)     # (自变量水平) etc.
    t = re.sub(r"^P\d+\.", "", t)
    t = TOPIC_ALIASES.get(t.strip(), t.strip())
    return t


def _group_matches(group: Dict[str, Any], low: str) -> bool:
    alls = [str(x).lower() for x in group.get("all", [])]
    anys = [str(x).lower() for x in group.get("any", [])]
    if alls and not all(tok in low for tok in alls):
        return False
    if anys and not any(tok in low for tok in anys):
        return False
    return bool(alls or anys)


def derive_value(topic: str, user_input: str) -> Dict[str, Any]:
    """Derive a unique value for `topic` from raw user text, or report ambiguity."""
    key = normalize_topic(topic)
    low = str(user_input or "").lower()
    groups = TOPIC_MATCHERS.get(key)
    if not groups:
        # Compound topic (e.g. "科学问题与可证伪假设") : merge the groups of
        # every matcher key that is a component of this topic. This is rule
        # merging, NOT the confirmed-topic substring check (which stays exact).
        merged: List[Dict[str, Any]] = []
        for mk, mg in TOPIC_MATCHERS.items():
            if len(mk) >= 2 and mk in key and mk != key:
                for g in mg:
                    if g not in merged:
                        merged.append(g)
        if merged:
            groups = merged
    if not groups:
        return {"covered": False, "value": None, "reason": "主题 %s 无匹配规则，需提问" % key,
                "topic_key": key}
    matched_values = []
    for g in groups:
        if _group_matches(g, low):
            if g["value"] not in matched_values:
                matched_values.append(g["value"])
    if len(matched_values) == 1:
        return {"covered": True, "value": matched_values[0],
                "reason": "USER_INPUT 中主题 %s 唯一命中 %s" % (key, matched_values[0]),
                "topic_key": key}
    if len(matched_values) > 1:
        return {"covered": False, "value": None,
                "reason": "主题 %s 命中多个互斥取值 %s，需提问" % (key, matched_values),
                "topic_key": key}
    return {"covered": False, "value": None,
            "reason": "主题 %s 未在 USER_INPUT 命中（关键词 %s）" % (
                key, [x for g in groups for x in (g.get("any", []) + g.get("all", []))][:6]),
            "topic_key": key}


def check(topic: str, user_input: str = "",
          confirmed_topics: Optional[Set[str]] = None) -> Dict[str, Any]:
    """Return the dedup verdict for `topic` (never fabricates a decision)."""
    key = normalize_topic(topic)
    confirmed = {normalize_topic(c) for c in (confirmed_topics or set())}
    # Exact normalised match only — no substring (BUG-006 fix).
    if key in confirmed:
        return {"topic": topic, "topic_key": key, "covered": True,
                "source": "CONFIRMED_DECISION", "value": None,
                "evidence": "规范化主题 %s 已在已确认决策中" % key,
                "should_ask": False,
                "note": "禁止重复提问；如需变更走 supersede"}
    d = derive_value(topic, user_input)
    auth_hint = any(h in topic for h in AUTH_TOPIC_HINTS)
    covered = bool(d["covered"]) and not auth_hint
    if d["covered"] and auth_hint:
        d = {**d, "covered": False,
             "reason": "涉及执行/绘图授权，关键词命中不足以跳过正式授权卡"}
    return {
        "topic": topic, "topic_key": key, "covered": covered,
        "source": "USER_INPUT" if covered else "NONE",
        "value": d["value"] if covered else None,
        "evidence": d["reason"],
        "should_ask": not covered,
        "note": ("可直接按 USER_INPUT 真实回答入账（不得伪造）；仍须 workflow_decide "
                 "或 decision_cli.py answer，"
                 "source=USER_INPUT" if covered else "未覆盖或歧义，按规范提问"),
    }


def check_pending(user_input: str, topics: List[str],
                  confirmed_topics: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
    """Batch verdicts for all pending topics — ask only the uncovered ones."""
    return [check(t, user_input, confirmed_topics) for t in topics]


def main() -> int:
    try:
        args = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    except json.JSONDecodeError:
        print(json.dumps({"error": "invalid JSON arg"}, ensure_ascii=False))
        return 2
    user_input = str(args.get("user_input", ""))
    confirmed = set(args.get("confirmed_topics", []) or [])
    topics = args.get("topics")
    if topics:
        result: Any = check_pending(user_input, list(topics), confirmed)
    elif args.get("topic"):
        result = check(str(args["topic"]), user_input, confirmed)
    else:
        print(json.dumps({"error": "missing 'topic' or 'topics'"}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
