"""CV-PR2 core: surrogate model cards, registry and unified prediction adapter.

The registry turns one-off training scripts into a traceable model lifecycle:

  - each registered model carries a ``ModelCard`` with dataset identity,
    data hash, grouped-split hash, condition fingerprint, feature ranges,
    hyperparameters, grouped-CV / conformal metrics and status;
  - a prediction adapter returns the existing ``SurrogatePrediction`` contract
    unchanged (``verification_status=NOT_RUN``, ``data_status=predicted``,
    ``is_calibration_result=False``, ``is_independent_validation=False``);
  - models can be listed, loaded, invalidated and persisted to JSON;
  - the optional numerical families (quadratic ridge, RBF kernel ridge and
    Gaussian-process mean) are numpy-only and kept behind lazy imports so the
    core package still works without numpy.

Nothing here is a calibration result or an independent validation. A model
card only says what model was fitted on which data/condition and how it scored
on grouped cross-validation.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .surrogate import SurrogateModel, SurrogatePrediction

_SCHEMA_VERSION = "2.0.0"
_MODEL_VERSION = "model-registry-2.0.0"

INVALIDATION_TRIGGERS = {
    "condition_fingerprint_changed",
    "data_hash_changed",
    "cross_dataset",
    "true_result_disagreement",
    "coverage_anomaly",
    "data_version_changed",
    "domain_violation",
    "manual",
}


class ModelRegistryError(ValueError):
    """Raised when a registry operation violates lifecycle/provenance rules."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uid(prefix: str) -> str:
    return "%s-%s" % (prefix, uuid.uuid4().hex[:10])


def _sha256_json(payload: Any) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def training_data_hash(samples: Sequence[Any]) -> str:
    """Canonical SHA-256 of a training sample collection."""
    rows = []
    for sample in samples:
        if hasattr(sample, "to_dict"):
            rows.append(sample.to_dict())
        elif isinstance(sample, Mapping):
            rows.append(dict(sample))
        else:
            raise TypeError("sample 必须是 TrainingSample 或 Mapping")
    return _sha256_json(rows)


def group_split_hash(groups: Mapping[str, str]) -> str:
    """Canonical hash of the sample_id -> group_id assignment."""
    return _sha256_json({str(k): str(v) for k, v in sorted(groups.items())})


def feature_ranges_from_samples(samples: Sequence[Any], feature_names: Sequence[str]) -> Dict[str, List[float]]:
    out: Dict[str, List[float]] = {}
    for name in feature_names:
        vals = []
        for sample in samples:
            features = sample.features if hasattr(sample, "features") else sample
            vals.append(float(features[name]))
        out[str(name)] = [min(vals), max(vals)]
    return out


