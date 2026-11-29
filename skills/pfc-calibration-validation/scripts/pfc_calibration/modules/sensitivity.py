"""Module 3 - Parameter Sensitivity & Coupling (参数敏感性与耦合分析).

Answers: which parameters are important and which ones influence each other.
Combines local sensitivity S_ij (RelationEngine) with coupling four-questions
and equivalent-solution detection (IdentifiabilityEngine). Local sensitivity is
explicitly labelled local - it must never be presented as a global law.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ..s4_contracts import CalibrationProject, ParameterGroup
from ..s4_identifiability import IdentifiabilityEngine
from ..s4_relation import RelationEngine


class SensitivityModule:
    """Sensitivity and coupling analysis for one calibration project."""

    def __init__(self, project: CalibrationProject) -> None:
        self.project = project
        self.relations = RelationEngine(project)
        self.identifiability = IdentifiabilityEngine(project)

    def local_sensitivity(self, relation_id: str, y_base: float,
                          y_perturbed: float, p_base: float,
                          p_perturbed: float) -> Dict[str, Any]:
        return self.relations.local_sensitivity(
            relation_id, y_base, y_perturbed, p_base, p_perturbed)

    def coupling_check(self, group: ParameterGroup) -> Dict[str, Any]:
        return self.identifiability.coupling_check(group)

    def equivalent_solutions(self, target_id: str,
                             candidate_sets: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.identifiability.equivalent_solutions(target_id, candidate_sets)

    def describe(self) -> Dict[str, Any]:
        return {
            "module": "sensitivity",
            "analyses": ["local_sensitivity_S_ij", "coupling_four_questions",
                         "equivalent_solution_detection"],
            "principle": "S_ij is local to the current parameter position; "
                         "coupling and non-uniqueness must be registered",
        }
