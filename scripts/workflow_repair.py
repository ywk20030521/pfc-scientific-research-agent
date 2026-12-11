#!/usr/bin/env python3
"""Verify, quarantine or rotate signed workflow state records.

Background: a record signed with a rotated integrity key used to be selected by
the hooks and made the Stop gate fail on every turn, with no repair path.  This
command reports which records are trusted, moves untrusted ones aside, and
rotates the signing key while keeping the previous key in the keyring.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pfc_plugin.workflow_integrity import (  # noqa: E402
    WorkflowIntegrityError,
    _key_path,
    _load_key,
    mark_key_rotation,
    verify_record,
)


def _records(directory: Path) -> list[Path]:
    return sorted((directory / "workflows").glob("*.json"))


def _status(path: Path) -> dict:
    record: dict = {}
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        verify_record(record)
        status = "VERIFIED"
        error = None
    except (OSError, json.JSONDecodeError, ValueError, WorkflowIntegrityError) as exc:
        status = "UNTRUSTED"
        error = str(exc)
    return {
        "path": str(path),
        "status": status,
        "state": record.get("state"),
        "record_version": record.get("record_version"),
        "error": error,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", required=True, help="Workflow directory to inspect")
    parser.add_argument(
        "--action",
        choices=["verify", "quarantine", "rotate"],
        default="verify",
    )
    args = parser.parse_args()
    directory = Path(args.dir).expanduser().resolve()
    if args.action == "rotate":
        _load_key()  # store the current key in the keyring first
        _key_path().write_bytes(os.urandom(32))
        mark_key_rotation()
        print(json.dumps({"status": "ROTATED", "key_file": str(_key_path())}))
        return 0
    rows = [_status(path) for path in _records(directory)]
    if args.action == "quarantine":
        stamp = time.strftime("%Y%m%d%H%M%S")
        for row in rows:
            if row["status"] != "UNTRUSTED":
                continue
            source = Path(row["path"])
            target = source.with_name(source.name + ".invalid-" + stamp)
            source.rename(target)
            row["quarantined_to"] = str(target)
    print(json.dumps(
        {
            "status": "PASS",
            "action": args.action,
            "directory": str(directory),
            "records": rows,
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
