#!/usr/bin/env python3
"""CV-PR6 final-stage readiness gate (offline; R2 §8 + risk table R6/R9).

The REAL closed loop may only be executed after ALL of the following hold
(the R2 plan explicitly forbids substituting offline results for them):

  E1. An authorized real PFC environment: IT/HL/SV collaboration plus a user
      OPERATION_PERMIT artifact with scope REAL_PFC_EXECUTION.
  E2. Multi-condition data covering the target material's conditions.
  E3. The necessary new soil-scale PFC scans (meso-labelled, macro-response
      paired) closing the current PFC300 domain gap.
  E4. A preregistered independent-validation protocol REGISTERED AND LOCKED
      (content hash recorded) BEFORE any validation run is executed.

This script performs the offline readiness check only:
  - inventories the current training data assets and their fidelity labels;
  - verifies presence/absence of authorization artifacts
    (assets/permits/OPERATION_PERMIT_*.json) and locked preregistered
    protocols (assets/protocols/PREREGISTERED_PROTOCOL_*.json), validating
    their fields against the ``closure`` contracts;
  - emits a machine-readable gap report with the operator runbook for the
    future authorized session.

It NEVER starts PFC, NEVER records a synthetic receipt as a real run, and the
real E2E status is reported as NOT_RUN until a genuine authorized session
fills the ledger with real receipts.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import train_pfc300_surrogate as t  # noqa: E402
from pfc_calibration import closure as cl  # noqa: E402

SKILL_ROOT = os.path.dirname(HERE)
TRAINING_DIR = os.path.join(SKILL_ROOT, "training")
PERMITS_DIR = os.path.join(SKILL_ROOT, "assets", "permits")
PROTOCOLS_DIR = os.path.join(SKILL_ROOT, "assets", "protocols")
SOIL_SCALE_DIR = os.path.join(TRAINING_DIR, "soil_scale_pfc_scans")
MULTI_CONDITION_DIR = os.path.join(TRAINING_DIR, "multicondition_targets")
TEMPLATE_PATH = os.path.join(
    SKILL_ROOT, "references", "CV-PR6-preregistered-validation-protocol-soil-scale.md")
DEFAULT_DATE = "2026-12-17"

KNOWN_FIDELITY = {
    "PFC300.csv": ("NUMERICAL_PFC_SCAN", "REAL_PFC",
                   "Zenodo21868039 PFC300 meso-macro paired scan"),
    "PFC300_metadata_v1_0.csv": ("METADATA", "REAL_PFC",
                                 "group_id near-duplicate grouping for splits"),
    "split_membership_5runs.csv": ("METADATA", "REAL_PFC",
                                   "5-run split membership"),
}
REQUIRED_NEW_ASSETS = [
    {
        "path": "training/soil_scale_pfc_scans/",
        "why": "R2 risk R6: 土尺度（目标材料）PFC 扫描缺失；PFC300 数值扫描域与"
               "实测土样存在域缺口，跨域只能诊断不能标定",
        "requirements": ["细观参数标签 + 宏观响应配对",
                         "覆盖目标材料的工况（多加载路径/围压/含水状态）",
                         "metadata 带 group_id 防近重复泄漏"],
    },
    {
        "path": "training/multicondition_targets/",
        "why": "R2 §8: 独立验证需多工况独立目标；当前 experimental_targets 仅单套",
        "requirements": ["至少一个非标定用途的独立工况",
                         "经 assert_target_isolation 的标定/验证目标划分"],
    },
]


def _rel(path: str) -> str:
    """Relative to SKILL_ROOT when possible (fallback: absolute path)."""
    try:
        return os.path.relpath(path, SKILL_ROOT)
    except ValueError:  # cross-drive paths (e.g. test fixtures on C:)
        return os.path.abspath(path)


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory_data_assets() -> Dict[str, Any]:
    assets: List[Dict[str, Any]] = []
    if os.path.isdir(TRAINING_DIR):
        for name in sorted(os.listdir(TRAINING_DIR)):
            path = os.path.join(TRAINING_DIR, name)
            if not os.path.isfile(path):
                continue
            fidelity, boundary, note = KNOWN_FIDELITY.get(
                name, ("UNKNOWN", "UNKNOWN", ""))
            assets.append({
                "path": "training/%s" % name,
                "sha256": _sha256(path),
                "fidelity_label": fidelity,
                "data_boundary": boundary,
                "note": note,
            })
    return {
        "assets": assets,
        "domain_coverage": {
            "covered": ["PFC300 数值扫描域（BALL 材料参数盒内插值/近域）"],
            "not_covered": ["目标土样的土尺度 PFC 扫描域（R2 R6）",
                            "实测目标材料的多工况独立验证域"],
        },
    }


def _load_permit(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    cl.OperationPermit(
        permit_id=str(payload.get("permit_id", "")),
        operator=str(payload.get("operator", "")),
        decision=str(payload.get("decision", "")),
        scope=str(payload.get("scope", "")),
        parameter_snapshot_hash=str(payload.get("parameter_snapshot_hash", "")),
        condition_fingerprint=str(payload.get("condition_fingerprint", "")),
        issued_at=str(payload.get("issued_at", "")))
    return {"path": _rel(path), "valid": True,
            "permit_id": payload.get("permit_id")}


def check_authorization() -> Dict[str, Any]:
    permits: List[Dict[str, Any]] = []
    invalid: List[Dict[str, Any]] = []
    if os.path.isdir(PERMITS_DIR):
        for path in sorted(glob.glob(os.path.join(
                PERMITS_DIR, "OPERATION_PERMIT_*.json"))):
            try:
                permits.append(_load_permit(path))
            except Exception as exc:
                invalid.append({"path": _rel(path),
                                "error": str(exc)})
    return {
        "status": "PRESENT" if permits else "MISSING",
        "artifact_dir": _rel(PERMITS_DIR),
        "expected_format": "closure.OperationPermit JSON (scope=REAL_PFC_EXECUTION)",
        "valid_permits": permits,
        "invalid_artifacts": invalid,
        "note": "批准参数不等于批准运行；OPERATION_PERMIT 由用户签发，"
                "仅当存在与本轮候选参数快照/条件指纹匹配的许可时方可记录真实运行",
    }


def check_preregistered_protocol() -> Dict[str, Any]:
    protocols: List[Dict[str, Any]] = []
    invalid: List[Dict[str, Any]] = []
    if os.path.isdir(PROTOCOLS_DIR):
        for path in sorted(glob.glob(os.path.join(
                PROTOCOLS_DIR, "PREREGISTERED_PROTOCOL_*.json"))):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    payload = json.load(fh)
                required = ["protocol_id", "version", "condition_definition",
                            "channel_tolerances", "failure_mode_criteria",
                            "repeatability", "applicability_scope",
                            "protocol_hash", "locked", "registered_at"]
                missing = [k for k in required if k not in payload]
                if missing:
                    raise ValueError("缺少字段: %s" % missing)
                if not payload["locked"] or not payload["protocol_hash"]:
                    raise ValueError("协议未锁定（locked/protocol_hash 缺失）")
                protocols.append({
                    "path": _rel(path),
                    "protocol_id": payload["protocol_id"],
                    "version": payload["version"],
                    "hash": payload["protocol_hash"],
                })
            except Exception as exc:
                invalid.append({"path": _rel(path),
                                "error": str(exc)})
    template_present = os.path.isfile(TEMPLATE_PATH)
    return {
        "status": "PRESENT" if protocols else "DRAFT_ONLY",
        "artifact_dir": _rel(PROTOCOLS_DIR),
        "template": _rel(TEMPLATE_PATH)
        if template_present else None,
        "template_locked": False,
        "locked_protocols": protocols,
        "invalid_artifacts": invalid,
        "note": "模板为草案（DRAFT，未锁定）；正式协议必须在实际验证运行前"
                "登记并锁定内容哈希，之后不可追溯修改",
    }


def check_new_data_requirements() -> List[Dict[str, Any]]:
    gaps: List[Dict[str, Any]] = []
    for req in REQUIRED_NEW_ASSETS:
        path = (SOIL_SCALE_DIR if "soil_scale" in req["path"]
                else MULTI_CONDITION_DIR)
        present = os.path.isdir(path) and bool(os.listdir(path))
        gaps.append({
            "path": req["path"],
            "status": "PRESENT" if present else "MISSING",
            "why": req["why"],
            "requirements": req["requirements"],
        })
    return gaps


def execution_runbook() -> List[Dict[str, str]]:
    """The authorized-session operator runbook: each step maps one R2 §8
    requirement to one ``closure`` call; order is mandatory."""
    return [
        {"step": "E1", "action": "closure.ClosureLedger.create_trial_request",
         "detail": "登记候选参数快照与模型条件指纹；候选保持 SURROGATE_PREDICTED"},
        {"step": "E1", "action": "ledger.approve_parameters(..., True)",
         "detail": "用户批准参数（不等于批准运行）"},
        {"step": "E1", "action": "ledger.issue_operation_permit(OperationPermit)",
         "detail": "用户签发 REAL_PFC_EXECUTION 许可并校验快照/指纹哈希"},
        {"step": "E1", "action": "IT→HL 真实执行 → ledger.record_run(RunReceipt)",
         "detail": "回执必须含 tool_task_id/data_ref/data_sha256/指标哈希；"
                   "ledger 自动做五类质量分类"},
        {"step": "E1", "action": "ledger.mark_audit + ledger.request_backflow",
         "detail": "仅审核通过 NORMAL_CONVERGED 回流训练集；旧快照保留"},
        {"step": "E2-E4", "action": "ValidationProtocol.create(...).lock()",
         "detail": "在实际验证运行前登记并锁定预注册协议（工况/容限/破坏模式判据/"
                   "重复性/适用域）；assert_target_isolation 强制目标隔离"},
        {"step": "E2-E4", "action": "ledger.register_protocol(proto, request_ids)",
         "detail": "登记时间必须早于验证运行时间，否则 PREREGISTRATION_VIOLATION"},
        {"step": "E2-E4", "action": "ledger.record_validation_result(...)",
         "detail": "按预注册容限逐通道记录独立验证结果与重复性"},
        {"step": "E2-E4", "action": "ledger.promote(request, "
                                    "EvidenceStage.SCIENTIFICALLY_VALIDATED)",
         "detail": "全部条款满足才升级；失败如实 VALIDATION_FAILED，禁止重试调参"},
        {"step": "final", "action": "冻结由用户最终决定",
         "detail": "CV 只提冻结建议；RE 登记；IT 组织确认（CV-07 §7 责任链）"},
    ]


def run(date: str = DEFAULT_DATE,
        out_path: Optional[str] = None) -> Dict[str, Any]:
    data = inventory_data_assets()
    authorization = check_authorization()
    protocol = check_preregistered_protocol()
    new_data_gaps = check_new_data_requirements()

    ready = (authorization["status"] == "PRESENT"
             and protocol["status"] == "PRESENT"
             and all(g["status"] == "PRESENT" for g in new_data_gaps))
    gates = {
        "E1_authorized_pfc_environment_and_permit":
            authorization["status"] == "PRESENT",
        "E2_multicondition_data":
            next(g for g in new_data_gaps
                 if g["path"] == REQUIRED_NEW_ASSETS[1]["path"]
                 )["status"] == "PRESENT",
        "E3_soil_scale_pfc_scans":
            next(g for g in new_data_gaps
                 if g["path"] == REQUIRED_NEW_ASSETS[0]["path"]
                 )["status"] == "PRESENT",
        "E4_preregistered_protocol_locked":
            protocol["status"] == "PRESENT",
    }
    report: Dict[str, Any] = {
        "run": "cv_pr6_readiness_gate",
        "date": date,
        "readiness_status": "READY_FOR_AUTHORIZED_RUN" if ready else "NOT_READY",
        "gates": gates,
        "data_inventory": data,
        "authorization": authorization,
        "preregistered_protocol": protocol,
        "new_data_requirements": new_data_gaps,
        "execution_runbook": execution_runbook(),
        "real_pfc_e2e": {
            "status": "NOT_RUN",
            "value": None,
            "reason": "等待 E1-E4 全部满足后的授权会话；本脚本不启动 PFC、"
                      "不记录合成回执",
        },
        "evidence_status": {
            "current_stage": "SURROGATE_PREDICTED",
            "real_pfc_verified": "NOT_VERIFIED",
            "scientifically_validated": "NOT_VERIFIED",
            "offline_substitute_forbidden": True,
        },
        "honesty": {
            "is_calibration_result": False,
            "is_independent_validation": False,
            "is_offline_readiness_check": True,
            "note": "就绪门禁只是清单核对；不因清单存在而暗示任何真实运行已发生",
        },
    }
    if out_path is None:
        out_path = os.path.join(SKILL_ROOT, "assets", "reports",
                                "pr6_readiness_%s.json" % date)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    report["_output_path"] = out_path
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=DEFAULT_DATE)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    report = run(date=args.date, out_path=args.out)
    print("CV-PR6 readiness gate — status: %s" % report["readiness_status"])
    for gate, ok in report["gates"].items():
        print("  [%s] %s" % ("x" if ok else " ", gate))
    print("real PFC E2E:", report["real_pfc_e2e"]["status"])
    print("JSON report:", report["_output_path"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
