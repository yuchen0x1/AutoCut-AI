# AutoCut AI Developer Guide

## Environment

From the repository root, run `scripts/setup_windows.ps1`. Use `-WithSpeech` or `-WithJianying` to install those optional dependencies, and `-Development` to add test and packaging tools. FFmpeg remains a separately installed system dependency.

## Code Boundaries

- `autocut/service.py` is the shared business API used by the desktop app, CLI, and MCP server.
- `autocut/store.py` owns SQLite projects, revisions, task state, settings, and event persistence.
- `autocut/tasks.py` dispatches serializable operations and reports progress, cancellation, pause, and recovery.
- `autocut/media.py`, `transcription.py`, and `render.py` own local inspection, optional ASR, rendering, and quality checks.
- `autocut/jianying.py` isolates version detection, draft safety, plaintext generation, and the native capability boundary.
- `autocut/mcp_server.py` exposes service operations through stdio. It does not provide an arbitrary command execution tool.
- `autocut/desktop.py` presents the service through native Qt widgets.

Keep UI, CLI, and MCP behavior in the service instead of duplicating business rules in each front end. Add an error code for unsupported or unavailable features instead of returning an invented successful result.

## Validation

Run these checks before making a release candidate:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pip_audit --strict --skip-editable
```

Media tests create temporary real fixtures with FFmpeg. Do not add user media, personal credentials, cached models, or private app data to the repository. For Jianying experiments, use a new destination outside the active draft root and confirm pre-existing drafts remain unchanged.

## Packaging And Release

1. Review `docs/TEST_REPORT.md` and update it only with checks that actually ran.
2. Refresh Qt license documents when changing the pinned PySide6 version with `scripts/fetch_legal.ps1 -QtVersion <version>`.
3. Build the validated x64 onedir portable folder with `scripts/build_windows.ps1`.
4. Launch the exact built executable, inspect all workspace screens, exercise a media workflow, and record real screenshots in `docs/screenshots`.
5. Re-run the test suite and dependency audit. Verify the third-party license and checksum reports in the package.
6. Push `main`, wait for CI and CodeQL, then create a matching `vMAJOR.MINOR.PATCH` tag. The release workflow re-runs checks and publishes the portable package and SHA-256 sums.

The release workflow checks all current project dependencies with `pip-audit`. A finding is a release blocker; record the corrected lock or dependency bound and verify it again before publishing.
