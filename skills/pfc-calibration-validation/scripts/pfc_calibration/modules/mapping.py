"""Module 1 - Macro-Micro Mapping (宏观—细观映射).

Answers: which micro parameters affect which macro responses, and through what
mechanism. Wraps RelationEngine; enforces the "no static one-to-one table"
guard and the five-layer mechanism + condition fingerprint requirement.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..s4_contracts import (
    CalibrationProject, EvidenceGrade, FiveLayerRelation, MacroTarget,
    MicroParameter, ParameterRelation, RelationStatus,
)
from ..s4_relation import RelationEngine


class MappingModule:
    """Macro-micro mapping for one calibration project."""

    def __init__(self, project: CalibrationProject) -> None:
        self.project = project
        self.engine = RelationEngine(project)

    def register_parameter(self, name: str, param_class: Any, contact_model: str,
                           unit: str = "", current_value: Any = None,
                           bounds: Optional[List[Any]] = None,
                           physical_meaning: str = "", transform: str = "linear",
                           source: str = "") -> MicroParameter:
        return self.engine.register_parameter(
            name, param_class, contact_model, unit=unit,
            current_value=current_value, bounds=bounds,
            physical_meaning=physical_meaning, transform=transform, source=source,
        )

    def register_target(self, metric: str, value: float, unit: str, tolerance: float,
                        weight: float = 1.0, priority: str = "soft",
                        role: Any = None, source: str = "") -> MacroTarget:
        return self.engine.register_target(
            metric, value, unit, tolerance, weight=weight,
            priority=priority, role=role, source=source,
        )

    def add_relation(self, parameter_id: str, target_id: str,
                     five_layers: FiveLayerRelation, relation_type: str = "unknown",
                     contact_model: str = "", evidence_grade: EvidenceGrade = EvidenceGrade.E0,
                     effect_estimate: Optional[float] = None,
                     uncertainty: Optional[float] = None,
                     limitations: Optional[List[str]] = None) -> ParameterRelation:
        return self.engine.add_relation(
            parameter_id, target_id, five_layers, relation_type=relation_type,
            contact_model=contact_model, evidence_grade=evidence_grade,
            effect_estimate=effect_estimate, uncertainty=uncertainty,
            limitations=limitations,
        )

    def reject_static_mapping(self, parameter_id: str, target_id: str) -> None:
        self.engine.reject_static_mapping(parameter_id, target_id)

    def query(self, parameter_id: Optional[str] = None,
              target_id: Optional[str] = None,
              min_status: Optional[RelationStatus] = None) -> List[ParameterRelation]:
        return self.engine.query_relations(parameter_id, target_id, min_status)

    def describe(self) -> Dict[str, Any]:
        return {
            "module": "mapping",
            "parameters": len(self.project.parameters),
            "targets": len(self.project.targets),
            "relations": len(self.project.relations),
            "principle": "relations require five-layer mechanism + contact model + condition fingerprint",
        }