@dataclass
class ModelCard:
    """Traceable metadata for one fitted surrogate model."""

    model_id: str
    dataset_id: str
    data_hash: str
    group_split_hash: str
    pfc_version: str
    dimension: str
    contact_model: str
    feature_names: List[str]
    response_names: List[str]
    feature_ranges: Dict[str, List[float]]
    hyperparams: Dict[str, Any]
    metrics: Dict[str, Any]
    status: str
    created_at: str = field(default_factory=_now)
    model_family: str = "quadratic"
    model_version: str = _MODEL_VERSION
    condition_fingerprint: str = ""
    data_boundary: str = "SYNTHETIC"
    fidelity: str = "SYNTHETIC"
    notes: str = ""
    invalidated_at: Optional[str] = None
    invalidation_reason: str = ""
    invalidation_trigger: str = ""
    # R2 additions (optional defaults preserve legacy card compatibility)
    card_schema_version: str = "2.0.0"
    generalization_status: str = "IN_DOMAIN"
    calibration: Dict[str, Any] = field(default_factory=dict)
    effective_rank: Optional[float] = None
    complexity: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.model_id:
            raise ValueError("model_id 不能为空")
        if not self.dataset_id:
            raise ValueError("dataset_id 不能为空")
        if not self.feature_names or not self.response_names:
            raise ValueError("feature_names / response_names 不能为空")
        missing = [f for f in self.feature_names if f not in self.feature_ranges]
        if missing:
            raise ValueError("feature_ranges 缺少特征: %s" % missing)
        for name in self.feature_names:
            bounds = self.feature_ranges[name]
            if len(bounds) != 2 or float(bounds[1]) <= float(bounds[0]):
                raise ValueError("特征 %s 的范围无效: %r" % (name, bounds))
        if not isinstance(self.hyperparams, dict) or not isinstance(self.metrics, dict):
            raise ValueError("hyperparams / metrics 必须是 dict")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_id": self.model_id,
            "model_family": self.model_family,
            "model_version": self.model_version,
            "dataset_id": self.dataset_id,
            "data_hash": self.data_hash,
            "group_split_hash": self.group_split_hash,
            "condition_fingerprint": self.condition_fingerprint,
            "pfc_version": self.pfc_version,
            "dimension": self.dimension,
            "contact_model": self.contact_model,
            "data_boundary": self.data_boundary,
            "fidelity": self.fidelity,
            "feature_names": list(self.feature_names),
            "response_names": list(self.response_names),
            "feature_ranges": {k: list(v) for k, v in self.feature_ranges.items()},
            "hyperparams": copy.deepcopy(self.hyperparams),
            "metrics": copy.deepcopy(self.metrics),
            "status": self.status,
            "created_at": self.created_at,
            "notes": self.notes,
            "invalidated_at": self.invalidated_at,
            "invalidation_reason": self.invalidation_reason,
            "invalidation_trigger": self.invalidation_trigger,
            "card_schema_version": self.card_schema_version,
            "generalization_status": self.generalization_status,
            "calibration": copy.deepcopy(self.calibration),
            "effective_rank": self.effective_rank,
            "complexity": copy.deepcopy(self.complexity),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ModelCard":
        return cls(
            model_id=str(data["model_id"]),
            model_family=str(data.get("model_family", "quadratic")),
            model_version=str(data.get("model_version", _MODEL_VERSION)),
            dataset_id=str(data["dataset_id"]),
            data_hash=str(data.get("data_hash", "")),
            group_split_hash=str(data.get("group_split_hash", "")),
            condition_fingerprint=str(data.get("condition_fingerprint", "")),
            pfc_version=str(data.get("pfc_version", "UNKNOWN")),
            dimension=str(data.get("dimension", "UNKNOWN")),
            contact_model=str(data.get("contact_model", "UNKNOWN")),
            data_boundary=str(data.get("data_boundary", "SYNTHETIC")),
            fidelity=str(data.get("fidelity", "SYNTHETIC")),
            feature_names=[str(f) for f in data.get("feature_names", [])],
            response_names=[str(r) for r in data.get("response_names", [])],
            feature_ranges={str(k): [float(v[0]), float(v[1])]
                            for k, v in (data.get("feature_ranges") or {}).items()},
            hyperparams=dict(data.get("hyperparams") or {}),
            metrics=dict(data.get("metrics") or {}),
            status=str(data.get("status", "TESTED_NOT_REAL_ENV")),
            created_at=str(data.get("created_at", _now())),
            notes=str(data.get("notes", "")),
            invalidated_at=data.get("invalidated_at"),
            invalidation_reason=str(data.get("invalidation_reason", "")),
            invalidation_trigger=str(data.get("invalidation_trigger", "")),
            card_schema_version=str(data.get("card_schema_version", "1.0.0")),
            generalization_status=str(data.get("generalization_status", "IN_DOMAIN")),
            calibration=dict(data.get("calibration") or {}),
            effective_rank=(float(data["effective_rank"])
                            if data.get("effective_rank") is not None else None),
            complexity=dict(data.get("complexity") or {}),
        )


# ---------------------------------------------------------------------------
# Optional numpy model helpers
# ---------------------------------------------------------------------------

DEFAULT_HYPERPARAMS = {
    "quadratic_ridge": {"lambda": 1e-2},
    "rbf_kernel_ridge": {"length_scale": 2.0, "lambda": 1e-2},
    "gaussian_process": {"length_scale": 2.0, "noise": 1e-2},
}


def _require_numpy() -> Any:
    try:
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover - depends on environment
        raise RuntimeError("MODEL_UNAVAILABLE: 该模型族需要可选依赖 numpy") from exc
    return np


def _sqdist_np(np: Any, a: Any, b: Any) -> Any:
    return (np.sum(a * a, axis=1)[:, None] + np.sum(b * b, axis=1)[None, :]
            - 2.0 * a @ b.T)


def _design_quadratic_np(np: Any, z: Any) -> Any:
    n, d = z.shape
    cols = [np.ones(n)]
    cols.extend(z[:, i] for i in range(d))
    cols.extend(z[:, i] * z[:, j] for i in range(d) for j in range(i, d))
    return np.column_stack(cols)


