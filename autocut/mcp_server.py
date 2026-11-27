"""Local stdio MCP bridge for the shared AutoCut service.

This module intentionally contains no business logic. The service performs
path validation, revision locking, backups and quality checks; MCP exposes the
same operations to a locally launched client.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

def _service() -> AutoCutService:
    # Instantiate lazily so MCP clients can call list_tools before Python
    # imports optional media dependencies. FastMCP calls tools one at a time.
    from .service import AutoCutService
    return AutoCutService()


def _call(function, **kwargs):
    try:
        return function(**kwargs)
    except Exception as exc:
        code = getattr(exc, "code", type(exc).__name__)
        details = getattr(exc, "details", None)
        raise RuntimeError(f"{code}: {exc}") from exc


mcp = FastMCP(
    "AutoCut AI",
    instructions=(
        "Local-first video editing bridge. Use get_task_status for tasks that "
        "return a task id. Jianying operations are version-gated and explicit "
        "manual takeover is not an implementation error."
    ),
)


@mcp.tool()
def autocut_get_system_info() -> dict[str, Any]:
    """Return hardware/runtime capabilities and dependency availability."""
    return _call(_service().system_info)


@mcp.tool()
def autocut_check_jianying() -> dict[str, Any]:
    """Detect the installed Jianying version, draft root and capabilities."""
    return _call(_service().check_jianying)


@mcp.tool()
def autocut_list_projects() -> list[dict[str, Any]]:
    """List locally persisted editing projects."""
    return _call(_service().list_projects)


@mcp.tool()
def autocut_create_project(name: str) -> dict[str, Any]:
    """Create a new editing project with a 1920x1080 default timeline."""
    return _call(_service().create_project, name=name)


@mcp.tool()
def autocut_import_media(project_id: str, paths: list[str]) -> list[dict[str, Any]]:
    """Probe and index local media files without modifying source files."""
    return _call(_service().import_media, project_id=project_id, paths=paths)


@mcp.tool()
def autocut_analyze_media(
    project_id: str,
    media_id: str | None = None,
    paths: list[str] | None = None,
) -> dict[str, Any]:
    """Run real FFmpeg metadata, scene, black-frame and silence analysis."""
    return _call(_service().analyze_media, project_id=project_id,
                 media_id=media_id, paths=paths)


@mcp.tool()
def autocut_analyze_video(
    project_id: str,
    media_id: str | None = None,
    transcribe: bool = False,
) -> dict[str, Any]:
    """Analyze a video using media evidence and optionally local ASR."""
    return _call(_service().analyze_video, project_id=project_id,
                 media_id=media_id, transcribe=transcribe)


@mcp.tool()
def autocut_transcribe_audio(
    project_id: str,
    media_id: str | None = None,
    path: str | None = None,
    language: str | None = None,
    model: str | None = None,
    allow_download: bool = False,
) -> dict[str, Any]:
    """Generate timestamped speech recognition data with faster-whisper."""
    return _call(
        _service().transcribe_audio, project_id=project_id, media_id=media_id,
        path=path, language=language, model=model, allow_download=allow_download,
    )


@mcp.tool()
def autocut_detect_scenes(project_id: str, media_id: str | None = None) -> dict[str, Any]:
    """Return real scene boundaries from cached or newly generated media analysis."""
    return _call(_service().detect_scenes, project_id=project_id, media_id=media_id)


@mcp.tool()
def autocut_find_highlights(
    project_id: str,
    media_id: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Rank evidence-backed candidate segments; this is not semantic understanding."""
    return _call(_service().find_highlights, project_id=project_id,
                 media_id=media_id, limit=limit)


