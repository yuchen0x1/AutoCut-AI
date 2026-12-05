---
name: autocut-ai
description: Analyze local media, plan and edit real video timelines, generate independent Jianying plaintext drafts, render with FFmpeg, and monitor persisted editing tasks using the AutoCut AI MCP server.
---

# AutoCut AI Workflow

Use this skill when a user asks to scan local video, audio, image assets, understand timing and speech, generate an editing plan, render a new video, create a Jianying draft, or inspect editing task status.

## Core rules

- Call `autocut_get_system_info` before choosing model or encoder paths. Do not assume a missing dependency is available.
- A project id is required for editing operations. If none exists, call `autocut_create_project`, then `autocut_import_media`.
- For timing decisions, call real analysis first: `autocut_analyze_video`, and optionally `autocut_transcribe_audio`. Never invent scene or transcript boundaries.
- Long renders may return a task id. Poll `autocut_get_task_status`; cancel with `autocut_cancel_task` when the user changes direction.
- Generate a plan with `autocut_generate_edit_plan` before `autocut_create_timeline`, and report the plan mode and warnings. `offline-rules` means evidence-based heuristics, not human-level semantic understanding.
- Native Jianying compatibility must be treated as unverified until `autocut_open_jianying` output and the user's real desktop session confirm it. If a native operation returns `MANUAL_TAKEOVER_REQUIRED`, say exactly that instead of pretending it succeeded.
- Never overwrite user media. `autocut_export_video` requires an explicit new `.mp4` destination when the service default is not acceptable.
- API keys are read only from user-configured environment variables. Do not ask to store them in project data or settings.

## Recommended sequence

1. `autocut_check_jianying` when the target is a Jianying draft; otherwise use the independent FFmpeg engine.
2. `autocut_create_project` and `autocut_import_media` with absolute local paths.
3. `autocut_analyze_media` or `autocut_analyze_video`; enable `transcribe=true` only when the user wants subtitles or speech-based cuts.
4. `autocut_generate_edit_plan` with a natural-language instruction and options such as target duration, aspect ratio, pace and style.
5. Review the plan with the user when it materially removes speech, reorders events, or changes framing.
6. `autocut_create_timeline`, then `autocut_validate_project`.
7. Render via `autocut_export_video`; include `quality_check=true` for final delivery.
8. For Jianying handoff, call `autocut_edit_jianying_project` with an explicit new draft destination and ask the user to open and verify the timeline in their installed version.

## Failure handling

Report the stable error code, ask for the smallest missing input, and avoid retry loops for dependency, permission or manual-takeover errors. If a render fails, keep the project unchanged and inspect `autocut_validate_project`; if a task is interrupted, use `autocut_retry_task`.
