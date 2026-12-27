"""Deterministic technical verification and workflow transitions.

This service is the only supported producer of trusted workflow assertions.
Callers provide artifact locations, never PASS reports or assertion values.
Every assertion is produced from the artifact currently bound to the workflow.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from .decision_ledger import DecisionLedgerStore
from .execution_parameters import (
    assess_run_loading,
    ledger_loading_issues,
    report_loading_issues,
)
from .provenance import FORMAL, classify_run
from .runtime import (
    TECHNICAL_STATES,
    TRUSTED_ASSERTIONS,
    WorkflowStore,
    atomic_write_json,
    canonical_hash,
    file_sha256,
    read_json,
    utc_now,
)
from .transition_service import validate_transition
from .workflow_integrity import sign_record, verify_record


PRODUCER = "pfc_verification_service"
REPORT_SCHEMA_VERSION = "1.0.0"


class VerificationError(ValueError):
    """A stable verification-service contract violation."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = dict(details or {})


_FIGURE_SUFFIXES = frozenset({".svg", ".png", ".pdf", ".jpg", ".jpeg", ".webp"})
_SVG_DRAWABLE = frozenset({
    "rect", "line", "polyline", "polygon", "circle", "ellipse", "path",
})
_SVG_DATA_MARKS = frozenset({"polyline", "polygon", "circle", "ellipse", "path"})
_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+[^)]*)?\)")


def _svg_content_status(path: Path) -> tuple[bool, str]:
    """Reject empty/blank SVGs without accepting a bare <svg/> placeholder."""
    try:
        raw = path.read_bytes()
        if not raw.strip():
            return False, "SVG_EMPTY"
        root = ET.fromstring(raw)
    except (OSError, ET.ParseError):
        return False, "SVG_UNREADABLE"
    tag = root.tag.split("}")[-1].lower()
    if tag != "svg":
        return False, "SVG_ROOT_INVALID"
    drawables: list[tuple[str, dict[str, str]]] = []
    for element in root.iter():
        name = element.tag.split("}")[-1].lower()
        if name in _SVG_DRAWABLE:
            drawables.append((name, {str(k).lower(): str(v) for k, v in element.attrib.items()}))
    if len(drawables) < 3:
        return False, "SVG_INSUFFICIENT_CONTENT"
    data_marks = [item for item in drawables if item[0] in _SVG_DATA_MARKS]
    colored_rects = []
    for name, attrs in drawables:
        if name != "rect":
            continue
        try:
            width = float(attrs.get("width", "0").rstrip("%"))
            height = float(attrs.get("height", "0").rstrip("%"))
        except ValueError:
            continue
        fill = (attrs.get("fill") or "").lower()
        if width > 1 and height > 1 and fill not in {"#ffffff", "#fff", "white"}:
            colored_rects.append((width, height, fill))
    if not data_marks and len(colored_rects) < 5:
        return False, "SVG_HAS_NO_DATA_MARKS"
    return True, "OK"


