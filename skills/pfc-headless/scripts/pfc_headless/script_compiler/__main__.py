"""Offline CLI for HL ExecutionPlan building and verification (never starts PFC)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .planner import build_execution_plan, load_execution_plan, write_execution_plan
from .presets import build_preset


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HL script_bundle ExecutionPlan offline planner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_preset = sub.add_parser("preset")
    p_preset.add_argument("--name", required=True)
    p_preset.add_argument("--overrides", default="{}")
    p_preset.add_argument("--out-dir", required=True)

    p_plan = sub.add_parser("plan")
    p_plan.add_argument("--program_spec-file", required=True)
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
        program_spec = json.loads(Path(args.spec_file).read_text(encoding="utf-8"))
        manual_docs = (
            json.loads(Path(args.manual_file).read_text(encoding="utf-8"))
            if args.manual_file else None
        )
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
