#!/usr/bin/env python3
"""Install the local AutoCut skill and register its local stdio MCP server.

The script edits only explicit Codex paths, makes timestamped backups before
writing configuration, and stores no API keys or secrets.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def codex_root(value: str | None) -> Path:
    path = Path(value or os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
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
        backup = skills_root / f"autocut-ai.backup-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns()}"
        shutil.copytree(target, backup)
        shutil.rmtree(target)
        print(f"Skill backup: {backup}")
    shutil.copytree(source, target)
    return target


def backup_codex_config(root: Path) -> Path | None:
    config = (root / "config.toml").resolve()
    if not config.is_file():
        return None
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns()}"
    backup = config.with_name(f"config.toml.autocut-backup-{stamp}")
    shutil.copy2(config, backup)
    return backup


def codex_environment(root: Path) -> dict[str, str]:
    environment = dict(os.environ)
    environment["CODEX_HOME"] = str(root)
    return environment


def register_mcp(name: str, server_name: str, root: Path, *, replace_existing: bool = False) -> None:
    python = python_executable()
    module = "autocut.mcp_server"
    project = project_root()
    environment = codex_environment(root)
    existing = subprocess.run(
        [shutil.which("codex") or "codex", "mcp", "get", name, "--json"],
        capture_output=True, text=True, timeout=30, env=environment,
    )
    if existing.returncode == 0:
        try:
            transport = json.loads(existing.stdout)["transport"]
        except (KeyError, TypeError, ValueError) as exc:
            raise SystemExit(f"Cannot verify existing MCP server {name!r}; leaving it unchanged.") from exc
        matches = (
            transport.get("type") == "stdio"
            and transport.get("command") == python
            and transport.get("args") == ["-m", module]
            and (transport.get("env") or {}).get("PYTHONPATH") == str(project)
        )
        if matches:
            print(f"MCP server {name!r} already points to this checkout; leaving it unchanged.")
            return
        if not replace_existing:
            raise SystemExit(
                f"MCP server {name!r} has a different configuration. "
                "Re-run with --replace-existing to replace it after backing up config.toml."
            )
    command = [shutil.which("codex") or "codex", "mcp", "add", name,
               "--env", f"PYTHONPATH={project}",
               "--", python, "-m", module]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, env=environment)
    if result.returncode:
        raise SystemExit(result.stderr or result.stdout or f"Failed to register MCP server {server_name}.")
    print(result.stdout.strip())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-home", help="Codex home; defaults to CODEX_HOME or ~/.codex")
    parser.add_argument("--mcp-name", default="autocut-ai")
    parser.add_argument("--replace-existing", action="store_true", help="Replace a different MCP configuration after backing it up")
    parser.add_argument("--remove", action="store_true", help="Remove only the configured MCP server")
    args = parser.parse_args()

    root = codex_root(args.codex_home)
    if args.remove:
        config_backup = backup_codex_config(root)
        subprocess.run(
            [shutil.which("codex") or "codex", "mcp", "remove", args.mcp_name],
            timeout=60, check=True, env=codex_environment(root),
        )
        if config_backup:
            print(f"Codex config backup: {config_backup}")
        return

    source = project_root() / "skills" / "autocut-ai"
    if not source.is_dir():
        raise SystemExit(f"Skill source is missing: {source}")
    target = install_skill(root, source)
    config_backup = backup_codex_config(root)
    register_mcp(args.mcp_name, "AutoCut AI", root, replace_existing=args.replace_existing)
    print(f"Skill installed: {target}")
    if config_backup:
        print(f"Codex config backup: {config_backup}")
    print("Run codex mcp get %s to verify the local stdio server." % args.mcp_name)


if __name__ == "__main__":
    main()
