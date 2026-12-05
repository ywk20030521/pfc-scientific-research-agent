from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BridgeSessionAuthorizationTests(unittest.TestCase):
    def _fixture(self, temp: Path) -> tuple[Path, Path]:
        project = temp / "outside-project"
        metadata = project / "runs" / "run1" / "metadata"
        metadata.mkdir(parents=True)
        (metadata / "run.json").write_text(
            json.dumps({
                "run_id": "run1",
                "instance_id": "pfc3d_9001",
                "mcp_task_id": "foreign-task",
            }),
            encoding="utf-8",
        )
        instance_dir = project / "instances" / "pfc3d_9001"
        instance_dir.mkdir(parents=True)
        (instance_dir / "instance.json").write_text(
            json.dumps({
                "schema_version": "1.0.0",
                "instance_id": "pfc3d_9001",
                "engine_type": "PFC3D_CONSOLE",
                "executable_path": "pfc3d-console",
                "pid": 1234,
                "bridge_port": 9001,
                "state": "READY",
                "bootstrap_path": "bootstrap.py",
                "identity_verified": True,
                "health_verified": True,
                "execution_verified": True,
                "mcp_verified": True,
                "started_utc": "2026-01-01T00:00:00+00:00",
                "stopped_utc": None,
            }),
            encoding="utf-8",
        )
        fake = temp / "fake_mcp.py"
        fake.write_text(
            "import json, sys\n"
            "if '--bridge-port' not in sys.argv:\n"
            "    print('MISSING_BRIDGE_PORT', file=sys.stderr)\n"
            "    raise SystemExit(3)\n"
            "for line in sys.stdin:\n"
            "    message = json.loads(line)\n"
            "    if message.get('method') == 'initialize':\n"
            "        print(json.dumps({'jsonrpc':'2.0','id':message.get('id'),"
            "'result':{'protocolVersion':'2025-06-18','capabilities':{},"
            "'serverInfo':{'name':'fake','version':'1'}}}), flush=True)\n"
            "    elif message.get('method') == 'tools/call':\n"
            "        payload = {'data': {'task_status': 'completed', "
            "'task_id': message['params']['arguments']['task_id']}}\n"
            "        print(json.dumps({'jsonrpc':'2.0','id':message.get('id'),"
            "'result':{'content':[{'type':'text','text':json.dumps(payload)}],"
            "'isError':False}}), flush=True)\n",
            encoding="utf-8",
        )
        return project, fake

    def _run(self, project: Path, fake: Path, roots: str | None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env.pop("PFC_PROJECT_ROOTS", None)
        if roots is not None:
            env["PFC_PROJECT_ROOTS"] = roots
        env["PFC_ITASCA_MCP_COMMAND"] = shlex.join([sys.executable, str(fake)])
        return subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "bridge_session.py"),
                "status",
                "--project", str(project),
                "--run-id", "run1",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            cwd=str(ROOT),
            env=env,
            timeout=30,
        )

    def test_bridge_status_rejects_project_outside_configured_roots(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project, fake = self._fixture(Path(temp))
            process = self._run(project, fake, roots=None)
            self.assertEqual(process.returncode, 2)
            self.assertIn("POLICY_DENIED", process.stdout)
            self.assertNotIn("foreign-task", process.stdout)

    def test_bridge_status_allows_authorized_project(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project, fake = self._fixture(root)
            process = self._run(project, fake, roots=str(root))
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            report = json.loads(process.stdout)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["task_id"], "foreign-task")


if __name__ == "__main__":
    unittest.main()
