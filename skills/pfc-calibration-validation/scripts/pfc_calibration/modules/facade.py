"""Unified facade exposing the six capability modules over one shared project.

The only function of this Skill is macro/micro parameter adjustment. This facade
gives one entry point that wires all six modules to the same CalibrationProject
and the same S4CalibrationSubsystem, so C1-C8 workflow state is consistent
across modules (a fresh subsystem per module would lose stage progress).
"""

from __future__ import annotations

from typing import Any, Dict

from ..s4_calibration import S4CalibrationSubsystem
from ..s4_contracts import CalibrationProject
from .calibration import CalibrationModule
from .identifiability import IdentifiabilityModule
from .mapping import MappingModule
from .negotiation import NegotiationModule
from .sensitivity import SensitivityModule
from .validation import ValidationModule


class ParameterCalibrationEngine:
    """Single entry point for parameter adjustment, decomposed into 6 modules."""

    def __init__(self, project: CalibrationProject) -> None:
        self.project = project
        self.subsystem = S4CalibrationSubsystem(project)
        # All six modules share the same project. The two modules that orchestrate
        # C1-C8 reuse the shared subsystem so stage progress is not lost.
        self.mapping = MappingModule(project)
        self.identifiability = IdentifiabilityModule(project)
        self.sensitivity = SensitivityModule(project)
        self.negotiation = NegotiationModule(project)
        self.calibration = CalibrationModule(project)
        self.validation = ValidationModule(project)
        self.calibration.subsystem = self.subsystem
        self.validation.subsystem = self.subsystem
        # give the rule/next engines a single shared instance too
        self.calibration.rules = self.subsystem.rules
        self.calibration.next_experiment = self.subsystem.next_experiment

    def describe(self) -> Dict[str, Any]:
        return {
            "skill": "pfc-calibration-validation",
            "single_function": "macro/micro parameter adjustment with independent validation",
            "modules": [
                self.mapping.describe(),
                self.identifiability.describe(),
                self.sensitivity.describe(),
                self.negotiation.describe(),
                self.calibration.describe(),
                self.validation.describe(),
            ],
            "note": "TESTED at design/protocol layer; real PFC calibration and "
                    "independent validation are NOT_VERIFIED",
        }
