"""Deterministic technical verification and workflow transitions.

This service is the only supported producer of trusted workflow assertions.
Callers provide artifact locations, never PASS reports or assertion values.
Every assertion is produced from the artifact currently bound to the workflow.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

from .decision_ledger import DecisionLedgerStore
from .provenance import FORMAL, classify_run
from .runtime import WorkflowStore, canonical_hash, file_sha256, read_json, utc_now
from .workflow_integrity import sign_record


PRODUCER = "pfc_verification_service"
REPORT_SCHEMA_VERSION = "1.0.0"
TECHNICAL_STATES = (
    "SIMULATION_READY",
    "DATA_READY",
    "ANALYSIS_READY",
    "EVIDENCE_REVIEW",
    "REPORT_READY",
)


class VerificationError(ValueError):
    """A stable verification-service contract violation."""


def _normalize_hash(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text[7:] if text.startswith("sha256:") else text


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def _require_file(path: Path, label: str) -> Path:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise VerificationError("%s_NOT_FOUND:%s" % (label, resolved))
    return resolved


def _require_directory(path: Path, label: str) -> Path:
    resolved = path.expanduser().resolve()
    if not resolved.is_dir():
        raise VerificationError("%s_NOT_FOUND:%s" % (label, resolved))
    return resolved


def _verification_report(
    *,
    state_dir: Path,
    kind: str,
    assertion: str,
    object_type: str,
    object_ref: Path,
    checks: dict[str, Any],
) -> tuple[Path, str]:
    content_hash = file_sha256(object_ref)
    report = sign_record({
        "schema_version": REPORT_SCHEMA_VERSION,
        "producer": PRODUCER,
        "verification_kind": kind,
        "assertion": assertion,
        "object_type": object_type,
        "object_ref": str(object_ref.resolve()),
        "content_hash": content_hash,
        "status": "PASS",
        "scientific_status": "NOT_VERIFIED",
        "checks": checks,
        "generated_utc": utc_now(),
    })
    report_path = (
        state_dir
        / "state"
        / "verification_reports"
        / kind
        / ("%s-%s.json" % (assertion, content_hash[7:23]))
    )
    _write_json(report_path, report)
    return report_path, content_hash


def _verify_delivery(delivery: Path) -> dict[str, Any]:
    headless_scripts = (
        Path(__file__).resolve().parents[2]
        / "skills"
        / "pfc-headless"
        / "scripts"
    )
    sys.path.insert(0, str(headless_scripts))
    from pfc_headless.data import verify_delivery  # noqa: PLC0415

    result = verify_delivery(delivery)
    if result.get("status") != "PASS":
        raise VerificationError(
            "DELIVERY_VERIFICATION_FAILED:"
            + json.dumps(result.get("errors") or [], ensure_ascii=False)
        )
    return result


def _verify_indexed_tree(root: Path, index: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    checked = 0
    for entry in index.get("files", []):
        if not isinstance(entry, dict):
            errors.append("INDEX_ENTRY_INVALID")
            continue
        if entry.get("required_for_scientific_package") is not True:
            continue
        relative = str(entry.get("path") or "")
        path = (root / relative).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            errors.append("INDEX_PATH_ESCAPES_ROOT:%s" % relative)
            continue
        if not path.is_file():
            errors.append("INDEX_FILE_MISSING:%s" % relative)
            continue
        checked += 1
        if path.stat().st_size != int(entry.get("size_bytes", -1)):
            errors.append("INDEX_SIZE_MISMATCH:%s" % relative)
        if _normalize_hash(file_sha256(path)) != _normalize_hash(entry.get("sha256")):
            errors.append("INDEX_HASH_MISMATCH:%s" % relative)
    if not checked:
        errors.append("INDEX_HAS_NO_SCIENTIFIC_FILES")
    if errors:
        raise VerificationError(
            "ANALYSIS_INDEX_INVALID:" + json.dumps(errors, ensure_ascii=False)
        )
    return {"checked_files": checked, "errors": errors}


def _verify_analysis_inputs(
    delivery: Path,
    analysis_root: Path,
) -> tuple[dict[str, Any], Path, Path]:
    delivery_check = _verify_delivery(delivery)
    analysis_root = _require_directory(analysis_root, "ANALYSIS_ROOT")
    analysis_path = _require_file(
        analysis_root / "03_analysis" / "analysis.json",
        "ANALYSIS_RESULT",
    )
    source_path = _require_file(
        analysis_root / "07_metadata" / "source_contract.json",
        "ANALYSIS_SOURCE_CONTRACT",
    )
    pipeline_path = _require_file(
        analysis_root / "07_metadata" / "pipeline_manifest.json",
        "ANALYSIS_PIPELINE_MANIFEST",
    )
    index_path = _require_file(
        analysis_root / "07_metadata" / "output_index.json",
        "ANALYSIS_OUTPUT_INDEX",
    )
    source = read_json(source_path)
    pipeline = read_json(pipeline_path)
    analysis = read_json(analysis_path)
    index = read_json(index_path)
    manifest_hash = file_sha256(delivery / "delivery_manifest.json")
    expected = _normalize_hash(manifest_hash)
    errors: list[str] = []
    if source.get("status") != "VERIFIED_READ_ONLY":
        errors.append("SOURCE_CONTRACT_NOT_VERIFIED_READ_ONLY")
    if _normalize_hash(source.get("manifest_sha256")) != expected:
        errors.append("SOURCE_CONTRACT_MANIFEST_MISMATCH")
    if Path(str(source.get("root") or "")).resolve() != delivery.resolve():
        errors.append("SOURCE_CONTRACT_ROOT_MISMATCH")
    if _normalize_hash(pipeline.get("source_manifest_sha256")) != expected:
        errors.append("PIPELINE_SOURCE_MANIFEST_MISMATCH")
    if analysis.get("status") != "GENERATED":
        errors.append("ANALYSIS_NOT_GENERATED")
    if analysis.get("data_boundary") != "REAL_PFC":
        errors.append("ANALYSIS_DATA_BOUNDARY_NOT_REAL_PFC")
    if index.get("data_boundary") != "REAL_PFC":
        errors.append("OUTPUT_INDEX_DATA_BOUNDARY_NOT_REAL_PFC")
    if errors:
        raise VerificationError(
            "ANALYSIS_SOURCE_INTEGRITY_FAILED:"
            + json.dumps(errors, ensure_ascii=False)
        )
    index_check = _verify_indexed_tree(analysis_root, index)
    checks = {
        "delivery": delivery_check.get("checks") or {},
        "source_contract": str(source_path),
        "pipeline_manifest": str(pipeline_path),
        "delivery_manifest_sha256": manifest_hash,
        "analysis_index": index_check,
    }
    return checks, analysis_path, source_path


class VerificationService:
    """Verify real artifacts, write signed reports, and advance technical states."""

    def __init__(self, state_dir: str | Path, project_id: str) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.project_id = str(project_id)
        self.store = WorkflowStore(
            self.state_dir,
            project_id=self.project_id,
        )

    def _bind_and_assert(
        self,
        *,
        object_type: str,
        object_ref: Path,
        assertion: str,
        value: str,
        kind: str,
        checks: dict[str, Any],
    ) -> dict[str, Any]:
        object_ref = _require_file(object_ref, object_type.upper())
        self.store.bind_object(
            object_type=object_type,
            object_ref=str(object_ref),
            version=file_sha256(object_ref),
        )
        report_path, _ = _verification_report(
            state_dir=self.state_dir,
            kind=kind,
            assertion=assertion,
            object_type=object_type,
            object_ref=object_ref,
            checks=checks,
        )
        workflow = self.store.set_verified_assertion(
            assertion,
            value,
            evidence={"report_ref": str(report_path)},
        )
        return {
            "assertion": assertion,
            "object_type": object_type,
            "object_ref": str(object_ref),
            "report": str(report_path),
            "workflow": workflow,
        }

    def _advance(
        self,
        stage_order: tuple[str, ...],
        target: str,
        *,
        trigger_receipts: list[str] | None = None,
    ) -> dict[str, Any]:
        status = self.store.status()
        current = str(status["state"])
        if current == target:
            receipt = next(
                (
                    item
                    for item in reversed(
                        list((status.get("transition_receipts") or {}).values())
                    )
                    if item.get("to_state") == target
                ),
                None,
            )
            if receipt is not None:
                status = {**status, "transition_receipt": receipt}
            return status
        if current in stage_order and target in stage_order:
            if stage_order.index(current) > stage_order.index(target):
                return status
            if stage_order.index(current) + 1 != stage_order.index(target):
                raise VerificationError(
                    "WORKFLOW_STAGE_OUT_OF_ORDER:%s->%s" % (current, target)
                )
        if not trigger_receipts:
            trigger_receipts = sorted({
                "verification:%s" % binding["report_sha256"]
                for binding in (
                    status.get("assertion_bindings") or {}
                ).values()
                if binding.get("trusted") is True
                and binding.get("report_sha256")
            })
        validators = {
            "DATA_READY": [{"id": "hl.run_data.verify", "version": "1.0.0"}],
            "ANALYSIS_READY": [{"id": "sv.analysis.verify", "version": "1.0.0"}],
            "EVIDENCE_REVIEW": [{"id": "re.evidence.verify", "version": "1.0.0"}],
            "REPORT_READY": [{"id": "re.report_scope.verify", "version": "1.0.0"}],
        }.get(target, [])
        # This service has just verified the artifact for this transition.
        # Record that result explicitly instead of storing a bare validator ID.
        validators = [
            {
                **spec,
                "status": "PASS",
                "verification": "NOT_VERIFIED",
                "source": "verification_service",
                "note": (
                    "artifact contract and hash checks passed; scientific "
                    "interpretation remains NOT_VERIFIED"
                ),
            }
            for spec in validators
        ]
        return self.store.commit_transition(
            target,
            expected_version=int(status.get("record_version") or 0),
            trigger_receipts=trigger_receipts,
            idempotency_key="%s->%s:%s" % (
                current,
                target,
                canonical_hash(trigger_receipts),
            ),
            validators=validators,
        )

    def verify_run_data(
        self,
        *,
        project: str | Path,
        run_id: str,
        delivery: str | Path,
        trigger_receipts: list[str] | None = None,
    ) -> dict[str, Any]:
        project_path = _require_directory(Path(project), "PROJECT")
        run_record_path = _require_file(
            project_path / "runs" / run_id / "metadata" / "run.json",
            "RUN_RECORD",
        )
        run_record = read_json(run_record_path)
        if str(run_record.get("run_id") or "") != str(run_id):
            raise VerificationError("RUN_ID_MISMATCH")
        if run_record.get("task_status") != "COMPLETED":
            raise VerificationError("RUN_NOT_COMPLETED")
        if (run_record.get("finalization") or {}).get("status") != "VALIDATED":
            raise VerificationError("RUN_NOT_FINALIZED_VALIDATED")
        delivery_path = _require_directory(Path(delivery), "DELIVERY")
        expected_delivery = (project_path / str(run_record.get("output_path") or "")).resolve()
        if delivery_path != expected_delivery:
            raise VerificationError(
                "DELIVERY_PATH_MISMATCH:%s!=%s"
                % (delivery_path, expected_delivery)
            )
        metadata_path = _require_file(delivery_path / "metadata.json", "DELIVERY_METADATA")
        manifest_path = _require_file(
            delivery_path / "delivery_manifest.json",
            "DELIVERY_MANIFEST",
        )
        metadata = read_json(metadata_path)
        if str(metadata.get("run_id") or "") != str(run_id):
            raise VerificationError("DELIVERY_RUN_ID_MISMATCH")
        delivery_check = _verify_delivery(delivery_path)
        provenance = classify_run(project_path, run_id)
        if provenance.get("provenance_class") != FORMAL:
            raise VerificationError(
                "RUN_PROVENANCE_NOT_FORMAL:%s"
                % provenance.get("provenance_class")
            )
        checks = {
            "run_id": str(run_id),
            "task_status": run_record.get("task_status"),
            "finalization": run_record.get("finalization"),
            "delivery_checks": delivery_check.get("checks") or {},
            "delivery_manifest_sha256": file_sha256(manifest_path),
            "provenance": provenance,
            "provenance_class": provenance["provenance_class"],
        }
        first = self._bind_and_assert(
            object_type="simulation_run",
            object_ref=run_record_path,
            assertion="run_status",
            value="completed",
            kind="run_data",
            checks=checks,
        )
        second = self._bind_and_assert(
            object_type="dataset",
            object_ref=metadata_path,
            assertion="data_verification",
            value="PASS",
            kind="run_data",
            checks=checks,
        )
        self.store.bind_object(
            object_type="artifact_manifest",
            object_ref=str(manifest_path),
            version=file_sha256(manifest_path),
        )
        workflow = self._advance(
            TECHNICAL_STATES,
            "DATA_READY",
            trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "run_data",
            "state": workflow["state"],
            "assertions": [first, second],
            "workflow": workflow,
            "transition_receipt": workflow.get("transition_receipt"),
            "scientific_status": "NOT_VERIFIED",
        }

    def verify_analysis(
        self,
        *,
        delivery: str | Path,
        analysis: str | Path,
        trigger_receipts: list[str] | None = None,
    ) -> dict[str, Any]:
        delivery_path = _require_directory(Path(delivery), "DELIVERY")
        metadata_path = _require_file(delivery_path / "metadata.json", "DELIVERY_METADATA")
        checks, analysis_path, _ = _verify_analysis_inputs(
            delivery_path,
            Path(analysis),
        )
        current = self.store.status()
        data_binding = (current.get("assertion_bindings") or {}).get(
            "data_verification"
        ) or {}
        if data_binding.get("trusted") is not True:
            raise VerificationError("FORMAL_DATA_VERIFICATION_REQUIRED")
        data_report = read_json(Path(str(data_binding.get("report_ref") or "")))
        if (data_report.get("checks") or {}).get("provenance_class") != FORMAL:
            raise VerificationError("ANALYSIS_SOURCE_NOT_FORMAL_AUTHORIZED_RUN")
        checks["provenance_class"] = FORMAL
        self.store.bind_object(
            object_type="dataset",
            object_ref=str(metadata_path),
            version=file_sha256(metadata_path),
        )
        source = self._bind_and_assert(
            object_type="dataset",
            object_ref=metadata_path,
            assertion="source_integrity",
            value="PASS",
            kind="analysis",
            checks=checks,
        )
        self.store.bind_object(
            object_type="analysis_result",
            object_ref=str(analysis_path),
            version=file_sha256(analysis_path),
        )
        workflow = self._advance(
            TECHNICAL_STATES,
            "ANALYSIS_READY",
            trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "analysis",
            "state": workflow["state"],
            "assertions": [source],
            "bound_objects": {"analysis_result": str(analysis_path)},
            "workflow": workflow,
            "transition_receipt": workflow.get("transition_receipt"),
            "scientific_status": "NOT_VERIFIED",
        }

    def verify_evidence(
        self,
        *,
        delivery: str | Path,
        analysis: str | Path,
        cv_result: str | Path,
        re_ledger: str | Path,
        re_summary: str | Path,
        trigger_receipts: list[str] | None = None,
    ) -> dict[str, Any]:
        delivery_path = _require_directory(Path(delivery), "DELIVERY")
        manifest_path = _require_file(
            delivery_path / "delivery_manifest.json",
            "DELIVERY_MANIFEST",
        )
        cv_path = _require_file(Path(cv_result), "CV_RESULT")
        ledger_path = _require_file(Path(re_ledger), "RE_LEDGER")
        summary_path = _require_file(Path(re_summary), "RE_SUMMARY")
        checks, _, source_path = _verify_analysis_inputs(delivery_path, Path(analysis))
        manifest_hash = file_sha256(manifest_path)
        cv = read_json(cv_path)
        cv_manifest = (cv.get("source") or {}).get("delivery_manifest_sha256")
        if _normalize_hash(cv_manifest) != _normalize_hash(manifest_hash):
            raise VerificationError("CV_DELIVERY_MANIFEST_MISMATCH")
        cv_task_id = str((cv.get("source") or {}).get("task_id") or "")
        if not cv_task_id:
            raise VerificationError("CV_TASK_ID_REQUIRED")

        summary = read_json(summary_path)
        if summary.get("status") != "PASS":
            raise VerificationError("RE_SUMMARY_NOT_PASS")
        if summary.get("scope") != "TECHNICAL_SAME_SOURCE_CHAIN_ONLY":
            raise VerificationError("RE_SCOPE_NOT_TECHNICAL_ONLY")
        if summary.get("scientific_validation") != "NOT_VERIFIED":
            raise VerificationError("RE_SCIENTIFIC_STATUS_LAUNDERED")
        if summary.get("formal_findings") != "NOT_IMPLEMENTED":
            raise VerificationError("RE_FORMAL_FINDINGS_OVERCLAIMED")
        if summary.get("task_id") != cv_task_id:
            raise VerificationError("RE_TASK_ID_MISMATCH")
        if _normalize_hash(summary.get("delivery_manifest_sha256")) != _normalize_hash(
            manifest_hash
        ):
            raise VerificationError("RE_DELIVERY_MANIFEST_MISMATCH")
        if Path(str(summary.get("ledger") or "")).resolve() != ledger_path:
            raise VerificationError("RE_LEDGER_PATH_MISMATCH")
        if str(summary.get("accepted_run") or "") != delivery_path.name:
            raise VerificationError("RE_ACCEPTED_RUN_MISMATCH")

        re_scripts = (
            Path(__file__).resolve().parents[2]
            / "skills"
            / "pfc-research-evidence"
            / "scripts"
        )
        sys.path.insert(0, str(re_scripts))
        from pfc_re import ResearchLedger  # noqa: PLC0415

        ledger = ResearchLedger(ledger_path)
        issues = ledger.validate_all()
        if issues:
            raise VerificationError(
                "RE_LEDGER_INVALID:"
                + json.dumps([item.to_dict() for item in issues], ensure_ascii=False)
            )
        object_ids = summary.get("objects") or {}
        missing = [
            key for key, value in object_ids.items()
            if not value or not any(obj.id == value for obj in ledger.list())
        ]
        if missing:
            raise VerificationError(
                "RE_SUMMARY_OBJECTS_MISSING:" + ",".join(sorted(missing))
            )
        checks.update({
            "source_contract": str(source_path),
            "cv_result": str(cv_path),
            "cv_task_id": cv_task_id,
            "re_ledger": str(ledger_path),
            "re_summary": str(summary_path),
            "re_object_count": len(ledger.list()),
            "delivery_manifest_sha256": manifest_hash,
        })
        self.store.bind_object(
            object_type="calibration_record",
            object_ref=str(cv_path),
            version=file_sha256(cv_path),
        )
        evidence_integrity = self._bind_and_assert(
            object_type="evidence",
            object_ref=summary_path,
            assertion="evidence_integrity",
            value="PASS",
            kind="evidence",
            checks=checks,
        )
        workflow = self._advance(
            TECHNICAL_STATES,
            "EVIDENCE_REVIEW",
            trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "evidence",
            "state": workflow["state"],
            "assertions": [evidence_integrity],
            "workflow": workflow,
            "transition_receipt": workflow.get("transition_receipt"),
            "scientific_status": "NOT_VERIFIED",
            "formal_findings": "NOT_IMPLEMENTED",
        }

    def verify_report_scope(
        self,
        *,
        evidence_summary: str | Path,
        decision_id: str,
        delivery_manifest: str | Path | None = None,
        trigger_receipts: list[str] | None = None,
    ) -> dict[str, Any]:
        summary_path = _require_file(Path(evidence_summary), "RE_SUMMARY")
        manifest_path = _require_file(
            Path(delivery_manifest)
            if delivery_manifest is not None
            else self.state_dir / "final_delivery" / "delivery_manifest.json",
            "FINAL_DELIVERY_MANIFEST",
        )
        try:
            delivery = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VerificationError("FINAL_DELIVERY_MANIFEST_INVALID:%s" % exc) from exc
        if delivery.get("contract") != "pfc.final-delivery@1.0.0":
            raise VerificationError("FINAL_DELIVERY_CONTRACT_MISMATCH")
        if not isinstance(delivery.get("captured"), list):
            raise VerificationError("FINAL_DELIVERY_MANIFEST_INVALID:CAPTURED")
        delivery_gaps = [str(item) for item in delivery.get("gaps") or []]
        ledger = DecisionLedgerStore(self.state_dir, self.project_id).load()
        decisions = ledger["research_task"]["decisions"]
        decision = next(
            (
                item for item in decisions
                if str(item.get("decision_id") or "") == str(decision_id)
            ),
            None,
        )
        if decision is None:
            raise VerificationError("REPORT_SCOPE_DECISION_NOT_FOUND")
        if decision.get("status") != "CONFIRMED":
            raise VerificationError("REPORT_SCOPE_DECISION_NOT_CONFIRMED")
        if (decision.get("user_response") or {}).get("source") != "USER_INPUT":
            raise VerificationError("REPORT_SCOPE_DECISION_NOT_USER_INPUT")
        if "结论范围" not in str(decision.get("topic") or ""):
            raise VerificationError("REPORT_SCOPE_TOPIC_MISMATCH")
        scope_record = sign_record({
            "schema_version": "1.0.0",
            "project_id": self.project_id,
            "decision_id": str(decision_id),
            "topic": decision.get("topic"),
            "user_response": decision.get("user_response"),
            "scope": "TECHNICAL_SAME_SOURCE_CHAIN_ONLY",
            "scientific_validation": "NOT_VERIFIED",
            "formal_findings": "NOT_IMPLEMENTED",
            "evidence_summary": str(summary_path),
            "evidence_summary_sha256": file_sha256(summary_path),
            "delivery_manifest": str(manifest_path),
            "delivery_manifest_sha256": file_sha256(manifest_path),
            "delivery_completeness": delivery.get("completeness"),
            "delivery_gaps": delivery_gaps,
            "generated_utc": utc_now(),
        })
        scope_path = (
            self.state_dir
            / "state"
            / "report_scopes"
            / ("%s.json" % str(decision_id))
        )
        _write_json(scope_path, scope_record)
        checks = {
            "decision_id": str(decision_id),
            "evidence_summary": str(summary_path),
            "evidence_summary_sha256": file_sha256(summary_path),
            "delivery_manifest": str(manifest_path),
            "delivery_manifest_sha256": file_sha256(manifest_path),
            "delivery_completeness": delivery.get("completeness"),
        }
        self.store.bind_object(
            object_type="report_scope",
            object_ref=str(scope_path),
            version=file_sha256(scope_path),
        )
        evidence = self._bind_and_assert(
            object_type="evidence",
            object_ref=summary_path,
            assertion="claim_scope",
            value="TECHNICAL_SAME_SOURCE_CHAIN_ONLY",
            kind="report_scope",
            checks=checks,
        )
        workflow = self._advance(
            TECHNICAL_STATES,
            "REPORT_READY",
            trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "report_scope",
            "state": workflow["state"],
            "assertions": [evidence],
            "report_scope": str(scope_path),
            "delivery_manifest": str(manifest_path),
            "delivery_completeness": delivery.get("completeness"),
            "delivery_gaps": delivery_gaps,
            "workflow": workflow,
            "transition_receipt": workflow.get("transition_receipt"),
            "scientific_status": "NOT_VERIFIED",
            "formal_findings": "NOT_IMPLEMENTED",
        }

    def verify(self, kind: str, args: dict[str, Any]) -> dict[str, Any]:
        actions: dict[str, Callable[[], dict[str, Any]]] = {
            "run_data": lambda: self.verify_run_data(
                project=args["project"],
                run_id=str(args["run_id"]),
                delivery=str(args["package"]),
                trigger_receipts=args.get("trigger_receipts"),
            ),
            "analysis": lambda: self.verify_analysis(
                delivery=str(args["package"]),
                analysis=str(args["analysis"]),
                trigger_receipts=args.get("trigger_receipts"),
            ),
            "evidence": lambda: self.verify_evidence(
                delivery=str(args["package"]),
                analysis=str(args["analysis"]),
                cv_result=str(args["cv_result"]),
                re_ledger=str(args["re_ledger"]),
                re_summary=str(args["re_summary"]),
                trigger_receipts=args.get("trigger_receipts"),
            ),
            "report_scope": lambda: self.verify_report_scope(
                evidence_summary=str(args["re_summary"]),
                decision_id=str(args["decision_id"]),
                delivery_manifest=args.get("delivery_manifest"),
                trigger_receipts=args.get("trigger_receipts"),
            ),
        }
        if kind not in actions:
            raise VerificationError("UNKNOWN_VERIFICATION_KIND:%s" % kind)
        return actions[kind]()
