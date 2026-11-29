"""Module 6 - Independent Validation & Freeze (独立验证与冻结).

Answers: does the parameter set have predictive power on conditions not used in
calibration, and what is its valid scope. Enforces the three-way distinction:
good fit != calibration complete != independent validation passed. Freeze
requires both an independent validation pass and an explicit research judgement.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..s4_calibration import S4CalibrationSubsystem
from ..s4_contracts import CalibrationProject


class ValidationModule:
    """Independent validation and parameter freeze for one calibration project."""

    def __init__(self, project: CalibrationProject) -> None:
        self.project = project
        self.subsystem = S4CalibrationSubsystem(project)

    def fit_status(self, parameter_id: str, errors: Dict[str, float],
                   tolerance_by_metric: Dict[str, float]) -> Dict[str, Any]:
        """Fit good is NOT calibration complete, NOT validation passed."""
        return self.subsystem.c8_fit_status(parameter_id, errors, tolerance_by_metric)

    def validate(self, held_out_conditions: List[str],
                 outcomes: Dict[str, float],
                 criteria: Optional[Dict[str, float]] = None,
                 mechanism_check: str = "") -> Any:
        return self.subsystem.c8_validate(held_out_conditions, outcomes,
                                          criteria, mechanism_check)

    def freeze(self, parameter_id: str, validation_id: str,
               user_response: str) -> Dict[str, Any]:
        return self.subsystem.freeze(parameter_id, validation_id, user_response)

    def describe(self) -> Dict[str, Any]:
        return {
            "module": "validation",
            "three_way_distinction": [
                "fit_good", "calibration_complete", "independent_validation_passed",
            ],
            "principle": "at least one held-out condition; mechanism check required; "
                         "freeze requires independent validation + research judgement",
        }
