"""Offline CLI for HL ExecutionPlan building and verification (never starts PFC)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .planner import build_execution_plan, load_execution_plan, write_execution_plan
from .presets import build_preset


def _resolve_spec_file(parser: argparse.ArgumentParser, args: argparse.Namespace) -> str:
    spec_file = args.spec_file
    program_spec_file = args.program_spec_file
    if spec_file and program_spec_file:
        if Path(spec_file).resolve() != Path(program_spec_file).resolve():
            parser.error("--spec-file and --program_spec-file conflict; pass only one")
        return spec_file
    if not spec_file and not program_spec_file:
        parser.error("one of --spec-file or --program_spec-file is required")
    return spec_file or program_spec_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HL script_bundle ExecutionPlan offline planner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_preset = sub.add_parser("preset")
    p_preset.add_argument("--name", required=True)
    p_preset.add_argument("--overrides", default="{}")
    p_preset.add_argument("--out-dir", required=True)

    p_plan = sub.add_parser("plan")
    p_plan.add_argument("--spec-file", dest="spec_file")
    p_plan.add_argument(
        "--program_spec-file",
        dest="program_spec_file",
        help="Alias of --spec-file (kept for backward compatibility).",
    )
    p_plan.add_argument("--manual-file")
    p_plan.add_argument("--out-dir", required=True)

    p_verify = sub.add_parser("verify-plan")
    p_verify.add_argument("--plan", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "preset":
        overrides = json.loads(args.overrides)
        program_spec = build_preset(args.name, **overrides)
        plan = build_execution_plan(program_spec)
        paths = write_execution_plan(plan, args.out_dir)
        print(json.dumps({
            "status": "PASS", "plan_hash": plan["plan_hash"],
            "experiment_type": program_spec["experiment_type"],
            "preflight": plan["preflight"]["status"], "files": paths,
        }, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "plan":
        spec_file = _resolve_spec_file(parser, args)
        try:
            program_spec = json.loads(Path(spec_file).read_text(encoding="utf-8"))
            manual_docs = (
                json.loads(Path(args.manual_file).read_text(encoding="utf-8"))
                if args.manual_file else None
            )
        except (OSError, json.JSONDecodeError) as exc:
            parser.error(f"cannot read input JSON: {exc}")
        if not isinstance(program_spec, dict):
            parser.error("--spec-file must contain a JSON object")
        plan = build_execution_plan(program_spec, manual_docs=manual_docs)
        paths = write_execution_plan(plan, args.out_dir)
        print(json.dumps({
            "status": "PASS", "plan_hash": plan["plan_hash"],
            "preflight": plan["preflight"]["status"], "files": paths,
        }, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "verify-plan":
        plan = load_execution_plan(args.plan)
        print(json.dumps({
            "status": "PASS", "plan_hash": plan["plan_hash"],
            "preflight": plan["preflight"]["status"], "recompiled": False,
        }, ensure_ascii=False))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
