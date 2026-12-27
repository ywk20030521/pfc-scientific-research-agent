#!/usr/bin/env python3
"""Build the final delivery index (HL delivery root + SV analysis + P4 artifacts).

This is the packaging step that makes ``final_delivery/delivery_manifest.json``
exist before REPORT_READY.  It indexes references and records missing items as
NOT_CAPTURED; it never copies or fabricates data.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

from pfc_headless.final_delivery import build_final_delivery  # noqa: E402
from pfc_headless.project import Project  # noqa: E402
from pfc_headless.retention import plan_experiment_cleanup  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow-dir", required=True)
    parser.add_argument("--project-dir")
    parser.add_argument("--hl-delivery-root")
    parser.add_argument("--sv-analysis-root")
    parser.add_argument("--task-id", default="")
    parser.add_argument(
        "--resource-disposition",
        help=(
            "JSON record describing the disposal of this experiment's "
            "instances/bindings (STOPPED/RELEASED/RETAINED/...); indexed into "
            "the final delivery manifest."
        ),
    )
    parser.add_argument("--cleanup", action="store_true",
                        help="After indexing, remove raw capture and runtime residue "
                             "for validated Runs")
    parser.add_argument("--drop-model-save", action="store_true")
    parser.add_argument("--retire-unfinalized", action="store_true")
    args = parser.parse_args()
    resource_disposition = None
    resource_record = None
    if args.resource_disposition:
        record_path = Path(args.resource_disposition).expanduser().resolve()
        payload = json.loads(record_path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict):
            raise SystemExit("RESOURCE_DISPOSITION_INVALID")
        if isinstance(payload.get("resource_disposition"), dict):
            resource_disposition = payload["resource_disposition"]
        else:
            resource_disposition = payload
        resource_record = str(record_path)
    manifest = build_final_delivery(
        workflow_dir=Path(args.workflow_dir),
        project_dir=Path(args.project_dir) if args.project_dir else None,
        hl_delivery_root=(
            Path(args.hl_delivery_root) if args.hl_delivery_root else None
        ),
        sv_analysis_root=(
            Path(args.sv_analysis_root) if args.sv_analysis_root else None
        ),
        task_id=args.task_id,
        resource_disposition=resource_disposition,
        resource_record=resource_record,
    )
    result = {"manifest": manifest}
    if args.cleanup:
        if not args.project_dir:
            result["retention"] = {
                "status": "SKIPPED",
                "reason": "cleanup requires --project-dir",
            }
        else:
            result["retention"] = plan_experiment_cleanup(
                Project.open(Path(args.project_dir)),
                apply=True,
                retire_unfinalized=args.retire_unfinalized,
                drop_model_save=args.drop_model_save,
            )
    payload = {
        "status": "PASS",
        "manifest": str(
            Path(args.workflow_dir) / "final_delivery" / "delivery_manifest.json"
        ),
        "completeness": manifest.get("completeness"),
        "gaps": manifest.get("gaps", []),
        "captured_count": len(manifest.get("captured", [])),
    }
    if "retention" in result:
        payload["retention"] = result["retention"]
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
