"""Module 5 - Automated Calibration & Diagnosis (自动化标定与诊断).

Answers: how trials are organized, results compared, and corrections proposed -
including which single experiment is worth running next. Wraps the rule library
(E0-E5 experience, 12 rules, PBM mapping), the next-experiment decision engine,
and the C1-C8 orchestration of the S4 subsystem. Proxy predictions never replace
real PFC validation.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..s4_calibration import C1_C8, S4CalibrationSubsystem
from ..s4_contracts import CalibrationProject, EvidenceGrade, ModelCondition
from ..s4_next_experiment import ACTIONS, NextExperimentEngine
from ..s4_rules import RuleLibrary
from ..surrogate import (
    SurrogateModel, TrainingSample, fit_surrogate, recommend_candidates,
)


class CalibrationModule:
    """Automated calibration, diagnosis and next-experiment decision.

    Surrogate-model training/prediction/candidate-ranking is an internal
    capability of this module (05 spec P5); it does not add a seventh module.
    """

    def __init__(self, project: CalibrationProject) -> None:
        self.project = project
        self.subsystem = S4CalibrationSubsystem(project)
        self.rules = RuleLibrary(project)
        self.next_experiment = NextExperimentEngine(project)
        self.surrogate: Optional[SurrogateModel] = None

    # ---- rule library / experience ----
    def list_rules(self, rule_class: str = "general") -> List[Dict[str, Any]]:
        return self.rules.list_rules(rule_class)

    def pbm_mapping(self, contact_model: str) -> List[Dict[str, str]]:
        return self.rules.pbm_mapping(contact_model)

    def add_experience(self, claim: str, grade: EvidenceGrade,
                       condition: ModelCondition, scope: str,
                       **kwargs: Any) -> Any:
        return self.rules.add_experience(claim, grade, condition, scope, **kwargs)

    def query_experience(self, condition: ModelCondition,
                         min_grade: EvidenceGrade = EvidenceGrade.E0) -> List[Any]:
        return self.rules.query_experience(condition, min_grade)

    def negate_experience(self, record_id: str, counterexample: str) -> None:
        self.rules.negate_experience(record_id, counterexample)

    # ---- next-best experiment ----
    def decide_next(self, candidates: List[Dict[str, Any]],
                    compensation_detected: bool = False,
                    equivalent_solutions: bool = False) -> Dict[str, Any]:
        return self.next_experiment.evaluate(
            candidates, compensation_detected, equivalent_solutions)

    # ---- C1-C8 orchestration ----
    def define_goal(self, metric: str, value: float, unit: str, tolerance: float,
                    **kwargs: Any) -> Any:
        return self.subsystem.c1_define_goal(metric, value, unit, tolerance, **kwargs)

    def register_parameter(self, name: str, param_class: Any,
                           contact_model: str = "", **kwargs: Any) -> Any:
        # C2 binds the parameter to the project's own condition fingerprint;
        # an explicit contact_model is accepted only as a consistency check.
        if contact_model and contact_model != self.project.condition.contact_model:
            raise ValueError("接触模型与项目工况指纹不一致，禁止跨模型套用")
        return self.subsystem.c2_register_parameter(name, param_class, **kwargs)

    def add_relation(self, parameter_id: str, target_id: str,
                     macro_goal: str, **kwargs: Any) -> Any:
        return self.subsystem.c3_add_relation(parameter_id, target_id,
                                              macro_goal, **kwargs)

    def plan(self, stages: Optional[List[str]] = None, **kwargs: Any) -> Any:
        return self.subsystem.c4_plan(stages, **kwargs)

    def approve_plan(self, plan_id: str, user_response: str) -> Any:
        return self.subsystem.c5_approve_plan(plan_id, user_response)

    def add_run(self, parameter_id: str, tool_task_id: str,
                data_ref: str, **kwargs: Any) -> Any:
        return self.subsystem.c6_add_run(parameter_id, tool_task_id, data_ref, **kwargs)

    def diagnose(self, parameter_id: str) -> Dict[str, Any]:
        """Read the current diagnosis view; C7 assessment is exposed in the
        identifiability module and next-experiment decision above."""
        return self.subsystem.snapshot()

    # ---- surrogate model (P5, internal capability) ------------------------
    def train_surrogate(self, samples: List[TrainingSample],
                        feature_names: List[str], response_names: List[str],
                        k_folds: int = 5,
                        data_boundary: Optional[str] = None) -> SurrogateModel:
        """Train a surrogate from (micro parameters -> macro responses) samples.

        Records training data hash, feature ranges, CV error and data boundary.
        Accepts SYNTHETIC data for pipeline demonstration; such a model is
        TESTED_SYNTHETIC and never supports a calibration claim.
        """
        model = fit_surrogate(samples, feature_names, response_names,
                              k_folds=k_folds, data_boundary=data_boundary)
        self.surrogate = model
        self.project.record("train_surrogate",
                            "%s; n=%d; boundary=%s"
                            % (model.model_id, model.n_samples, model.data_boundary))
        return model

    def predict_response(self, features: Dict[str, float]) -> Dict[str, Any]:
        """Predict macro responses for candidate micro parameters.

        Returns predicted status with uncertainty, domain risk and an explicit
        is_calibration_result=False flag. Requires a trained surrogate.
        """
        if self.surrogate is None:
            raise ValueError("尚未训练代理模型，无法预测宏观响应")
        return self.surrogate.predict(features).to_dict()

    def recommend_candidates(self, target_metric: str, target_value: float,
                             candidates: List[Dict[str, float]],
                             current_best_error: Optional[float] = None
                             ) -> List[Dict[str, Any]]:
        """Rank candidate micro-parameter sets by Expected Improvement.

        Out-of-domain candidates are flagged and excluded from ranking. Every
        result is verification_status=NOT_RUN; real PFC validation is mandatory.
        """
        if self.surrogate is None:
            raise ValueError("尚未训练代理模型，无法推荐候选参数")
        return recommend_candidates(self.surrogate, target_metric, target_value,
                                    candidates, current_best_error)

    def describe(self) -> Dict[str, Any]:
        return {
            "module": "calibration",
            "stages": list(C1_C8),
            "actions": list(ACTIONS),
            "surrogate": {
                "trained": self.surrogate is not None,
                "status": self.surrogate.status if self.surrogate else None,
                "capabilities": ["train", "predict", "EI_recommend", "out_of_domain_guard"],
            },
            "principle": "proxy prediction never replaces real PFC validation; "
                         "compensation or equivalent solutions force a new observation",
        }
