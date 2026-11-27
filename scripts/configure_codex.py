#!/usr/bin/env python3
"""Install the local AutoCut skill and register its local stdio MCP server.

The script edits only explicit Codex paths, makes timestamped backups before
writing configuration, and stores no API keys or secrets.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import time


def codex_root(value: str | None) -> Path:
    path = Path(value or __import__("os").environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
    if not path.exists():
        raise SystemExit(f"Codex root does not exist: {path}")
    return path


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def python_executable() -> str:
    candidate = project_root() / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    return str(candidate) if candidate.exists() else sys.executable


def install_skill(root: Path, source: Path) -> Path:
    skills_root = (root / "skills").resolve()
    target = (skills_root / "autocut-ai").resolve()
    if target.parent != skills_root or target.name != "autocut-ai":
        raise SystemExit(f"Refusing to replace unexpected skill path: {target}")
    skills_root.mkdir(parents=True, exist_ok=True)
    if target.exists():
        backup = skills_root / f"autocut-ai.backup-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copytree(target, backup)
        shutil.rmtree(target)
    shutil.copytree(source, target)
    return target


def backup_codex_config(root: Path) -> Path | None:
    config = (root / "config.toml").resolve()
    if not config.is_file():
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = config.with_name(f"config.toml.autocut-backup-{stamp}")
    shutil.copy2(config, backup)
    return backup


def register_mcp(name: str, server_name: str) -> None:
    python = python_executable()
    module = "autocut.mcp_server"
    root = project_root()
    existing = subprocess.run(
        [shutil.which("codex") or "codex", "mcp", "get", name],
        capture_output=True, text=True, timeout=30,
    )
    if existing.returncode == 0:
        print(f"MCP server {name!r} already exists; leaving it unchanged.")
        return
    command = [shutil.which("codex") or "codex", "mcp", "add", name,
               "--env", f"PYTHONPATH={root}",
               "--", python, "-m", module]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise SystemExit(result.stderr or result.stdout or f"Failed to register MCP server {server_name}.")
    print(result.stdout.strip())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-home", help="Codex home; defaults to CODEX_HOME or ~/.codex")
    parser.add_argument("--mcp-name", default="autocut-ai")
    parser.add_argument("--remove", action="store_true", help="Remove only the configured MCP server")
    args = parser.parse_args()

    root = codex_root(args.codex_home)
    if args.remove:
        subprocess.run([shutil.which("codex") or "codex", "mcp", "remove", args.mcp_name], timeout=60)
        return

    source = project_root() / "skills" / "autocut-ai"
    if not source.is_dir():
        raise SystemExit(f"Skill source is missing: {source}")
    target = install_skill(root, source)
    config_backup = backup_codex_config(root)
    register_mcp(args.mcp_name, "AutoCut AI")
    print(f"Skill installed: {target}")
    if config_backup:
        print(f"Codex config backup: {config_backup}")
    print("Run codex mcp get %s to verify the local stdio server." % args.mcp_name)


if __name__ == "__main__":
    main()
