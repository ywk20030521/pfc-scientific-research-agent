"""Module 2 - Parameter Identifiability (参数可辨识性分析).

Answers: can the available observations distinguish one parameter from another?
Wraps IdentifiabilityEngine - five questions, equivalent solutions, blind-search
refusal. Does not claim identifiability from a single objective.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import pr0_audit
from .. import sensitivity as global_sensitivity
from ..s4_contracts import CalibrationProject, ParameterGroup
from ..s4_identifiability import IdentifiabilityEngine


class IdentifiabilityModule:
    """Parameter identifiability diagnostics for one calibration project."""

    def __init__(self, project: CalibrationProject) -> None:
        self.project = project
        self.engine = IdentifiabilityEngine(project)

    def assess(self, parameter_id: str, target_ids: List[str],
               sensitivities: Dict[str, Dict[str, float]],
               pairwise_correlations: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
        """sensitivities: {target_id: {param_id: S_ij}}."""
        return self.engine.assess(parameter_id, target_ids, sensitivities,
                                  pairwise_correlations)

    def coupling_check(self, group: ParameterGroup) -> Dict[str, Any]:
        return self.engine.coupling_check(group)

    def equivalent_solutions(self, target_id: str,
                             candidate_sets: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.engine.equivalent_solutions(target_id, candidate_sets)

    def identifiability_report(self, model: Any, samples: List[Any],
                               sensitivity_result: Optional[Dict[str, Any]] = None,
                               response: Optional[str] = None) -> Dict[str, Any]:
        """PR0 Jacobian/SVD identifiability report, optionally crossed with
        a sensitivity result (high sensitivity ≠ identifiable)."""
        base = pr0_audit.identify(model, list(samples))
        out: Dict[str, Any] = {
            "module": "identifiability",
            "identifiability": base,
            "sensitivity_cross_check": None,
        }
        if sensitivity_result is not None:
            out["sensitivity_cross_check"] = global_sensitivity.identifiability_cross_check(
                sensitivity_result, model, list(samples), response)
        self.project.record(
            "identifiability_report",
            "weak_directions=%s" % base.get("weak_direction_count"))
        return out

    def describe(self) -> Dict[str, Any]:
        return {
            "module": "identifiability",
            "questions": [
                "has_effect", "effect_significant", "effects_distinguishable",
                "data_can_constrain", "need_more_observations",
            ],
            "pr0_report": "Jacobian/SVD local identifiability with weak directions",
            "principle": "a single objective cannot identify a parameter; "
                         "high sensitivity does not imply identifiability; "
                         "wide-range scan without evidence is refused",
        }
