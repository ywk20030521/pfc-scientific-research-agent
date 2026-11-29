"""PFC Interaction 6.0: IT professional-interaction cognition runner.

Implements PFCI-COGN-6.0 (spec 02) seven cognition capabilities. This is NOT an
M1-M6 execution module runner: 6.0 removes IT internal professional execution
modules. It only enforces that substantive discussion (D0-D3 gate) happened
before IT forms a structured professional-interaction result, reports evidence
and unresolved items, and points to the functional skill that owns the actual
professional computation.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from scripts.core.v501_deep_discussion import DeepDiscussionEngine
from scripts.core.v501_issues import IssueTree

# Seven IT cognition capabilities (spec 02 section 3) and their owning skill.
COGNITION_DEPTH_REQUIREMENTS: Dict[str, List[str]] = {
    "PROBLEM_DECOMPOSITION": ["research_question", "competing_explanations", "scope"],
    "EXPERIMENT_DESIGN_LOGIC": ["control_strategy", "variable_map", "measurement_plan"],
    "MODELING_ROUTE": ["model_assumptions", "validation_plan", "data_spec"],
    "PARAMETER_NEGOTIATION": ["parameter_map", "acceptance_criteria", "risk_notes"],
    "ANOMALY_COMMUNICATION": ["phenomenon", "evidence_layers", "cause_hypotheses"],
    "RESULT_INTERPRETATION": ["metric_definitions", "hypothesis_assessment", "limitations"],
    "CONCLUSION_BOUNDARY": ["claim_scope", "evidence_chain", "unverified_items"],
}

COGNITION_OWNER: Dict[str, str] = {
    "PROBLEM_DECOMPOSITION": "RE",
    "EXPERIMENT_DESIGN_LOGIC": "RE",
    "MODELING_ROUTE": "HL",
    "PARAMETER_NEGOTIATION": "CV",
    "ANOMALY_COMMUNICATION": "RE",
    "RESULT_INTERPRETATION": "SV",
    "CONCLUSION_BOUNDARY": "RE",
}

# Backward-compatible alias: legacy callers using M1-M6 codes are mapped to
# cognition capabilities; no professional computation is executed either way.
LEGACY_MODULE_MAP: Dict[str, str] = {
    "M1": "PROBLEM_DECOMPOSITION",
    "M2": "EXPERIMENT_DESIGN_LOGIC",
    "M3": "MODELING_ROUTE",
    "M4": "ANOMALY_COMMUNICATION",
    "M5": "ANOMALY_COMMUNICATION",
    "M6": "RESULT_INTERPRETATION",
}
MODULE_DEPTH_REQUIREMENTS = COGNITION_DEPTH_REQUIREMENTS


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class V510DeepModuleRunner:
    """Runs IT cognition only after substantive discussion; never computes science."""

    def __init__(self, legacy_bus: Optional[Any] = None) -> None:
        # legacy_bus retained only for backward compatibility; IT must not call
        # it to perform professional computation in 6.0.
        self.legacy_bus = legacy_bus

    def run(self, capability_id: str, issue_id: str, payload: Dict[str, Any],
            issues: IssueTree, engine: DeepDiscussionEngine,
            evidence: Optional[Iterable[str]] = None,
            research_task_id: str = "") -> Dict[str, Any]:
        cid = str(capability_id).upper()
        cid = LEGACY_MODULE_MAP.get(cid, cid)
        if cid not in COGNITION_DEPTH_REQUIREMENTS:
            raise ValueError("未知 IT 交互认知能力: %s" % capability_id)
        issue = issues.get(issue_id)
        gate = engine.gate(issue_id)
        requirements = COGNITION_DEPTH_REQUIREMENTS[cid]
        provided = set(payload.keys())
        missing = [r for r in requirements if r not in provided]
        if not gate["ready"] or missing:
            return {
                "capability_id": cid, "spec_version": "6.0",
                "research_task_id": research_task_id or issues.research_task_id,
                "stage_id": issue.stage_id, "current_issue": issue_id,
                "status": "blocked", "method": "depth_check",
                "owner_skill": COGNITION_OWNER[cid],
                "candidates": payload.get("candidates", []),
                "key_evidence": list(evidence or []),
                "conclusion": "认知结果未形成", "confidence": "none",
                "unresolved_items": [f"讨论门槛未完成: {m}" for m in gate["missing"]] +
                                    [f"缺少交互认知输入: {m}" for m in missing],
                "decisions_required": [], "affected_assets": [],
                "delegations_required": [COGNITION_OWNER[cid]],
                "next_recommendation": "补齐实质讨论与输入后重跑；专业计算须委托职能 Skill",
                "input_refs": [], "created_at": _now(),
            }

        return {
            "capability_id": cid, "spec_version": "6.0",
            "cognition_id": "%s-%s" % (cid, uuid.uuid4().hex[:8]),
            "research_task_id": research_task_id or issues.research_task_id,
            "stage_id": issue.stage_id, "current_issue": issue_id,
            "input_refs": list(payload.get("input_refs", [])),
            "preconditions": [f"D{gate['depth']}: {cid} 讨论深度门槛通过"],
            "status": "completed", "method": payload.get("method", "deep_review"),
            "owner_skill": COGNITION_OWNER[cid],
            "candidates": list(payload.get("candidates", [])),
            "key_evidence": list(evidence or []),
            "conclusion": payload.get("conclusion", "形成阶段判断"),
            "confidence": payload.get("confidence", "provisional"),
            "unresolved_items": list(payload.get("unresolved_items", [])),
            "decisions_required": list(payload.get("decisions_required", [])),
            "affected_assets": list(payload.get("affected_assets", [])),
            "delegations_required": list(payload.get("delegations_required", [])),
            "next_recommendation": payload.get(
                "next_recommendation", "委托职能 Skill 产出专业结果后再向用户汇报"),
            "note": "IT 只组织专业议题，不执行专业计算（规范 02 §1）",
            "created_at": _now(),
        }


__all__ = [
    "COGNITION_DEPTH_REQUIREMENTS", "COGNITION_OWNER", "LEGACY_MODULE_MAP",
    "MODULE_DEPTH_REQUIREMENTS", "V510DeepModuleRunner",
]
