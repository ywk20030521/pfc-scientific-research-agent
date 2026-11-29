#!/usr/bin/env python3
"""Modelling-readiness checklist: 'ask slow, model fast'.

Every topic here was promoted from a real rebuild during the two-bench slope
task (four failed attempts). The gate requires these to be *asked and
confirmed* BEFORE the modelling stage, so scientific/design contradictions are
resolved in conversation rather than discovered after days of simulation.

Design principle:
  - P1 topics guard SCIENTIFIC consistency (question / falsifier / channels).
  - P2 topics guard TECHNICAL feasibility (generation / contact / scale).
  - RE then does per-item professional consistency confirmation (task 6).

The gate matches each required topic as a substring of a CONFIRMED decision
topic, so a user answer phrased naturally still satisfies it. Keeping this
list in ONE module means stop_guard and every host variant share one truth.
"""
from __future__ import annotations

# topic key -> (match token(s), why it matters / failure it prevents)
P1_READINESS: dict[str, tuple[tuple[str, ...], str]] = {
    "材料对象": (("材料对象", "研究对象", "材料"), "明确建模介质，避免材料与接触模型错配"),
    "科学问题": (("科学问题",), "锁定可证伪问题，避免为不清楚的目标建模"),
    "验证基准": (("验证基准",), "区分数值可复现 vs 实验验证，避免结论越界"),
    "实验类型": (("实验类型", "仿真维度", "加载方式"), "确定 2D/3D 与加载方案，避免薄片/维度返工"),
    "观测通道": (("观测通道",), "观测通道决定宏细观参数可辨识性，防 BTS 型缺口"),
    "对照与反证": (("对照", "反证", "证伪"), "无对照则反证判据不可执行，防 H1 无法判定"),
    "几何量级": (("几何量级", "缩放", "尺度"), "几何尺寸/缩放相似性先行，防量级不匹配返工"),
}

P2_READINESS: dict[str, tuple[tuple[str, ...], str]] = {
    "强度目标": (("强度目标", "标定目标"), "明确有无实验靶值与接受标准"),
    "几何尺寸": (("几何尺寸", "几何参数"), "锁定最终建模几何"),
    "粘结模型": (("粘结模型", "接触模型"), "确定接触/粘结模型类型"),
    "标定参数": (("标定参数", "参数策略"), "参数来源与可辨识性；锁定或反演需明确"),
    "参数方案批准": (("参数方案", "批准范围"), "批准参数方案（≠批准运行）"),
    "成模工艺": (("成模工艺", "生成方式", "沉积", "成型"), "ball distribute 重叠爆炸 / generate 接触不足——先定工艺再建模"),
    "接触与粘结时序": (("接触", "粘结时序", "接触网络"), "接触网络形成与粘结安装顺序，防粘结装不上"),
    "颗粒尺度匹配": (("颗粒尺度", "模型量级", "颗粒半径"), "颗粒尺寸与几何/计算量匹配，防算不动或分辨率不足"),
    "稳定性判据": (("稳定性判据", "失稳判据", "收敛判据"), "先定义什么算失稳/平衡，防把未收敛当结果"),
}

STAGE_READINESS = {"P1": P1_READINESS, "P2": P2_READINESS}


def required_tokens(stage: str) -> list[tuple[str, tuple[str, ...]]]:
    """Return (key, match_tokens) for a stage's readiness checklist."""
    return [(key, meta[0]) for key, meta in STAGE_READINESS.get(stage, {}).items()]


def missing_topics(stage: str, confirmed_topics: list[str]) -> list[str]:
    """Topics whose match tokens appear in no confirmed decision topic."""
    missing: list[str] = []
    for key, tokens in required_tokens(stage):
        if not any(t in ct for t in tokens for ct in confirmed_topics):
            missing.append(key)
    return missing


def checklist(stage: str) -> list[dict[str, str]]:
    """Full checklist with rationale, for RE per-item confirmation and display."""
    return [
        {"stage": stage, "topic": key, "match_any": list(meta[0]), "why": meta[1]}
        for key, meta in STAGE_READINESS.get(stage, {}).items()
    ]


def re_confirmation_slots(stage: str) -> list[dict[str, str]]:
    """Build the per-item confirmation slots RE must fill before P1/P2 closes.

    Each slot is a *structure waiting for a real RE judgment*, NOT a fabricated
    PASS. RE (whose M1-M6 modules are NOT_IMPLEMENTED at the time of writing)
    must fill verdict/explanation from its professional review and mark the
    verification status honestly. IT must not pre-fill these.
    """
    slots = []
    for item in checklist(stage):
        slots.append({
            "topic": item["topic"],
            "checkpoint": item["why"],
            "verdict": "PENDING",          # RE fills: PASS / CONFLICT / NOT_CAPTURED / NOT_VERIFIED
            "explanation": "",             # RE fills: why, and if CONFLICT, what contradicts what
            "verification": "NOT_VERIFIED",  # honest status; never launder to PASS without evidence
        })
    return slots
