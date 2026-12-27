"""Module 3 - Parameter Sensitivity & Coupling (参数敏感性与耦合分析).

Answers: which parameters are important and which ones influence each other.
Combines local sensitivity S_ij (RelationEngine) with coupling four-questions
and equivalent-solution detection (IdentifiabilityEngine). Local sensitivity is
explicitly labelled local - it must never be presented as a global law.
"""

from __future__ import annotations

from typing import Any, Dict, List

from .. import sensitivity as global_sensitivity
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

    def global_sensitivity(self, model_or_callable: Any,
                           feature_ranges: Dict[str, List[float]],
                           response_names: Optional[List[str]] = None,
                           observed_samples: Optional[List[Any]] = None,
                           input_mode: str = "uniform_box",
                           n_trajectories: int = 10,
                           levels: int = 4,
                           n_base_samples: int = 128,
                           seed: int = 42,
                           n_bootstrap: int = 50,
                           compute_sobol: bool = True) -> Dict[str, Any]:
        """Morris screening + Sobol variance decomposition + collinearity.

        ``input_mode`` must be declared explicitly (uniform_box or
        observed_distribution). Results are model-based and non-causal; a high
        sensitivity index is never a substitute for identifiability evidence.
        """
        morris = global_sensitivity.morris_screen(
            model_or_callable, feature_ranges,
            n_trajectories=n_trajectories, levels=levels, seed=seed,
            input_mode=input_mode, observed_samples=observed_samples,
            responses=response_names,
        )
        out: Dict[str, Any] = {
            "module": "sensitivity",
            "method_version": morris["method_version"],
            "input_mode": input_mode,
            "input_distribution": morris["input_distribution"],
            "morris": morris,
            "collinearity": (
                global_sensitivity.collinearity_diagnostics(
                    observed_samples, list(feature_ranges))
                if observed_samples is not None else None
            ),
        }
        if input_mode == "uniform_box":
            out["analysis_space"] = "independent_parameter_space"
            if compute_sobol:
                sobol = global_sensitivity.sobol_indices(
                    model_or_callable, feature_ranges,
                    n_base_samples=n_base_samples, seed=seed,
                    input_mode="uniform_box", observed_samples=observed_samples,
                    responses=response_names, n_bootstrap=n_bootstrap,
                )
                out["sobol"] = sobol
                out["interactions"] = {
                    r: global_sensitivity.interaction_matrix(sobol, r)
                    for r in sobol["response_names"]
                }
        else:
            out["analysis_space"] = "correlated_parameter_space"
            if observed_samples is None:
                raise ValueError("相关输入空间分析需要 observed_samples")
            conditional = global_sensitivity.conditional_sensitivity(
                model_or_callable, feature_ranges, observed_samples,
                responses=response_names)
            shapley = global_sensitivity.shapley_effects(
                model_or_callable, feature_ranges, observed_samples,
                responses=response_names, seed=seed,
                n_bootstrap=min(10, max(0, int(n_bootstrap) // 5)))
            out["conditional"] = conditional
            out["shapley"] = shapley
            out["correlated_observed"] = {
                "conditional": conditional, "shapley": shapley}
            out["sobol"] = None
            out["interactions"] = None
        out["note"] = ("全局敏感性只描述声明输入分布下模型的基本效应与方差分解；"
                       "相关输入下使用 Shapley/条件敏感性，不得解释为独立贡献或因果，"
                       "且敏感 ≠ 可辨识")
        self.project.record(
            "global_sensitivity",
            "mode=%s; features=%d; method=%s" % (
                input_mode, len(feature_ranges), morris["method_version"]))
        return out

    def identifiability_cross_check(self, sensitivity_result: Dict[str, Any],
                                    model: Any, samples: List[Any],
                                    response: Optional[str] = None) -> Dict[str, Any]:
        """Compare sensitivity ranking with PR0 Jacobian/SVD verdicts."""
        return global_sensitivity.identifiability_cross_check(
            sensitivity_result, model, samples, response)

    def describe(self) -> Dict[str, Any]:
        return {
            "module": "sensitivity",
            "analyses": ["local_sensitivity_S_ij", "coupling_four_questions",
                         "equivalent_solution_detection",
                         "morris_screen", "sobol_indices",
                         "conditional_sensitivity", "shapley_effects",
                         "collinearity_diagnostics"],
            "input_modes": ["uniform_box", "observed_distribution"],
            "analysis_spaces": ["independent_parameter_space",
                                "correlated_parameter_space",
                                "inverse_identifiability"],
            "principle": "S_ij is local to the current parameter position; "
                         "global sensitivity is model-based and non-causal; "
                         "coupling and non-uniqueness must be registered",
        }
