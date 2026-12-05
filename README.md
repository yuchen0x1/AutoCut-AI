# AutoCut AI

AutoCut AI is a local-first Windows video editing workstation. Its shared Python service powers a native PySide6 desktop app, command-line interface, and local stdio MCP server. FFmpeg performs the actual media analysis and rendering; project history and resumable tasks are stored locally in SQLite.

## Desktop Preview

![AutoCut AI desktop workspace](docs/screenshots/01-ai.png)

The screenshots under `docs/screenshots/` are regenerated from the running application (`scripts/capture_desktop_screenshots.py`) during release verification, so they match the shipped build rather than a mockup. Empty workspaces explain the next action instead of showing a bare table.

## Features

- Import video, audio, and image files without changing their source files.
- Read media metadata and analyze scene changes, black frames, silence, and audio peaks with FFmpeg.
- Build explainable offline edit plans from duration, aspect ratio, platform, style, pace, and subtitle instructions.
- Edit and validate a continuous timeline; render MP4 with subtitles, music, clip speed/fades, and basic color adjustments.
- Decode-check exports and run a separate output quality report.
- Persist projects, revisions, task status, and events locally; tasks support progress, cancellation, retry, pause, and recovery.
- Optionally use faster-whisper with a local model for timestamped speech recognition.
- Detect installed Jianying, index native drafts read-only, and generate separate plaintext draft folders.
- Expose the same service through a local Codex Skill and MCP stdio server.
- Check GitHub stable releases and notify users when a newer version is available. Updates are not downloaded or installed silently.

## Windows Requirements

- Windows 10 or 11, x64.
- The portable package requires no Python installation. Extract it and run `AutoCut AI.exe`.
- Install FFmpeg and make `ffmpeg` and `ffprobe` available on `PATH` for media processing. FFmpeg is intentionally not bundled.
- Speech recognition requires an explicit local faster-whisper model; the model weights are not bundled or downloaded automatically.
- Jianying integration is optional. Native opening, saving, exporting, and Jianying-only effects are not considered supported until a version-specific desktop round-trip has passed.

Application state is kept under `%LOCALAPPDATA%\AutoCutAI` by default. Set `AUTOCUT_HOME` before launching to use a different location.

## Install From Source

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,speech,jianying]"
.\.venv\Scripts\python.exe -m autocut.desktop
```

Install FFmpeg separately, then verify it is available:

```powershell
ffmpeg -version
ffprobe -version
```

## Use The App

Create a project, import local media, inspect its analysis, and describe the intended edit. Review the generated plan before creating the timeline. Validate it before export; the output is decoded and quality-checked. To hand off a project to Jianying, create a new independent plaintext draft and verify it manually in the installed Jianying version.

Useful CLI commands:

```powershell
.\.venv\Scripts\autocut.exe system-info
.\.venv\Scripts\autocut.exe create-project "My Short Film"
.\.venv\Scripts\autocut.exe check-jianying
.\.venv\Scripts\autocut.exe check-update
```

## Codex MCP And Skill

From the repository root, run:

```powershell
.\.venv\Scripts\python.exe scripts\configure_codex.py
codex mcp get autocut-ai
```

The script detects `CODEX_HOME` or the default Codex directory, backs up `config.toml`, installs the project Skill, and registers a local stdio server. It stores no API keys. If an MCP server named `autocut-ai` already points to a different checkout, the script leaves it alone; review the existing config backup and pass `--replace-existing` only when replacement is intended. Restart Codex after changing MCP configuration.

To remove only this MCP entry, use `python scripts/configure_codex.py --remove`. The Skill is a separate folder under the detected Codex `skills` directory and can be removed independently.

An optional OpenAI-compatible planner reads its key only from the environment variable named by the non-secret `key_env` setting. It does not upload the source video by default. The offline rule planner remains available without API credentials.

## Jianying Compatibility

The adapter detects Jianying Professional `11.8.6.14891` on the development machine. Protected native drafts are opaque and remain read-only. Generated plaintext drafts are placed in a new directory, outside the Jianying draft root. This does not prove that Jianying can open, save, reopen, or export them. Unverified native operations return an explicit capability or manual-takeover result.

See [the compatibility evidence](docs/JIANYING_COMPATIBILITY.md) before using the adapter with other Jianying versions.

## Data And Safety

- Source files are indexed but not moved or modified.
- Existing Jianying drafts and installation files are protected from writes.
- Export and draft targets must be explicit, new paths; existing outputs are not silently overwritten.
- Project revisions and operation events are retained in the local data directory.
- The update checker only queries stable GitHub releases and shows a prompt. It does not execute downloaded packages.

## Project Documentation

- [Environment audit](docs/ENVIRONMENT_REPORT.md)
- [Open-source and license research](docs/OPEN_SOURCE_RESEARCH.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Jianying compatibility](docs/JIANYING_COMPATIBILITY.md)
- [User guide](docs/USER_GUIDE.md)
- [Developer guide](docs/DEVELOPER_GUIDE.md)
- [Test report](docs/TEST_REPORT.md)
- [Development progress](docs/DEVELOPMENT_PROGRESS.md)
- [Known limitations](docs/KNOWN_LIMITATIONS.md)
- [Release notes](docs/RELEASE_NOTES.md)

## Development And Release

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pip_audit --strict --skip-editable
.\scripts\build_windows.ps1
```

The Windows build creates an onedir portable folder under `dist`. A release tag runs tests and dependency auditing, builds the package, generates a SHA-256 checksum file, and publishes a GitHub Release. The package includes third-party license notices and does not include FFmpeg or model weights.

## License

AutoCut AI source code is licensed under Apache-2.0; see [LICENSE](LICENSE). Dependencies retain their own licenses. Qt/PySide and Python runtime license notices are included in the portable package. Jianying is a separate product, and its software, resources, media, and account permissions are not redistributed here.

## Roadmap

Next steps include verified Jianying desktop round-trips, richer timeline and video preview controls, optional visual-language analysis with user-selected models, and broader versioned export/render verification. Unverified capabilities remain disabled rather than being presented as complete.
