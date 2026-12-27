"""S4 Calibration Engine - migrated from PFC Interaction 5.2.0.

Data contracts, relation analysis, identifiability, negotiation, rule library,
next-best-experiment decision and C1-C8 orchestration for micro-parameter
calibration and independent validation.
"""

from .s4_contracts import (  # noqa: F401
    CalibrationPlan, CalibrationProject, CalibrationRun, CalibrationValidation,
    DataStatus, EvidenceGrade, FitPhase, FiveLayerRelation, MacroTarget,
    MicroParameter, ModelCondition, ParamClass, ParamState, ParameterRelation,
)
from .s4_calibration import C1_C8, S4CalibrationSubsystem  # noqa: F401
from .s4_relation import RelationEngine  # noqa: F401
from .s4_identifiability import IdentifiabilityEngine  # noqa: F401
from .s4_negotiation import NegotiationEngine, SEVEN_STEPS  # noqa: F401
from .s4_rules import RuleLibrary, RULES, PBM_MAPPING  # noqa: F401
from .s4_next_experiment import NextExperimentEngine, ACTIONS  # noqa: F401
from .modules import (  # noqa: F401
    MODULES, ParameterCalibrationEngine,
    MappingModule, IdentifiabilityModule, SensitivityModule,
    NegotiationModule, CalibrationModule, ValidationModule,
)
from .surrogate import (  # noqa: F401
    SurrogateModel, SurrogatePrediction, TrainingSample,
    fit_surrogate, cross_validate, recommend_candidates,
)
from .sensitivity import (  # noqa: F401
    collinearity_diagnostics, morris_screen, sobol_indices,
    interaction_matrix, kendall_tau, identifiability_cross_check,
    conditional_sensitivity, shapley_effects,
)
from .model_registry import (  # noqa: F401
    ModelCard, ModelRegistry, RegisteredModel, ModelRegistryError,
    DEFAULT_HYPERPARAMS, fit_numerical_surrogate,
    training_data_hash, group_split_hash, feature_ranges_from_samples,
)
from . import acquisition  # noqa: F401
from . import bo  # noqa: F401
from . import pareto  # noqa: F401
from . import explain  # noqa: F401
from . import closure  # noqa: F401
from .synthetic_data import (  # noqa: F401
    FEATURE_NAMES, RESPONSE_NAMES, FEATURE_BOUNDS,
    synthetic_mapping, generate_synthetic_dataset, dataset_manifest,
    candidate_grid,
)
from .spec_contracts import (  # noqa: F401
    EvidenceLabel, ValidationStatus, DataFidelity, SplitStrategy,
    TargetUse, SplitRecord, TrustBoundary,
    promote_evidence, assert_status_transition, assert_target_isolation,
    assert_no_group_leakage, grouped_split, check_trust_boundary,
)
from . import pr0_audit  # noqa: F401
from . import inverse  # noqa: F401  (Level 2 parameter inversion)

__all__ = [
    "CalibrationPlan", "CalibrationProject", "CalibrationRun", "CalibrationValidation",
    "DataStatus", "EvidenceGrade", "FitPhase", "FiveLayerRelation", "MacroTarget",
    "MicroParameter", "ModelCondition", "ParamClass", "ParamState", "ParameterRelation",
    "C1_C8", "S4CalibrationSubsystem", "RelationEngine", "IdentifiabilityEngine",
    "NegotiationEngine", "SEVEN_STEPS", "RuleLibrary", "RULES", "PBM_MAPPING",
    "NextExperimentEngine", "ACTIONS",
    "MODULES", "ParameterCalibrationEngine",
    "MappingModule", "IdentifiabilityModule", "SensitivityModule",
    "NegotiationModule", "CalibrationModule", "ValidationModule",
    "SurrogateModel", "SurrogatePrediction", "TrainingSample",
    "fit_surrogate", "cross_validate", "recommend_candidates",
    "collinearity_diagnostics", "morris_screen", "sobol_indices",
    "interaction_matrix", "kendall_tau", "identifiability_cross_check",
    "conditional_sensitivity", "shapley_effects",
    "ModelCard", "ModelRegistry", "RegisteredModel", "ModelRegistryError",
    "DEFAULT_HYPERPARAMS", "fit_numerical_surrogate",
    "training_data_hash", "group_split_hash", "feature_ranges_from_samples",
    "acquisition", "bo",
    "FEATURE_NAMES", "RESPONSE_NAMES", "FEATURE_BOUNDS",
    "synthetic_mapping", "generate_synthetic_dataset", "dataset_manifest",
    "candidate_grid",
    "EvidenceLabel", "ValidationStatus", "DataFidelity", "SplitStrategy",
    "TargetUse", "SplitRecord", "TrustBoundary",
    "promote_evidence", "assert_status_transition", "assert_target_isolation",
    "assert_no_group_leakage", "grouped_split", "check_trust_boundary",
    "pr0_audit", "inverse",
]