def _fit_numeric_payload(np: Any, x: Any, y: Any, family: str,
                         hyperparams: Mapping[str, Any]) -> Dict[str, Any]:
    xm = x.mean(axis=0)
    xs = x.std(axis=0)
    xs[xs == 0] = 1.0
    ym = y.mean(axis=0)
    ys = y.std(axis=0)
    ys[ys == 0] = 1.0
    xtr = (x - xm) / xs
    ytr = (y - ym) / ys
    hp = dict(hyperparams)
    if family == "quadratic_ridge":
        a = _design_quadratic_np(np, xtr)
        lam = float(hp.get("lambda", 1e-2))
        reg = lam * np.eye(a.shape[1])
        reg[0, 0] = 0.0
        coef = np.linalg.solve(a.T @ a + reg, a.T @ ytr)
        return {"family": family, "hyperparams": hp,
                "standardizer": {"xm": xm.tolist(), "xs": xs.tolist(),
                                 "ym": ym.tolist(), "ys": ys.tolist()},
                "x_train": xtr.tolist(), "coefficients": coef.tolist()}
    if family in ("rbf_kernel_ridge", "gaussian_process"):
        length = float(hp.get("length_scale", 2.0))
        k = np.exp(-0.5 * _sqdist_np(np, xtr, xtr) / length ** 2)
        if family == "rbf_kernel_ridge":
            lam = float(hp.get("lambda", 1e-2))
            alpha = np.linalg.solve(k + lam * np.eye(len(xtr)), ytr)
        else:
            noise = float(hp.get("noise", 1e-2))
            k = k + (noise ** 2) * np.eye(len(xtr))
            jitter = 1e-8
            while True:
                try:
                    chol = np.linalg.cholesky(k + jitter * np.eye(len(xtr)))
                    break
                except np.linalg.LinAlgError:
                    jitter *= 10.0
            alpha = np.linalg.solve(chol.T, np.linalg.solve(chol, ytr))
        return {"family": family, "hyperparams": hp,
                "standardizer": {"xm": xm.tolist(), "xs": xs.tolist(),
                                 "ym": ym.tolist(), "ys": ys.tolist()},
                "x_train": xtr.tolist(), "alpha": alpha.tolist()}
    raise ValueError("未知数值模型族: %s" % family)