@mcp.tool()
def autocut_generate_edit_plan(
    project_id: str,
    instruction: str,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create an explainable edit plan without changing the saved project."""
    return _call(_service().generate_edit_plan, project_id=project_id,
                 instruction=instruction, options=options)


@mcp.tool()
def autocut_create_timeline(
    project_id: str,
    plan: dict[str, Any] | None = None,
    instruction: str | None = None,
) -> dict[str, Any]:
    """Apply or generate a validated timeline plan and save a new revision."""
    return _call(_service().create_timeline, project_id=project_id,
                 plan=plan, instruction=instruction)


@mcp.tool()
def autocut_cut_video(
    project_id: str,
    clips: list[dict[str, Any]] | None = None,
    output: str | None = None,
) -> dict[str, Any]:
    """Render selected or current clips with the independent FFmpeg engine."""
    return _call(_service().cut_video, project_id=project_id, clips=clips, output=output)


@mcp.tool()
def autocut_add_subtitles(
    project_id: str,
    subtitles: list[dict[str, Any]] | None = None,
    transcribe: bool = False,
) -> dict[str, Any]:
    """Add explicit subtitles or generate them from local speech recognition."""
    return _call(_service().add_subtitles, project_id=project_id,
                 subtitles=subtitles, transcribe=transcribe)


@mcp.tool()
def autocut_add_music(
    project_id: str,
    path: str,
    start: float = 0,
    duration: float | None = None,
    volume: float = 0.15,
    loop: bool = False,
) -> dict[str, Any]:
    """Add a validated local music overlay to the timeline."""
    return _call(_service().add_music, project_id=project_id, path=path,
                 start=start, duration=duration, volume=volume, loop=loop)


@mcp.tool()
def autocut_add_sound_effects(
    project_id: str,
    path: str,
    start: float,
    duration: float | None = None,
    volume: float = 0.35,
) -> dict[str, Any]:
    """Add a validated short local sound effect overlay."""
    return _call(_service().add_sound_effects, project_id=project_id, path=path,
                 start=start, duration=duration, volume=volume)


@mcp.tool()
def autocut_add_transition(
    project_id: str,
    after_clip_id: str,
    effect: str = "crossfade",
    duration: float = 0.5,
) -> dict[str, Any]:
    """Apply supported clip fades. Native Jianying transitions are not auto-enabled."""
    return _call(_service().add_transition, project_id=project_id,
                 after_clip_id=after_clip_id, effect=effect, duration=duration)


@mcp.tool()
def autocut_apply_effects(
    project_id: str,
    clip_id: str | None = None,
    effects: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Apply supported local effects or return an explicit capability error."""
    return _call(_service().apply_effects, project_id=project_id,
                 clip_id=clip_id, effects=effects)


@mcp.tool()
def autocut_apply_color_grading(
    project_id: str,
    brightness: float | None = None,
    contrast: float | None = None,
    saturation: float | None = None,
    gamma: float | None = None,
) -> dict[str, Any]:
    """Apply FFmpeg color controls to the whole timeline."""
    return _call(_service().apply_color_grading, project_id=project_id,
                 brightness=brightness, contrast=contrast,
                 saturation=saturation, gamma=gamma)


@mcp.tool()
def autocut_reframe_video(
    project_id: str,
    width: int,
    height: int,
    mode: str = "fit",
) -> dict[str, Any]:
    """Set output framing. 'fit' is implemented; automatic subject tracking is not."""
    return _call(_service().reframe_video, project_id=project_id,
                 width=width, height=height, mode=mode)


@mcp.tool()
def autocut_edit_jianying_project(project_id: str, destination: str) -> dict[str, Any]:
    """Generate an independent plaintext Jianying draft from the project."""
    return _call(_service().edit_jianying_project, project_id=project_id,
                 destination=destination)


@mcp.tool()
def autocut_open_jianying(project_path: str | None = None) -> dict[str, Any]:
    """Launch Jianying. Opening a generated project still requires native verification."""
    return _call(_service().open_jianying, project_path=project_path)


@mcp.tool()
def autocut_save_project() -> dict[str, Any]:
    """Explicit capability boundary: drafts are revisioned before generation."""
    return {"status": "unsupported", "code": "MANUAL_TAKEOVER_REQUIRED",
            "message": "Saving a native Jianying draft through its desktop UI is not enabled."}


@mcp.tool()
def autocut_preview_project(project_id: str, output: str | None = None) -> dict[str, Any]:
    """Render a project for playback; return a task for long renders."""
    return _call(_service().preview_project, project_id=project_id, output=output)


@mcp.tool()
def autocut_validate_project(project_id: str) -> dict[str, Any]:
    """Validate media, timing, audio, subtitles and output dimensions."""
    return _call(_service().validate_project, project_id=project_id)


@mcp.tool()
def autocut_export_video(
    project_id: str,
    output: str | None = None,
    quality_check: bool = True,
) -> dict[str, Any]:
    """Render, decode-verify and independently quality-check an output video."""
    return _call(_service().export_video, project_id=project_id,
                 output=output, quality_check=quality_check)


@mcp.tool()
def autocut_get_task_status(task_id: str) -> dict[str, Any]:
    """Read persisted task state, progress, result or error."""
    return _call(_service().get_task_status, task_id=task_id)


@mcp.tool()
def autocut_cancel_task(task_id: str) -> dict[str, Any]:
    """Request cooperative cancellation of a queued or running task."""
    return _call(_service().cancel_task, task_id=task_id)


@mcp.tool()
def autocut_pause_task(task_id: str) -> dict[str, Any]:
    """Request cooperative pause at the next progress checkpoint."""
    return _call(_service().pause_task, task_id=task_id)


@mcp.tool()
def autocut_resume_task(task_id: str) -> dict[str, Any]:
    """Resume a paused task through the persistent worker queue."""
    return _call(_service().resume_task, task_id=task_id)


@mcp.tool()
def autocut_retry_task(task_id: str) -> dict[str, Any]:
    """Retry an interrupted or failed task using its persisted inputs."""
    return _call(_service().retry_task, task_id=task_id)


@mcp.tool()
def autocut_restore_project(project_id: str, revision: int) -> dict[str, Any]:
    """Restore project data from a stored revision while preserving history."""
    return _call(_service().restore_project, project_id=project_id, revision=revision)


@mcp.tool()
def autocut_get_settings() -> dict[str, Any]:
    """Read non-secret application settings."""
    return _call(_service().get_settings)


@mcp.tool()
def autocut_save_settings(values: dict[str, Any]) -> dict[str, Any]:
    """Save whitelisted non-secret settings; API keys must use environment variables."""
    return _call(_service().save_settings, values=values)


def main() -> None:
    """Run the MCP server on local stdio only."""
    mcp.run("stdio")


if __name__ == "__main__":
    main()
