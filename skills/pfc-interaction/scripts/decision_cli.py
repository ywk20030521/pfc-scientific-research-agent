#!/usr/bin/env python3
"""Create and answer signed IT decisions in the standard decision ledger."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.decision_ledger import DecisionLedgerError, DecisionLedgerStore  # noqa: E402


def _print(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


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

    answer = commands.add_parser("answer")
    answer.add_argument("--interaction-id", required=True)
    answer.add_argument("--response", required=True)
    answer.add_argument(
        "--decision-status",
        choices=["CONFIRMED", "REJECTED", "DEFERRED"],
        default="CONFIRMED",
    )
    answer.add_argument("--channel", default="native_chat")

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
            )
        elif args.command == "answer":
            result = store.answer(
                interaction_id=args.interaction_id,
                response=args.response,
                decision_status=args.decision_status,
                channel=args.channel,
                source="USER_INPUT",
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
