from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "pfc-headless" / "scripts"))

from pfc_plugin.execution_guard import workflow_snapshot_reasons  # noqa: E402
from pfc_plugin.runtime import WorkflowStore, canonical_hash, file_sha256  # noqa: E402
from pfc_plugin.workflow_integrity import sign_record  # noqa: E402
from pfc_headless.execution_authorization import (  # noqa: E402
    verify_execution_authorization,
)


def _load_module():
    path = ROOT / "scripts" / "issue_execution_credential.py"
    spec = importlib.util.spec_from_file_location("issue_execution_credential_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class ExecutionCredentialGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key_temp = tempfile.TemporaryDirectory()
        self.env_key = "PFC_WORKFLOW_INTEGRITY_KEY_FILE"
        self.previous_key = os.environ.get(self.env_key)
        os.environ[self.env_key] = str(Path(self.key_temp.name) / "state.key")
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.state_dir = root / "workflow"
        self.project = root / "project"
        self.project.mkdir()
        self.model = self.project / "model.dat"
        self.model.write_text("model", encoding="utf-8")
        self.parameters = self.project / "parameters.json"
        self.parameters.write_text('{"mu": 0.5}', encoding="utf-8")
        self.run_config_data = {"run_id": "r1", "cycles": 600}
        self.run_config = self.project / "run_config.json"
        self.run_config.write_text(
            json.dumps(self.run_config_data),
            encoding="utf-8",
        )
        self.store = WorkflowStore(
            self.state_dir,
            project_id="p1",
            experiment_id="exp1",
            root=ROOT,
        )
        self.store.create()
        self.module = _load_module()
        self.ledger_path = self.state_dir / "state" / "decision_ledger.json"
        self.output = self.state_dir / "credentials" / "run.json"

    def tearDown(self) -> None:
        if self.previous_key is None:
            os.environ.pop(self.env_key, None)
        else:
            os.environ[self.env_key] = self.previous_key
        self.temp.cleanup()
        self.key_temp.cleanup()

    def _reach_simulation_ready(self) -> None:
        for name in ("research_question", "hypothesis", "evidence_requirements"):
            self.store.bind_object(object_type=name, object_ref=str(self.model))
        self.store.advance("RESEARCH_PLANNING")
        self.store.bind_object(object_type="calibration_plan", object_ref=str(self.model))
        self.store.advance("CALIBRATION_READY")
        self.store.bind_object(object_type="model", object_ref=str(self.model))
        self.store.bind_object(object_type="parameter_set", object_ref=str(self.parameters))
        self.store.bind_object(object_type="run_config", object_ref=str(self.run_config))
        self.store.advance("SIMULATION_READY")

    def _write_signed_ledger(self, project_path: str | None = None) -> None:
        now = datetime.now(timezone.utc)
        run_config_hash = self.module._canonical_hash(self.run_config_data)
        ledger = {
            "schema_version": "1.1.0",
            "project_id": "p1",
            "research_task": {
                "research_task_id": "p1",
                "context_version": "cv1",
                "decisions": [{
                    "decision_id": "d1",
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
                    "authorization_id": "a1",
                    "decision_id": "d1",
                    "decision_kind": "operation_permit",
                    "research_task_id": "p1",
                    "operation": "run.prepare",
                    "context_version": "cv1",
                    "project_id": "p1",
                    "project_path": project_path or str(self.project),
                    "experiment_id": "exp1",
                    "model_ref": "model.dat",
                    "model_hash": self.module._sha256(self.model),
                    "parameter_set_ref": "parameters.json",
                    "parameter_set_hash": self.module._sha256(self.parameters),
                    "run_config_hash": run_config_hash,
                    "nonce": "n1",
                    "expires_utc": (now + timedelta(hours=1)).isoformat(),
                    "revoked": False,
                    "target": "PFC3D r1",
                    "scope": "one run",
                }],
            },
        }
        self.ledger_path.parent.mkdir(parents=True)
        self.ledger_path.write_text(
            json.dumps(sign_record(ledger), indent=2),
            encoding="utf-8",
        )
        self.store.bind_object(
            object_type="decision_ledger",
            object_ref=str(self.ledger_path),
        )

    def _issue(self) -> dict:
        return self.module.issue(
            ledger_path=self.ledger_path,
            state_dir=self.state_dir,
            authorization_id="a1",
            operation="run.prepare",
            project_path=self.project,
            run_config=self.run_config_data,
            output=self.output,
        )

    def test_store_authorize_produces_issuable_permit(self) -> None:
        """The real DecisionLedgerStore.authorize() path must issue a credential."""
        from pfc_plugin.decision_ledger import DecisionLedgerStore

        self._reach_simulation_ready()
        store = DecisionLedgerStore(self.state_dir, "p1")
        store.propose(
            topic="P3.执行授权",
            question="授权？",
            interaction_id="auth-real",
            decision_kind="OPERATION_PERMIT",
        )
        store.answer(
            interaction_id="auth-real",
            response="批准 PFC3D Console 方法学演示 Run",
            source="USER_INPUT",
        )
        ctx = store.load()["research_task"].get("context_version") or "p1"
        result = store.authorize(
            interaction_id="auth-real",
            operation="run.prepare",
            target="PFC3D console",
            scope="methodology_demo",
            project_id="p1",
            project_path=str(self.project),
            experiment_id="exp1",
            model_ref="model.dat",
            model_hash=self.module._sha256(self.model),
            parameter_set_ref="parameters.json",
            parameter_set_hash=self.module._sha256(self.parameters),
            run_config_hash=self.module._canonical_hash(self.run_config_data),
            context_version=ctx,
        )
        auth_id = result["authorization"]["authorization_id"]
        credential = self.module.issue(
            ledger_path=self.ledger_path,
            state_dir=self.state_dir,
            authorization_id=auth_id,
            operation="run.prepare",
            project_path=self.project,
            run_config=self.run_config_data,
            output=self.output,
        )
        self.assertEqual(credential["authorization_id"], auth_id)
        self.assertTrue(credential.get("binding", {}).get("nonce") or credential.get("nonce"))

    def test_issue_rejects_operation_not_bound_to_authorization(self) -> None:
        self._reach_simulation_ready()
        self._write_signed_ledger()
        with self.assertRaisesRegex(
            ValueError,
            "EXECUTION_OPERATION_MISMATCH",
        ):
            self.module.issue(
                ledger_path=self.ledger_path,
                state_dir=self.state_dir,
                authorization_id="a1",
                operation="run.execute",
                project_path=self.project,
                run_config=self.run_config_data,
                output=self.output,
            )

    def test_reissue_after_nonce_consumption_fails_closed(self) -> None:
        self._reach_simulation_ready()
        self._write_signed_ledger()
        audit = self.project / "audit" / "execution_authorization.jsonl"
        audit.parent.mkdir(parents=True)
        audit.write_text(
            json.dumps({
                "event": "EXECUTION_AUTHORIZATION_CONSUMED",
                "nonce": "n1",
                "authorization_id": "a1",
                "operation": "run.prepare",
            }) + "\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            ValueError,
            "EXECUTION_NONCE_ALREADY_CONSUMED",
        ):
            self._issue()

    def test_signed_ledger_in_simulation_ready_issues_credential(self) -> None:
        self._reach_simulation_ready()
        self._write_signed_ledger()
        credential = self._issue()
        self.assertEqual(credential["authorization_id"], "a1")
        self.assertTrue(self.output.is_file())
        self.assertEqual(
            credential["binding"]["parameter_set_hash"],
            self.module._sha256(self.parameters),
        )
        workflow = credential["workflow"]
        stored = self.store.load()
        receipt = stored["transition_receipts"][
            workflow["transition_receipt_id"]
        ]
        self.assertEqual(workflow["state"], "SIMULATION_READY")
        self.assertEqual(workflow["record_path"], str(self.store.record_path))
        self.assertEqual(receipt["from_state"], "CALIBRATION_READY")
        self.assertEqual(receipt["to_state"], "SIMULATION_READY")
        result = verify_execution_authorization(
            authorization_credential=credential,
            target_object_ref="model.dat",
            target_object_version="",
            target_object_hash=self.module._sha256(self.model),
            run_config=self.run_config_data,
            request_hash=credential["binding"]["request_hash"],
            actor_context={
                "operation": "run.prepare",
                "experiment_id": "exp1",
                "project_path": str(self.project),
                "parameter_set_ref": "parameters.json",
                "parameter_set_version": "",
            },
            execution_mode="controlled",
        )
        self.assertTrue(result.authorized, result.reason_codes)

    def test_equivalent_project_path_spelling_is_authorized(self) -> None:
        self._reach_simulation_ready()
        equivalent_path = (
            f"{self.project.parent}{os.sep}{self.project.name}"
            f"{os.sep}..{os.sep}{self.project.name}"
        )
        self._write_signed_ledger(project_path=equivalent_path)
        credential = self._issue()
        self.assertNotEqual(
            credential["authorization"]["project_path"],
            credential["binding"]["project_path"],
        )
        result = verify_execution_authorization(
            authorization_credential=credential,
            target_object_ref="model.dat",
            target_object_version="",
            target_object_hash=self.module._sha256(self.model),
            run_config=self.run_config_data,
            request_hash=credential["binding"]["request_hash"],
            actor_context={
                "operation": "run.prepare",
                "experiment_id": "exp1",
                "project_path": str(self.project),
                "parameter_set_ref": "parameters.json",
                "parameter_set_version": "",
            },
            execution_mode="controlled",
        )
        self.assertTrue(result.authorized, result.reason_codes)

    def test_workflow_change_after_issue_invalidates_credential(self) -> None:
        self._reach_simulation_ready()
        self._write_signed_ledger()
        credential = self._issue()
        self.store.set_assertion("post_issue_change", "changed")
        result = verify_execution_authorization(
            authorization_credential=credential,
            target_object_ref="model.dat",
            target_object_version="",
            target_object_hash=self.module._sha256(self.model),
            run_config=self.run_config_data,
            request_hash=credential["binding"]["request_hash"],
            actor_context={
                "operation": "run.prepare",
                "experiment_id": "exp1",
                "project_path": str(self.project),
                "parameter_set_ref": "parameters.json",
                "parameter_set_version": "",
            },
            execution_mode="controlled",
        )
        self.assertFalse(result.authorized)
        self.assertIn(
            "EXECUTION_WORKFLOW_SNAPSHOT_STALE",
            result.reason_codes,
        )

    def test_ledger_change_after_issue_invalidates_credential(self) -> None:
        self._reach_simulation_ready()
        self._write_signed_ledger()
        credential = self._issue()
        self.ledger_path.write_text(
            self.ledger_path.read_text(encoding="utf-8") + "\n",
            encoding="utf-8",
        )
        result = verify_execution_authorization(
            authorization_credential=credential,
            target_object_ref="model.dat",
            target_object_version="",
            target_object_hash=self.module._sha256(self.model),
            run_config=self.run_config_data,
            request_hash=credential["binding"]["request_hash"],
            actor_context={
                "operation": "run.prepare",
                "experiment_id": "exp1",
                "project_path": str(self.project),
                "parameter_set_ref": "parameters.json",
                "parameter_set_version": "",
            },
            execution_mode="controlled",
        )
        self.assertFalse(result.authorized)
        self.assertIn(
            "EXECUTION_DECISION_LEDGER_STALE",
            result.reason_codes,
        )

    def test_credential_cannot_issue_before_simulation_ready(self) -> None:
        self.store.bind_object(
            object_type="research_question",
            object_ref=str(self.model),
        )
        self.store.bind_object(
            object_type="hypothesis",
            object_ref=str(self.model),
        )
        self.store.bind_object(
            object_type="evidence_requirements",
            object_ref=str(self.model),
        )
        self.store.advance("RESEARCH_PLANNING")
        self._write_signed_ledger()
        with self.assertRaisesRegex(Exception, "EXECUTION_WORKFLOW_STAGE_INVALID"):
            self._issue()
        self.assertFalse(self.output.exists())

    def test_instance_stop_snapshot_allows_post_delivery_state(self) -> None:
        self._reach_simulation_ready()
        record = self.store.load()
        record["state"] = "EVIDENCE_REVIEW"
        record["record_version"] = int(record.get("record_version") or 0) + 1
        record.pop("integrity", None)
        record = sign_record(record)
        path = self.state_dir / "post_delivery_workflow.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        receipts = record.get("transition_receipts") or {}
        receipt_id, receipt = next(
            (key, value)
            for key, value in receipts.items()
            if value.get("from_state") == "CALIBRATION_READY"
            and value.get("to_state") == "SIMULATION_READY"
        )
        credential = {
            "workflow": {
                "state": "EVIDENCE_REVIEW",
                "record_path": str(path),
                "record_version": record["record_version"],
                "record_sha256": file_sha256(path),
                "transition_receipt_id": receipt_id,
                "transition_receipt_sha256": canonical_hash(receipt),
            }
        }
        reasons, _ = workflow_snapshot_reasons(
            credential,
            expected_project_id="p1",
            operation="instance.stop",
        )
        self.assertEqual(reasons, [])
        other_reasons, _ = workflow_snapshot_reasons(
            credential,
            expected_project_id="p1",
            operation="run.prepare",
        )
        self.assertIn("EXECUTION_WORKFLOW_STAGE_MISMATCH", other_reasons)

    def test_gateway_precheck_allows_stop_after_delivery(self) -> None:
        import pfc_gateway

        self._reach_simulation_ready()
        self._write_signed_ledger()
        record = self.store.load()
        record["state"] = "DATA_READY"
        record["record_version"] = int(record.get("record_version") or 0) + 1
        record.pop("integrity", None)
        record = sign_record(record)
        path = self.state_dir / "post_delivery_workflow.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        receipts = record.get("transition_receipts") or {}
        receipt_id, receipt = next(
            (key, value)
            for key, value in receipts.items()
            if value.get("from_state") == "CALIBRATION_READY"
            and value.get("to_state") == "SIMULATION_READY"
        )
        expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        credential = sign_record({
            "schema_version": "1.0.0",
            "authorization_id": "a1",
            "decision_id": "d1",
            "nonce": "n-stop",
            "expires_utc": expiry,
            "decision_ledger": {
                "path": str(self.ledger_path),
                "snapshot_sha256": file_sha256(self.ledger_path),
            },
            "workflow": {
                "state": "DATA_READY",
                "record_path": str(path),
                "record_version": record["record_version"],
                "record_sha256": file_sha256(path),
                "transition_receipt_id": receipt_id,
                "transition_receipt_sha256": canonical_hash(receipt),
            },
            "authorization": {
                "authorization_id": "a1",
                "decision_id": "d1",
                "operation": "instance.stop",
                "project_id": "p1",
                "experiment_id": "exp1",
                "expires_utc": expiry,
            },
            "binding": {
                "operation": "instance.stop",
                "project_path": str(self.project),
            },
        })
        credential_path = self.state_dir / "credentials" / "stop.json"
        credential_path.parent.mkdir(parents=True, exist_ok=True)
        credential_path.write_text(json.dumps(credential), encoding="utf-8")
        gateway = pfc_gateway.Gateway()
        result = gateway._credential_precheck(
            {"authorization_credential": str(credential_path), "project_id": "p1"},
            operation="instance.stop",
        )
        self.assertIsNone(result)
        rejected = gateway._credential_precheck(
            {"authorization_credential": str(credential_path), "project_id": "p1"},
            operation="run.prepare",
        )
        self.assertIn("EXECUTION_WORKFLOW_STAGE_MISMATCH", rejected["reason_codes"])

    def test_mutated_ledger_breaks_credential_issue(self) -> None:
        self._reach_simulation_ready()
        self._write_signed_ledger()
        payload = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        payload["research_task"]["authorizations"][0]["scope"] = "expanded"
        self.ledger_path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(Exception, "EXECUTION_LEDGER_INTEGRITY_INVALID"):
            self._issue()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
