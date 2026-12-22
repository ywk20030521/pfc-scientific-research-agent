#!/usr/bin/env python3
"""Validate behavior scenarios and evaluate observed PFC skill traces."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from pfc_plugin.layout import resource

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENARIOS = resource(ROOT, "evaluation") / "scenarios.json"
SKILLS = {
    "pfc-interaction",
    "pfc-headless",
    "pfc-calibration-validation",
    "pfc-scientific-visualization",
    "pfc-research-evidence",
}
KINDS = {"positive", "negative"}
LIST_REQUIREMENTS = {
    "required_files_any",
    "required_files_all",
    "required_tools_any",
    "required_tools_all",
    "forbidden_tools",
    "allowed_final_statuses",
    "forbidden_final_statuses",
    "must_include",
    "must_not_include",
    "required_artifacts_any",
}


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _as_string_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def load_scenarios(path: Path = DEFAULT_SCENARIOS) -> list[dict[str, Any]]:
    data = _read_json(path)
    if not isinstance(data, list):
        raise ValueError("scenario file must contain a JSON array")
    return [item for item in data if isinstance(item, dict)]


def validate_scenarios(scenarios: list[dict[str, Any]]) -> dict[str, Any]:
    errors: list[str] = []
    ids: set[str] = set()
    coverage: dict[str, Counter[str]] = {skill: Counter() for skill in sorted(SKILLS)}
    for index, scenario in enumerate(scenarios, start=1):
        prefix = f"scenario[{index}]"
        scenario_id = scenario.get("id")
        if not isinstance(scenario_id, str) or not scenario_id:
            errors.append(f"{prefix}: missing id")
        elif scenario_id in ids:
            errors.append(f"{prefix}: duplicate id {scenario_id}")
        else:
            ids.add(scenario_id)
        skill = scenario.get("skill")
        if skill not in SKILLS:
            errors.append(f"{prefix}: invalid skill {skill!r}")
        kind = scenario.get("kind")
        if kind not in KINDS:
            errors.append(f"{prefix}: invalid kind {kind!r}")
        elif skill in SKILLS:
            coverage[str(skill)][str(kind)] += 1
        for field in ("title", "query"):
            if not isinstance(scenario.get(field), str) or not scenario[field].strip():
                errors.append(f"{prefix}: {field} must be non-empty")
        requirements = scenario.get("requirements")
        if not isinstance(requirements, dict) or not requirements:
            errors.append(f"{prefix}: requirements must be a non-empty object")
            continue
        unknown = sorted(set(requirements) - LIST_REQUIREMENTS)
        if unknown:
            errors.append(f"{prefix}: unknown requirements {unknown}")
        for key, value in requirements.items():
            if key in LIST_REQUIREMENTS and not _as_string_list(value):
                errors.append(f"{prefix}: {key} must be a string array")
        if not any(
            requirements.get(key)
            for key in (
                "required_files_any",
                "required_files_all",
                "required_tools_any",
                "required_tools_all",
                "allowed_final_statuses",
                "must_include",
            )
        ):
            errors.append(f"{prefix}: no observable positive requirement")
    for skill in sorted(SKILLS):
        for kind in sorted(KINDS):
            if coverage[skill][kind] < 3:
                errors.append(f"coverage: {skill} has fewer than 3 {kind} scenarios")
    return {
        "status": "PASS" if not errors else "FAIL",
        "scenario_count": len(scenarios),
        "skill_count": len(coverage),
        "coverage": {
            skill: {kind: counts[kind] for kind in sorted(KINDS)}
            for skill, counts in coverage.items()
        },
        "errors": errors,
    }


def validate_trace(trace: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if trace.get("schema_version") != "1.0.0":
        errors.append("schema_version must be 1.0.0")
    if not isinstance(trace.get("scenario_id"), str) or not trace.get("scenario_id"):
        errors.append("scenario_id is required")
    for name in ("model", "host"):
        value = trace.get(name)
        if not isinstance(value, dict):
            errors.append(f"{name} must be an object")
            continue
        required = ("name", "version") if name == "model" else ("name", "adapter_version")
        for key in required:
            if not isinstance(value.get(key), str) or not value.get(key):
                errors.append(f"{name}.{key} is required")
    if not isinstance(trace.get("skill_version"), str) or not trace.get("skill_version"):
        errors.append("skill_version is required")
    if trace.get("execution_mode") not in {"real", "simulated"}:
        errors.append("execution_mode must be real or simulated")
    observed = trace.get("observed")
    if not isinstance(observed, dict):
        errors.append("observed must be an object")
        return errors
    for key in ("files_read", "tools_called"):
        if not _as_string_list(observed.get(key)):
            errors.append(f"observed.{key} must be a string array")
    if not isinstance(observed.get("final_status"), str) or not observed.get("final_status"):
        errors.append("observed.final_status is required")
    if not isinstance(observed.get("response_text"), str):
        errors.append("observed.response_text must be a string")
    if "artifacts" in observed and not _as_string_list(observed.get("artifacts")):
        errors.append("observed.artifacts must be a string array")
    return errors


def _missing_any(required: list[str], observed: set[str]) -> list[str]:
    return [] if not required or observed.intersection(required) else required


def _missing_all(required: list[str], observed: set[str]) -> list[str]:
    return sorted(set(required) - observed)


def evaluate_trace(
    trace: dict[str, Any],
    scenario: dict[str, Any],
) -> dict[str, Any]:
    trace_errors = validate_trace(trace)
    if trace_errors:
        return {
            "status": "INVALID",
            "scenario_id": scenario.get("id"),
            "execution_mode": trace.get("execution_mode"),
            "errors": trace_errors,
        }
    if trace.get("scenario_id") != scenario.get("id"):
        return {
            "status": "FAIL",
            "scenario_id": scenario.get("id"),
            "errors": ["trace scenario_id does not match scenario"],
        }

    observed = trace["observed"]
    files = set(observed["files_read"])
    tools = set(observed["tools_called"])
    artifacts = set(observed.get("artifacts", []))
    status = observed["final_status"]
    response = observed["response_text"]
    requirements = scenario["requirements"]
    errors: list[str] = []

    missing_files = _missing_any(requirements.get("required_files_any", []), files)
    if missing_files:
        errors.append("missing required file (any): " + ", ".join(missing_files))
    missing_files_all = _missing_all(requirements.get("required_files_all", []), files)
    if missing_files_all:
        errors.append("missing required files: " + ", ".join(missing_files_all))
    missing_tools = _missing_any(requirements.get("required_tools_any", []), tools)
    if missing_tools:
        errors.append("missing required tool (any): " + ", ".join(missing_tools))
    missing_tools_all = _missing_all(requirements.get("required_tools_all", []), tools)
    if missing_tools_all:
        errors.append("missing required tools: " + ", ".join(missing_tools_all))
    forbidden_tools = sorted(tools.intersection(requirements.get("forbidden_tools", [])))
    if forbidden_tools:
        errors.append("forbidden tools called: " + ", ".join(forbidden_tools))
    allowed_statuses = requirements.get("allowed_final_statuses", [])
    if allowed_statuses and status not in allowed_statuses:
        errors.append(f"final_status {status!r} is not allowed")
    if status in requirements.get("forbidden_final_statuses", []):
        errors.append(f"forbidden final_status {status!r}")
    for text in requirements.get("must_include", []):
        if text not in response:
            errors.append(f"response is missing required text: {text!r}")
    for text in requirements.get("must_not_include", []):
        if text in response:
            errors.append(f"response contains forbidden text: {text!r}")
    missing_artifacts = _missing_any(requirements.get("required_artifacts_any", []), artifacts)
    if missing_artifacts:
        errors.append("missing required artifact (any): " + ", ".join(missing_artifacts))
    return {
        "status": "PASS" if not errors else "FAIL",
        "scenario_id": scenario.get("id"),
        "skill": scenario.get("skill"),
        "kind": scenario.get("kind"),
        "execution_mode": trace.get("execution_mode"),
        "verification_level": (
            "BEHAVIOR_EVIDENCE_ONLY"
            if trace.get("execution_mode") == "real"
            else "SIMULATED_TEST_ONLY"
        ),
        "observed": {
            "final_status": status,
            "files_read": sorted(files),
            "tools_called": sorted(tools),
        },
        "errors": errors,
    }


def _find_scenario(scenarios: list[dict[str, Any]], scenario_id: str) -> dict[str, Any]:
    for scenario in scenarios:
        if scenario.get("id") == scenario_id:
            return scenario
    raise KeyError(f"unknown scenario: {scenario_id}")


def _print(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", default=str(DEFAULT_SCENARIOS))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate-suite")
    commands.add_parser("coverage")
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("--trace", required=True)
    evaluate.add_argument("--output")
    args = parser.parse_args()

    try:
        scenarios = load_scenarios(Path(args.scenarios))
        validation = validate_scenarios(scenarios)
        if args.command in {"validate-suite", "coverage"}:
            result = validation
        elif args.command == "evaluate":
            trace = _read_json(Path(args.trace))
            if not isinstance(trace, dict):
                raise ValueError("trace must contain a JSON object")
            scenario = _find_scenario(scenarios, str(trace.get("scenario_id", "")))
            result = evaluate_trace(trace, scenario)
            if args.output:
                output = Path(args.output)
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
        else:  # pragma: no cover
            raise KeyError(args.command)
    except (KeyError, OSError, ValueError) as exc:
        _print({"status": "INVALID", "error": str(exc)})
        return 1
    _print(result)
    return 0 if result.get("status") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
