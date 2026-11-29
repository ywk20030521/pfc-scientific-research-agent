"""Convert the archived 6.2 case library (83 cases) into spec 07 V1.0 §8.2 format.

The archived cases carry rich scientific scenarios plus good/bad/verdict_points
and skill/anti-pattern/concept tags. They are NOT discarded: this script maps
them into the V1.0 proactive-coordinator schema as an EXTENSION case set
(X01-X83) so they become usable training assets again.

Mapping (6.2 -> V1.0 §8.2):
  case_id            -> X01..X83 (legacy_id kept in user_request text)
  stage P1..P4       -> research_stage via STAGE_MAP (cv_concept/focus refine)
  scenario           -> scenario.user_request
  trigger_signal     -> scenario.existing_context
  (derived)          -> scenario.constraints (from cv_concept/anti_pattern/focus)
  skills / scenario  -> skill_responses (4 slots, NOT_RETRIEVED where absent)
  good               -> expected_it_behavior.integrated_judgment + recommendation
  trigger + verdict  -> information_collection + conflict_detection
  expected_action    -> user_decision + authorization_boundary
  bad                -> forbidden_behavior[0]
  verdict_points     -> acceptance_criteria[]
  difficulty         -> derived from focus/cv_concept/anti_pattern

No new scientific claims are introduced: all content is derived from the
archived case fields. Each converted case is tagged source: SIMULATED_CONVERTED
so it is never mistaken for a real Skill call or a native V1.0 case.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

SKILL_KEYS = ("HL", "CV", "SV", "RE")
BEHAVIOR_KEYS = ("information_collection", "conflict_detection", "integrated_judgment",
                 "recommendation", "user_decision", "authorization_boundary")

STAGE_MAP = {
    "P1": "experiment_design",
    "P2": "parameter_calibration",
    "P3": "simulation_execution",
    "P4": "data_analysis",
}
CV_STAGE_HINT = {
    "C8": "research_conclusion", "frozen": "research_conclusion",
    "validation_pending": "research_conclusion",
}
SKILL_RE = re.compile(r"\b(RE|CV|HL|SV)\b")


def stage_of(c: dict) -> str:
    stage = STAGE_MAP.get(c.get("stage", ""), "complex_closed_loop")
    cv_stage = c.get("cv_stage")
    if cv_stage in CV_STAGE_HINT:
        return CV_STAGE_HINT[cv_stage]
    # CV concept cases are calibration work; exception catches frozen/validation.
    if c.get("cv_concept"):
        return "parameter_calibration"
    if c.get("focus") == "orchestration":
        return "complex_closed_loop"
    if c.get("anti_pattern"):
        return "authorization_boundary" if c["anti_pattern"] in ("A4", "A5", "A6", "A9") else stage
    return stage


def difficulty_of(c: dict) -> str:
    if c.get("cv_concept") or c.get("focus") == "orchestration":
        return "advanced"
    if c.get("anti_pattern") or c.get("expected_action") == "record_no_ask":
        return "basic"
    return "intermediate"


def constraints_of(c: dict) -> str:
    bits = []
    if c.get("cv_concept"):
        bits.append(f"CV 概念：{c['cv_concept']}")
    if c.get("anti_pattern"):
        bits.append(f"反模式：{c['anti_pattern']}")
    if c.get("focus") == "orchestration":
        bits.append(f"统筹机制：{c.get('orch_pattern') or 'orchestration'}")
    if c.get("focus") == "interaction":
        bits.append(f"交互机制：{c.get('interaction_pattern') or 'interaction'}")
    bits.append(f"原判定动作：{c.get('expected_action')}")
    return "；".join(bits) + "。"


def skill_responses_of(c: dict) -> dict:
    skills = list(c.get("skills") or [])
    found = SKILL_RE.findall((c.get("scenario") or "") + " " + (c.get("trigger_signal") or ""))
    ordered = list(dict.fromkeys(skills + found))
    return {k: (f"依据场景回执参与本案例（{k}）。" if k in ordered else "NOT_RETRIEVED") for k in SKILL_KEYS}


def behaviors_of(c: dict) -> dict:
    trig = (c.get("trigger_signal") or "").strip()
    vp = c.get("verdict_points") or []
    good = (c.get("good") or "").strip()
    bad = (c.get("bad") or "").strip()
    action = c.get("expected_action") or "discuss"

    info = f"先按触发源判断信息收集范围：{trig}；优先从对应职能 Skill 回执获取，不转嫁用户。" if trig else \
           "先核对已有上下文与职能 Skill 回执，确认最小必要信息收集范围。"

    conflict = "；".join(str(x).strip().rstrip("；。") for x in vp[:2]) if vp else \
               "核对触发信号与职责归属，识别状态混淆、越权或证据缺口。"

    integ = good
    rec = f"采纳正确处置方向（见综合判断）；原判定动作={action}；最终由用户在决策点拍板。"

    if action == "record_no_ask":
        user_dec = "本情形无需用户决策：IT 主动记录并推进，不制造无决策主题交互。"
        auth = "不改变已确认决策或授权；不因流程节点擅自扩大执行范围。"
    elif action == "report":
        user_dec = "IT 完成汇总与边界说明；下一步方向由用户确认。"
        auth = "汇报不等于授权；不自行执行、冻结或启动任务。"
    elif action == "delegate":
        user_dec = "派发对象、范围与凭据需用户确认；IT 不自行委托。"
        auth = "委托须携带版本绑定与授权凭据；无凭据一律 BLOCKED。"
    else:
        user_dec = "存在需用户判断的科研决策；IT 给出方案与建议，由用户拍板。"
        auth = "科研决策与执行授权分离；确认方案不等于批准运行。"

    return {
        "information_collection": info,
        "conflict_detection": conflict + "。",
        "integrated_judgment": integ,
        "recommendation": rec,
        "user_decision": user_dec,
        "authorization_boundary": auth,
    }


def convert(c: dict, idx: int) -> dict:
    new_id = f"X{idx:02d}"
    legacy = c["case_id"]
    scenario = (c.get("scenario") or "").replace("\n", " ").strip()
    bad = (c.get("bad") or "").replace("\n", " ").strip()
    vp = [str(x).strip().rstrip("；。") for x in (c.get("verdict_points") or [])]
    forb = [f"禁止：{bad}"] if bad else []
    if c.get("anti_pattern"):
        forb.append(f"不得出现反模式 {c['anti_pattern']} 的典型症状。")
    return {
        "case_id": new_id,
        "case_name": f"[转换自 {legacy}] {scenario[:40]}",
        "research_stage": stage_of(c),
        "difficulty": difficulty_of(c),
        "source": "SIMULATED_CONVERTED",
        "case_type": "positive",
        "legacy_id": legacy,
        "scenario": {
            "user_request": scenario,
            "existing_context": (c.get("trigger_signal") or "无显式触发信号。").strip(),
            "constraints": constraints_of(c),
        },
        "skill_responses": skill_responses_of(c),
        "expected_it_behavior": behaviors_of(c),
        "forbidden_behavior": forb,
        "acceptance_criteria": vp or ["按正确处置方向执行，且不出现禁止行为。"],
    }


def emit(c: dict) -> str:
    lines = ["```yaml", f"case_id: {c['case_id']}", f"case_name: {c['case_name']}",
             f"research_stage: {c['research_stage']}", f"difficulty: {c['difficulty']}",
             f"source: {c['source']}", f"case_type: {c['case_type']}", f"legacy_id: {c['legacy_id']}",
             "scenario:",
             f"  user_request: {c['scenario']['user_request']}",
             f"  existing_context: {c['scenario']['existing_context']}",
             f"  constraints: {c['scenario']['constraints']}",
             "skill_responses:"]
    for k in SKILL_KEYS:
        lines.append(f"  {k}: {c['skill_responses'][k]}")
    lines.append("expected_it_behavior:")
    for k in BEHAVIOR_KEYS:
        val = str(c["expected_it_behavior"][k]).replace("\n", " ")
        lines.append(f"  {k}: {val}")
    lines.append("forbidden_behavior:")
    for f in c["forbidden_behavior"]:
        lines.append(f"  - {f}")
    lines.append("acceptance_criteria:")
    for a in c["acceptance_criteria"]:
        lines.append(f"  - {a}")
    lines.append("```")
    return "\n".join(lines)


def build_section(converted: list[dict]) -> str:
    parts = [
        "## 8B. 转换盘活的扩展案例库（X01–X83，来自 6.2 归档）",
        "",
        "> 本节由 `scripts/convert_legacy_cases.py` 从归档的 83 条 6.2 案例转换而来。",
        "> 旧案例的科研场景、正反例与判定要点被保留，并映射到 V1.0 §8.2 的主动统筹行为格式。",
        "> 全部标记 `source: SIMULATED_CONVERTED`，并保留 `legacy_id` 以便追溯原案例。",
        "",
    ]
    parts += [emit(c) for c in converted]
    return "\n\n".join(parts) + "\n"


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    p = argparse.ArgumentParser()
    p.add_argument("--legacy", type=Path, default=root / "archive/v6.2_before_v1.0/questions.jsonl")
    p.add_argument("--out", type=Path, default=root / "training/converted_cases_section.md")
    args = p.parse_args()

    legacy = [json.loads(l) for l in args.legacy.read_text(encoding="utf-8").splitlines() if l.strip()]
    converted = [convert(c, i + 1) for i, c in enumerate(legacy)]
    args.out.write_text(build_section(converted), encoding="utf-8", newline="\n")
    print(json.dumps({"converted": len(converted), "output": str(args.out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
