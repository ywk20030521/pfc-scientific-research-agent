"""Six capability modules for micro/macro parameter calibration.

Only one function is owned here: adjusting micro parameters so that a PFC model
reproduces target macro responses, with independent validation. The six modules
decompose that single function according to the six core capabilities of the
05 specification:

1. mapping            - macro-micro mapping (five-layer relations)
2. identifiability    - whether observations distinguish parameters
3. sensitivity        - which parameters matter and how they couple
4. negotiation        - parameter values/ranges decided with the researcher
5. calibration        - automated trial, diagnosis and next-experiment decision
6. validation         - independent validation and parameter freeze

Each module is a thin, documented facade over the underlying S4 engine. The
engine implementation stays in ``pfc_calibration.s4_*`` so the historical 49
tests remain valid; these modules add no new scientific claims.
"""

from .mapping import MappingModule  # noqa: F401
from .identifiability import IdentifiabilityModule  # noqa: F401
from .sensitivity import SensitivityModule  # noqa: F401
from .negotiation import NegotiationModule  # noqa: F401
from .calibration import CalibrationModule  # noqa: F401
from .validation import ValidationModule  # noqa: F401
from .facade import ParameterCalibrationEngine  # noqa: F401

MODULES = (
    "mapping",
    "identifiability",
    "sensitivity",
    "negotiation",
    "calibration",
    "validation",
)

__all__ = [
    "MappingModule", "IdentifiabilityModule", "SensitivityModule",
    "NegotiationModule", "CalibrationModule", "ValidationModule",
    "ParameterCalibrationEngine", "MODULES",
]
