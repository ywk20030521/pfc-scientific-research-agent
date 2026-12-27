"""Analyze a read-only pfc-headless standardized experiment.

This command verifies the standardized delivery manifest, then writes analysis,
Viewer and publication products to a separate output root. It never starts PFC,
connects to the Bridge, captures raw data or standardizes arrays.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from adapters import inspect_experiment_capabilities
from analysis import analyze_experiment
from analysis.recommend import build_chart_plan
from analysis.physics import (
    infer_physics_context, redundancy_analysis, coverage_analysis,
)
from analysis.requested_scope import compute_requested_scope
from charts import write_publication_plan
from charts.static_render import compose_figure, render_chart_spec
from packaging import materialize_output_contract
from packaging.experiment_output import _json_dump as _dump
from schema import (
    make_analysis_data_layer,
    make_display_data_layer,
    make_provenance,
)
from standard_contract import sha256_file as _sha256, verify_standard_contract
from viewer import build_viewer
from viewer.linkage import evaluate_linkage_decisions
from observability import StageRecorder, write_report as write_stage_report


REPORT_COMPLETE_MARKER = "<!-- pfc-sv-report:COMPLETE -->"
_REPORT_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+[^)]*)?\)")
_SVG_DRAWABLE = frozenset({
    "rect", "line", "polyline", "polygon", "circle", "ellipse", "path",
})
_SVG_DATA_MARKS = frozenset({"polyline", "polygon", "circle", "ellipse", "path"})


def _chart_safe_name(chart_id: str) -> str:
    return "".join(
        character if character.isalnum() or character in {"-", "_"} else "_"
        for character in chart_id
    )


def _chart_file_valid(path: Path) -> bool:
    """A rendered chart must be a readable SVG with real data marks."""
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
        root = ET.fromstring(path.read_bytes())
    except (OSError, ET.ParseError):
        return False
    if root.tag.split("}")[-1].lower() != "svg":
        return False
    drawables = 0
    data_marks = 0
    colored_rects = 0
    for element in root.iter():
        tag = element.tag.split("}")[-1].lower()
        if tag not in _SVG_DRAWABLE:
            continue
        drawables += 1
        if tag in _SVG_DATA_MARKS:
            data_marks += 1
        if tag == "rect":
            attrs = {str(k).lower(): str(v) for k, v in element.attrib.items()}
            try:
                width = float(attrs.get("width", "0").rstrip("%"))
                height = float(attrs.get("height", "0").rstrip("%"))
            except ValueError:
                continue
            if width > 1 and height > 1 and (attrs.get("fill") or "").lower() not in {
                "#ffffff", "#fff", "white",
            }:
                colored_rects += 1
    if drawables < 3:
        return False
    return bool(data_marks or colored_rects >= 5)


def _report_is_complete(
    path: Path,
    *,
    output_root: Path | None = None,
    required_chart_ids: list[str] | None = None,
) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    if REPORT_COMPLETE_MARKER not in text:
        return False
    targets = _REPORT_IMAGE_RE.findall(text)
    if not targets:
        return False
    for target in targets:
        target = target.strip("<>")
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
            continue
        resolved = path.parent / target
        if not resolved.is_file() or not _chart_file_valid(resolved):
            return False
    if required_chart_ids:
        normalized = {
            (path.parent / target.strip("<>")).resolve()
            for target in targets
            if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target.strip("<>"))
        }
        base = (output_root or path.parents[1]).resolve()
        for chart_id in required_chart_ids:
            expected = (
                base
                / "06_publication_figures"
                / "rendered"
                / (_chart_safe_name(chart_id) + ".svg")
            ).resolve()
            if expected not in normalized:
                return False
    return True


def _canonical_sha(value: Any) -> str:
    import hashlib

    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _figure_provenance_path(output_root: Path) -> Path:
    return output_root / "06_publication_figures" / "figure_provenance.json"


def _load_figure_provenance(output_root: Path) -> dict[str, Any] | None:
    path = _figure_provenance_path(output_root)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("charts"), dict):
        return None
    return payload


def _write_figure_provenance(
    output_root: Path, entries: dict[str, Any], source_manifest_sha256: str
) -> None:
    path = _figure_provenance_path(output_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "1.0.0",
        "source_manifest_sha256": source_manifest_sha256,
        "charts": entries,
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _figure_provenance_entry(
    chart_id: str, spec: dict[str, Any], path: Path, source_manifest_sha256: str
) -> dict[str, Any]:
    return {
        "chart_id": chart_id,
        "spec_sha256": _canonical_sha(spec),
        "source_manifest_sha256": source_manifest_sha256,
        "file_sha256": _sha256(path),
    }


def _figure_provenance_matches(
    entry: Any,
    *,
    chart_id: str,
    spec: dict[str, Any],
    path: Path,
    source_manifest_sha256: str,
) -> bool:
    if not isinstance(entry, dict):
        return False
    return (
        str(entry.get("chart_id") or "") == chart_id
        and str(entry.get("spec_sha256") or "") == _canonical_sha(spec)
        and str(entry.get("source_manifest_sha256") or "")
        == source_manifest_sha256
        and str(entry.get("file_sha256") or "")
        == _sha256(path).removeprefix("sha256:")
    )


def _load_loading_parameters(input_root: Path) -> dict[str, Any]:
    """Best-effort read-only loading consistency for the report section."""
    try:
        root = Path(__file__).resolve().parents[3]
        if (root / "scripts").is_dir() and str(root / "scripts") not in sys.path:
            sys.path.insert(0, str(root / "scripts"))
        from pfc_plugin.execution_parameters import assess_run_loading
    except Exception:
        return {"status": "NOT_AVAILABLE"}
    if input_root.parent.name != "deliveries":
        return {"status": "NOT_AVAILABLE"}
    run_dir = input_root.parents[1] / "runs" / input_root.name
    try:
        return assess_run_loading(run_dir)
    except Exception:
        return {"status": "NOT_AVAILABLE"}


def _loading_lines(assessment: dict[str, Any]) -> list[str]:
    if not isinstance(assessment, dict) or assessment.get("status") != "PASS":
        return []
    design = assessment.get("design") or {}
    executed = assessment.get("executed") or {}
    observed = assessment.get("observed") or {}
    axis = assessment.get("axis") or ""
    design_speed = design.get("top_velocity_m_s")
    executed_speed = executed.get("velocity_magnitude_m_s")
    observed_speed = observed.get("velocity_magnitude_m_s")
    actual_length = executed.get("actual_length_m")
    nominal_length = design.get("characteristic_length_m")
    design_mm_s = (
        "%g" % (float(design_speed) * 1000.0)
        if design_speed is not None else "NOT_RECORDED"
    )
    return [
        "## 设计参数、最终执行参数与反算值",
        "",
        "- 设计加载速度（名义几何）：%s mm/s，加载轴 %s，特征长度 %s m；目标应变 %s，持续时间 %s s。"
        % (
            design_mm_s, axis or "NOT_RECORDED",
            nominal_length if nominal_length is not None else "NOT_RECORDED",
            design.get("target_strain"),
            design.get("duration_s"),
        ),
        "- 最终执行加载速度：%s（量值；有符号 %s m/s），来自实际命令与压板调整后的试样长度 %s m（名义长度 %s m）。"
        % (
            "%s m/s" % format(float(executed_speed), ".6g")
            if executed_speed is not None else "NOT_RECORDED",
            executed.get("velocity_signed_m_s"),
            actual_length if actual_length is not None else "NOT_RECORDED",
            nominal_length if nominal_length is not None else "NOT_RECORDED",
        ),
        "- 原始数据反算速度：%s，由真实首末帧顶压板位移/机械时间差计算。"
        % (
            "%s m/s" % format(float(observed_speed), ".6g")
            if observed_speed is not None else "NOT_RECORDED"
        ),
        "- 一致性核验：PASS（设计/命令/压板调整/反算在容差内一致；速度差异来自实际试样长度调整，报告与账本使用最终执行值）。",
        "",
    ]


def _report(output_root: Path, pipeline: dict[str, Any]) -> None:
    generated = pipeline["generated"]
    lines = [
        "# PFC 科研可视化实验结果",
        "",
        f"- 实验：{pipeline['title']}",
        f"- 数据边界：`{pipeline['data_boundary']}`",
        f"- 标准化输入契约：`{pipeline['source_contract']['name']}@{pipeline['source_contract']['version']}`",
        f"- 输入契约 SHA-256：`{pipeline['source_contract']['manifest_sha256']}`",
        f"- 验证状态：`NOT_VERIFIED`",
        f"- 生成时间：{pipeline['generated_utc']}",
        "",
        "## 实际生成",
        "",
    ]
    lines.extend(f"- `{value}`" for value in generated)
    lines.extend(
        [
            "",
            "## 未生成或未验证",
            "",
            "- Viewer 未进行浏览器运行验收。",
            "- 本章节不包含真实 PFC 求解或实验验证结果。",
            "- 没有输入数据的物理量、图表和图片不会被补齐或伪造。",
            "- 本次没有执行单元测试、集成测试或性能测试。",
            "",
            "## 真实性与边界",
            "",
            "- 原始采集、质量检查和标准化由 pfc-headless 管理。",
            "- 本结果只读消费标准化契约，不复制或修改其原始数据与数组。",
            "- 本结果只在独立输出目录写分析、图表和视觉产物。",
            "- 标准化数组使用变长实体偏移，不假设固定颗粒数。",
            "- 派生量记录公式、输入、单位、来源和适用条件。",
            "- 播放与时间轴只切换真实采样帧，不插值。",
            "",
            "## 文件索引",
            "",
            "参见 `07_metadata/output_index.json`。",
            "",
        ]
    )
    if pipeline.get("rejected"):
        lines.extend(["## 图表未生成原因", ""])
        lines.extend(
            f"- `{item['id']}`: `{item['status']}` — {item['reason']}"
            for item in pipeline["rejected"]
        )
        lines.append("")
    if pipeline.get("capability_summary"):
        lines.extend(["## 数据能力摘要", ""])
        lines.extend(
            f"- `{key}`: `{value}`"
            for key, value in pipeline["capability_summary"].items()
        )
        lines.append("")
    scope = pipeline.get("requested_scope")
    if scope:
        lines.extend(["## 已批准的 P4 分析范围", ""])
        if scope.get("plot_authorization"):
            lines.append(f"- 绘图授权：{scope['plot_authorization']}")
        for case in scope.get("cases", []):
            for item in case.get("items", []):
                value = item.get("value")
                if item.get("status") == "COMPUTED":
                    lines.append(
                        f"- `{item['id']}`: COMPUTED = {value} {item.get('unit', '')}".rstrip()
                    )
                else:
                    lines.append(
                        f"- `{item['id']}`: `{item.get('status')}` — {item.get('reason', '')}"
                    )
        for unsupported in scope.get("unsupported_metrics", []):
            lines.append(
                f"- `{unsupported}`: `UNSUPPORTED` — 不在本分析器支持范围内，未计算。"
            )
        lines.append("")
    lines.extend(_loading_lines(pipeline.get("loading_parameters") or {}))
    chart_entries = pipeline.get("rendered_chart_entries") or []
    if chart_entries:
        lines.extend(["## 图件", ""])
        for entry in chart_entries:
            chart_id = str(entry.get("id") or "")
            title = str(entry.get("title") or chart_id)
            filename = _chart_safe_name(chart_id) + ".svg"
            lines.append(
                "![%s](../06_publication_figures/rendered/%s)"
                % (title.replace("]", ")"), filename)
            )
            lines.append("")
    lines.extend([REPORT_COMPLETE_MARKER, ""])
    (output_root / "report").mkdir(parents=True, exist_ok=True)
    (output_root / "report" / "experiment_report.md").write_text(
        "\n".join(lines), encoding="utf-8", newline="\n"
    )


def _file_records(root: Path, paths: list[Path]) -> list[dict[str, Any]]:
    records = []
    for path in paths:
        if not path.is_file():
            continue
        records.append(
            {
                "path": path.relative_to(root).as_posix(),
                "sha256": _sha256(path),
                "size_bytes": path.stat().st_size,
            }
        )
    return records


def _write_data_layers(
    output_root: Path,
    source_contract: dict[str, Any],
    experiment: dict[str, Any],
    analysis: dict[str, Any],
) -> dict[str, Any]:
    analysis_root = output_root / "03_analysis"
    source_root = Path(source_contract["root"])
    source_case_map = {
        int(item["case_id"]): item for item in source_contract["cases"]
    }
    display_data = {
        "status": "GENERATED",
        "policy": (
            "Display formatting is derived from chart values at render time. "
            "Per-point formatted strings are not used as analysis inputs."
        ),
        "charts": [
            {
                "chart_id": chart["id"],
                "display": chart.get("display", {}),
                "conversions": chart.get("conversions", []),
            }
            for chart in analysis.get("charts", [])
        ],
        "verification": "NOT_VERIFIED",
    }
    _dump(analysis_root / "display_data.json", display_data)
    layers = []
    for case in experiment["cases"]:
        case_id = int(case["case_id"])
        source_case = source_case_map[case_id]
        source_arrays_path = source_root / source_case["arrays_path"]
        analysis_files = _file_records(
            output_root,
            [
                analysis_root / f"case_{case_id}" / "analysis_arrays.npz",
                analysis_root / f"case_{case_id}" / "analysis.json",
            ],
        )
        operations = [
            {
                "method": item.get("formula") or item.get("applicability") or item["id"],
                "outputs": [item["id"]],
                "unit": item.get("unit"),
                "source": item.get("source"),
            }
            for item in next(
                (
                    case_result.get("channels", [])
                    for case_result in analysis["cases"]
                    if int(case_result["case_id"]) == case_id
                ),
                [],
            )
        ]
        analysis_layer = make_analysis_data_layer(
            case_id,
            analysis_files,
            parent_layer_id=(
                f"pfc-headless:{source_contract['manifest_sha256']}:case_{case_id}"
            ),
            operations=operations,
            provenance=make_provenance(
                source="DERIVED",
                input_files=[
                    {
                        "path": str(source_root / "experiment.json"),
                        "sha256": source_contract["manifest"]["experiment"]["sha256"],
                        "size_bytes": source_contract["manifest"]["experiment"][
                            "size_bytes"
                        ],
                    },
                    {
                        "path": str(source_arrays_path),
                        "sha256": source_case["arrays_sha256"],
                        "size_bytes": source_arrays_path.stat().st_size,
                    },
                ],
                method="Formula-gated analysis over standardized arrays.",
                applicability="Only fields with complete declared inputs are derived.",
            ),
        )
        display_layer = make_display_data_layer(
            case_id,
            _file_records(
                output_root,
                [
                    analysis_root / "chart_specs.json",
                    analysis_root / "display_data.json",
                ],
            ),
            parent_layer_ids=[analysis_layer["layer_id"]],
            formatting={
                "method": "AUTO_SCIENTIFIC_OR_DECIMAL_DISPLAY_ONLY",
                "significant_digits": 4,
                "tooltip_digits": 8,
                "rules": (
                    "Display strings and unit scaling are metadata; chart values "
                    "retain the declared numerical transform and never feed analysis."
                ),
            },
        )
        layers.extend([analysis_layer, display_layer])
    manifest = {
        "status": "GENERATED",
        "layers": ["ANALYSIS_DATA", "DISPLAY_DATA"],
        "records": layers,
        "external_parent": {
            "owner": "pfc-headless",
            "contract": source_contract["contract"],
            "manifest_sha256": source_contract["manifest_sha256"],
            "read_only": True,
        },
        "policy": {
            "standardized_input_immutable": True,
            "raw_owned_by_pfc_headless": True,
            "derived_requires_formula_and_inputs": True,
            "display_never_used_as_analysis_input": True,
        },
        "verification": "NOT_VERIFIED",
    }
    _dump(analysis_root / "data_layers.json", manifest)
    return manifest


def _write_source_contract(
    output_root: Path,
    source_contract: dict[str, Any],
) -> None:
    _dump(
        output_root / "07_metadata" / "source_contract.json",
        {
            "status": "VERIFIED_READ_ONLY",
            "owner": "pfc-headless",
            "root": source_contract["root"],
            "contract": source_contract["contract"],
            "manifest_sha256": source_contract["manifest_sha256"],
            "experiment_id": source_contract["experiment"]["experiment_id"],
            "case_count": len(source_contract["cases"]),
            "cases": source_contract["cases"],
            "consumer_policy": {
                "read_only": True,
                "may_write_inside_contract": False,
            },
        },
    )


def _index_hash_matches(output_root: Path, path: Path) -> bool:
    index_path = output_root / "07_metadata" / "output_index.json"
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    relative = path.resolve().relative_to(output_root.resolve()).as_posix()
    entry = next(
        (item for item in index.get("files") or [] if item.get("path") == relative),
        None,
    )
    if entry is None:
        return True
    if entry.get("size_bytes") is not None and path.stat().st_size != int(entry["size_bytes"]):
        return False
    if entry.get("sha256"):
        digest = __import__("hashlib").sha256(path.read_bytes()).hexdigest()
        return digest == str(entry["sha256"]).removeprefix("sha256:")
    return True


def resume_pipeline(
    input_root: Path,
    output_root: Path,
    *,
    source_contract: dict[str, Any],
    experiment: dict[str, Any],
    title: str,
    rerender_figures: bool = False,
) -> dict[str, Any]:
    """Complete missing/invalid post-processing artifacts from existing analysis.

    Never reruns PFC, analysis or raw capture. Valid existing charts are reused
    byte-for-byte; only missing/blank/index-mismatched charts, a missing/broken
    composite figure, an incomplete report and the output index are rewritten.
    """
    input_root = input_root.resolve()
    output_root = output_root.resolve()
    analysis_root = output_root / "03_analysis"
    publication_root = output_root / "06_publication_figures"
    report_path = output_root / "report" / "experiment_report.md"
    analysis_path = analysis_root / "analysis.json"
    specs_path = analysis_root / "chart_specs.json"
    if not analysis_path.is_file() or not specs_path.is_file():
        raise FileNotFoundError(
            "RESUME_ANALYSIS_MISSING: 03_analysis/analysis.json and chart_specs.json are required"
        )
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    specs_payload = json.loads(specs_path.read_text(encoding="utf-8"))
    specs = specs_payload.get("charts") if isinstance(specs_payload, dict) else specs_payload
    if not isinstance(specs, list):
        raise ValueError("chart_specs.json must contain a list of chart specifications")
    spec_by_id = {str(item.get("id")): item for item in specs if isinstance(item, dict)}
    try:
        chart_decisions = json.loads(
            (analysis_root / "chart_decisions.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        chart_decisions = {}
    plan_path = publication_root / "figure_plan.json"
    plan: dict[str, Any] = {}
    if plan_path.is_file():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            plan = {}
    if not any(
        isinstance(figure, dict) and figure.get("panels")
        for figure in plan.get("figures") or []
    ):
        plan = write_publication_plan(
            analysis.get("charts") or [],
            plan_path,
            max_panels_per_figure=None,
        )
    selected_ids: list[str] = []
    for figure in plan.get("figures") or []:
        if not isinstance(figure, dict):
            continue
        for panel in figure.get("panels") or []:
            chart_id = panel.get("chart_id") if isinstance(panel, dict) else None
            if chart_id and str(chart_id) not in selected_ids:
                selected_ids.append(str(chart_id))
    if not selected_ids:
        selected_ids = [
            str(item.get("id")) for item in analysis.get("charts") or []
            if isinstance(item, dict) and item.get("id")
        ]
    rendered_dir = publication_root / "rendered"
    rendered_dir.mkdir(parents=True, exist_ok=True)
    source_manifest_sha = str(source_contract.get("manifest_sha256") or "")
    provenance = _load_figure_provenance(output_root)
    provenance_entries: dict[str, Any] = dict(
        (provenance or {}).get("charts") or {}
    )
    regenerated: list[str] = []
    reused: list[str] = []
    skipped: list[str] = []
    failures: dict[str, str] = {}
    selected_specs: list[dict[str, Any]] = []
    for chart_id in selected_ids:
        spec = spec_by_id.get(chart_id)
        if spec is None:
            skipped.append(chart_id)
            failures[chart_id] = "CHART_SPEC_MISSING"
            continue
        path = rendered_dir / (_chart_safe_name(chart_id) + ".svg")
        valid = path.is_file() and _chart_file_valid(path) and _index_hash_matches(output_root, path)
        if valid and provenance is not None:
            # A chart whose recorded spec/source/file digest no longer matches
            # was produced from another input or changed source; regenerate it.
            valid = _figure_provenance_matches(
                provenance_entries.get(chart_id),
                chart_id=chart_id,
                spec=spec,
                path=path,
                source_manifest_sha256=source_manifest_sha,
            )
        if rerender_figures or not valid:
            svg = None
            last_error = None
            for _attempt in range(2):
                try:
                    svg = render_chart_spec(spec)
                except OSError as exc:
                    last_error = str(exc)
                    svg = None
                    continue
                if svg is not None:
                    try:
                        rendered_dir.mkdir(parents=True, exist_ok=True)
                        path.write_text(svg, encoding="utf-8")
                    except OSError as exc:
                        last_error = str(exc)
                        svg = None
                        continue
                    break
                last_error = "CHART_UNRENDERABLE"
            if svg is None:
                skipped.append(chart_id)
                failures[chart_id] = last_error or "CHART_UNRENDERABLE"
                continue
            regenerated.append(chart_id)
        else:
            reused.append(chart_id)
        selected_specs.append(spec)
        provenance_entries[chart_id] = _figure_provenance_entry(
            chart_id, spec, path, source_manifest_sha
        )
    figure_path = publication_root / "figure_1.svg"
    composite_regenerated = False
    if rerender_figures or regenerated or not _chart_file_valid(figure_path):
        composed = compose_figure(selected_specs, figure_path)
        composite_regenerated = composed.get("status") == "GENERATED"
    report_regenerated = False
    required_chart_ids = [
        str(spec.get("id")) for spec in selected_specs if spec.get("id")
    ]
    if not _report_is_complete(
        report_path,
        output_root=output_root,
        required_chart_ids=required_chart_ids,
    ):
        try:
            index = json.loads(
                (output_root / "07_metadata" / "output_index.json").read_text(encoding="utf-8")
            )
            generated = (index.get("actual_generation") or {}).get("generated") or []
        except (OSError, json.JSONDecodeError):
            generated = []
        requested_scope = analysis.get("requested_metrics")
        if not requested_scope:
            scope_path = analysis_root / "requested_metrics.json"
            if scope_path.is_file():
                try:
                    requested_scope = json.loads(scope_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    requested_scope = None
        try:
            capabilities = json.loads(
                (output_root / "07_metadata" / "experiment_capabilities.json").read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, json.JSONDecodeError):
            capabilities = {}
        pipeline = {
            "status": "GENERATED",
            "verification": "NOT_VERIFIED",
            "title": title,
            "data_boundary": experiment.get("data_boundary", "UNKNOWN"),
            "source_contract": {
                **source_contract["contract"],
                "manifest_sha256": source_contract["manifest_sha256"],
            },
            "generated_utc": analysis.get("generated_utc", experiment.get("generated_utc")),
            "generated": generated,
            "rejected": chart_decisions.get("rejected", []),
            "capability_summary": capabilities.get("common", {}),
            "requested_scope": requested_scope,
            "rendered_chart_entries": [
                {"id": item.get("id"), "title": item.get("title")}
                for item in selected_specs
            ],
            "loading_parameters": _load_loading_parameters(input_root),
        }
        _report(output_root, pipeline)
        report_regenerated = True
    if provenance_entries:
        _write_figure_provenance(
            output_root, provenance_entries, source_manifest_sha
        )
    index = materialize_output_contract(
        output_root,
        title=title,
        data_boundary=experiment.get("data_boundary", "UNKNOWN"),
    )
    return {
        "status": "GENERATED",
        "verification": "NOT_VERIFIED",
        "resume": True,
        "title": title,
        "data_boundary": experiment.get("data_boundary", "UNKNOWN"),
        "source_contract": {
            **source_contract["contract"],
            "manifest_sha256": source_contract["manifest_sha256"],
        },
        "reused_charts": reused,
        "regenerated_charts": regenerated,
        "skipped_charts": skipped,
        "failed_charts": failures,
        "composite_regenerated": composite_regenerated,
        "report_regenerated": report_regenerated,
        "index_files": len(index.get("files") or []),
        "solve_submissions": 0,
    }


def run_pipeline(
    input_root: Path,
    output_root: Path,
    *,
    title: str | None = None,
    max_frames: int = 0,
    chart_overrides: dict[str, Any] | None = None,
    chart_selection: list[str] | None = None,
    plan_only: bool = False,
    analysis_scope: Any = None,
    measure: bool = False,
    warm: bool = False,
    resume: bool = False,
    rerender_figures: bool = False,
) -> dict[str, Any]:
    input_root = input_root.resolve()
    output_root = output_root.resolve()
    if (
        output_root == input_root
        or output_root in input_root.parents
        or input_root in output_root.parents
    ):
        raise ValueError(
            "Analysis output must be separate from the standardized input contract"
        )
    recorder = StageRecorder(warm=warm) if measure else None
    if recorder is not None:
        recorder.__enter__()
        recorder.begin("input_validation", [input_root / "delivery_manifest.json"])

    source_contract = verify_standard_contract(input_root)
    if recorder is not None:
        recorder.end([input_root / "experiment.json"], status="success")
    experiment = source_contract["experiment"]
    title = title or str(experiment["title"])
    if resume:
        return resume_pipeline(
            input_root,
            output_root,
            source_contract=source_contract,
            experiment=experiment,
            title=title,
            rerender_figures=bool(rerender_figures),
        )
    if not plan_only:
        materialize_output_contract(
            output_root,
            title=title,
            data_boundary=experiment.get("data_boundary", "UNKNOWN"),
        )
    analysis_root = output_root / "03_analysis"
    viewer_root = output_root / "04_viewer"
    chart_root = output_root / "05_charts"
    publication_root = output_root / "06_publication_figures"

    if recorder is not None:
        recorder.begin("analysis", [input_root])
    analysis = analyze_experiment(
        input_root,
        analysis_root,
        chart_overrides=chart_overrides,
        chart_selection=chart_selection,
    )
    if recorder is not None:
        recorder.end([analysis_root], status="success")
    if plan_only:
        decisions = json.loads(
            (analysis_root / "chart_decisions.json").read_text(encoding="utf-8")
        )
        plan = build_chart_plan(decisions)
        plan["source"] = {
            "root": str(input_root),
            "manifest_sha256": source_contract["manifest_sha256"],
            "experiment_id": experiment["experiment_id"],
        }
        plan_path = output_root / "01_chart_plan" / "chart_plan.json"
        _dump(plan_path, plan)
        if recorder is not None:
            recorder.__exit__(None, None, None)
        return {
            "status": plan["status"],
            "verification": "NOT_VERIFIED",
            "plan_path": str(plan_path),
            "plan": plan,
        }
    if recorder is not None:
        recorder.begin("data_layers", [analysis_root])

    requested_scope = None
    if analysis_scope is not None:
        requested_scope = compute_requested_scope(analysis, analysis_scope)
        analysis["requested_metrics"] = requested_scope
        # Rewrite the top-level analysis record so the approved scope is part
        # of the analysis artifact itself, not a side file only.
        _dump(analysis_root / "analysis.json", analysis)
        _dump(analysis_root / "requested_metrics.json", requested_scope)

    _write_source_contract(output_root, source_contract)
    data_layers = _write_data_layers(
        output_root,
        source_contract,
        experiment,
        analysis,
    )
    if recorder is not None:
        recorder.end([analysis_root / "data_layers.json"], status="success")
        recorder.begin("capabilities", [analysis_root])

    capabilities = inspect_experiment_capabilities(
        input_root,
        analysis_root,
    )
    if recorder is not None:
        recorder.end([output_root / "07_metadata"], status="success")
    supported_metrics = tuple(
        metric
        for metric, key in (
            ("displacement", "particle_displacement"),
            ("speed", "particle_speed"),
        )
        if capabilities.get("common", {}).get(key) == "SUPPORTED"
    )
    linkage = evaluate_linkage_decisions(
        contact_network=capabilities.get("common", {}).get(
            "contact_network", "NOT_CAPTURED"
        ),
        particle_metrics=supported_metrics,
    )
    if recorder is not None:
        recorder.begin("viewer_payload", [analysis_root])
    viewer_manifest = build_viewer(
        input_root,
        viewer_root / "scientific_viewer.html",
        analysis_root=analysis_root,
        max_frames=max_frames,
        title=title,
        linkage=linkage,
    )
    if recorder is not None:
        recorder.end([viewer_root], status="success")
    _dump(
        chart_root / "chart_specs.json",
        json.loads((analysis_root / "chart_specs.json").read_text(encoding="utf-8")),
    )
    if recorder is not None:
        recorder.begin("publication_plan", [analysis_root])
    figure_plan = write_publication_plan(
        analysis["charts"],
        publication_root / "figure_plan.json",
        # analysis["charts"] is already the user-confirmed selection; a panel
        # cap here would silently drop a chart the user asked to see.
        max_panels_per_figure=None,
    )
    if recorder is not None:
        recorder.end([publication_root], status="success")
    # Offline publication figures: no browser export step is required.  Missing
    # or unsupported panels stay absent and are listed by the renderer.
    rendered_figures: dict[str, Any] = {"status": "NOT_GENERATED", "rendered": []}
    provenance_entries: dict[str, Any] = {}
    try:
        spec_by_id = {str(item.get("id")): item for item in analysis.get("charts", [])}
        selected_ids: list[str] = []
        figures = figure_plan.get("figures") or []
        if figures:
            selected_ids = [
                str(panel.get("chart_id"))
                for panel in figures[0].get("panels", [])
                if panel.get("chart_id")
            ]
        rendered_dir = publication_root / "rendered"
        rendered_ids: list[str] = []
        for chart_id in selected_ids:
            spec = spec_by_id.get(chart_id)
            if spec is None:
                continue
            svg = render_chart_spec(spec)
            if svg is None:
                continue
            safe = "".join(
                character if character.isalnum() or character in {"-", "_"} else "_"
                for character in chart_id
            )
            rendered_dir.mkdir(parents=True, exist_ok=True)
            chart_path = rendered_dir / (safe + ".svg")
            chart_path.write_text(svg, encoding="utf-8")
            rendered_ids.append(chart_id)
            provenance_entries[chart_id] = _figure_provenance_entry(
                chart_id,
                spec,
                chart_path,
                source_contract["manifest_sha256"],
            )
        composed = compose_figure(
            [spec_by_id[chart_id] for chart_id in selected_ids if chart_id in spec_by_id],
            publication_root / "figure_1.svg",
        )
        rendered_figures = {
            **composed,
            "rendered_charts": rendered_ids,
            "composed_path": "06_publication_figures/figure_1.svg",
        }
    except Exception as exc:  # never fail the analysis because a figure could not render
        rendered_figures = {
            "status": "NOT_GENERATED",
            "error": str(exc),
            "rendered_charts": [],
        }
    finally:
        if provenance_entries:
            _write_figure_provenance(
                output_root,
                provenance_entries,
                source_contract["manifest_sha256"],
            )
    chart_decisions = json.loads(
        (analysis_root / "chart_decisions.json").read_text(encoding="utf-8")
    )
    # Physics-aware decision record: intent, coverage and redundancy are
    # auditable; charts themselves are still selected by the data gates.
    try:
        _source_cases = source_contract.get("cases", [])
        _default_case = next(iter(_source_cases), {}) if isinstance(_source_cases, list) else {}
        _ctx = infer_physics_context({
            "case_name": " ".join(str(_default_case.get(k, "")) for k in ("case_name", "name", "title", "label")),
            "run_id": str(experiment.get("title", "") or experiment.get("experiment_id", "")),
            "physics_context": _default_case.get("physics_context", {}),
        })
        _redundancy = redundancy_analysis(analysis.get("charts", []))
        _coverage = coverage_analysis(analysis.get("charts", []), _ctx)
        _dump(
            analysis_root / "chart_decision_record.json",
            {
                "status": "GENERATED",
                "case_id": _default_case.get("case_id"),
                "physics_context": _ctx,
                "data_inventory": list(capabilities.get("common", {}).keys()),
                "selected_charts": [c.get("chart_id") for c in analysis.get("charts", [])],
                "rejected_charts": [r.get("id") for r in chart_decisions.get("rejected", [])],
                "redundancy_analysis": _redundancy,
                "coverage_analysis": _coverage,
                "limitations": [
                    "Physics context is inferred from case name unless explicitly declared.",
                    "Coverage reflects chart intent only; all selected charts passed real-data gates."
                ],
            },
        )
    except Exception as _exc:  # never break the main pipeline for metadata
        _dump(analysis_root / "chart_decision_record.json",
              {"status": "NOT_GENERATED", "error": str(_exc)})
    output_contract = {
        "status": "GENERATED",
        "verification": "NOT_VERIFIED",
        "items": [
            {
                "id": "source_standardized_contract",
                "status": "VERIFIED_READ_ONLY",
                "path": source_contract["root"],
                "owner": "pfc-headless",
                "manifest_sha256": source_contract["manifest_sha256"],
            },
            {
                "id": "analysis_data",
                "status": "GENERATED",
                "path": "03_analysis/",
            },
            {
                "id": "offline_viewer",
                "status": "GENERATED",
                "path": "04_viewer/scientific_viewer.html",
                "verification": "NOT_VERIFIED",
            },
            {
                "id": "charts",
                "status": "GENERATED" if analysis["charts"] else "NOT_GENERATED",
                "path": "03_analysis/chart_specs.json",
                "rejected": chart_decisions.get("rejected", []),
            },
            {
                "id": "publication_figure_plan",
                "status": (
                    "GENERATED"
                    if figure_plan.get("figures")
                    else "NOT_GENERATED"
                ),
                "path": "06_publication_figures/figure_plan.json",
                "verification": "NOT_VERIFIED",
            },
            {
                "id": "publication_composed_svg",
                "status": (
                    "GENERATED"
                    if rendered_figures.get("status") == "GENERATED"
                    else "NOT_GENERATED"
                ),
                "path": (
                    "06_publication_figures/figure_1.svg"
                    if rendered_figures.get("status") == "GENERATED"
                    else None
                ),
                "renderer": rendered_figures.get("renderer"),
                "rendered_charts": rendered_figures.get("rendered_charts", []),
                "reason": (
                    None
                    if rendered_figures.get("status") == "GENERATED"
                    else rendered_figures.get("error")
                    or "No chart was renderable without a browser."
                ),
            },
            {
                "id": "publication_pdf",
                "status": "NOT_SUPPORTED",
                "reason": "Use a local vector converter on composed SVG; no PDF backend is bundled.",
            },
            {
                "id": "experiment_report",
                "status": "GENERATED",
                "path": "report/experiment_report.md",
                "verification": "NOT_VERIFIED",
            },
        ],
        "unverified": [
            "browser rendering and interaction",
            "PNG/SVG export",
            "test suite execution",
            "performance measurement",
        ],
    }
    _dump(output_root / "07_metadata" / "experiment_capabilities.json", capabilities)
    _dump(output_root / "07_metadata" / "output_contract.json", output_contract)
    _dump(
        output_root / "07_metadata" / "pipeline_manifest.json",
        {
            "status": "GENERATED",
            "verification": "NOT_VERIFIED",
            "source_contract": source_contract["contract"],
            "source_manifest_sha256": source_contract["manifest_sha256"],
            "experiment": experiment,
            "data_layers": data_layers,
            "capabilities": capabilities,
            "linkage": linkage,
            "viewer": viewer_manifest,
            "analysis_chart_count": len(analysis["charts"]),
            "figure_plan": figure_plan,
            "output_contract": output_contract,
        },
    )
    generated = [
        "03_analysis/analysis.json",
        "03_analysis/chart_specs.json",
        "03_analysis/chart_decisions.json",
        "03_analysis/chart_decision_record.json",
        "03_analysis/display_data.json",
        "03_analysis/data_layers.json",
        "04_viewer/scientific_viewer.html",
        "04_viewer/viewer/",
        "04_viewer/data/",
        "04_viewer/linkage_decisions.json",
        "04_viewer/viewer_manifest.json",
        "05_charts/chart_specs.json",
        "06_publication_figures/figure_plan.json",
        "07_metadata/source_contract.json",
        "07_metadata/experiment_capabilities.json",
        "07_metadata/output_contract.json",
        "07_metadata/output_index.json",
        "report/experiment_report.md",
    ]
    if requested_scope is not None:
        generated.append("03_analysis/requested_metrics.json")
    if rendered_figures.get("status") == "GENERATED":
        generated.extend([
            "06_publication_figures/figure_1.svg",
            "06_publication_figures/rendered/",
        ])
    pipeline = {
        "status": "GENERATED",
        "verification": "NOT_VERIFIED",
        "title": title,
        "data_boundary": experiment["data_boundary"],
        "source_contract": {
            **source_contract["contract"],
            "manifest_sha256": source_contract["manifest_sha256"],
        },
        "generated_utc": analysis.get(
            "generated_utc", experiment["generated_utc"]
        ),
        "generated": generated,
        "rejected": chart_decisions.get("rejected", []),
        "capability_summary": capabilities.get("common", {}),
        "requested_scope": requested_scope,
        "rendered_chart_entries": [
            {
                "id": str(spec_by_id[chart_id].get("id")),
                "title": spec_by_id[chart_id].get("title"),
            }
            for chart_id in (rendered_figures.get("rendered_charts") or [])
            if chart_id in spec_by_id
        ],
        "loading_parameters": _load_loading_parameters(input_root),
        "publication_figures": rendered_figures,
        "not_generated": (
            []
            if rendered_figures.get("status") == "GENERATED"
            else ["06_publication_figures/figure_1.svg (no renderable chart)"]
        )
        + ["publication PNG (requires Viewer browser capture)"],
    }
    _report(output_root, pipeline)
    if recorder is not None:
        recorder.begin("packaging", [output_root])

    materialize_output_contract(
        output_root,
        title=title,
        data_boundary=experiment["data_boundary"],
    )
    if recorder is not None:
        recorder.end([output_root], status="success")
        report = recorder.report(input_hash=source_contract["manifest_sha256"])
        write_stage_report(output_root / "07_metadata" / "stage_timings.json", report)
        recorder.__exit__(None, None, None)
        # Rebuild the index so stage_timings.json is itself hashed and listed.
        materialize_output_contract(
            output_root,
            title=title,
            data_boundary=experiment["data_boundary"],
        )
    return pipeline


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        required=True,
        help="Read-only standardized contract produced by pfc-headless.",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="New analysis-result directory; must be separate from --input.",
    )
    parser.add_argument("--title")
    parser.add_argument(
        "--max-frames",
        type=int,
        default=0,
        help="0 preserves every real frame; a positive value is disclosed as explicit sampling",
    )
    parser.add_argument(
        "--chart-overrides",
        help="Optional JSON object keyed by chart ID; overrides are validated against data structure.",
    )
    parser.add_argument(
        "--chart-selection",
        help=(
            "Optional JSON array (or {\"chart_ids\": [...]}) of user-confirmed chart IDs. "
            "Only these charts are rendered; the rest are recorded as NOT_SELECTED."
        ),
    )
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help=(
            "Analyze the delivery and write 01_chart_plan/chart_plan.json with the "
            "data-supported chart recommendations; render nothing."
        ),
    )
    parser.add_argument(
        "--analysis-scope",
        help=(
            "JSON analysis scope approved at P4, e.g. "
            '{"metrics":["peak_axial_stress","initial_axial_stiffness"],'
            '"plot_authorization":"stress-strain"}.'
        ),
    )
    parser.add_argument(
        "--measure",
        action="store_true",
        help="Record per-stage timing and dual-memory measurements in 07_metadata/stage_timings.json.",
    )
    parser.add_argument(
        "--resume-existing",
        action="store_true",
        help=(
            "Complete missing/invalid charts and report from an existing analysis "
            "output without rerunning PFC or analysis."
        ),
    )
    parser.add_argument(
        "--rerender-figures",
        action="store_true",
        help="With --resume-existing, re-render all selected figures and composite.",
    )
    parser.add_argument(
        "--warm",
        action="store_true",
        help="Label the measurement as a warm/cached run (cold by default).",
    )
    args = parser.parse_args()
    chart_overrides = (
        json.loads(Path(args.chart_overrides).read_text(encoding="utf-8"))
        if args.chart_overrides
        else None
    )
    chart_selection = None
    if args.chart_selection:
        payload = json.loads(
            Path(args.chart_selection).read_text(encoding="utf-8")
        )
        if isinstance(payload, dict):
            payload = payload.get("chart_ids") or []
        if not isinstance(payload, list):
            raise SystemExit("--chart-selection must be a JSON array of chart IDs")
        chart_selection = [str(item) for item in payload]
    analysis_scope = (
        json.loads(args.analysis_scope) if args.analysis_scope else None
    )
    result = run_pipeline(
        Path(args.input),
        Path(args.output),
        title=args.title,
        max_frames=args.max_frames,
        chart_overrides=chart_overrides,
        chart_selection=chart_selection,
        plan_only=bool(args.plan_only),
        analysis_scope=analysis_scope,
        measure=args.measure,
        warm=args.warm,
        resume=bool(args.resume_existing),
        rerender_figures=bool(args.rerender_figures),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
