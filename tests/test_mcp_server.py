"""MCP protocol and tool-surface verification with no simulated success."""

import json
from pathlib import Path
import os
import sys

import pytest


pytest.importorskip("mcp")


def list_tool_names():
    from autocut.mcp_server import mcp
    import asyncio
    return {tool.name for tool in asyncio.run(mcp.list_tools())}


def expected_tools():
    return {
        "autocut_get_system_info", "autocut_check_jianying", "autocut_list_projects",
        "autocut_create_project", "autocut_save_project",
        "autocut_import_media", "autocut_analyze_media", "autocut_analyze_video",
        "autocut_transcribe_audio", "autocut_detect_scenes", "autocut_find_highlights",
        "autocut_generate_edit_plan", "autocut_create_timeline", "autocut_cut_video",
        "autocut_add_subtitles", "autocut_add_music", "autocut_add_sound_effects",
        "autocut_add_transition", "autocut_apply_effects", "autocut_apply_color_grading",
        "autocut_reframe_video", "autocut_edit_jianying_project", "autocut_open_jianying",
        "autocut_save_project", "autocut_preview_project", "autocut_validate_project",
        "autocut_export_video", "autocut_get_task_status", "autocut_cancel_task",
        "autocut_pause_task", "autocut_resume_task", "autocut_retry_task",
        "autocut_restore_project", "autocut_get_settings", "autocut_save_settings",
    }


def test_exposes_required_tool_surface():
    names = list_tool_names()
    missing = expected_tools() - names
    unexpected = names - expected_tools()
    assert not missing, missing
    assert not unexpected, unexpected


def test_skill_install_script_is_configurable(tmp_path: Path):
    import scripts.configure_codex as installer

    root = tmp_path / "codex-home"
    (root / "skills").mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "skills" / "autocut-ai"
    target = installer.install_skill(root, source)
    assert (target / "SKILL.md").is_file()
    assert target.name == "autocut-ai"


def test_configure_codex_reports_missing_root():
    import scripts.configure_codex as installer
    with pytest.raises(SystemExit, match="does not exist"):
        installer.codex_root(str(Path("Z:/definitely/not/a/codex/root")))


def test_codex_config_backup_is_created(tmp_path: Path):
    import scripts.configure_codex as installer

    root = tmp_path / "codex-home"
    root.mkdir()
    config = root / "config.toml"
    config.write_text("[mcp_servers.demo]\ncommand = 'demo'\n", encoding="utf-8")
    backup = installer.backup_codex_config(root)
    assert backup is not None
    assert backup.read_text(encoding="utf-8") == config.read_text(encoding="utf-8")


def test_real_stdio_client_lists_and_calls_tools():
    """Exercise the official MCP client over the stdio transport."""
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    root = Path(__file__).resolve().parents[1]
    python = root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.exists():
        python = Path(sys.executable)

    async def exercise():
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(root)
        parameters = StdioServerParameters(
            command=str(python),
            args=["-m", "autocut.mcp_server"],
            cwd=str(root),
            env=environment,
        )
        async with stdio_client(parameters) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                listed = await session.list_tools()
                names = {tool.name for tool in listed.tools}
                assert expected_tools() == names
                result = await session.call_tool("autocut_save_project", {})
                assert not result.isError
                assert result.structuredContent["status"] == "unsupported"
                assert result.structuredContent["code"] == "MANUAL_TAKEOVER_REQUIRED"

    anyio.run(exercise)
