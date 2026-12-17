"""Module 5 - Automated Calibration & Diagnosis (自动化标定与诊断).

Answers: how trials are organized, results compared, and corrections proposed -
including which single experiment is worth running next. Wraps the rule library
(E0-E5 experience, 12 rules, PBM mapping), the next-experiment decision engine,
and the C1-C8 orchestration of the S4 subsystem. Proxy predictions never replace
real PFC validation.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import acquisition as acq
from .. import bo as bo_engine
from .. import inverse as inversion
from ..model_registry import (
    DEFAULT_HYPERPARAMS, ModelCard, ModelRegistry, RegisteredModel,
    feature_ranges_from_samples, fit_numerical_surrogate, training_data_hash,
)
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
        self.surrogate: Optional[Any] = None
        self.registry: Optional[ModelRegistry] = None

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
                        data_boundary: Optional[str] = None,
                        model_family: str = "quadratic",
                        hyperparams: Optional[Dict[str, Any]] = None,
                        metrics: Optional[Dict[str, Any]] = None,
                        dataset_id: str = "",
                        group_split_hash: str = "",
                        pfc_version: str = "UNKNOWN",
                        dimension: str = "3D",
                        contact_model: str = "",
                        register: bool = False,
                        registry: Optional[ModelRegistry] = None) -> Any:
        """Train a surrogate from (micro parameters -> macro responses) samples.

        Records training data hash, feature ranges, CV error and data boundary.
        Accepts SYNTHETIC data for pipeline demonstration; such a model is
        TESTED_SYNTHETIC and never supports a calibration claim.

        ``model_family`` defaults to the historical quadratic response surface.
        Numerical families (quadratic_ridge / rbf_kernel_ridge /
        gaussian_process) require optional numpy and are exposed through the
        unified ``RegisteredModel`` prediction adapter. Passing
        ``register=True`` records a ``ModelCard`` in the given registry (or
        ``self.registry``), preserving data/condition provenance.
        """
        family = str(model_family or "quadratic")
        boundary = data_boundary or (samples[0].data_boundary if samples else "SYNTHETIC")
        condition_ref = getattr(self.project.condition, "fingerprint", "")
        contact = contact_model or getattr(self.project.condition, "contact_model", "")
        if family == "quadratic":
            model = fit_surrogate(samples, feature_names, response_names,
                                  k_folds=k_folds, data_boundary=data_boundary)
            payload = {"family": "quadratic", "model": model.to_dict()}
            card_metrics = metrics if metrics is not None else {
                "per_response": {r: dict(v) for r, v in model.cv_results.items()},
                "evaluation": "k_fold_cv_legacy_order",
            }
            card = ModelCard(
                model_id=model.model_id, model_family="quadratic",
                model_version=model.model_version,
                dataset_id=dataset_id or "unspecified_dataset",
                data_hash=model.training_data_hash,
                group_split_hash=group_split_hash or "UNGROUPED_SPLIT_NOT_RECORDED",
                condition_fingerprint=condition_ref,
                pfc_version=pfc_version, dimension=dimension,
                contact_model=contact,
                data_boundary=model.data_boundary,
                fidelity="SYNTHETIC" if model.data_boundary == "SYNTHETIC" else "NUMERICAL_PFC_SCAN",
                feature_names=list(feature_names),
                response_names=list(response_names),
                feature_ranges={k: list(v) for k, v in model.feature_ranges.items()},
                hyperparams={}, metrics=card_metrics, status=model.status,
            )
            trained: Any = model
        else:
            if family not in DEFAULT_HYPERPARAMS:
                raise ValueError("未知代理模型族: %s" % family)
            payload = fit_numerical_surrogate(
                samples, feature_names, response_names, family, hyperparams)
            model_id = "num-%s-%s" % (family, training_data_hash(samples)[:12])
            adaptive_metrics = metrics if metrics is not None else {
                "per_response": {}, "evaluation": "NOT_RUN",
                "note": "Call train_surrogate_benchmark.py for grouped CV metrics",
            }
            card = ModelCard(
                model_id=model_id, model_family=family,
                dataset_id=dataset_id or "unspecified_dataset",
                data_hash=training_data_hash(samples),
                group_split_hash=group_split_hash or "UNGROUPED_SPLIT_NOT_RECORDED",
                condition_fingerprint=condition_ref,
                pfc_version=pfc_version, dimension=dimension,
                contact_model=contact,
                data_boundary=boundary,
                fidelity="SYNTHETIC" if boundary == "SYNTHETIC" else "NUMERICAL_PFC_SCAN",
                feature_names=list(feature_names),
                response_names=list(response_names),
                feature_ranges=feature_ranges_from_samples(samples, feature_names),
                hyperparams=dict(payload.get("hyperparams", {})),
                metrics=adaptive_metrics,
                status=("TESTED_SYNTHETIC" if boundary == "SYNTHETIC"
                        else "TESTED_NOT_REAL_ENV"),
            )
            trained = RegisteredModel(card, payload)
        if register:
            reg = registry or self.registry or ModelRegistry()
            reg.register_model(card, payload, replace=False)
            self.registry = reg
        self.surrogate = trained
        self.project.record("train_surrogate",
                            "%s; family=%s; n=%d; boundary=%s; registered=%s"
                            % (card.model_id, family, len(samples), boundary, bool(register)))
        return trained

    def load_registered_model(self, model_id: str,
                              registry: Optional[ModelRegistry] = None) -> Any:
        """Load a registered model as the active prediction adapter."""
        reg = registry or self.registry
        if reg is None:
            raise ValueError("尚未提供模型注册表")
        model = reg.load_model(model_id)
        self.registry = reg
        self.surrogate = model
        self.project.record("load_registered_model", model_id)
        return model

    def compare_surrogates(self, responses: Optional[List[str]] = None,
                           registry: Optional[ModelRegistry] = None) -> Dict[str, Any]:
        """Compare registered model cards (does not claim calibration)."""
        reg = registry or self.registry
        if reg is None:
            return {"models": [], "by_response": {},
                    "note": "尚无注册模型；请先注册或加载模型"}
        result = reg.compare_models(responses)
        self.project.record("compare_surrogates", "%d models" % len(result["models"]))
        return result

    def invert_targets(self, targets: Dict[str, float],
                       channels: Optional[List[str]] = None,
                       weights: Optional[Dict[str, float]] = None,
                       bounds: Optional[Dict[str, List[float]]] = None,
                       model_id: Optional[str] = None,
                       model: Optional[Any] = None,
                       target_roles: Optional[Dict[str, str]] = None,
                       response_domain: Optional[Dict[str, List[float]]] = None,
                       n_starts: int = 12, seed: int = 42,
                       max_iter: int = 120, accept_error: float = 0.05,
                       tol_scale: Optional[Dict[str, float]] = None,
                       parameter_tol: float = 0.05,
                       response_tol: float = 1e-3,
                       uncertainty_weight: float = 0.0,
                       uncertainty_label: str = "UNCONFIGURED",
                       uncertainty_fn: Optional[Any] = None,
                       rank_threshold: float = 0.1) -> Dict[str, Any]:
        """Target-driven candidate-set inversion over any registered model.

        Returns a JSON-serialisable candidate set with equivalent solutions,
        solution-set identifiability and ``inverted_candidate`` labels. A target
        outside the model response domain returns ``OUT_OF_DOMAIN``; this is
        never a calibration result and never an independent validation.
        """
        active: Optional[Any] = model
        card: Optional[ModelCard] = None
        if active is None and model_id is not None:
            reg = self.registry
            if reg is None:
                raise ValueError("指定 model_id 前需先设置或传入模型注册表")
            active = reg.load_model(model_id)
            card = reg.get_card(model_id)
        if active is None:
            active = self.surrogate
        if active is None:
            raise ValueError("尚未提供反演模型（model / model_id / train_surrogate）")
        spec = inversion.InversionSpec(
            targets=dict(targets), channels=channels,
            response_weights=dict(weights or {}),
            parameter_bounds=bounds,
            target_roles=dict(target_roles or {}),
            uncertainty_weight=uncertainty_weight,
            uncertainty_label=uncertainty_label,
        )
        result = inversion.invert(
            active, spec, n_starts=n_starts, seed=seed, max_iter=max_iter,
            accept_error=accept_error, tol_scale=tol_scale,
            response_domain=response_domain,
            uncertainty_fn=uncertainty_fn,
            rank_threshold=rank_threshold,
        )
        out = result.to_dict()
        out["identifiability"] = inversion.identifiability_from_solutions(
            result, response_tol=response_tol, parameter_tol=parameter_tol)
        if card is not None:
            out["model_card"] = card.to_dict()
        self.project.record(
            "invert_targets",
            "%s; status=%s; accepted=%d" % (result.model_id, result.status,
                                            len(result.accepted)))
        return out

    def recommend_next_trial(self, targets: Dict[str, float],
                             candidates: List[Dict[str, float]],
                             channels: Optional[List[str]] = None,
                             weights: Optional[Dict[str, float]] = None,
                             scales: Optional[Dict[str, float]] = None,
                             acquisition: str = "ei",
                             kappa: float = 1.96,
                             batch_size: int = 1,
                             incumbent_error: Optional[float] = None,
                             model: Optional[Any] = None,
                             model_id: Optional[str] = None,
                             compensation_detected: bool = False,
                             equivalent_solutions: bool = False,
                             min_normalized_distance: float = 0.0,
                             uncertainty_source: str = "PROBABILISTIC_PREDICTIVE") -> Dict[str, Any]:
        """Return a structured next-trial request (never executes PFC).

        When compensation or equivalent solutions are present, the S4
        NextExperimentEngine hard override routes the request to
        ``new_observation`` instead of further blind parameter search.
        Otherwise candidates are scored with the selected acquisition and a
        batch is selected; real PFC execution requires IT authorization.
        """
        if compensation_detected or equivalent_solutions:
            actions = [
                {"action": "new_observation", "information_gain": 2.0,
                 "cost": 1.0, "parameter_uncertainty": 1.0,
                 "scientific_value": 1.0,
                 "rationale": "检测到参数补偿或等效解，强制新增独立观测/工况"},
                {"action": "single_perturbation", "information_gain": 2.0,
                 "cost": 1.0, "parameter_uncertainty": 1.0,
                 "scientific_value": 0.0,
                 "rationale": "继续参数搜索"},
                {"action": "pause_and_negotiate", "information_gain": 0.0,
                 "cost": 1.0, "parameter_uncertainty": 0.0,
                 "scientific_value": 0.0, "rationale": "暂停协商"},
            ]
            decision = self.next_experiment.evaluate(
                actions, compensation_detected=True, equivalent_solutions=True)
            result = {
                "request_type": "new_observation_request",
                "action": decision["chosen"]["action"],
                "selected_candidates": [],
                "excluded_candidates": [],
                "forced_by_compensation": True,
                "pause_parameter_search": True,
                "next_experiment_decision": decision,
                "requires_user_authorization": True,
                "verification_status": "NOT_RUN",
                "data_status": "SURROGATE_PREDICTED",
                "is_calibration_result": False,
                "is_independent_validation": False,
                "note": "不可辨识/补偿场景不得继续盲目扩大参数搜索；需新增独立观测或工况",
            }
            self.project.record("recommend_next_trial", "forced new_observation")
            return result

        active: Optional[Any] = model
        card: Optional[ModelCard] = None
        if active is None and model_id is not None:
            reg = self.registry
            if reg is None:
                raise ValueError("指定 model_id 前需先设置或传入模型注册表")
            active = reg.load_model(model_id)
            card = reg.get_card(model_id)
        if active is None:
            active = self.surrogate
        if active is None:
            raise ValueError("尚未提供代理模型（model / model_id / train_surrogate）")

        scored = bo_engine.score_candidates(
            active, candidates, targets, channels=channels, weights=weights,
            scales=scales, acquisition=acquisition, kappa=kappa,
            incumbent_error=incumbent_error,
            uncertainty_source=uncertainty_source,
        )
        batch = bo_engine.select_next_batch(
            scored, batch_size=batch_size,
            min_normalized_distance=min_normalized_distance,
            feature_ranges=getattr(active, "feature_ranges", None),
        )
        selected = batch.get("selected", [])
        top = selected[0] if selected else None
        action = ("joint_perturbation" if len(selected) > 1
                  else "single_perturbation")
        decision_actions = [{
            "action": action,
            "information_gain": float(top["acquisition"]) if top else 0.0,
            "cost": 1.0,
            "parameter_uncertainty": float(top["objective_uncertainty"]) if top else 0.0,
            "scientific_value": 0.0,
            "rationale": ("按 %s 采集函数选出的下一批候选" % scored["acquisition"]),
        }]
        decision = self.next_experiment.evaluate(decision_actions)
        result = {
            "request_type": "trial_request",
            "action": decision["chosen"]["action"],
            "selected_candidates": selected,
            "excluded_candidates": batch.get("excluded", []) + batch.get("skipped", []),
            "n_eligible": batch.get("n_eligible", 0),
            "acquisition": scored["acquisition"],
            "uncertainty_source": scored.get("uncertainty_source"),
            "kappa": scored["kappa"],
            "incumbent_error": scored["incumbent_error"],
            "incumbent_source": scored["incumbent_source"],
            "trials_requested": len(selected),
            "requires_user_authorization": True,
            "next_experiment_decision": decision,
            "verification_status": "NOT_RUN",
            "data_status": "SURROGATE_PREDICTED",
            "is_calibration_result": False,
            "is_independent_validation": False,
            "note": "只生成结构化试算请求；真实 PFC 运行须由 IT 记录用户授权后交 HL 执行",
        }
        if card is not None:
            result["model_card"] = card.to_dict()
        self.project.record(
            "recommend_next_trial",
            "%s; selected=%d; eligible=%d" % (
                scored["acquisition"], len(selected), batch.get("n_eligible", 0)))
        return result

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
                "status": getattr(self.surrogate, "status", None) if self.surrogate else None,
                "model_family": getattr(self.surrogate, "model_family", "quadratic") if self.surrogate else None,
                "capabilities": ["train", "predict", "EI_recommend", "out_of_domain_guard",
                                 "model_family", "registry", "load_registered_model",
                                 "compare_surrogates", "invert_targets",
                                 "recommend_next_trial"],
            },
            "principle": "proxy prediction never replaces real PFC validation; "
                         "compensation or equivalent solutions force a new observation",
        }
