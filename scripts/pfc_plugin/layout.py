"""Resolve package-relative assets in a checkout or an installed distribution."""

from pathlib import Path


def resource(root: Path, name: str) -> Path:
    """Source groups assets by purpose. Installers retain the flat package layout."""
    if (root / "config").is_dir():
        if name in {".workbuddy-plugin", "ai.workbuddy"}:
            return root / "host_adapters" / "workbuddy" / name
        if name in {"acceptance", "evaluation"}:
            return root / "verification" / name
        if name in {"tools", "ASK_USER_PANEL.md"}:
            return root / "docs" / name
        if name in {
            "capabilities.json", "deployment_profiles.json", "version_matrix.json",
            "context", "knowledge", "policies", "profile", "workflow",
        }:
            return root / "config" / name
    return root / name
