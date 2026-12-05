# AutoCut AI User Guide

## Start

1. Install the AutoCut portable folder or create a Python environment using the README instructions.
2. Install FFmpeg separately and confirm both `ffmpeg` and `ffprobe` resolve on `PATH`.
3. Launch `AutoCut AI.exe` or run `python -m autocut.desktop` from the repository environment.
4. Open System Info to confirm FFmpeg, storage, and optional model availability.

Projects, task history, and cached analysis are stored in `%LOCALAPPDATA%\AutoCutAI` unless `AUTOCUT_HOME` is set before launch.

## Make An Edit

1. Create a project and import videos, audio, or still images from local paths.
2. Select the imported media and request analysis. Scene boundaries, black frames, silence, and audio peaks are measured from the actual files.
3. Enter an instruction with desired duration, aspect ratio, platform, pace, style, and caption intent. The plan view states whether the offline evidence-based planner or an explicitly configured compatible planner was used.
4. Review the plan, apply it to the project, and validate the timeline.
5. Optionally trim, reorder, or remove timeline clips; add time-aligned subtitles, music, or supported local fades and color settings.
6. Choose a new `.mp4` output path. The export task reports progress and can be cancelled; completed output is decoded and independently checked.
7. Use the task workspace to inspect status, errors, retries, and recovered interrupted work.

The rule planner does not identify people, infer story context, assess emotion, or guarantee that a segment is subjectively interesting. Inspect the plan before exporting edits that change dialogue or story order.

## Speech And Captions

Install the optional `speech` extra. Choose a language and model in Settings; ASR runs locally with faster-whisper. Model files are not bundled. Enabling a first-time model download requires an explicit setting. Until a model is present, transcription returns a clear missing-model error and does not create placeholder captions.

Captions generated from a transcript are mapped through each clip's source trim and playback speed. Review their text and timing before export.

## Jianying Handoff

Install the optional `jianying` extra. AutoCut can detect the installed app and generate a separate plaintext draft outside the active Jianying drafts root. Never use an existing draft as the output destination. Current native draft opening, saving, native effects, and exporting have not passed a full round-trip in Jianying `11.8.6.14891`; verify the generated draft manually and retain the original project. An explicit manual-takeover result is expected for unsupported native operations.

## Codex

Run `python scripts/configure_codex.py` from the source checkout. Inspect the printed config backup, then restart Codex. Use `codex mcp get autocut-ai` to confirm the local stdio server is registered. The AutoCut Skill can analyze local assets, plan work, call the editing service, and poll long tasks. It does not bypass media permissions or Jianying's host authorization.

If the same MCP name is already used by a different checkout, the installer stops and preserves it. Pass `--replace-existing` only after deciding the current entry should be replaced. The `--remove` option backs up Codex config before removing just the named MCP entry.

## Updates And Recovery

Update discovery checks the latest published stable GitHub Release and presents an actionable notification. It never downloads or runs an update in the background. Follow the release asset instructions and keep a copy of project state before replacing a portable folder.

Use the project revision list to restore a prior saved project revision. Interrupted or failed background tasks retain their inputs and can be retried. Task recovery is not guaranteed to resume an FFmpeg process at its last encoded byte; a retry starts the operation again from its saved input.

## Troubleshooting

- **FFmpeg unavailable:** install a Windows FFmpeg build separately, add its `bin` folder to `PATH`, and restart AutoCut.
- **Export fails:** inspect the task error, confirm the source media remains present and readable, check free disk space, and validate the project before retrying.
- **GPU encoding fails:** use the automatic encoder setting; a failed hardware initialization selects the CPU encoder.
- **No captions appear:** install the speech extra, verify the selected model exists locally, and confirm the source has an audio stream.
- **Jianying draft is not recognized:** verify the app version and choose a new independent output location. Native compatibility is version-gated and may require manual verification.
- **Codex cannot see the MCP server:** restart Codex and run `codex mcp get autocut-ai`; use the printed backup to inspect the configured checkout without exposing any secret values.

For the evidence and remaining limits, see [TEST_REPORT.md](TEST_REPORT.md), [JIANYING_COMPATIBILITY.md](JIANYING_COMPATIBILITY.md), and [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).