def fit_numerical_surrogate(samples: Sequence[Any], feature_names: Sequence[str],
                            response_names: Sequence[str], model_family: str,
                            hyperparams: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Fit a numpy-backed payload for one numerical model family.

    Supported families: ``quadratic_ridge``, ``rbf_kernel_ridge`` and
    ``gaussian_process`` (posterior mean). The returned payload is a plain
    JSON-serialisable dict.
    """
    if model_family not in DEFAULT_HYPERPARAMS:
        raise ValueError("未知数值模型族: %s" % model_family)
    np = _require_numpy()
    feats = [str(f) for f in feature_names]
    resps = [str(r) for r in response_names]
    x = np.array([[float((s.features if hasattr(s, "features") else s)[f]) for f in feats]
                  for s in samples], dtype=float)
    y = np.array([[float((s.responses if hasattr(s, "responses") else s)[r]) for r in resps]
                  for s in samples], dtype=float)
    hp = dict(DEFAULT_HYPERPARAMS[model_family])
    if hyperparams:
        hp.update(dict(hyperparams))
    payload = _fit_numeric_payload(np, x, y, model_family, hp)
    payload["response_names"] = resps
    payload["feature_names"] = feats
    return payload


def _predict_numeric_payload(payload: Mapping[str, Any], features: Mapping[str, float]) -> Tuple[Dict[str, float], Optional[Dict[str, float]]]:
    np = _require_numpy()
    feats = list(payload.get("feature_names", []))
    resps = list(payload.get("response_names", []))
    std = payload["standardizer"]
    xm = np.array(std["xm"], dtype=float)
    xs = np.array(std["xs"], dtype=float)
    ym = np.array(std["ym"], dtype=float)
    ys = np.array(std["ys"], dtype=float)
    x = np.array([float(features[f]) for f in feats], dtype=float)
    z = ((x - xm) / xs)[None, :]
    xtr = np.array(payload["x_train"], dtype=float)
    family = payload["family"]
    hp = payload.get("hyperparams", {})
    if family == "quadratic_ridge":
        a = _design_quadratic_np(np, z)
        coef = np.array(payload["coefficients"], dtype=float)
        pred_z = (a @ coef)[0]
        std_z = None
    elif family in ("rbf_kernel_ridge", "gaussian_process"):
        length = float(hp.get("length_scale", 2.0))
        ks = np.exp(-0.5 * _sqdist_np(np, z, xtr) / length ** 2)
        alpha = np.array(payload["alpha"], dtype=float)
        pred_z = (ks @ alpha)[0]
        std_z = None
    else:
        raise ValueError("未知模型族: %s" % family)
    pred = pred_z * ys + ym
    out = {r: float(pred[i]) for i, r in enumerate(resps)}
    std_out = None
    if std_z is not None:
        std_out = {r: float(std_z[i] * ys[i]) for i, r in enumerate(resps)}
    return out, std_out


# ---------------------------------------------------------------------------
# Unified prediction adapter
# ---------------------------------------------------------------------------

def _domain_status(feature_ranges: Mapping[str, Sequence[float]],
                   features: Mapping[str, float]) -> str:
    extrap, near = False, False
    for name, bounds in feature_ranges.items():
        if name not in features:
            raise KeyError("预测缺少特征: %s" % name)
        lo, hi = float(bounds[0]), float(bounds[1])
        v = float(features[name])
        span = hi - lo if hi != lo else 1.0
        if v < lo or v > hi:
            extrap = True
        elif (v - lo) / span < 0.05 or (hi - v) / span < 0.05:
            near = True
    if extrap:
        return "HIGH_EXTRAPOLATION"
    if near:
        return "NEAR_BOUNDARY"
    return "IN_DOMAIN"


def _card_halfwidth(card: ModelCard, response: str) -> Optional[float]:
    metrics = card.metrics or {}
    containers: List[Mapping[str, Any]] = [metrics]
    per_response = metrics.get("per_response")
    if isinstance(per_response, Mapping):
        containers.append(per_response)
    aggregate = metrics.get("aggregate")
    if isinstance(aggregate, Mapping):
        containers.append(aggregate)
    for container in containers:
        block = container.get(response)
        if isinstance(block, Mapping):
            for key in ("conformal90_halfwidth_mean", "conformal90_halfwidth",
                        "conformal90_half_width"):
                if key in block and block[key] is not None:
                    try:
                        return float(block[key])
                    except (TypeError, ValueError):
                        pass
    return None


class RegisteredModel:
    """Unified prediction adapter over a ``ModelCard`` and its payload."""

    def __init__(self, card: ModelCard, payload: Mapping[str, Any]) -> None:
        self.card = card
        self.payload = copy.deepcopy(dict(payload))
        self.model_id = card.model_id
        self.feature_names = list(card.feature_names)
        self.response_names = list(card.response_names)
        self.feature_ranges = {k: [float(v[0]), float(v[1])]
                               for k, v in card.feature_ranges.items()}
        self.model_family = card.model_family
        self._quadratic: Optional[SurrogateModel] = None
        if self.model_family == "quadratic":
            model_data = self.payload.get("model", self.payload)
            self._quadratic = SurrogateModel.from_dict(model_data)
        elif self.model_family not in DEFAULT_HYPERPARAMS:
            raise ModelRegistryError("不支持预测的模型族: %s" % self.model_family)

    @property
    def status(self) -> str:
        return self.card.status

    def domain_status(self, features: Mapping[str, float]) -> str:
        return _domain_status(self.feature_ranges, features)

    def predict(self, features: Mapping[str, float]) -> SurrogatePrediction:
        x = {str(k): float(v) for k, v in features.items()}
        for name in self.feature_names:
            if name not in x:
                raise KeyError("预测缺少特征: %s" % name)
        status = self.domain_status(x)
        if self.model_family == "quadratic":
            assert self._quadratic is not None
            # Use the registered card's feature order and identity while keeping
            # the existing prediction contract unchanged.
            ordered = {name: x[name] for name in self.feature_names}
            pred = self._quadratic.predict(ordered)
            pred.model_id = self.model_id
            pred.verification_status = "NOT_RUN"
            return pred
        responses, _ = _predict_numeric_payload(self.payload, x)
        uncertainty: Dict[str, float] = {}
        basis: Dict[str, str] = {}
        for r in self.response_names:
            half = _card_halfwidth(self.card, r)
            if half is not None:
                uncertainty[r] = half
                basis[r] = "CONFORMAL90"
            else:
                uncertainty[r] = 0.0
                basis[r] = "UNAVAILABLE"
        if status == "HIGH_EXTRAPOLATION":
            note = ("超训练域外推（高风险）：不得据此决定真实 PFC 运行；"
                    "须先扩充训练数据或经用户明确批准")
        elif status == "NEAR_BOUNDARY":
            note = "接近训练域边界，预测不确定性增大，建议真实 PFC 验证"
        else:
            note = ("代理预测（predicted），不等于标定结果或独立验证；"
                    "候选仍需真实 PFC 运行确认")
        return SurrogatePrediction(
            responses={r: responses[r] for r in self.response_names},
            uncertainty=uncertainty,
            domain_status=status,
            note=note,
            model_id=self.model_id,
            verification_status="NOT_RUN",
            uncertainty_basis=basis,
        )

    def predict_dict(self, features: Mapping[str, float]) -> Dict[str, Any]:
        return self.predict(features).to_dict()


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

class ModelRegistry:
    """In-memory model registry with optional JSON persistence."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path
        self._entries: Dict[str, Dict[str, Any]] = {}
        if path and os.path.exists(path):
            self._load_from(path)

    # ---- persistence ------------------------------------------------------
    def _load_from(self, path: str) -> None:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        entries = data.get("entries", [])
        self._entries = {}
        for entry in entries:
            card = ModelCard.from_dict(entry["card"])
            self._entries[card.model_id] = {
                "card": card,
                "payload": copy.deepcopy(entry.get("payload", {})),
            }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": _SCHEMA_VERSION,
            "registry_version": _MODEL_VERSION,
            "entries": [
                {"card": self._entries[mid]["card"].to_dict(),
                 "payload": copy.deepcopy(self._entries[mid]["payload"])}
                for mid in sorted(self._entries)
            ],
        }

    def save(self, path: Optional[str] = None) -> str:
        target = path or self.path
        if not target:
            raise ValueError("未指定注册表保存路径")
        parent = os.path.dirname(os.path.abspath(target))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        self.path = target
        return target

    @classmethod
    def load(cls, path: str) -> "ModelRegistry":
        return cls(path=path)

    # ---- lifecycle --------------------------------------------------------
    def register_model(self, card: ModelCard, payload: Mapping[str, Any],
                       replace: bool = False) -> ModelCard:
        if not isinstance(card, ModelCard):
            card = ModelCard.from_dict(card)
        if not isinstance(payload, Mapping):
            raise ModelRegistryError("模型 payload 必须是 Mapping")
        payload_copy = copy.deepcopy(dict(payload))
        if "family" not in payload_copy:
            if "model" in payload_copy:
                payload_copy["family"] = "quadratic"
            else:
                raise ModelRegistryError("模型 payload 缺少 family 字段")
        if payload_copy["family"] != card.model_family:
            raise ModelRegistryError("ModelCard.model_family 与 payload.family 不一致")
        if card.model_id in self._entries and not replace:
            raise ModelRegistryError("模型已存在: %s（如需替换请显式 replace=True）" % card.model_id)
        card.status = str(card.status)
        card.invalidated_at = None
        card.invalidation_reason = ""
        card.invalidation_trigger = ""
        self._entries[card.model_id] = {"card": card, "payload": payload_copy}
        if self.path:
            self.save(self.path)
        return card

    def get_card(self, model_id: str) -> ModelCard:
        if model_id not in self._entries:
            raise KeyError("模型不存在: %s" % model_id)
        return self._entries[model_id]["card"]

    def list_models(self, include_invalidated: bool = False,
                    dataset_id: Optional[str] = None,
                    response: Optional[str] = None,
                    status: Optional[str] = None) -> List[ModelCard]:
        cards = []
        for mid in sorted(self._entries):
            card = self._entries[mid]["card"]
            if not include_invalidated and card.status == "INVALIDATED":
                continue
            if dataset_id is not None and card.dataset_id != dataset_id:
                continue
            if response is not None and response not in card.response_names:
                continue
            if status is not None and card.status != status:
                continue
            cards.append(card)
        return cards

    def load_model(self, model_id: str) -> RegisteredModel:
        if model_id not in self._entries:
            raise KeyError("模型不存在: %s" % model_id)
        entry = self._entries[model_id]
        card = entry["card"]
        if card.status == "INVALIDATED":
            raise ModelRegistryError(
                "模型已失效，拒绝加载预测: %s（trigger=%s, reason=%s）"
                % (model_id, card.invalidation_trigger, card.invalidation_reason))
        return RegisteredModel(card, entry["payload"])

    def invalidate_model(self, model_id: str, reason: str,
                         trigger: str = "manual") -> ModelCard:
        if trigger not in INVALIDATION_TRIGGERS:
            raise ValueError("未知失效触发条件: %s；允许: %s"
                             % (trigger, sorted(INVALIDATION_TRIGGERS)))
        if not reason:
            raise ValueError("失效必须记录 reason")
        card = self.get_card(model_id)
        card.status = "INVALIDATED"
        card.invalidated_at = _now()
        card.invalidation_reason = str(reason)
        card.invalidation_trigger = str(trigger)
        if self.path:
            self.save(self.path)
        return card

    def check_invalidations(self, condition_fingerprint: Optional[str] = None,
                            data_hash: Optional[str] = None,
                            dataset_id: Optional[str] = None) -> List[ModelCard]:
        """Invalidate active models whose provenance no longer matches."""
        changed: List[ModelCard] = []
        for mid in sorted(self._entries):
            card = self._entries[mid]["card"]
            if card.status == "INVALIDATED":
                continue
            if condition_fingerprint is not None and card.condition_fingerprint != condition_fingerprint:
                changed.append(self.invalidate_model(
                    mid, "条件指纹变化：%s -> %s" % (card.condition_fingerprint, condition_fingerprint),
                    "condition_fingerprint_changed"))
            elif data_hash is not None and card.data_hash != data_hash:
                changed.append(self.invalidate_model(
                    mid, "训练数据哈希变化：%s -> %s" % (card.data_hash, data_hash),
                    "data_hash_changed"))
            elif dataset_id is not None and card.dataset_id != dataset_id:
                changed.append(self.invalidate_model(
                    mid, "数据体系不匹配：%s -> %s" % (card.dataset_id, dataset_id),
                    "cross_dataset"))
        return changed

    def compare_models(self, responses: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        """Return card summaries and best card per response by reported R²/RMSE."""
        cards = self.list_models()
        rows = []
        for card in cards:
            rows.append({
                "model_id": card.model_id, "model_family": card.model_family,
                "dataset_id": card.dataset_id, "status": card.status,
                "metrics": copy.deepcopy(card.metrics),
            })
        by_response: Dict[str, Any] = {}
        target_responses = (list(responses) if responses is not None
                            else sorted({r for c in cards for r in c.response_names}))
        for r in target_responses:
            candidates = []
            for card in cards:
                block = card.metrics.get("per_response", {}).get(r, {})
                if isinstance(block, Mapping):
                    candidates.append((card.model_id, block))
            best_r2 = None
            best_rmse = None
            for mid, block in candidates:
                if "r2_mean" in block:
                    if best_r2 is None or float(block["r2_mean"]) > float(best_r2[1]):
                        best_r2 = (mid, float(block["r2_mean"]))
                elif "r2" in block:
                    if best_r2 is None or float(block["r2"]) > float(best_r2[1]):
                        best_r2 = (mid, float(block["r2"]))
                if "rmse_mean" in block:
                    if best_rmse is None or float(block["rmse_mean"]) < float(best_rmse[1]):
                        best_rmse = (mid, float(block["rmse_mean"]))
                elif "rmse" in block:
                    if best_rmse is None or float(block["rmse"]) < float(best_rmse[1]):
                        best_rmse = (mid, float(block["rmse"]))
            by_response[r] = {
                "best_by_r2": ({"model_id": best_r2[0], "r2": best_r2[1]} if best_r2 else None),
                "best_by_rmse": ({"model_id": best_rmse[0], "rmse": best_rmse[1]} if best_rmse else None),
            }
        return {"models": rows, "by_response": by_response,
                "registry_version": _MODEL_VERSION}


__all__ = [
    "INVALIDATION_TRIGGERS", "ModelCard", "ModelRegistry", "ModelRegistryError",
    "RegisteredModel", "DEFAULT_HYPERPARAMS", "fit_numerical_surrogate",
    "training_data_hash", "group_split_hash", "feature_ranges_from_samples",
]
