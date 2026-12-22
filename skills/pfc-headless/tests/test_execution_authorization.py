from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
HEADLESS_SCRIPTS = ROOT / "skills" / "pfc-headless" / "scripts"
PLUGIN_SCRIPTS = ROOT / "scripts"
sys.path[:0] = [str(HEADLESS_SCRIPTS), str(PLUGIN_SCRIPTS)]

from issue_execution_credential import issue  # noqa: E402
from pfc_plugin.runtime import WorkflowStore  # noqa: E402
from pfc_plugin.workflow_integrity import sign_record  # noqa: E402
from pfc_headless.cli_authorization import (  # noqa: E402
    build_request_from_cli,
    load_credential_file,
)
from pfc_headless.execution_authorization import (  # noqa: E402
    execution_dispatch,
    verify_execution_authorization,
)


class ExecutionAuthorizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.model = self.project / "model.dat"
        self.parameters = self.project / "parameters.json"
        self.model.write_text("verified model\n", encoding="utf-8")
        self.parameters.write_text("{\"emod\": 1}\n", encoding="utf-8")
        self.ledger = self.root / "p1_decisions.json"
        self.run_config = {"case_id": 1, "run_id": "r1"}
        self.run_config_path = self.project / "run_config.json"
        self.run_config_path.write_text(
            json.dumps(self.run_config),
            encoding="utf-8",
        )
        self.state_dir = self.root / "workflow"
        import hashlib

        self.model_hash = "sha256:" + hashlib.sha256(self.model.read_bytes()).hexdigest()
        self.parameter_hash = "sha256:" + hashlib.sha256(self.parameters.read_bytes()).hexdigest()
        self.old_env = {
            name: os.environ.get(name)
            for name in (
                "PFC_WORKFLOW_INTEGRITY_KEY_FILE",
                "PFC_EXECUTION_BOUNDARY",
                "PFC_PROJECT_ROOTS",
            )
        }
        os.environ["PFC_WORKFLOW_INTEGRITY_KEY_FILE"] = str(self.root / "state.key")
        os.environ["PFC_EXECUTION_BOUNDARY"] = str(
            ROOT / "config" / "policies" / "execution_boundary.json"
        )
        os.environ["PFC_PROJECT_ROOTS"] = str(self.root)
        self.store = WorkflowStore(
            self.state_dir,
            project_id="p1",
            experiment_id="exp1",
            root=ROOT,
        )
        self.store.create()
        for name in ("research_question", "hypothesis", "evidence_requirements"):
            self.store.bind_object(object_type=name, object_ref=str(self.model))
        self.store.advance("RESEARCH_PLANNING")
        self.store.bind_object(
            object_type="calibration_plan",
            object_ref=str(self.model),
        )
        self.store.advance("CALIBRATION_READY")
        self.store.bind_object(object_type="model", object_ref=str(self.model))
        self.store.bind_object(
            object_type="parameter_set",
            object_ref=str(self.parameters),
        )
        self.store.bind_object(
            object_type="run_config",
            object_ref=str(self.run_config_path),
        )
        self.store.advance("SIMULATION_READY")
        self._write_ledger()

    def tearDown(self) -> None:
        for name, value in self.old_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.temp.cleanup()

    def _write_ledger(self, *, context_version: str = "cv5") -> None:
        from pfc_headless.execution_authorization import _canonical_hash

        expires = (
            datetime.now(timezone.utc) + timedelta(minutes=10)
        ).isoformat(timespec="seconds")
        self.ledger.write_text(
            json.dumps(sign_record({
                "project_id": "p1",
                "research_task": {
                    "research_task_id": "p1",
                    "context_version": context_version,
                    "decisions": [{
                        "decision_id": "dec-exec",
                        "topic": "P3.执行授权",
                        "decision_kind": "OPERATION_PERMIT",
                        "status": "CONFIRMED",
                        "user_response": {
                            "content": "授权执行",
                            "confirmed": True,
                            "source": "USER_INPUT",
                        },
                    }],
                    "authorizations": [{
                        "authorization_id": "auth-exec",
                        "decision_id": "dec-exec",
                        "research_task_id": "p1",
                        "operation": "pilot_run",
                        "target": "PFC3D run r1",
                        "scope": "project/p1/r1",
                        "model_version": "m1",
                        "parameter_version": "pv1",
                        "matrix_version": "mx1",
                        "assumption_version": "v1",
                        "context_version": "cv5",
                        "decision_kind": "operation_permit",
                        "project_id": "p1",
                        "project_path": str(self.project.resolve()),
                        "experiment_id": "exp1",
                        "model_ref": "model.dat",
                        "model_hash": self.model_hash,
                        "parameter_set_ref": "parameters.json",
                        "parameter_set_hash": self.parameter_hash,
                        "run_config_hash": _canonical_hash(self.run_config),
                        "nonce": "nonce-123",
                        "expires_utc": expires,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "revoked": False,
                    }],
                }
            }), ensure_ascii=False),
            encoding="utf-8",
        )
        self.store.bind_object(
            object_type="decision_ledger",
            object_ref=str(self.ledger),
        )

    def _credential(self) -> tuple[Path, dict]:
        output = self.root / "credential.json"
        issue(
            ledger_path=self.ledger,
            state_dir=self.state_dir,
            authorization_id="auth-exec",
            operation="run.execute",
            project_path=self.project,
            run_config=self.run_config,
            output=output,
        )
        return output, load_credential_file(output)

    def _args(self, credential: Path) -> SimpleNamespace:
        return SimpleNamespace(
            domain="run",
            command="execute",
            project=str(self.project),
            run_id="r1",
            instance_id="pfc3d_9001",
            authorization_credential=str(credential),
        )

    def _verify(self, credential: dict, *, model_version: str = "m1"):
        args = self._args(self.root / "credential.json")
        request = build_request_from_cli(args, credential)
        from pfc_headless.controlled_execution import request_hash

        return verify_execution_authorization(
            authorization_credential=credential,
            target_object_ref=request.model_ref or "",
            target_object_version=model_version,
            target_object_hash=request.model_hash or "",
            run_config=request.run_config,
            request_hash=request_hash(request.to_plain()),
            actor_context={
                "operation": request.operation,
                "project_id": request.project_id,
                "project_path": request.project_id,
                "experiment_id": request.experiment_id,
                "parameter_set_ref": request.parameter_set_ref,
                "parameter_set_version": request.parameter_set_version,
            },
            execution_mode="LIVE",
        )

    def test_signed_bound_credential_authorizes_formal_execution(self) -> None:
        credential_path, credential = self._credential()
        calls = []

        result = execution_dispatch(
            self._args(credential_path),
            lambda: calls.append("executed") or {"status": "PASS"},
        )

        self.assertEqual(result["status"], "PASS")
        self.assertEqual(calls, ["executed"])

    def test_unsigned_credential_fails_closed(self) -> None:
        credential_path, credential = self._credential()
        credential.pop("integrity")
        result = self._verify(credential)
        self.assertFalse(result.authorized)
        self.assertIn("EXECUTION_CREDENTIAL_UNTRUSTED", result.reason_codes)

    def test_model_version_drift_is_rejected(self) -> None:
        _, credential = self._credential()
        result = self._verify(credential, model_version="m2")
        self.assertFalse(result.authorized)
        self.assertIn("EXECUTION_MODEL_VERSION_MISMATCH", result.reason_codes)

    def test_context_version_drift_is_rejected_from_current_ledger(self) -> None:
        _, credential = self._credential()
        self._write_ledger(context_version="cv6")
        result = self._verify(credential)
        self.assertFalse(result.authorized)
        self.assertIn("EXECUTION_CONTEXT_VERSION_STALE", result.reason_codes)

    def test_model_file_change_invalidates_existing_credential(self) -> None:
        _, credential = self._credential()
        self.model.write_text("changed model\n", encoding="utf-8")
        result = self._verify(credential)
        self.assertFalse(result.authorized)
        self.assertIn("EXECUTION_MODEL_FILE_HASH_STALE", result.reason_codes)


if __name__ == "__main__":
    unittest.main()
