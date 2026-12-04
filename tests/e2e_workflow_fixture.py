"""Create a signed local workflow fixture for an isolated real-environment E2E."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from pfc_plugin.runtime import WorkflowStore, read_json  # noqa: E402
from pfc_plugin.workflow_integrity import sign_record  # noqa: E402


def _load_issuer():
    path = ROOT / "scripts" / "issue_execution_credential.py"
    spec = importlib.util.spec_from_file_location("e2e_issue_credential", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--experiment-id", default="bridge-entry-e2e")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--reuse-existing", action="store_true")
    args = parser.parse_args()

    project = Path(args.project).resolve()
    state_dir = Path(args.state_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    project_id = str(read_json(project / "project.json")["project_id"])
    experiment_id = str(args.experiment_id)
    run_config = {"run_id": str(args.run_id), "case_id": 1}
    model = project / "cases" / "case_1" / "case_config.json"
    parameters = output_dir / "parameters.json"
    parameters.write_text(
        json.dumps({"mu": 0.5, "e2e": True}, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    run_config_path = output_dir / "run_config.json"
    run_config_path.write_text(
        json.dumps(run_config, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    issuer = _load_issuer()
    run_config_hash = issuer._canonical_hash(run_config)
    model_hash = issuer._sha256(model)
    parameter_hash = issuer._sha256(parameters)

    store = WorkflowStore(
        state_dir,
        project_id=project_id,
        experiment_id=experiment_id,
        root=ROOT,
    )
    if not (args.reuse_existing and store.exists()):
        store.create()
        for name in ("research_question", "hypothesis", "evidence_requirements"):
            store.bind_object(object_type=name, object_ref=str(model))
        store.advance("RESEARCH_PLANNING")
        store.bind_object(object_type="calibration_plan", object_ref=str(model))
        store.advance("CALIBRATION_READY")
    elif store.load().get("state") != "SIMULATION_READY":
        raise ValueError("reused E2E workflow is not SIMULATION_READY")
    store.bind_object(object_type="model", object_ref=str(model))
    store.bind_object(object_type="parameter_set", object_ref=str(parameters))
    store.bind_object(object_type="run_config", object_ref=str(run_config_path))
    if store.load().get("state") != "SIMULATION_READY":
        store.advance("SIMULATION_READY")

    now = datetime.now(timezone.utc)
    operations = (
        "instance.start",
        "run.prepare",
        "run.execute",
        "run.finalize",
        "instance.stop",
    )
    auths = []
    for index, operation in enumerate(operations):
        auths.append({
            "authorization_id": "auth-%s-%d" % (args.run_id, index),
            "decision_id": "decision-e2e",
            "research_task_id": project_id,
            "stage_id": "P3",
            "topic": "P3.执行授权",
            "operation": operation,
            "target": "pfc3d_9001",
            "scope": "isolated bridge-entry E2E",
            "model_version": "e2e-v1",
            "parameter_version": "e2e-v1",
            "matrix_version": "e2e-v1",
            "assumption_version": "e2e-v1",
            "context_version": "e2e-cv1",
            "decision_kind": "operation_permit",
            "project_id": project_id,
            "project_path": str(project),
            "experiment_id": experiment_id,
            "model_ref": "cases/case_1/case_config.json",
            "model_hash": model_hash,
            "parameter_set_ref": str(parameters),
            "parameter_set_hash": parameter_hash,
            "run_config_hash": run_config_hash,
            "nonce": "e2e-%s-nonce-%d" % (args.run_id, index),
            "expires_utc": (now + timedelta(hours=2)).isoformat(),
            "created_at": now.isoformat(),
            "revoked": False,
        })
    ledger_path = state_dir / "state" / "decision_ledger.json"
    if ledger_path.is_file():
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        ledger.pop("integrity", None)
        ledger["research_task"]["authorizations"] = auths
    else:
        ledger = {
            "schema_version": "1.1.0",
            "project_id": project_id,
            "research_task": {
                "research_task_id": project_id,
                "context_version": "e2e-cv1",
                "decisions": [{
                    "decision_id": "decision-e2e",
                    "topic": "P3.执行授权",
                    "decision_kind": "OPERATION_PERMIT",
                    "status": "CONFIRMED",
                    "user_response": {
                        "content": "Fixture user grant for isolated E2E",
                        "confirmed": True,
                        "source": "USER_INPUT",
                    },
                }],
                "authorizations": auths,
            },
        }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(
        json.dumps(sign_record(ledger), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    store.bind_object(object_type="decision_ledger", object_ref=str(ledger_path))

    credentials = {}
    for index, operation in enumerate(operations):
        output = output_dir / ("credential-%s.json" % operation.replace(".", "-"))
        issuer.issue(
            ledger_path=ledger_path,
            state_dir=state_dir,
            authorization_id="auth-%s-%d" % (args.run_id, index),
            operation=operation,
            project_path=project,
            run_config=run_config,
            output=output,
        )
        credentials[operation] = str(output)
    print(json.dumps({
        "status": "PASS",
        "project": str(project),
        "state_dir": str(state_dir),
        "experiment_id": experiment_id,
        "run_id": str(args.run_id),
        "credentials": credentials,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
