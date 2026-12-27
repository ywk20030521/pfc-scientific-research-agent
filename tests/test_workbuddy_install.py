from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from install_workbuddy import Installer  # noqa: E402
from pfc_plugin.install_manifest import verify_install_manifest  # noqa: E402


def make_stage(parent: Path) -> Path:
    stage = parent / "stage"
    stage.mkdir(parents=True)
    shutil.copytree(
        ROOT / "hooks",
        stage / "hooks",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(
        ROOT / "scripts",
        stage / "scripts",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copy2(ROOT / "plugin.json", stage / "plugin.json")
    shutil.copy2(ROOT / "config" / "capabilities.json", stage / "capabilities.json")
    shutil.copy2(ROOT / "build_manifest.json", stage / "build_manifest.json")
    manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    (stage / ".workbuddy-plugin").mkdir()
    (stage / ".workbuddy-plugin" / "plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False),
        encoding="utf-8",
    )
    return stage


class WorkBuddyInstallTests(unittest.TestCase):
    def test_global_mcp_registry_preserves_host_servers_and_adds_gateway(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            config_dir = base / "workbuddy"
            config_dir.mkdir()
            existing = {
                "mcpServers": {
                    "itasca-mcp": {
                        "type": "stdio",
                        "command": "uvx",
                        "args": ["itasca-mcp"],
                    }
                }
            }
            (config_dir / "mcp.json").write_text(
                json.dumps(existing),
                encoding="utf-8",
            )
            installer = Installer(base / "source", config_dir, force=True)
            installer.target.mkdir(parents=True)
            (installer.target / "scripts").mkdir()
            source_gateway = ROOT / "scripts" / "start_gateway.py"
            (installer.target / "scripts" / "start_gateway.py").write_bytes(
                source_gateway.read_bytes()
            )

            path = installer.update_mcp_registry(Path(sys.executable))
            config = json.loads(path.read_text(encoding="utf-8"))
            servers = config["mcpServers"]
            self.assertIn("itasca-mcp", servers)
            self.assertIn("pfc-expert", servers)
            gateway = servers["pfc-expert"]
            self.assertTrue(Path(gateway["command"]).is_absolute())
            self.assertEqual(gateway["args"][:2], ["-X", "utf8"])
            self.assertEqual(
                Path(gateway["cwd"]).resolve(),
                installer.target.resolve(),
            )

    def test_installer_binds_hooks_to_the_installed_plugin_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            stage = make_stage(base)
            config_dir = base / "workbuddy-home"
            target = (
                config_dir
                / "plugins"
                / "marketplaces"
                / "workbuddy-plugins-local"
                / "pfc-scientific-research-agent"
            )
            target.mkdir(parents=True)
            venv.EnvBuilder(with_pip=False).create(target / ".venv")
            target_python = target / ".venv" / "Scripts" / "python.exe"
            if not target_python.is_file():
                target_python = target / ".venv" / "bin" / "python"

            installer = Installer(stage, config_dir, force=True)
            report = installer.run()

            self.assertEqual(
                Path(report["python_executable"]).resolve(),
                target_python.resolve(),
            )
            hooks = (target / "hooks" / "hooks.json").read_text(encoding="utf-8")
            record = (target / "hooks" / ".pfc_hook_install.json").read_text(
                encoding="utf-8"
            )
            self.assertNotIn(str(ROOT.resolve()), hooks)
            self.assertNotIn(str(ROOT.resolve()), record)
            self.assertIn(target_python.resolve().as_posix(), hooks)
            self.assertEqual(report["preflight"]["status"], "PASS")
            manifest = verify_install_manifest(target)
            self.assertEqual(manifest["status"], "PASS", manifest)
            changed = target / "capabilities.json"
            changed.write_text(
                changed.read_text(encoding="utf-8") + "\n",
                encoding="utf-8",
            )
            tampered = verify_install_manifest(target)
            self.assertEqual(tampered["status"], "FAIL")
            self.assertTrue(
                any("changed:capabilities.json" in item for item in tampered["errors"])
            )

    def test_blocked_merge_writes_nothing_before_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            stage = base / "stage"
            (stage / "hooks").mkdir(parents=True)
            (stage / "a_new.txt").write_text("new\n", encoding="utf-8")
            (stage / "hooks" / "prompt_gate.py").write_text("new\n", encoding="utf-8")
            config_dir = base / "workbuddy"
            config_dir.mkdir()
            installer = Installer(stage, config_dir, force=False)
            installer.target.mkdir(parents=True)
            (installer.target / "hooks").mkdir()
            (installer.target / "hooks" / "prompt_gate.py").write_text(
                "old\n", encoding="utf-8"
            )

            with self.assertRaisesRegex(RuntimeError, "BLOCKED"):
                installer.merge_tree()
            self.assertFalse((installer.target / "a_new.txt").exists())
            self.assertEqual(
                (installer.target / "hooks" / "prompt_gate.py").read_text(
                    encoding="utf-8"
                ),
                "old\n",
            )

    def test_hook_record_rebound_before_later_install_failure(self) -> None:
        modules_before = dict(sys.modules)
        path_before = list(sys.path)
        try:
            with tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                stage = make_stage(base)
                prompt_gate = stage / "hooks" / "prompt_gate.py"
                prompt_gate.write_text(
                    prompt_gate.read_text(encoding="utf-8") + "\n# updated\n",
                    encoding="utf-8",
                )
                manifest_path = stage / ".workbuddy-plugin" / "plugin.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest["name"] = "not-the-plugin"
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

                config_dir = base / "workbuddy"
                target = (
                    config_dir
                    / "plugins"
                    / "marketplaces"
                    / "workbuddy-plugins-local"
                    / "pfc-scientific-research-agent"
                )
                target.mkdir(parents=True)
                venv.EnvBuilder(with_pip=False).create(target / ".venv")

                installer = Installer(stage, config_dir, force=True)
                with self.assertRaisesRegex(ValueError, "identity mismatch"):
                    installer.run()

                record = json.loads(
                    (target / "hooks" / ".pfc_hook_install.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(
                    record["scripts"]["hooks/prompt_gate.py"],
                    hashlib.sha256(prompt_gate.read_bytes()).hexdigest(),
                )
                config = json.loads(
                    (target / "hooks" / "hooks.json").read_text(encoding="utf-8")
                )
                command = config["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
                process = subprocess.run(
                    shlex.split(command, posix=True),
                    input=json.dumps({"prompt": "你好", "user_prompt": "你好"}),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=20,
                )
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(json.loads(process.stdout), {"decision": "allow"})
        finally:
            sys.path[:] = path_before
            for name in list(sys.modules):
                if name not in modules_before:
                    del sys.modules[name]
            sys.modules.update(modules_before)

    def test_install_scripts_finalize_workbuddy_hooks(self) -> None:
        powershell = (ROOT / "install.ps1").read_text(encoding="utf-8")
        shell = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("--host workbuddy --config-root $WorkbuddyConfigDir", powershell)
        self.assertIn("--host workbuddy", shell)
        self.assertIn("finalize_host_hooks.py", shell)
        self.assertIn("$env:PFC_PLUGIN_PYTHON = $pythonPath", powershell)
        self.assertIn('export PFC_PLUGIN_PYTHON="$PYTHON"', shell)


if __name__ == "__main__":
    unittest.main()
