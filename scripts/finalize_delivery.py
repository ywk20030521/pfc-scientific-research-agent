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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow-dir", required=True)
    parser.add_argument("--project-dir")
    parser.add_argument("--hl-delivery-root")
    parser.add_argument("--sv-analysis-root")
    parser.add_argument("--task-id", default="")
    args = parser.parse_args()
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
    )
    print(json.dumps(
        {
            "status": "PASS",
            "manifest": str(
                Path(args.workflow_dir) / "final_delivery" / "delivery_manifest.json"
            ),
            "completeness": manifest.get("completeness"),
            "gaps": manifest.get("gaps", []),
            "captured_count": len(manifest.get("captured", [])),
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
