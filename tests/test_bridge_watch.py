from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "scripts" / "bridge_session.py"


def _fixture(temp: Path) -> tuple[Path, Path]:
    project = temp / "project"
    metadata = project / "runs" / "run1" / "metadata"
    metadata.mkdir(parents=True)
    (metadata / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run1",
                "instance_id": "pfc3d_9001",
                "mcp_task_id": "task-1",
            }
        ),
        encoding="utf-8",
    )
    instance_dir = project / "instances" / "pfc3d_9001"
    instance_dir.mkdir(parents=True)
    (instance_dir / "instance.json").write_text(
        json.dumps(
            {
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
            }
        ),
        encoding="utf-8",
    )
    fake = temp / "fake_mcp.py"
    fake.write_text(
        "import json, sys\n"
        "if '--bridge-port' not in sys.argv:\n"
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


def _run(project: Path, fake: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PFC_PROJECT_ROOTS"] = str(project.parent)
    env["PFC_ITASCA_MCP_COMMAND"] = shlex.join([sys.executable, str(fake)])
    return subprocess.run(
        [sys.executable, str(BRIDGE), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        cwd=str(ROOT),
        env=env,
        timeout=30,
    )


class DetachedWatchTests(unittest.TestCase):
    def test_watch_status_before_start(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project, fake = _fixture(Path(temp))
            process = _run(
                project, fake, "watch-status", "--project", str(project),
                "--run-id", "run1",
            )
            self.assertEqual(process.returncode, 2)
            report = json.loads(process.stdout)
            self.assertEqual(report["state"], "NOT_STARTED")

    def test_watch_start_is_detached_and_reaches_terminal_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project, fake = _fixture(Path(temp))
            started = _run(
                project, fake, "watch-start", "--project", str(project),
                "--run-id", "run1", "--timeout-s", "20",
                "--interval-s", "0.2", "--max-interval-s", "0.2",
            )
            self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
            start_report = json.loads(started.stdout)
            self.assertEqual(start_report["state"], "STARTED")
            self.assertGreater(start_report["watcher_pid"], 0)

            deadline = time.monotonic() + 15
            status = {}
            while time.monotonic() < deadline:
                polled = _run(
                    project, fake, "watch-status", "--project", str(project),
                    "--run-id", "run1",
                )
                status = json.loads(polled.stdout)
                if status.get("terminal"):
                    break
                time.sleep(0.2)
            self.assertTrue(status.get("terminal"), status)
            self.assertEqual(status.get("state"), "COMPLETED")
            self.assertEqual(status.get("task_status"), "completed")
            # The watcher records terminal=true before the process exits, so a
            # poll can legitimately observe a terminal state while the detached
            # PID is still alive. Wait for it to release before asserting.
            exit_deadline = time.monotonic() + 10
            while status.get("watcher_alive") and time.monotonic() < exit_deadline:
                time.sleep(0.2)
                status = json.loads(
                    _run(
                        project, fake, "watch-status", "--project", str(project),
                        "--run-id", "run1",
                    ).stdout
                )
            self.assertFalse(status.get("watcher_alive"))


if __name__ == "__main__":
    unittest.main()
