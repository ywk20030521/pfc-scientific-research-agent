import contextlib
import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import console_cli
from console_runtime import ConsoleRuntime, ConsoleRuntimeError
from pfc_headless.runtime.itasca_mcp_execution import (
    ItascaMCPClient, UpstreamToolError, unwrap_upstream_reply,
)


class BridgeRegressionTests(unittest.TestCase):
    def test_cli_lifecycle_uses_credential_dispatch(self):
        for action in ("start", "stop"):
            argv = ["console_cli", action, "--dimension", "3", "--workdir", "pilot",
                    "--authorization-credential", "permit.json"]
            with patch.object(sys, "argv", argv), patch.object(console_cli, "ConsoleRuntime") as runtime, \
                    patch.object(console_cli, "execution_dispatch", return_value={}) as dispatch, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(console_cli.main(), 0)
                args, _ = dispatch.call_args.args
                self.assertEqual((args.domain, args.command, args.instance_id),
                                 ("instance", action, "pfc3d_9001"))
                self.assertEqual(args.authorization_credential, "permit.json")
                getattr(runtime.return_value, action).assert_not_called()

    def test_rejected_contract_is_not_reused(self):
        client = ItascaMCPClient(Mock())
        client.transport.request.return_value = {"result": {"tools": []}}
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "CONTRACT_REJECTED"):
                client._call_tool("itasca_list_tasks", {})
        self.assertEqual([c.args[1] for c in client.transport.request.call_args_list],
                         ["tools/list", "tools/list"])

    def test_live_version_takes_precedence_over_directory_hint(self):
        runtime = ConsoleRuntime.__new__(ConsoleRuntime)
        runtime.client = Mock()
        runtime.engine = Path("pfc3d9_console.exe").resolve()
        runtime.workdir = Path.cwd()
        runtime.dimension = 3
        runtime.client.execute_code.return_value = {"data": {"output":
            'PFC3D Version 9.7 Release 49\nPFC_HEADLESS_PROBE='
            '{"cwd":".","dimension":3,"executable":"pfc3d9_console.exe"}'}}
        self.assertEqual(runtime.preflight()["probe"]["engine_version"], "9.7.49")

    def test_save_requires_new_nonempty_file_at_absolute_path(self):
        runtime = ConsoleRuntime.__new__(ConsoleRuntime)
        runtime.client = Mock()
        with tempfile.TemporaryDirectory() as folder:
            runtime.workdir = Path(folder)
            target = runtime.workdir / "test.sav"
            runtime.client.execute_code.return_value = {"data": {"output": "MODEL_SAVE_OK"}}
            with self.assertRaises(ConsoleRuntimeError):
                runtime._save_model("test")

            def empty(*args, **kwargs):
                target.touch()
                return {"data": {"output": "MODEL_SAVE_OK"}}

            runtime.client.execute_code.side_effect = empty
            with self.assertRaisesRegex(ConsoleRuntimeError, "Empty saved model"):
                runtime._save_model("test")
            target.unlink()

            def save(code, **kwargs):
                self.assertIn(target.as_posix(), code)
                target.write_bytes(b"demo")
                return {"data": {"output": "MODEL_SAVE_OK"}}

            runtime.client.execute_code.side_effect = save
            receipt = runtime._save_model("test.sav")
            self.assertEqual(Path(receipt["saved_model"]), target.resolve())
            self.assertEqual(receipt["saved_model_sha256"], hashlib.sha256(b"demo").hexdigest())
            with self.assertRaises(ConsoleRuntimeError):
                runtime._save_model("test")

    def test_partial_success_is_rejected(self):
        for data in [
            {"output": "abc\n... (truncated, 16390 total chars. Use pagination or filter to see more.)"},
            {"output": "... [TRUNCATED: 987 earlier chars omitted, showing most recent 10000 chars]"},
            {"_truncated": True}, {"truncated": True},
        ]:
            with self.assertRaisesRegex(UpstreamToolError, "OUTPUT_TRUNCATED"):
                unwrap_upstream_reply({"ok": True, "data": data}, tool="itasca_execute_code")

    def test_snapshot_is_single_evaluation_verified_and_released(self):
        client = ItascaMCPClient()
        ns = {"items": ["岩石Δ\n" * 3000]}
        def execute(name, args):
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                exec(args["code"], ns)
            text = stream.getvalue()
            self.assertLess(len(text), 8000)
            return {"ok": True, "data": {"output": text}}
        client._call_tool = execute
        expected = ns["items"][0]
        self.assertEqual(client._read_text_snapshot("items.pop()"), expected)
        self.assertFalse(any(k.startswith("_pfc_snapshot_") for k in ns))
        self.assertEqual(client._read_text_snapshot("''"), "")

    def test_corrupt_snapshot_is_rejected(self):
        client = ItascaMCPClient()
        client._call_tool = Mock(side_effect=[
            {"data": {"output": "3 " + "0" * 64}},
            {"data": {"output": "YWJj"}}, {"data": {"output": ""}},
        ])
        with self.assertRaisesRegex(UpstreamToolError, "SNAPSHOT_INTEGRITY"):
            client._read_text_snapshot("'abc'")
