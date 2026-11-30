#!/usr/bin/env python3
"""CLI for the plugin's executable workflow state machine."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pfc_plugin.runtime import WorkflowStore


def _store(args: argparse.Namespace) -> WorkflowStore:
    return WorkflowStore(
        args.state_dir,
        project_id=args.project_id,
        experiment_id=args.experiment_id,
    )


def _print(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--experiment-id")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create")
    commands.add_parser("status")
    bind = commands.add_parser("bind")
    bind.add_argument("--object-type", required=True)
    bind.add_argument("--object-ref", required=True)
    bind.add_argument("--version")
    bind.add_argument("--content-hash")
    bind.add_argument("--status")
    assertion = commands.add_parser("assert")
    assertion.add_argument("--name", required=True)
    assertion.add_argument("--value", required=True)
    assertion.add_argument("--evidence", help="JSON file: {report_ref, sha256}")
    assertion.add_argument("--issued-by", default="cli")
    advance = commands.add_parser("advance")
    advance.add_argument("--target", required=True)
    args = parser.parse_args()

    try:
        store = _store(args)
        if args.command == "create":
            result = store.create()
        elif args.command == "status":
            result = store.status()
        elif args.command == "bind":
            result = store.bind_object(
                object_type=args.object_type,
                object_ref=args.object_ref,
                version=args.version,
                content_hash=args.content_hash,
                status=args.status,
            )
        elif args.command == "assert":
            if getattr(args, "evidence", None):
                evidence = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
                result = store.set_verified_assertion(
                    args.name,
                    args.value,
                    evidence=evidence,
                    issued_by=args.issued_by,
                )
            else:
                result = store.set_assertion(args.name, args.value)
        elif args.command == "advance":
            result = store.advance(args.target)
        else:  # pragma: no cover
            raise ValueError(args.command)
    except (KeyError, OSError, ValueError) as exc:
        _print({"status": "FAIL", "error": str(exc)})
        return 1
    _print({"status": "PASS", "workflow": result})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
