from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

import _host  # noqa: E402
from pfc_plugin.workflow_integrity import (  # noqa: E402
    _key_path,
    _load_key,
    mark_key_rotation,
    sign_record,
    verify_record,
)


class WorkflowIntegrityRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.key_env = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
        self.previous = os.environ.get(self.key_env)
        os.environ[self.key_env] = str(Path(self.temp.name) / "state.key")

    def tearDown(self) -> None:
        if self.previous is None:
            os.environ.pop(self.key_env, None)
        else:
            os.environ[self.key_env] = self.previous
        self.temp.cleanup()

    def _workflow_dir(self) -> Path:
        directory = Path(self.temp.name) / "workflow"
        (directory / "workflows").mkdir(parents=True)
        return directory

    def test_untrusted_record_is_not_selected(self) -> None:
        directory = self._workflow_dir()
        bad = directory / "workflows" / "bad.json"
        bad.write_text(
            json.dumps({
                "project_id": "bad",
                "state": "PROJECT_READY",
                "record_version": 1,
                "integrity": {
                    "algorithm": "hmac-sha256-v1",
                    "digest": "0" * 64,
                },
            }),
            encoding="utf-8",
        )
        # Ambient discovery (bounded search / pointer) skips the untrusted dir,
        # while an explicitly addressed dir still exposes the record so the
        # loader can fail closed.
        self.assertFalse(_host._valid_workflow_dir(directory))
        self.assertEqual(_host.state_file(directory), bad)

    def test_verified_record_is_selected(self) -> None:
        directory = self._workflow_dir()
        record = sign_record({
            "project_id": "good",
            "state": "PROJECT_READY",
            "record_version": 1,
        })
        path = directory / "workflows" / "good.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        self.assertTrue(_host._valid_workflow_dir(directory))
        self.assertEqual(_host.state_file(directory), path)

    def test_project_pin_prefers_matching_workflow(self) -> None:
        root = Path(self.temp.name) / "workspace"
        for name, project in (("a", "project-a"), ("b", "project-b")):
            directory = root / name
            (directory / "workflows").mkdir(parents=True)
            record = sign_record({
                "project_id": project,
                "state": "PROJECT_READY",
                "record_version": 1,
            })
            (directory / "workflows" / (name + ".json")).write_text(
                json.dumps(record),
                encoding="utf-8",
            )
        self.assertEqual(
            _host._bounded_find(root, project_id="project-b"),
            (root / "b").resolve(),
        )
        self.assertIsNotNone(_host._bounded_find(root))

    def test_key_rotation_keeps_old_records_verifiable(self) -> None:
        record = sign_record({"project_id": "p", "state": "PROJECT_READY"})
        verify_record(record)
        # Simulate rotation: replace the key file with a new secret.  The old
        # key was stored in the keyring when it signed the record.
        _load_key()
        _key_path().write_bytes(os.urandom(32))
        mark_key_rotation()
        verify_record(record)
        fresh = sign_record({"project_id": "p", "state": "REPORT_READY"})
        self.assertNotEqual(
            fresh["integrity"]["digest"],
            record["integrity"]["digest"],
        )

    def test_legacy_record_without_key_id_survives_explicit_rotation(self) -> None:
        legacy = sign_record({"project_id": "p", "state": "DATA_READY"})
        legacy["integrity"].pop("key_id")  # record signed before key_id existed
        verify_record(legacy)
        _load_key()
        _key_path().write_bytes(os.urandom(32))
        mark_key_rotation()
        verify_record(legacy)

    def test_verification_does_not_create_a_missing_key(self) -> None:
        record = sign_record({"project_id": "p", "state": "PROJECT_READY"})
        _key_path().unlink()
        with self.assertRaises(ValueError) as raised:
            verify_record(record)
        self.assertIn("workflow integrity key is missing", str(raised.exception))
        self.assertFalse(_key_path().exists())


if __name__ == "__main__":
    unittest.main()
