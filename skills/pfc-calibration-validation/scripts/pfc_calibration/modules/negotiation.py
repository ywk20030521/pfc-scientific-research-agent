"""Module 4 - Parameter Determination & Negotiation (参数确定与协商).

Answers: how the parameter values, ranges and their justification are decided
with the researcher one by one. Wraps NegotiationEngine and NegotiationCard.
Enforces the "submit != confirm != authorize" rule and the B-plan group joint
decision (per-parameter dossier and joint identification run in parallel).
"""

from __future__ import annotations

from typing import Any, Dict, List

from ..s4_contracts import CalibrationProject, ParamState
from ..s4_negotiation import (
    SEVEN_STEPS, NegotiationCard, NegotiationEngine,
)


class NegotiationModule:
    """Seven-step per-parameter negotiation for one calibration project."""

    def __init__(self, project: CalibrationProject) -> None:
        self.project = project
        self.engine = NegotiationEngine(project)

    def start(self, parameter_id: str) -> List[str]:
        return self.engine.start(parameter_id)

    def advance(self, parameter_id: str, step: str, content: str) -> List[str]:
        return self.engine.advance(parameter_id, step, content)

    def create_card(self, parameter_id: str, question: str,
                    context: List[str], options: List[str]) -> NegotiationCard:
        return self.engine.create_card(parameter_id, question, context, options)

    def decide(self, parameter_id: str, topic: str, recommendation: str,
               candidates: List[str], evidence_refs: List[str]) -> Any:
        return self.engine.decide(parameter_id, topic, recommendation,
                                  candidates, evidence_refs)

    def confirm_state(self, parameter_id: str, decision_id: str, response: str,
                      state: ParamState = ParamState.USER_CONFIRMED) -> None:
        return self.engine.confirm_state(parameter_id, decision_id, response, state)

    def create_group(self, name: str, parameter_ids: List[str],
                     rationale: str) -> Any:
        return self.engine.create_group(name, parameter_ids, rationale)

    def set_coupling_answer(self, group_id: str, param_a: str, param_b: str,
                            question: str, answer: bool) -> None:
        return self.engine.set_coupling_answer(group_id, param_a, param_b,
                                               question, answer)

    def joint_decision(self, group_id: str, decision: str) -> None:
        return self.engine.joint_decision(group_id, decision)

    def describe(self) -> Dict[str, Any]:
        return {
            "module": "negotiation",
            "seven_steps": list(SEVEN_STEPS),
            "principle": "submit != confirm != authorize; "
                         "per-parameter dossier and joint identification in parallel (B-plan)",
        }