def _readable_figure(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
        head = path.read_bytes()[:512]
    except OSError:
        return False
    if path.suffix.lower() == ".svg":
        return _svg_content_status(path)[0]
    if path.suffix.lower() == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if path.suffix.lower() == ".pdf":
        return head.lstrip().startswith(b"%PDF")
    if path.suffix.lower() in {".jpg", ".jpeg"}:
        return head.startswith(b"\xff\xd8")
    return True


def _readable_report(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return bool(text.strip())


def _render_chart_relative_path(chart_id: str) -> str:
    safe = "".join(
        character if character.isalnum() or character in {"-", "_"} else "_"
        for character in chart_id
    )
    return "06_publication_figures/rendered/%s.svg" % safe


def _index_entries(root: Path) -> dict[str, dict[str, Any]] | None:
    path = root / "07_metadata" / "output_index.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    entries: dict[str, dict[str, Any]] = {}
    for item in payload.get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            entries[str(item["path"])] = item
    return entries


def _check_indexed_file(
    root: Path,
    relative: str,
    path: Path,
    issues: list[str],
    *,
    label: str,
) -> None:
    entries = _index_entries(root)
    if entries is None:
        issues.append("OUTPUT_INDEX_MISSING:07_metadata/output_index.json")
        return
    entry = entries.get(relative)
    if entry is None:
        issues.append("OUTPUT_INDEX_ENTRY_MISSING:%s" % label)
        return
    if entry.get("size_bytes") is not None and path.stat().st_size != int(entry["size_bytes"]):
        issues.append("OUTPUT_INDEX_SIZE_MISMATCH:%s" % label)
    if entry.get("sha256") and (
        _normalize_hash(entry.get("sha256")) != _normalize_hash(file_sha256(path))
    ):
        issues.append("OUTPUT_INDEX_HASH_MISMATCH:%s" % label)


def _confirmed_chart_ids(state_dir: Path | None, project_id: str | None) -> list[str] | None:
    if state_dir is None or not project_id:
        return None
    try:
        ledger = DecisionLedgerStore(state_dir, project_id).load()
    except (OSError, ValueError, KeyError):
        return None
    decisions = ((ledger.get("research_task") or {}).get("decisions") or [])
    approved: list[str] | None = None
    for decision in decisions:
        if decision.get("status") != "CONFIRMED":
            continue
        if "图表选择" not in str(decision.get("topic") or ""):
            continue
        response = decision.get("user_response") or {}
        content = response.get("content")
        if isinstance(content, str):
            try:
                content = json.loads(content)
            except json.JSONDecodeError:
                continue
        if isinstance(content, dict):
            content = content.get("chart_ids")
        if isinstance(content, list) and content:
            approved = [str(item) for item in content]
    return approved


def _captured_root(entry: dict[str, Any], base: Path) -> Path | None:
    raw = entry.get("path")
    if not raw:
        return None
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        path = base / path
    try:
        return path.resolve()
    except OSError:
        return None


def _captured_ref_paths(entry: dict[str, Any], base: Path) -> list[dict[str, Any]]:
    refs = entry.get("refs")
    if not isinstance(refs, list):
        return []
    resolved: list[dict[str, Any]] = []
    for ref in refs:
        if not isinstance(ref, dict):
            resolved.append({"entry": ref, "path": None})
            continue
        raw = ref.get("path")
        path = Path(str(raw)).expanduser() if raw else None
        if path is not None and not path.is_absolute():
            path = base / path
        try:
            path = path.resolve() if path is not None else None
        except OSError:
            path = None
        resolved.append({"entry": ref, "path": path})
    return resolved


def _trusted_status_stage(status: dict[str, Any]) -> str | None:
    """Highest verified post-processing stage held by a signed workflow."""
    objects = status.get("objects") or {}
    assertions = status.get("assertions") or {}
    bindings = status.get("assertion_bindings") or {}

    def verified(name: str) -> bool:
        entry = objects.get(name) or {}
        return entry.get("verified") is True and entry.get("stale") is not True

    def assertion_ok(name: str, value: str) -> bool:
        binding = bindings.get(name) or {}
        return (
            assertions.get(name) == value
            and binding.get("trusted") is True
            and binding.get("status") != "STALE"
        )

    if verified("report_scope") and assertion_ok(
        "claim_scope", "TECHNICAL_SAME_SOURCE_CHAIN_ONLY"
    ):
        return "REPORT_READY"
    if verified("evidence") and assertion_ok("evidence_integrity", "PASS"):
        return "EVIDENCE_REVIEW"
    if verified("analysis_result") and assertion_ok("source_integrity", "PASS"):
        return "ANALYSIS_READY"
    if verified("dataset") and assertion_ok("data_verification", "PASS"):
        return "DATA_READY"
    return None


_RECOVERY_INTERRUPT_STATES = frozenset(
    {"RECOVERY_REQUIRED", "BLOCKED", "FAILED", "INTERRUPTED"}
)


def _approved_chart_provenance_issue(
    root: Path, chart_id: str, path: Path
) -> str | None:
    """Reject an approved chart that came from another spec or source."""
    provenance_path = root / "06_publication_figures" / "figure_provenance.json"
    if not provenance_path.is_file():
        return None
    try:
        payload = json.loads(provenance_path.read_text(encoding="utf-8"))
        charts = payload.get("charts") if isinstance(payload, dict) else None
        entry = (charts or {}).get(chart_id) if isinstance(charts, dict) else None
    except (OSError, json.JSONDecodeError):
        return "APPROVED_CHART_SOURCE_MISMATCH:%s" % chart_id
    if not isinstance(entry, dict):
        return "APPROVED_CHART_SOURCE_MISMATCH:%s" % chart_id
    if _normalize_hash(entry.get("file_sha256")) != _normalize_hash(
        file_sha256(path)
    ):
        return "APPROVED_CHART_SOURCE_MISMATCH:%s" % chart_id
    specs_path = root / "03_analysis" / "chart_specs.json"
    if specs_path.is_file():
        try:
            raw = json.loads(specs_path.read_text(encoding="utf-8"))
            specs = raw.get("charts") if isinstance(raw, dict) else raw
            spec = next(
                (
                    item for item in specs or []
                    if isinstance(item, dict)
                    and str(item.get("id") or "") == chart_id
                ),
                None,
            )
        except (OSError, json.JSONDecodeError):
            spec = None
        if spec is not None:
            digest = __import__("hashlib").sha256(
                json.dumps(
                    spec, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            ).hexdigest()
            if _normalize_hash(entry.get("spec_sha256")) != digest:
                return "APPROVED_CHART_SOURCE_MISMATCH:%s" % chart_id
    return None


def _verify_final_delivery(
    delivery: dict[str, Any],
    manifest_path: Path,
    status: dict[str, Any],
    *,
    approved_chart_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Verify the final delivery index against real, readable artifacts.

    The manifest is only an index: COMPLETE is a claim, not evidence. Every
    captured reference must exist with the recorded hash, belong to the
    workflow-bound run/analysis, the approved charts must each be present as a
    readable non-blank figure matching the output index, the report must embed
    readable figures, and resource disposal must be traceable.
    """
    base = (
        manifest_path.parent.parent
        if manifest_path.parent.name == "final_delivery"
        else manifest_path.parent
    )
    captured = delivery.get("captured")
    gaps = [str(item) for item in delivery.get("gaps") or []]
    issues: list[str] = []
    if not isinstance(captured, list) or not captured:
        issues.append("CAPTURED_EMPTY")
        captured = []

    def _string_paths(value: Any) -> list[Path]:
        found: list[Path] = []
        if isinstance(value, str) and value.strip():
            found.append(Path(value).expanduser())
        elif isinstance(value, dict):
            for item in value.values():
                found.extend(_string_paths(item))
        elif isinstance(value, list):
            for item in value:
                found.extend(_string_paths(item))
        return found

    resource = delivery.get("resource_disposition")
    resource_status = "NOT_RECORDED"
    resource_refs: list[Path] = []
    if not isinstance(resource, dict):
        issues.append("RESOURCE_DISPOSITION_MISSING")
    else:
        status_text = str(resource.get("status") or "").upper()
        resource_status = status_text or "NOT_RECORDED"
        if status_text not in {
            "RELEASED", "STOPPED", "NOT_STARTED", "ABSENT", "NOOP", "RETAINED",
        }:
            issues.append("RESOURCE_NOT_DISPOSED:" + (status_text or "NOT_RECORDED"))
        if status_text == "RETAINED":
            authorization = next(
                (
                    resource.get(key)
                    for key in (
                        "authorization", "authorization_ref", "decision_id",
                        "decision_ref", "retain_decision_id",
                    )
                    if resource.get(key)
                ),
                None,
            )
            if not authorization:
                issues.append("RESOURCE_RETENTION_UNAUTHORIZED")
        evidence_paths: list[Path] = []
        for key in ("record", "evidence", "evidence_ref", "stop_result"):
            if key in resource:
                evidence_paths.extend(_string_paths(resource.get(key)))
        traceable = False
        for candidate in evidence_paths:
            if not candidate.is_absolute():
                candidate = base / candidate
            if candidate.exists():
                traceable = True
                resource_refs.append(candidate)
                break
        if not traceable:
            issues.append("RESOURCE_DISPOSITION_UNTRACEABLE")

    objects = status.get("objects") or {}
    delivery_root: Path | None = None
    dataset = objects.get("dataset") or {}
    if dataset.get("verified") is True and dataset.get("resolved_path"):
        delivery_root = Path(str(dataset["resolved_path"])).resolve().parent
    analysis_root: Path | None = None
    analysis_obj = objects.get("analysis_result") or {}
    if analysis_obj.get("verified") is True and analysis_obj.get("resolved_path"):
        analysis_path = Path(str(analysis_obj["resolved_path"])).resolve()
        if analysis_path.parent.name == "03_analysis":
            analysis_root = analysis_path.parent.parent

    hl_roots: list[Path] = []
    sv_roots: list[Path] = []
    workflow_figure_refs: list[Path] = []
    workflow_report_refs: list[Path] = []
    for entry in captured:
        if not isinstance(entry, dict):
            issues.append("CAPTURED_ENTRY_INVALID")
            continue
        source = str(entry.get("source") or "")
        artifact = str(entry.get("artifact") or "")
        root = _captured_root(entry, base)
        if root is not None:
            if not root.exists():
                issues.append("CAPTURED_PATH_MISSING:%s" % entry.get("path"))
            elif entry.get("sha256") and root.is_file():
                if _normalize_hash(file_sha256(root)) != _normalize_hash(entry.get("sha256")):
                    issues.append("CAPTURED_HASH_MISMATCH:%s" % entry.get("path"))
            elif entry.get("size") is not None and root.is_file():
                if root.stat().st_size != int(entry.get("size")):
                    issues.append("CAPTURED_SIZE_MISMATCH:%s" % entry.get("path"))
            if source == "HL" and root.is_dir():
                hl_roots.append(root)
            if source == "SV" and root.is_dir():
                sv_roots.append(root)
        refs = _captured_ref_paths(entry, base)
        for ref in refs:
            ref_path = ref.get("path")
            if ref_path is None or not ref_path.exists():
                issues.append("CAPTURED_REF_MISSING:%s" % ref.get("entry"))
                continue
            ref_entry = ref["entry"] if isinstance(ref.get("entry"), dict) else {}
            if ref_path.is_file():
                if ref_entry.get("sha256") and (
                    _normalize_hash(file_sha256(ref_path))
                    != _normalize_hash(ref_entry.get("sha256"))
                ):
                    issues.append("CAPTURED_HASH_MISMATCH:%s" % ref_entry.get("path"))
                if ref_entry.get("size") is not None and (
                    ref_path.stat().st_size != int(ref_entry.get("size"))
                ):
                    issues.append("CAPTURED_SIZE_MISMATCH:%s" % ref_entry.get("path"))
            if artifact == "figure_manifest":
                workflow_figure_refs.append(ref_path)
            elif artifact == "analysis_report":
                workflow_report_refs.append(ref_path)

    if delivery_root is not None:
        if not hl_roots or any(root != delivery_root for root in hl_roots):
            issues.append("HL_SOURCE_RUN_MISMATCH")
    if isinstance(resource, dict):
        # A resource disposition must belong to THIS experiment. Old-task
        # cleanup or an unrelated project's stop record cannot close this one.
        expected_project = str(status.get("project_id") or "")
        expected_run = ""
        expected_task = ""
        if delivery_root is not None:
            try:
                delivery_metadata = read_json(delivery_root / "metadata.json")
            except (OSError, ValueError):
                delivery_metadata = {}
            expected_run = str(delivery_metadata.get("run_id") or "")
            run_record_path = read_json(
                delivery_root / "delivery_manifest.json"
            ) if (delivery_root / "delivery_manifest.json").is_file() else {}
            expected_task = str(run_record_path.get("task_id") or "")
        record_sources: list[dict[str, Any]] = [resource]
        for ref in resource_refs:
            if ref.is_file() and ref.suffix.lower() == ".json":
                try:
                    payload = json.loads(ref.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(payload, dict):
                    record_sources.append(payload)
                    if isinstance(payload.get("resource_disposition"), dict):
                        record_sources.append(payload["resource_disposition"])
        for source in record_sources:
            other_project = str(source.get("project_id") or "")
            other_run = str(source.get("run_id") or "")
            other_task = str(source.get("task_id") or "")
            if (
                expected_project
                and other_project
                and other_project != expected_project
            ):
                issues.append("RESOURCE_DISPOSITION_OTHER_PROJECT")
            if expected_run and other_run and other_run != expected_run:
                issues.append("RESOURCE_DISPOSITION_OTHER_RUN")
            if expected_task and other_task and other_task != expected_task:
                issues.append("RESOURCE_DISPOSITION_OTHER_TASK")
    if analysis_root is not None:
        if not sv_roots or any(root != analysis_root for root in sv_roots):
            issues.append("SV_SOURCE_RUN_MISMATCH")
    if delivery_root is not None and analysis_root is not None:
        source_contract = analysis_root / "07_metadata" / "source_contract.json"
        try:
            contract = read_json(source_contract)
        except (OSError, ValueError):
            contract = {}
        if contract:
            if Path(str(contract.get("root") or "")).resolve() != delivery_root:
                issues.append("ANALYSIS_SOURCE_RUN_MISMATCH")
            if _normalize_hash(contract.get("manifest_sha256")) != _normalize_hash(
                file_sha256(delivery_root / "delivery_manifest.json")
            ):
                issues.append("ANALYSIS_SOURCE_MANIFEST_MISMATCH")

    analysis_roots: list[Path] = []
    for candidate in list(sv_roots) + list(workflow_figure_refs) + list(workflow_report_refs):
        base_path = candidate if candidate.is_dir() else candidate.parent
        for parent in [base_path, *base_path.parents]:
            if (parent / "07_metadata" / "output_index.json").is_file() or (
                parent / "03_analysis"
            ).is_dir():
                if parent not in analysis_roots:
                    analysis_roots.append(parent)
                break
    planned_chart_ids: list[str] = []
    for root in analysis_roots:
        plan_path = root / "06_publication_figures" / "figure_plan.json"
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for figure in plan.get("figures") or []:
            if not isinstance(figure, dict):
                continue
            for panel in figure.get("panels") or []:
                if isinstance(panel, dict) and panel.get("chart_id"):
                    chart_id = str(panel["chart_id"])
                    if chart_id not in planned_chart_ids:
                        planned_chart_ids.append(chart_id)

    expected_charts: list[str] = []
    for chart_id in list(approved_chart_ids or []) + planned_chart_ids:
        if chart_id not in expected_charts:
            expected_charts.append(chart_id)
    if approved_chart_ids and planned_chart_ids:
        for chart_id in approved_chart_ids:
            if chart_id not in planned_chart_ids:
                issues.append("APPROVED_CHART_NOT_PLANNED:%s" % chart_id)

    figure_ok = True
    checked_charts: list[str] = []
    if expected_charts:
        for chart_id in expected_charts:
            relative = _render_chart_relative_path(chart_id)
            located: tuple[Path, Path] | None = None
            for root in analysis_roots:
                candidate = root / relative
                if candidate.is_file():
                    located = (root, candidate)
                    break
            if located is None:
                issues.append("APPROVED_CHART_MISSING:%s" % chart_id)
                figure_ok = False
                continue
            root, path = located
            readable, reason = (
                _svg_content_status(path)
                if path.suffix.lower() == ".svg"
                else (True, "OK")
            )
            if not readable:
                issues.append("APPROVED_CHART_INVALID:%s:%s" % (chart_id, reason))
                figure_ok = False
            _check_indexed_file(root, relative, path, issues, label=relative)
            source_issue = _approved_chart_provenance_issue(root, chart_id, path)
            if source_issue:
                issues.append(source_issue)
                figure_ok = False
            checked_charts.append(chart_id)
    else:
        def _has_figure(paths: list[Path]) -> bool:
            for path in paths:
                if path.is_file() and path.suffix.lower() in _FIGURE_SUFFIXES:
                    if _readable_figure(path):
                        return True
                elif path.is_dir():
                    for candidate in sorted(path.rglob("*")):
                        if (
                            candidate.is_file()
                            and candidate.suffix.lower() in _FIGURE_SUFFIXES
                            and _readable_figure(candidate)
                        ):
                            return True
            return False

        figure_candidates = list(sv_roots) + workflow_figure_refs
        figure_candidates.extend(root / "06_publication_figures" for root in sv_roots)
        figure_ok = _has_figure(figure_candidates)

    report_files: list[Path] = []
    for root in analysis_roots:
        candidate = root / "report" / "experiment_report.md"
        if candidate.is_file():
            report_files.append(candidate)
        report_dir = root / "report"
        if report_dir.is_dir():
            for item in sorted(report_dir.rglob("*.md")):
                if item not in report_files and item.is_file():
                    report_files.append(item)
    for path in workflow_report_refs:
        if path.is_file() and path not in report_files:
            report_files.append(path)
        elif path.is_dir():
            for item in sorted(path.rglob("*.md")):
                if item not in report_files and item.is_file():
                    report_files.append(item)
    report_ok = False
    for report_path in report_files:
        if not _readable_report(report_path):
            continue
        report_root: Path | None = None
        for root in analysis_roots:
            try:
                report_path.resolve().relative_to(root.resolve())
                report_root = root
                break
            except ValueError:
                continue
        if report_root is not None:
            relative_report = report_path.resolve().relative_to(report_root.resolve()).as_posix()
            _check_indexed_file(
                report_root, relative_report, report_path, issues,
                label=relative_report,
            )
        try:
            text = report_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        image_targets = [match.strip("<>") for match in _MARKDOWN_IMAGE_RE.findall(text)]
        image_targets = [
            target for target in image_targets
            if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target)
        ]
        if not image_targets:
            issues.append("REPORT_FIGURE_EMBED_MISSING:%s" % report_path.name)
            continue
        for target in image_targets:
            candidates = [report_path.parent / target]
            if report_root is not None:
                candidates.append(report_root / target)
            resolved = next((item for item in candidates if item.is_file()), None)
            if (
                resolved is None
                or resolved.suffix.lower() not in _FIGURE_SUFFIXES
                or not _readable_figure(resolved)
            ):
                issues.append("REPORT_IMAGE_INVALID:%s" % target)
        report_ok = True
        break
    if not report_ok and not any(
        issue.startswith("REPORT_") for issue in issues
    ):
        issues.append("REQUIRED_MISSING:report")

    missing: list[str] = []
    if not figure_ok:
        missing.append("figure")
    if not report_ok:
        missing.append("report")
    if missing and not any(issue.startswith("REQUIRED_MISSING:") for issue in issues):
        issues.append("REQUIRED_MISSING:" + ",".join(missing))
    if issues:
        raise VerificationError(
            "FINAL_DELIVERY_INVALID:" + json.dumps(
                {"missing": missing, "gaps": gaps, "issues": issues},
                ensure_ascii=False,
            ),
            details={"missing": missing, "gaps": gaps, "issues": issues},
        )
    return {
        "completeness": delivery.get("completeness"),
        "gaps": gaps,
        "captured_count": len(captured),
        "figure_ok": figure_ok,
        "report_ok": report_ok,
        "approved_chart_ids": approved_chart_ids,
        "checked_chart_ids": checked_charts,
        "resource_disposition": resource_status,
    }

def _normalize_hash(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text[7:] if text.startswith("sha256:") else text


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
        / ("%s-%s.json" % (assertion, canonical_hash(report)[7:]))
    )
    atomic_write_json(report_path, report)
    return report_path, content_hash


def _verify_delivery(delivery: Path) -> dict[str, Any]:
    from .bundled.pfc_headless.data import verify_delivery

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

    @staticmethod
    def _require_bound(status: dict[str, Any], name: str, path: Path) -> None:
        obj = status["objects"].get(name) or {}
        if (
            obj.get("verified") is not True
            or obj.get("stale") is True
            or Path(str(obj.get("resolved_path") or "")) != path.resolve()
            or obj.get("content_hash") != file_sha256(path)
        ):
            raise VerificationError("VERIFICATION_SOURCE_MISMATCH:" + name)

    def _require_delivery(self, status: dict[str, Any], delivery: Path) -> None:
        metadata = delivery / "metadata.json"
        manifest = delivery / "delivery_manifest.json"
        self._require_bound(status, "dataset", metadata)
        self._require_bound(status, "artifact_manifest", manifest)
        binding = status["assertion_bindings"].get("data_verification") or {}
        if (
            status["assertions"].get("data_verification") != "PASS"
            or binding.get("trusted") is not True
            or binding.get("status") == "STALE"
        ):
            raise VerificationError("FORMAL_DATA_VERIFICATION_REQUIRED")
        path = Path(binding["report_ref"])
        if file_sha256(path) != binding["report_sha256"]:
            raise VerificationError("EVIDENCE_REPORT_CHANGED:data_verification")
        report = read_json(path)
        verify_record(report)
        checks = report.get("checks") or {}
        if checks.get("provenance_class") != FORMAL:
            raise VerificationError("ANALYSIS_SOURCE_NOT_FORMAL_AUTHORIZED_RUN")
        if (
            checks.get("run_id") != str(read_json(metadata).get("run_id") or "")
            or checks.get("delivery_manifest_sha256") != status["objects"]["artifact_manifest"]["content_hash"]
            or report.get("content_hash") != status["objects"]["dataset"]["content_hash"]
            or Path(report["object_ref"]) != metadata
        ):
            raise VerificationError("VERIFICATION_SOURCE_MISMATCH:run_data")

    def _advance(
        self,
        status: dict[str, Any],
        target: str,
        *,
        kind: str,
        objects: dict[str, Path],
        assertions: dict[str, str],
        checks: dict[str, Any],
        trigger_receipts: list[str] | None,
    ) -> dict[str, Any]:
        current = str(status["state"])
        if current in _RECOVERY_INTERRUPT_STATES:
            trusted = _trusted_status_stage(status)
            if (
                trusted in {"DATA_READY", "ANALYSIS_READY", "EVIDENCE_REVIEW"}
                and target
                == TECHNICAL_STATES[TECHNICAL_STATES.index(trusted) + 1]
            ):
                # Resume only the missing post-processing step from verified
                # data; never return to solving.
                current = trusted
        if current not in TECHNICAL_STATES:
            raise VerificationError("WORKFLOW_STAGE_OUT_OF_ORDER:%s->%s" % (current, target))
        distance = TECHNICAL_STATES.index(target) - TECHNICAL_STATES.index(current)
        if distance <= 0:
            # A retry may inspect an existing verification, never replace it.
            for name, path in objects.items():
                self._require_bound(status, name, path)
            for name, value in assertions.items():
                binding = status["assertion_bindings"].get(name) or {}
                if (
                    status["assertions"].get(name) != value
                    or not binding.get("trusted")
                    or binding.get("status") == "STALE"
                    or file_sha256(Path(binding["report_ref"])) != binding["report_sha256"]
                ):
                    raise VerificationError("VERIFICATION_SOURCE_MISMATCH:" + name)
            for item in reversed(list(status["transition_receipts"].values())):
                if item["to_state"] == target:
                    status["transition_receipt"] = item
                    break
            return status
        if distance != 1:
            raise VerificationError("WORKFLOW_STAGE_OUT_OF_ORDER:%s->%s" % (current, target))

        bindings = {name: (str(path), file_sha256(path)) for name, path in objects.items()}
        reports = {}
        for name, value in assertions.items():
            object_type = TRUSTED_ASSERTIONS[name]
            report, _ = _verification_report(
                state_dir=self.state_dir, kind=kind, assertion=name,
                object_type=object_type, object_ref=objects[object_type], checks=checks,
            )
            reports[name] = (value, str(report))
        if not trigger_receipts:
            trigger_receipts = sorted(
                "verification:" + file_sha256(Path(path)) for _, path in reports.values()
            )
        return self.store.commit_transition(
            target,
            expected_version=int(status.get("record_version") or 0),
            trigger_receipts=trigger_receipts,
            idempotency_key="%s->%s:%s" % (
                current,
                target,
                canonical_hash(trigger_receipts),
            ),
            validate=validate_transition,
            verified_objects=bindings,
            verified_assertions=reports,
        )

    @staticmethod
    def _assertion_result(workflow: dict[str, Any], name: str) -> dict[str, Any]:
        binding = workflow["assertion_bindings"][name]
        return {
            "assertion": name,
            "object_type": binding["object_type"],
            "object_ref": binding["object_ref"],
            "report": binding["report_ref"],
            "workflow": workflow,
        }

    def verify_run_data(
        self,
        *,
        project: str | Path,
        run_id: str,
        delivery: str | Path,
        trigger_receipts: list[str] | None = None,
    ) -> dict[str, Any]:
        status = self.store.status()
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
        workflow = self._advance(
            status, "DATA_READY", kind="run_data",
            objects={
                "simulation_run": run_record_path, "dataset": metadata_path,
                "artifact_manifest": manifest_path,
            },
            assertions={"run_status": "completed", "data_verification": "PASS"},
            checks=checks, trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "run_data",
            "state": workflow["state"],
            "assertions": [
                self._assertion_result(workflow, name)
                for name in ("run_status", "data_verification")
            ],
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
        status = self.store.status()
        delivery_path = _require_directory(Path(delivery), "DELIVERY")
        metadata_path = _require_file(delivery_path / "metadata.json", "DELIVERY_METADATA")
        checks, analysis_path, _ = _verify_analysis_inputs(
            delivery_path,
            Path(analysis),
        )
        self._require_delivery(status, delivery_path)
        checks["provenance_class"] = FORMAL
        workflow = self._advance(
            status, "ANALYSIS_READY", kind="analysis",
            objects={"dataset": metadata_path, "analysis_result": analysis_path},
            assertions={"source_integrity": "PASS"},
            checks=checks, trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "analysis",
            "state": workflow["state"],
            "assertions": [self._assertion_result(workflow, "source_integrity")],
            "bound_objects": {"analysis_result": str(analysis_path)},
            "workflow": workflow,
            "transition_receipt": workflow.get("transition_receipt"),
            "scientific_status": "NOT_VERIFIED",
        }

    def _validate_evidence_inputs(
        self,
        status: dict[str, Any],
        delivery_path: Path,
        analysis: str | Path,
        cv_result: str | Path,
        re_ledger: str | Path,
        re_summary: str | Path,
    ) -> dict[str, Any]:
        manifest_path = _require_file(
            delivery_path / "delivery_manifest.json",
            "DELIVERY_MANIFEST",
        )
        cv_path = _require_file(Path(cv_result), "CV_RESULT")
        ledger_path = _require_file(Path(re_ledger), "RE_LEDGER")
        summary_path = _require_file(Path(re_summary), "RE_SUMMARY")
        checks, analysis_path, source_path = _verify_analysis_inputs(delivery_path, Path(analysis))
        self._require_delivery(status, delivery_path)
        self._require_bound(status, "analysis_result", analysis_path)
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

        from .bundled.pfc_re import ResearchLedger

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
        project_dir = (
            delivery_path.parents[1]
            if delivery_path.parent.name == "deliveries"
            else None
        )
        run_dir = project_dir / "runs" / delivery_path.name if project_dir else None
        if run_dir is not None and (run_dir / "data" / "metadata" / "result.json").is_file():
            loading_assessment = assess_run_loading(run_dir)
            if loading_assessment.get("status") == "CONFLICT":
                raise VerificationError(
                    "LOADING_PARAMETER_CONFLICT:"
                    + json.dumps(
                        loading_assessment.get("issues") or [],
                        ensure_ascii=False,
                    )
                )
            ledger_payload = read_json(ledger_path)
            loading_issues = ledger_loading_issues(ledger_payload, loading_assessment)
            if loading_issues:
                raise VerificationError(
                    "LOADING_PARAMETER_INCONSISTENT:"
                    + json.dumps(loading_issues, ensure_ascii=False)
                )
            checks["loading_parameter_consistency"] = {
                "status": loading_assessment.get("status"),
                "design": loading_assessment.get("design"),
                "executed": loading_assessment.get("executed"),
                "observed": loading_assessment.get("observed"),
                "checks": loading_assessment.get("checks"),
            }
        checks.update({
            "source_contract": str(source_path),
            "cv_result": str(cv_path),
            "cv_task_id": cv_task_id,
            "re_ledger": str(ledger_path),
            "re_summary": str(summary_path),
            "re_object_count": len(ledger.list()),
            "delivery_manifest_sha256": manifest_hash,
        })
        return {
            "checks": checks,
            "analysis_path": analysis_path,
            "source_path": source_path,
            "manifest_path": manifest_path,
            "manifest_hash": manifest_hash,
            "cv_task_id": cv_task_id,
            "cv_path": cv_path,
            "ledger_path": ledger_path,
            "summary_path": summary_path,
            "ledger": ledger,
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
        status = self.store.status()
        delivery_path = _require_directory(Path(delivery), "DELIVERY")
        validated = self._validate_evidence_inputs(
            status, delivery_path, analysis, cv_result, re_ledger, re_summary,
        )
        workflow = self._advance(
            status, "EVIDENCE_REVIEW", kind="evidence",
            objects={
                "calibration_record": validated["cv_path"],
                "evidence": validated["summary_path"],
            },
            assertions={"evidence_integrity": "PASS"},
            checks=validated["checks"], trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "evidence",
            "state": workflow["state"],
            "assertions": [self._assertion_result(workflow, "evidence_integrity")],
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
        status = self.store.status()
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
        self._require_bound(status, "evidence", summary_path)
        dataset_obj = (status.get("objects") or {}).get("dataset") or {}
        dataset_path = str(dataset_obj.get("resolved_path") or "")
        if dataset_path and Path(dataset_path).is_file():
            delivery_path = Path(dataset_path).resolve().parent
            project_dir = delivery_path.parents[1]
            run_dir = project_dir / "runs" / delivery_path.name
            loading_assessment = assess_run_loading(run_dir)
            if loading_assessment.get("status") == "CONFLICT":
                raise VerificationError(
                    "LOADING_PARAMETER_CONFLICT:"
                    + json.dumps(
                        loading_assessment.get("issues") or [],
                        ensure_ascii=False,
                    )
                )
            if loading_assessment.get("status") == "PASS":
                analysis_obj = (status.get("objects") or {}).get("analysis_result") or {}
                analysis_path = str(analysis_obj.get("resolved_path") or "")
                report_path = (
                    Path(analysis_path).resolve().parent.parent
                    / "report"
                    / "experiment_report.md"
                    if analysis_path
                    else None
                )
                if report_path is not None and report_path.is_file():
                    report_issues = report_loading_issues(
                        report_path.read_text(encoding="utf-8"),
                        loading_assessment,
                    )
                    if report_issues:
                        raise VerificationError(
                            "REPORT_PARAMETER_INCONSISTENT:"
                            + json.dumps(report_issues, ensure_ascii=False)
                        )
        delivery_check = _verify_final_delivery(
            delivery,
            manifest_path,
            status,
            approved_chart_ids=_confirmed_chart_ids(self.state_dir, self.project_id),
        )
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
            / ("%s.json" % canonical_hash(scope_record)[7:])
        )
        if status["state"] == "REPORT_READY":
            scope_path = Path(status["objects"]["report_scope"]["object_ref"])
            previous = read_json(scope_path)
            if any(previous.get(k) != v for k, v in scope_record.items()
                   if k not in {"integrity", "generated_utc"}):
                raise VerificationError("VERIFICATION_SOURCE_MISMATCH:report_scope")
        else:
            atomic_write_json(scope_path, scope_record)
        checks = {
            "decision_id": str(decision_id),
            "evidence_summary": str(summary_path),
            "evidence_summary_sha256": file_sha256(summary_path),
            "delivery_manifest": str(manifest_path),
            "delivery_manifest_sha256": file_sha256(manifest_path),
            "delivery_completeness": delivery.get("completeness"),
            "delivery_gaps": delivery_gaps,
            "delivery_check": delivery_check,
        }
        workflow = self._advance(
            status, "REPORT_READY", kind="report_scope",
            objects={"report_scope": scope_path, "evidence": summary_path},
            assertions={"claim_scope": "TECHNICAL_SAME_SOURCE_CHAIN_ONLY"},
            checks=checks, trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "report_scope",
            "state": workflow["state"],
            "assertions": [self._assertion_result(workflow, "claim_scope")],
            "report_scope": str(scope_path),
            "delivery_manifest": str(manifest_path),
            "delivery_completeness": delivery.get("completeness"),
            "delivery_gaps": delivery_gaps,
            "workflow": workflow,
            "transition_receipt": workflow.get("transition_receipt"),
            "scientific_status": "NOT_VERIFIED",
            "formal_findings": "NOT_IMPLEMENTED",
        }

    def verify_bound_report_delivery(self) -> dict[str, Any]:
        """Re-verify the final delivery indexed by the approved report scope."""
        status = self.store.status()
        scope_obj = status["objects"].get("report_scope") or {}
        scope_ref = str(scope_obj.get("resolved_path") or "")
        if not scope_ref:
            raise VerificationError(
                "FINAL_DELIVERY_MANIFEST_NOT_FOUND:report_scope"
            )
        scope_path = Path(scope_ref).expanduser().resolve()
        self._require_bound(status, "report_scope", scope_path)
        scope = read_json(scope_path)
        verify_record(scope)
        manifest_path = Path(str(scope.get("delivery_manifest") or ""))
        if not manifest_path.is_file():
            raise VerificationError(
                "FINAL_DELIVERY_MANIFEST_NOT_FOUND:%s" % manifest_path,
                details={"issues": ["FINAL_DELIVERY_MANIFEST_MISSING"]},
            )
        if str(scope.get("delivery_manifest_sha256") or "") != file_sha256(
            manifest_path
        ):
            raise VerificationError(
                "FINAL_DELIVERY_MANIFEST_CHANGED",
                details={"issues": ["FINAL_DELIVERY_MANIFEST_CHANGED"]},
            )
        try:
            delivery = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VerificationError(
                "FINAL_DELIVERY_MANIFEST_INVALID:%s" % exc,
                details={"issues": ["FINAL_DELIVERY_MANIFEST_INVALID"]},
            ) from exc
        return _verify_final_delivery(
            delivery,
            manifest_path,
            status,
            approved_chart_ids=_confirmed_chart_ids(self.state_dir, self.project_id),
        )

    def revise_evidence_and_report_scope(
        self,
        *,
        delivery: str | Path,
        analysis: str | Path,
        cv_result: str | Path,
        re_ledger: str | Path,
        re_summary: str | Path,
        decision_id: str,
        reason: str,
        delivery_manifest: str | Path | None = None,
        trigger_receipts: list[str] | None = None,
    ) -> dict[str, Any]:
        """Re-verify corrected evidence/report artifacts at REPORT_READY.

        The previous signed artifacts and workflow history remain on disk; this
        writes a new revision record bound to the corrected evidence summary,
        report scope and delivery manifest.
        """
        status = self.store.status()
        if status["state"] != "REPORT_READY":
            raise VerificationError(
                "VERIFICATION_REVISION_REQUIRES_REPORT_READY:%s" % status["state"]
            )
        delivery_path = _require_directory(Path(delivery), "DELIVERY")
        validated = self._validate_evidence_inputs(
            status, delivery_path, analysis, cv_result, re_ledger, re_summary,
        )
        summary_path = validated["summary_path"]
        manifest_path = _require_file(
            Path(delivery_manifest)
            if delivery_manifest is not None
            else self.state_dir / "final_delivery" / "delivery_manifest.json",
            "FINAL_DELIVERY_MANIFEST",
        )
        try:
            delivery_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VerificationError("FINAL_DELIVERY_MANIFEST_INVALID:%s" % exc) from exc
        if delivery_payload.get("contract") != "pfc.final-delivery@1.0.0":
            raise VerificationError("FINAL_DELIVERY_CONTRACT_MISMATCH")
        if not isinstance(delivery_payload.get("captured"), list):
            raise VerificationError("FINAL_DELIVERY_MANIFEST_INVALID:CAPTURED")
        delivery_gaps = [str(item) for item in delivery_payload.get("gaps") or []]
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
        run_dir = (
            delivery_path.parents[1] / "runs" / delivery_path.name
            if delivery_path.parent.name == "deliveries"
            else None
        )
        loading_assessment = assess_run_loading(run_dir) if run_dir is not None else {}
        if loading_assessment.get("status") == "CONFLICT":
            raise VerificationError(
                "LOADING_PARAMETER_CONFLICT:"
                + json.dumps(loading_assessment.get("issues") or [], ensure_ascii=False)
            )
        if loading_assessment.get("status") == "PASS":
            report_path = validated["analysis_path"].parent.parent / "report" / "experiment_report.md"
            if report_path.is_file():
                report_issues = report_loading_issues(
                    report_path.read_text(encoding="utf-8"),
                    loading_assessment,
                )
                if report_issues:
                    raise VerificationError(
                        "REPORT_PARAMETER_INCONSISTENT:"
                        + json.dumps(report_issues, ensure_ascii=False)
                    )
        delivery_check = _verify_final_delivery(
            delivery_payload,
            manifest_path,
            status,
            approved_chart_ids=_confirmed_chart_ids(self.state_dir, self.project_id),
        )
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
            "delivery_completeness": delivery_payload.get("completeness"),
            "delivery_gaps": delivery_gaps,
            "revision_reason": str(reason),
            "generated_utc": utc_now(),
        })
        scope_path = (
            self.state_dir
            / "state"
            / "report_scopes"
            / ("%s.json" % canonical_hash(scope_record)[7:])
        )
        atomic_write_json(scope_path, scope_record)
        checks = {
            "decision_id": str(decision_id),
            "evidence_summary": str(summary_path),
            "evidence_summary_sha256": file_sha256(summary_path),
            "delivery_manifest": str(manifest_path),
            "delivery_manifest_sha256": file_sha256(manifest_path),
            "delivery_completeness": delivery_payload.get("completeness"),
            "delivery_gaps": delivery_gaps,
            "delivery_check": delivery_check,
            "revision_reason": str(reason),
        }
        evidence_report, _ = _verification_report(
            state_dir=self.state_dir,
            kind="evidence",
            assertion="evidence_integrity",
            object_type="evidence",
            object_ref=summary_path,
            checks=validated["checks"],
        )
        claim_report, _ = _verification_report(
            state_dir=self.state_dir,
            kind="report_scope",
            assertion="claim_scope",
            object_type="evidence",
            object_ref=summary_path,
            checks=checks,
        )
        workflow = self.store.revise_verification(
            reason=str(reason),
            objects={
                "evidence": (str(summary_path), file_sha256(summary_path)),
                "report_scope": (str(scope_path), file_sha256(scope_path)),
            },
            assertions={
                "evidence_integrity": ("PASS", str(evidence_report)),
                "claim_scope": ("TECHNICAL_SAME_SOURCE_CHAIN_ONLY", str(claim_report)),
            },
            trigger_receipts=trigger_receipts,
        )
        return {
            "status": "PASS",
            "kind": "evidence_report_revision",
            "state": workflow["state"],
            "report_scope": str(scope_path),
            "delivery_manifest": str(manifest_path),
            "delivery_completeness": delivery_payload.get("completeness"),
            "delivery_gaps": delivery_gaps,
            "delivery_check": delivery_check,
            "workflow": workflow,
            "scientific_status": "NOT_VERIFIED",
            "formal_findings": "NOT_IMPLEMENTED",
            "revision_record": (workflow.get("verification_revisions") or [])[-1],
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
