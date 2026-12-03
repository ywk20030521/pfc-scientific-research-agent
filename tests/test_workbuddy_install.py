from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from install_workbuddy import Installer  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
