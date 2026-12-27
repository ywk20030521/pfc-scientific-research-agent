from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "scripts"))

import hook_config  # noqa: E402
import hook_preflight  # noqa: E402
import mcp_config  # noqa: E402


def make_fixture(parent: Path) -> Path:
    fixture = parent / "PFC 插件 with spaces"
    fixture.mkdir(parents=True)
    shutil.copytree(ROOT / "hooks", fixture / "hooks")
    shutil.copytree(
        ROOT / "scripts",
        fixture / "scripts",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copy2(ROOT / "plugin.json", fixture / "plugin.json")
    return fixture


class HookInstallBindingTests(unittest.TestCase):
    def test_source_package_has_no_directly_deployable_hook_template(self) -> None:
        source_config = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(set(source_config), {"description", "hooks"})
        self.assertEqual(source_config["hooks"], {})
        self.assertEqual(list((ROOT / "hooks" / "variants").glob("*.json")), [])

    def test_codex_accepts_only_description_and_hooks_at_top_level(self) -> None:
        config = hook_config.build_config("codex", ROOT)
        self.assertEqual(set(config), {"description", "hooks"})
        for field in ("_host", "_binding"):
            with self.subTest(field=field):
                errors = hook_config.validate_config({**config, field: "extra"}, "codex", ROOT)
                self.assertTrue(any(field in error for error in errors), errors)

    def test_every_host_pins_the_absolute_isolated_interpreter(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            for host in hook_config.host_names():
                fixture = make_fixture(temp_root / host)
                hook_config.materialize(fixture, host)
                config = json.loads(
                    hook_config.config_path_for(fixture, host).read_text(encoding="utf-8")
                )
                command_pairs = (
                    [
                        command
                        for items in config["hooks"].values()
                        for item in items
                        for command in [item["command"]]
                    ]
                    if host == "cursor"
                    else [
                        hook["command"]
                        for groups in config["hooks"].values()
                        for group in groups
                        for hook in group["hooks"]
                    ]
                )
                self.assertTrue(command_pairs)
                for command in command_pairs:
                    argv = shlex.split(command, posix=True)
                    self.assertEqual(Path(argv[0]).resolve(), Path(sys.executable).resolve())
                    self.assertEqual(argv[1], "-I")
                    self.assertEqual(argv[2:4], ["-X", "utf8"])
                    self.assertNotIn("PLUGIN_ROOT", command)
                result = hook_preflight.preflight(fixture, host)
                self.assertEqual(result["status"], "PASS", result)

    def test_workbuddy_binding_ignores_host_root_variable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = make_fixture(Path(temp))
            hook_config.materialize(fixture, "workbuddy")
            config = json.loads(
                hook_config.config_path_for(fixture, "workbuddy").read_text(encoding="utf-8")
            )
            rendered = json.dumps(config, ensure_ascii=False)
            self.assertNotIn("${", rendered)
            self.assertNotIn("<ABS_PLUGIN_ROOT>", rendered)
            self.assertEqual(
                set(config["hooks"]),
                {"SessionStart", "Stop", "UserPromptSubmit"},
            )
            result = hook_preflight.preflight(fixture, "workbuddy")
            self.assertEqual(result["status"], "PASS", result)

            wrong_root = Path(temp) / "PortableGit"
            wrong_root.mkdir()
            env = os.environ.copy()
            env["PLUGIN_ROOT"] = str(wrong_root)
            env["CODEBUDDY_PLUGIN_ROOT"] = str(wrong_root)
            command = config["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
            argv = shlex.split(command, posix=True)
            process = subprocess.run(
                argv,
                input='{"user_prompt":"hello"}',
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=wrong_root,
                env=env,
                timeout=20,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertEqual(json.loads(process.stdout), {"decision": "allow"})

    def test_hook_protocol_stdout_is_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = make_fixture(Path(temp))
            hook_config.materialize(fixture, "workbuddy")
            config = json.loads(
                hook_config.config_path_for(fixture, "workbuddy").read_text(encoding="utf-8")
            )
            command = config["hooks"]["SessionStart"][0]["hooks"][0]["command"]
            process = subprocess.run(
                shlex.split(command, posix=True),
                input=b"{}",
                capture_output=True,
                cwd=str(fixture),
                timeout=20,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            rendered = process.stdout.decode("utf-8", errors="strict")
            payload = json.loads(rendered)
            self.assertEqual(
                payload["hookSpecificOutput"]["hookEventName"],
                "SessionStart",
            )

    def test_launcher_rejects_cross_host_and_changed_script(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = make_fixture(Path(temp))
            hook_config.materialize(fixture, "workbuddy")
            launcher = fixture / "hooks" / "hook_launcher.py"
            wrong_host = subprocess.run(
                [sys.executable, str(launcher), "UserPromptSubmit", "codex"],
                input="{}",
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(wrong_host.returncode, 2)
            self.assertIn("does not match installed host", wrong_host.stderr)

            script = fixture / "hooks" / "prompt_gate.py"
            with script.open("a", encoding="utf-8") as handle:
                handle.write("\n# changed after installation\n")
            changed = subprocess.run(
                [sys.executable, str(launcher), "UserPromptSubmit", "workbuddy"],
                input="{}",
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(changed.returncode, 2)
            self.assertIn("script is missing or changed", changed.stderr)

    def test_launcher_rejects_record_interpreter_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = make_fixture(Path(temp))
            hook_config.materialize(fixture, "workbuddy")
            record_path = hook_config.record_path_for(fixture)
            record = json.loads(record_path.read_text(encoding="utf-8"))
            record["python_executable"] = str(Path(temp) / "other-python")
            record_path.write_text(
                json.dumps(record, ensure_ascii=False),
                encoding="utf-8",
            )
            launcher = fixture / "hooks" / "hook_launcher.py"
            process = subprocess.run(
                [sys.executable, "-I", str(launcher), "UserPromptSubmit", "workbuddy"],
                input="{}",
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(process.returncode, 2)
            self.assertIn("interpreter mismatch", process.stderr)

    def test_preflight_validates_the_recorded_interpreter_binding(self) -> None:
        base_executable = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
        current_executable = Path(sys.executable).resolve()
        if base_executable == current_executable:
            self.skipTest("current interpreter has no distinct base executable")
        with tempfile.TemporaryDirectory() as temp:
            fixture = make_fixture(Path(temp))
            hook_config.materialize(fixture, "workbuddy")
            config_path = hook_config.config_path_for(fixture, "workbuddy")
            current = hook_config.normalize_path(current_executable)
            replacement = hook_config.normalize_path(base_executable)
            config = json.loads(
                config_path.read_text(encoding="utf-8").replace(current, replacement)
            )
            config_path.write_text(
                json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            record_path = hook_config.record_path_for(fixture)
            record = json.loads(record_path.read_text(encoding="utf-8"))
            record["python_executable"] = replacement
            record["config_sha256"] = hook_config.sha256_file(config_path)
            record_path.write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            result = hook_preflight.preflight(fixture, "workbuddy")
            self.assertEqual(result["status"], "PASS", result)

    def test_finalizer_rematerializes_installed_plugin_tree(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installed = root / "home" / ".claude" / "plugins" / "marketplaces" / "local"
            installed = installed / "pfc-scientific-research-agent"
            installed.parent.mkdir(parents=True)
            shutil.copytree(ROOT / "hooks", installed / "hooks")
            shutil.copytree(ROOT / "scripts", installed / "scripts")
            shutil.copy2(ROOT / "plugin.json", installed / "plugin.json")
            process = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "finalize_host_hooks.py"),
                    "--host", "claude",
                    "--config-root", str(root / "home" / ".claude"),
                    "--python", sys.executable,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
            report = json.loads(process.stdout)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(Path(report["layout_root"]).resolve(), installed.resolve())
            self.assertEqual(Path(report["python_executable"]).resolve(), Path(sys.executable).resolve())
            self.assertEqual(mcp_config.validate(installed), [])
            config = json.loads(
                (installed / "hooks" / "hooks.json").read_text(encoding="utf-8")
            )
            self.assertNotIn("PLUGIN_ROOT", json.dumps(config))

    def test_project_scoped_host_layouts_pass_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = make_fixture(root / "source")
            for host, nested in (("cursor", ".cursor"), ("gemini", ".gemini")):
                output = root / ("host-" + host)
                process = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "scripts" / "host_official_install.py"),
                        "--host", host,
                        "--source", str(source),
                        "--output", str(output),
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=30,
                )
                self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
                report = json.loads(process.stdout)
                self.assertEqual(report["status"], "PASS")
                self.assertEqual(
                    Path(report["preflight"]["layout_root"]).resolve(),
                    (output / nested).resolve(),
                )

    def test_claude_stage_is_a_self_hosted_marketplace(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = make_fixture(root / "source")
            output = root / "host-claude"
            process = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "host_official_install.py"),
                    "--host", "claude",
                    "--source", str(source),
                    "--output", str(output),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
            marketplace = json.loads(
                (output / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
            )
            self.assertEqual(marketplace["name"], "pfc-local")
            self.assertEqual(marketplace["plugins"][0]["name"], "pfc-scientific-research-agent")
            self.assertEqual(marketplace["plugins"][0]["source"], "./")
            self.assertTrue((output / ".claude-plugin" / "plugin.json").is_file())
            self.assertEqual(
                json.loads((output / ".mcp.json").read_text(encoding="utf-8")),
                json.loads((output / "mcp.json").read_text(encoding="utf-8")),
            )

    def test_every_host_materializes_agent_question_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = make_fixture(root / "source")
            for host in (
                "codex",
                "claude",
                "workbuddy",
                "zcode",
                "cursor",
                "gemini",
                "kimi",
                "trae",
                "deepseek-harness",
            ):
                with self.subTest(host=host):
                    output = root / ("host-" + host)
                    process = subprocess.run(
                        [
                            sys.executable,
                            str(ROOT / "scripts" / "host_official_install.py"),
                            "--host",
                            host,
                            "--source",
                            str(source),
                            "--output",
                            str(output),
                        ],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=30,
                    )
                    self.assertEqual(
                        process.returncode,
                        0,
                        process.stderr + process.stdout,
                    )
                    report = json.loads(process.stdout)
                    self.assertEqual(report["status"], "PASS")
                    instruction = (
                        output / "AGENTS.md"
                        if host in {"kimi", "trae", "deepseek-harness"}
                        else output / "hooks" / "prompt_gate.py"
                    )
                    self.assertTrue(instruction.is_file(), instruction)
                    self.assertIn(
                        "host_handoff",
                        instruction.read_text(encoding="utf-8"),
                    )

    def test_workbuddy_installer_materializes_real_target(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stage = make_fixture(root / "stage")
            manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
            (stage / ".workbuddy-plugin").mkdir()
            (stage / ".workbuddy-plugin" / "plugin.json").write_text(
                json.dumps(manifest, ensure_ascii=False),
                encoding="utf-8",
            )
            config_dir = root / "workbuddy-home"
            process = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "install_workbuddy.py"),
                    "--source", str(stage),
                    "--config-dir", str(config_dir),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
            report = json.loads(process.stdout)
            self.assertEqual(report["status"], "PASS")
            target = Path(report["target"])
            installed_config = json.loads(
                (target / "hooks" / "hooks.json").read_text(encoding="utf-8")
            )
            self.assertNotIn("PLUGIN_ROOT", json.dumps(installed_config))
            self.assertEqual(report["preflight"]["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
