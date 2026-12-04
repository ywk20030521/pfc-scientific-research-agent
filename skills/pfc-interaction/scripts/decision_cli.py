#!/usr/bin/env python3
"""Create and answer signed IT decisions in the standard decision ledger."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.decision_ledger import (  # noqa: E402
    DECISION_KINDS,
    DecisionLedgerError,
    DecisionLedgerStore,
)


def _print(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=True, indent=2, allow_nan=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--project-id", required=True)
    commands = parser.add_subparsers(dest="command", required=True)

    propose = commands.add_parser("propose")
    propose.add_argument("--interaction-id")
    propose.add_argument("--topic", required=True)
    propose.add_argument("--question", required=True)
    propose.add_argument("--option", action="append", default=[])
    propose.add_argument("--recommendation")
    propose.add_argument(
        "--decision-kind",
        choices=sorted(DECISION_KINDS),
        default="SCIENTIFIC_APPROVAL",
    )
    propose.add_argument("--supersedes")

    answer = commands.add_parser("answer")
    answer.add_argument("--interaction-id", required=True)
    answer.add_argument("--response", required=True)
    answer.add_argument(
        "--decision-status",
        choices=["CONFIRMED", "REJECTED", "DEFERRED"],
        default="CONFIRMED",
    )
    answer.add_argument("--channel", default="native_chat")

    authorize = commands.add_parser("authorize")
    authorize.add_argument("--interaction-id", required=True)
    authorize.add_argument("--operation", required=True)
    authorize.add_argument("--target", required=True)
    authorize.add_argument("--scope", required=True)
    authorize.add_argument("--project-id", required=True)
    authorize.add_argument("--project-path", required=True)
    authorize.add_argument("--experiment-id", required=True)
    authorize.add_argument("--model-ref", required=True)
    authorize.add_argument("--model-hash", required=True)
    authorize.add_argument("--parameter-set-ref", required=True)
    authorize.add_argument("--parameter-set-hash", required=True)
    authorize.add_argument("--run-config-hash", required=True)
    authorize.add_argument("--model-version", default="v1")
    authorize.add_argument("--parameter-version", default="v1")
    authorize.add_argument("--matrix-version", default="v1")
    authorize.add_argument("--assumption-version", default="v1")
    authorize.add_argument("--context-version", default="")
    authorize.add_argument("--expires-in-seconds", type=int, default=900)

    commands.add_parser("status")
    commands.add_parser("migrate")
    args = parser.parse_args()

    try:
        store = DecisionLedgerStore(args.state_dir, args.project_id)
        if args.command == "propose":
            result = store.propose(
                topic=args.topic,
                question=args.question,
                options=args.option,
                recommendation=args.recommendation,
                interaction_id=args.interaction_id,
                decision_kind=args.decision_kind,
                supersedes=args.supersedes,
            )
        elif args.command == "answer":
            result = store.answer(
                interaction_id=args.interaction_id,
                response=args.response,
                decision_status=args.decision_status,
                channel=args.channel,
                source="USER_INPUT",
            )
        elif args.command == "authorize":
            result = store.authorize(
                interaction_id=args.interaction_id,
                operation=args.operation,
                target=args.target,
                scope=args.scope,
                project_id=args.project_id,
                project_path=args.project_path,
                experiment_id=args.experiment_id,
                model_ref=args.model_ref,
                model_hash=args.model_hash,
                parameter_set_ref=args.parameter_set_ref,
                parameter_set_hash=args.parameter_set_hash,
                run_config_hash=args.run_config_hash,
                model_version=args.model_version,
                parameter_version=args.parameter_version,
                matrix_version=args.matrix_version,
                assumption_version=args.assumption_version,
                context_version=args.context_version,
                expires_in_seconds=args.expires_in_seconds,
            )
        elif args.command == "status":
            result = store.status()
        elif args.command == "migrate":
            result = store.migrate()
        else:  # pragma: no cover
            raise DecisionLedgerError("UNKNOWN_COMMAND")
    except (DecisionLedgerError, OSError, ValueError) as exc:
        _print({"status": "FAIL", "error": str(exc)})
        return 1
    _print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
