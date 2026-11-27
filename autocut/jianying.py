"""Version-aware, conservative integration with the local Jianying desktop app.

The adapter never decrypts native drafts or edits an existing draft in place.
Plaintext draft generation is a separate operation from native compatibility.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid
from typing import Any


MAX_DRAFT_BYTES = 64 * 1024 * 1024
VERIFIED_NATIVE_VERSIONS: frozenset[str] = frozenset()
KNOWN_WINDOW_SELECTORS: dict[str, dict[str, str]] = {
    "home": {"automation_id": "HomeWindow"},
    "editor": {"automation_id": "MainWindow"},
}
PROTECTED_INSTALL_MARKERS = {"JianyingPro.exe", "uninst.exe"}


class JianyingError(RuntimeError):
    """An actionable integration error with a stable machine-readable code."""

    def __init__(self, code: str, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def _registry_installs() -> list[dict]:
    if sys.platform != "win32":
        return []
    import winreg

    found = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for prefix in (
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
            r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ):
            try:
                with winreg.OpenKey(hive, prefix) as key:
                    count = winreg.QueryInfoKey(key)[0]
                    for index in range(count):
                        try:
                            with winreg.OpenKey(key, winreg.EnumKey(key, index)) as sub:
                                def value(name: str) -> str:
                                    try:
                                        return str(winreg.QueryValueEx(sub, name)[0])
                                    except OSError:
                                        return ""

                                name = value("DisplayName")
                                if not re.search(r"剪映|Jianying", name, re.I):
                                    continue
                                found.append({"name": name, "version": value("DisplayVersion"),
                                              "location": value("InstallLocation"),
                                              "icon": value("DisplayIcon"),
                                              "uninstall": value("UninstallString"),
                                              "quiet_uninstall": value("QuietUninstallString")})
                        except OSError:
                            continue
            except OSError:
                continue
    return found


def _executable_from_command(value: str) -> Path | None:
    """Extract an executable path from a registry icon or uninstall command."""
    if not value:
        return None
    match = re.search(r'(?i)(?:"([^"]+\.exe)"|([^\r\n"]+?\.exe))', value.strip())
    if not match:
        return None
    raw = match.group(1) or match.group(2) or ""
    try:
        return Path(raw.strip()).expanduser()
    except (OSError, ValueError):
        return None


def _installation_roots(installs: list[dict]) -> list[Path]:
    """Resolve only registry-declared roots; never scan an entire drive."""
    roots: list[Path] = []
    for item in installs:
        candidates: list[Path] = []
        if item.get("location"):
            candidates.append(Path(item["location"]))
        for key in ("icon", "uninstall", "quiet_uninstall"):
            executable = _executable_from_command(item.get(key, ""))
            if executable:
                candidates.append(executable.parent)
        for candidate in candidates:
            try:
                resolved = candidate.expanduser().resolve()
            except (OSError, ValueError):
                continue
            if resolved not in roots:
                roots.append(resolved)
    return roots


def _version_sort(path: Path) -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", path.parent.name))


def _candidate_executables(root: Path) -> list[Path]:
    """Return the root launcher and versioned executables below one root."""
    candidates: list[Path] = []
    root_executable = root / "JianyingPro.exe"
    if root_executable.is_file():
        candidates.append(root_executable)
    if root.is_dir():
        try:
            children = list(root.iterdir())
        except OSError:
            children = []
        for child in children:
            executable = child / "JianyingPro.exe"
            if child.is_dir() and re.fullmatch(r"\d+(?:\.\d+)+", child.name) and executable.is_file():
                candidates.append(executable)
    return candidates


def _executable_version(path: Path) -> str | None:
    if re.fullmatch(r"\d+(?:\.\d+)+", path.parent.name):
        return path.parent.name
    return None


def _custom_draft_root(user_data: Path) -> Path | None:
    settings = user_data / "Config" / "globalSetting"
    if not settings.is_file() or settings.stat().st_size > 2 * 1024 * 1024:
        return None
    for line in settings.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if line.startswith("currentCustomDraftPath="):
            raw = line.split("=", 1)[1].strip().replace("\\\\", "\\")
            if raw:
                return Path(raw)
    return None


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _content_format(path: Path) -> str:
    """Classify a draft payload without attempting to decrypt or modify it."""
    try:
        with path.open("rb") as stream:
            sample = stream.read(4096).lstrip(b"\xef\xbb\xbf\x00\t\r\n ")
    except OSError:
        return "unreadable"
    if sample.startswith((b"{", b"[")):
        return "plaintext_json"
    return "opaque"


def _list_drafts(draft_root: Path) -> list[dict]:
    """Index top-level projects and their bounded Timelines subtree read-only."""
    drafts: list[dict] = []
    if not draft_root.is_dir():
        return drafts
    try:
        children = sorted(draft_root.iterdir(), key=lambda item: item.name.casefold())
    except OSError:
        return drafts
    for child in children:
        if not child.is_dir() or child.name.startswith("."):
            continue
        direct = child / "draft_content.json"
        timeline_root = child / "Timelines"
        timeline_paths: list[Path] = []
        if timeline_root.is_dir():
            try:
                timeline_children = sorted(timeline_root.iterdir(), key=lambda item: item.name.casefold())
            except OSError:
                timeline_children = []
            for timeline in timeline_children:
                content = timeline / "draft_content.json"
                if timeline.is_dir() and content.is_file():
                    timeline_paths.append(content)
        if not direct.is_file() and not timeline_paths:
            continue
        content_paths = ([direct] if direct.is_file() else []) + timeline_paths
        primary = direct if direct.is_file() else timeline_paths[0]
        drafts.append({
            "name": child.name,
            "path": str(child),
            "bytes": primary.stat().st_size,
            "content_path": str(primary),
            "timeline_content_paths": [str(path) for path in timeline_paths],
            "format": _content_format(primary),
            "read_only": True,
        })
    return drafts


def _process_executable(process_id: int) -> str | None:
    if os.name != "nt" or process_id <= 0:
        return None
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000, False, int(process_id))
        if not handle:
            return None
        try:
            size = ctypes.c_ulong(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return None
            return buffer.value
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, ValueError):
        return None


def _safe_property(control: Any, name: str, default: Any = None) -> Any:
    try:
        return getattr(control, name)
    except Exception:
        return default


def _window_selector(window: Any, installation_root: Path | None) -> tuple[str | None, str | None]:
    automation_id = str(_safe_property(window, "AutomationId", "") or "")
    if automation_id == "HomeWindow":
        return "home", "automation_id"
    if automation_id == "MainWindow":
        return "editor", "automation_id"
    process_path = _process_executable(int(_safe_property(window, "ProcessId", 0) or 0))
    if process_path:
        try:
            executable = Path(process_path).resolve()
        except (OSError, ValueError):
            executable = Path(process_path)
        if installation_root and _is_within(executable, installation_root):
            return "jianying_process", "process_path"
        if executable.name.casefold() == "jianyingpro.exe":
            return "jianying_process", "process_name"
    return None, None


def _control_summary(window: Any, limit: int = 100) -> list[dict]:
    controls: list[dict] = []

    def visit(control: Any, depth: int) -> None:
        if len(controls) >= limit or depth > 4:
            return
        try:
            children = control.GetChildren()
        except Exception:
            return
        for child in children:
            if len(controls) >= limit:
                return
            name = str(_safe_property(child, "Name", "") or "")
            automation_id = str(_safe_property(child, "AutomationId", "") or "")
            control_type = str(_safe_property(child, "ControlTypeName", "") or "")
            class_name = str(_safe_property(child, "ClassName", "") or "")
            if name or automation_id or control_type:
                controls.append({
                    "name": name,
                    "automation_id": automation_id,
                    "control_type": control_type,
                    "class_name": class_name,
                    "depth": depth,
                })
            visit(child, depth + 1)

    visit(window, 1)
    return controls


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def native_compatibility_status(version: str | None) -> dict[str, str]:
    """Report native-format support without treating a detected version as proof."""
    if not version:
        return {
            "status": "unknown_version",
            "native_verified": "false",
            "message": "Jianying version could not be determined.",
        }
    if version in VERIFIED_NATIVE_VERSIONS:
        return {
            "status": "verified",
            "native_verified": "true",
            "message": f"Jianying {version} native compatibility was verified by an installed-version round trip.",
        }
    return {
        "status": "unverified",
        "native_verified": "false",
        "message": f"Jianying {version} is detected, but native draft compatibility is not verified.",
    }


def assert_native_compatibility(version: str | None) -> None:
    """Version gate for operations that would depend on native draft semantics."""
    if version not in VERIFIED_NATIVE_VERSIONS:
        raise JianyingError(
            "JIANYING_VERSION_UNVERIFIED",
            "This Jianying version has not passed a native draft round-trip test.",
            details={"version": version, "verified_versions": sorted(VERIFIED_NATIVE_VERSIONS)},
        )


def detect_jianying() -> dict[str, Any]:
    """Inspect registry-declared roots and one bounded settings key.

    The detector never walks a drive. It checks only the installation root,
    immediate version directories, the active draft root, and one setting key.
    """
    user_data = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "JianyingPro" / "User Data"
    installs = _registry_installs()
    roots = _installation_roots(installs)
    roots.extend([
        Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "JianyingPro" / "Apps",
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "JianyingPro",
        Path("D:/JianyingPro"),
    ])
    candidates: dict[Path, dict[str, Any]] = {}
    for root in dict.fromkeys(roots):
        for candidate in _candidate_executables(root):
            kind = "versioned" if _executable_version(candidate) else "launcher"
            candidates[candidate] = {"path": candidate, "kind": kind}
    ordered = sorted(candidates, key=lambda path: (_version_sort(path), path.parent.name == ""), reverse=True)
    executable = next((path for path in ordered if candidates[path]["kind"] == "versioned"), None)
    executable = executable or (ordered[0] if ordered else None)
    launcher = next((path for path in ordered if candidates[path]["kind"] == "launcher"), None)
    registry_version = next((item.get("version", "") for item in installs if item.get("version")), None)
    version = _executable_version(executable) if executable else None
    version = version or registry_version
    if executable and executable.parent.name and executable.parent.name in {
        item.get("version", "") for item in installs
    }:
        version = executable.parent.name
    installation_root = None
    if executable:
        installation_root = executable.parent.parent if _executable_version(executable) else executable.parent
    draft_root = _custom_draft_root(user_data) or user_data / "Projects" / "com.lveditor.draft"
    drafts = _list_drafts(draft_root)
    executable_details = []
    for path in ordered:
        detail = candidates[path]
        executable_details.append({
            "path": str(path),
            "kind": detail["kind"],
            "version": _executable_version(path),
        })
    compatibility = native_compatibility_status(version)
    return {
        "installed": executable is not None,
        "version": version,
        "executable": str(executable) if executable else None,
        "launcher_executable": str(launcher) if launcher else None,
        "install_directory": str(executable.parent) if executable else None,
        "installation_root": str(installation_root) if installation_root else None,
        "executables": [str(path) for path in ordered],
        "executable_details": executable_details,
        "draft_root": str(draft_root),
        "user_data": str(user_data),
        "drafts": drafts,
        "native_compatibility_verified": compatibility["native_verified"] == "true",
        "native_compatibility": compatibility,
        "capabilities": capability_map(),
    }


def capability_map() -> dict[str, dict[str, str]]:
    return {
        "detect_installation": {"status": "supported", "route": "registry_install_root_and_settings"},
        "read_plaintext_draft": {"status": "supported", "route": "json_read_only"},
        "read_protected_draft": {"status": "unsupported", "route": "manual_takeover"},
        "generate_plaintext_draft": {"status": "optional_dependency", "route": "pyJianYingDraft"},
        "native_version_gate": {"status": "supported", "route": "verified_version_allowlist"},
        "native_open_generated_draft": {"status": "unverified", "route": "manual_takeover"},
        "launch_application": {"status": "supported", "route": "process"},
        "inspect_windows": {"status": "supported_on_windows", "route": "uia_read_only_selectors"},
        "native_export": {"status": "unverified", "route": "manual_takeover"},
        "native_effects": {"status": "unverified", "route": "manual_takeover"},
    }


def read_draft(path: str | Path) -> dict:
    """Return an actual plaintext draft document, or a stable format error."""
    source = Path(path).expanduser().resolve()
    if source.is_dir():
        source /= "draft_content.json"
    if not source.is_file():
        raise JianyingError("DRAFT_NOT_FOUND", "Draft content file does not exist.")
    if source.stat().st_size > MAX_DRAFT_BYTES:
        raise JianyingError("DRAFT_TOO_LARGE", "Draft exceeds the 64 MiB inspection limit.")
    try:
        document = json.loads(source.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise JianyingError("UNSUPPORTED_DRAFT_FORMAT",
                           "This draft is not plaintext JSON. Use the matching Jianying application; protected drafts are not decrypted.") from exc
    if not isinstance(document, dict) or not isinstance(document.get("tracks"), list):
        raise JianyingError("INVALID_DRAFT_STRUCTURE", "Expected a draft object with a tracks array.")
    return document


def _number(value: Any, field: str, *, minimum: float = 0.0, positive: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise JianyingError("INVALID_TIMELINE", f"Invalid numeric field: {field}.") from exc
    if not math.isfinite(number) or number < minimum or (positive and number <= minimum):
        raise JianyingError("INVALID_TIMELINE", f"Out-of-range numeric field: {field}.")
    return number


def _validate_project(project: dict) -> tuple[dict, dict, list]:
    timeline = project.get("timeline")
    if not isinstance(timeline, dict) or not isinstance(timeline.get("clips"), list):
        raise JianyingError("INVALID_TIMELINE", "Project requires a timeline with clips.")
    for field, default in (("width", 1920), ("height", 1080), ("fps", 30)):
        value = _number(timeline.get(field, default), field, positive=True)
        if value != int(value) or value > (16384 if field != "fps" else 240):
            raise JianyingError("INVALID_TIMELINE", f"Unsupported {field}.")
    media = {str(item["id"]): item for item in project.get("media", [])}
    if not timeline["clips"]:
        raise JianyingError("EMPTY_TIMELINE", "At least one video/image clip is required.")
    previous_end = 0.0
    for clip in sorted(timeline["clips"], key=lambda item: item.get("start", 0)):
        material = media.get(str(clip.get("media_id")))
        if material is None:
            raise JianyingError("MISSING_MEDIA", "Timeline refers to an unknown media id.")
        source = Path(material.get("path", "")).expanduser().resolve()
        if not source.is_file():
            raise JianyingError("MISSING_MEDIA", "Referenced media file does not exist.")
        start = _number(clip.get("start", 0), "clip.start")
        duration = _number(clip.get("duration"), "clip.duration", positive=True)
        offset = _number(clip.get("source_start", 0), "clip.source_start")
        speed = _number(clip.get("speed", 1), "clip.speed", positive=True)
        _number(clip.get("volume", 1), "clip.volume")
        target_duration = duration / speed
        if start < previous_end - 0.000001:
            raise JianyingError("OVERLAPPING_CLIPS", "Primary video clips overlap; use a separate overlay track.")
        previous_end = start + target_duration
        if material.get("kind") not in {"image", "picture"}:
            available = _number(material.get("duration"), "media.duration", positive=True)
            if offset + duration > available + 0.05:
                raise JianyingError("SOURCE_RANGE_EXCEEDED", "Clip exceeds its source duration.")
    return timeline, media, timeline["clips"]


def generate_draft(project: dict, destination: str | Path) -> dict:
    """Create a new legacy/plaintext draft without touching native indexes.

    The generated project remains explicitly unverified for the installed native
    version. The caller must open it and inspect its timeline before delivery.
    """
    target = Path(destination).expanduser()
    if not target.is_absolute():
        raise JianyingError("ABSOLUTE_PATH_REQUIRED", "Draft destination must be an explicit absolute directory.")
    target = target.resolve()
    installation = detect_jianying()
    configured_root = Path(installation["draft_root"]).resolve() if installation.get("draft_root") else None
    if configured_root and (target == configured_root or configured_root in target.parents):
        raise JianyingError("JIANYING_DRAFT_ROOT_PROTECTED", "Refusing to write into the active Jianying draft root; choose an independent destination.")
    installation_root = Path(installation["installation_root"]).resolve() if installation.get("installation_root") else None
    if installation_root and (target == installation_root or installation_root in target.parents):
        raise JianyingError("JIANYING_INSTALLATION_PROTECTED", "Refusing to write inside the Jianying installation directory.")
    user_data = Path(installation["user_data"]).resolve() if installation.get("user_data") else None
    default_drafts = user_data / "Projects" / "com.lveditor.draft" if user_data else None
    if default_drafts and (target == default_drafts or default_drafts in target.parents):
        raise JianyingError("JIANYING_DRAFT_ROOT_PROTECTED", "Refusing to write into Jianying's default draft root; choose an independent destination.")
    if target.exists():
        raise JianyingError("DESTINATION_EXISTS", "Draft destination already exists; no files were overwritten.")
    timeline, media, clips = _validate_project(project)
    try:
        import pyJianYingDraft as draft
    except ImportError as exc:
        raise JianyingError("DEPENDENCY_MISSING", "Install the optional pyJianYingDraft dependency to generate plaintext drafts.") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = target.parent / f".{target.name}.autocut-{uuid.uuid4().hex}.staging"
    stage.mkdir()
    output = stage / target.name
    try:
        script = draft.DraftFolder(str(stage)).create_draft(
            target.name, int(timeline.get("width", 1920)), int(timeline.get("height", 1080)),
            int(timeline.get("fps", 30)), allow_replace=False,
        )
        video_track = script.append_track(draft.TrackSpec(draft.TrackType.video, "AutoCut Video"))
        for clip in clips:
            material = media[str(clip["media_id"])]
            source = str(Path(material["path"]).expanduser().resolve())
            us = lambda value: round(float(value) * 1_000_000)
            speed = float(clip.get("speed", 1))
            source_duration = float(clip["duration"])
            target_duration = source_duration / speed
            target_time = draft.Timerange(us(clip.get("start", 0)), us(target_duration))
            kwargs = {
                "volume": float(clip.get("volume", 1)),
                "speed": speed,
            }
            if material.get("kind") not in {"image", "picture"}:
                kwargs["source_timerange"] = draft.Timerange(
                    us(clip.get("source_start", 0)), us(source_duration)
                )
            script.add_segment(draft.VideoSegment(source, target_time, **kwargs), video_track)
        subtitles = timeline.get("subtitles", [])
        if subtitles:
            text_track = script.append_track(draft.TrackSpec(draft.TrackType.text, "AutoCut Subtitles"))
            for subtitle in subtitles:
                start = _number(subtitle.get("start"), "subtitle.start")
                end = _number(subtitle.get("end"), "subtitle.end")
                if end <= start or not str(subtitle.get("text", "")).strip():
                    raise JianyingError("INVALID_SUBTITLE", "Subtitle needs text and a positive time range.")
                segment = draft.TextSegment(str(subtitle["text"]), draft.Timerange(us(start), us(end - start)),
                                            clip_settings=draft.ClipSettings(transform_y=-0.8))
                script.add_segment(segment, text_track)
        for index, music in enumerate(timeline.get("music", [])):
            path = Path(music.get("path", "")).expanduser().resolve()
            if not path.is_file():
                raise JianyingError("MISSING_MEDIA", "Music source file does not exist.")
            track = script.append_track(draft.TrackSpec(draft.TrackType.audio, f"AutoCut Music {index + 1}"))
            start = _number(music.get("start", 0), "music.start")
            duration = _number(music.get("duration"), "music.duration", positive=True)
            volume = _number(music.get("volume", 0.2), "music.volume")
            segment = draft.AudioSegment(str(path), draft.Timerange(us(start), us(duration)), volume=volume)
            script.add_segment(segment, track)
        script.save()
        content = read_draft(output)
        meta_path = output / "draft_meta_info.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        meta.update({"draft_id": content.get("id", str(uuid.uuid4())),
                     "draft_name": project.get("name", target.name),
                     "draft_fold_path": str(target), "draft_root_path": str(target.parent),
                     "draft_timeline_materials_size": 0,
                     "tm_draft_create": int(time.time() * 1_000_000),
                     "tm_draft_modified": int(time.time() * 1_000_000)})
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        backup = output / ".autocut-backup"
        backup.mkdir()
        backup_entries = []
        for name in ("draft_content.json", "draft_meta_info.json"):
            shutil.copy2(output / name, backup / name)
            source = output / name
            backup_entries.append({
                "name": name,
                "bytes": source.stat().st_size,
                "sha256": _sha256_file(source),
            })
        backup_manifest = {
            "format": "autocut-backup-v1",
            "created": int(time.time()),
            "files": backup_entries,
        }
        (backup / "manifest.json").write_text(
            json.dumps(backup_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        manifest = {"generator": "AutoCut AI", "format": "pyJianYingDraft plaintext",
                    "project_id": project.get("id"), "native_verified": False,
                    "warning": "Open in the installed Jianying version and verify the timeline before delivery."}
        (output / "autocut_compatibility.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        output.rename(target)
        stage.rmdir()
    except Exception as exc:
        if isinstance(exc, JianyingError):
            exc.details["staging_directory"] = str(stage)
            raise
        raise JianyingError("DRAFT_GENERATION_FAILED", "Draft generation failed; partial files remain in the isolated staging directory.",
                           details={"staging_directory": str(stage), "reason": str(exc)}) from exc
    return {"path": str(target), "content_path": str(target / "draft_content.json"),
            "backup": str(target / ".autocut-backup"),
            "backup_manifest": str(target / ".autocut-backup" / "manifest.json"),
            "native_verified": False,
            "format": "plaintext", "clips": len(clips),
            "warning": manifest["warning"]}


def inspect_windows() -> dict:
    """Inspect visible Jianying windows without clicking or invoking controls."""
    if sys.platform != "win32":
        return {"windows": [], "uia_available": False, "reason": "Windows is required."}
    try:
        import uiautomation as auto
    except ImportError:
        return {"windows": [], "uia_available": False, "reason": "Install uiautomation for native window inspection."}
    installation = detect_jianying()
    installation_root = Path(installation["installation_root"]) if installation.get("installation_root") else None
    windows = []
    with auto.UIAutomationInitializerInThread():
        for window in auto.GetRootControl().GetChildren():
            selector, selector_source = _window_selector(window, installation_root)
            name = str(_safe_property(window, "Name", "") or "")
            if selector is None and not re.search(r"剪映|Jianying", name, re.I):
                continue
            children = _safe_property(window, "GetChildren", None)
            try:
                child_count = len(children()) if callable(children) else 0
            except Exception:
                child_count = 0
            windows.append({
                "name": name,
                "automation_id": str(_safe_property(window, "AutomationId", "") or ""),
                "class_name": str(_safe_property(window, "ClassName", "") or ""),
                "handle": int(_safe_property(window, "NativeWindowHandle", 0) or 0),
                "process_id": int(_safe_property(window, "ProcessId", 0) or 0),
                "process_path": _process_executable(int(_safe_property(window, "ProcessId", 0) or 0)),
                "selector": selector,
                "selector_source": selector_source,
                "child_count": child_count,
                "controls": _control_summary(window),
            })
    return {
        "windows": windows,
        "uia_available": True,
        "read_only": True,
        "known_selectors": KNOWN_WINDOW_SELECTORS,
    }


def open_jianying(project_path: str | Path | None = None) -> dict:
    """Launch Jianying; never claim an unverified project-open command worked."""
    installation = detect_jianying()
    if not installation["installed"]:
        raise JianyingError("JIANYING_NOT_INSTALLED", "Jianying was not found in registered install locations.")
    executable = installation.get("executable")
    if not executable:
        raise JianyingError("JIANYING_NOT_INSTALLED", "Jianying executable could not be located.")
    if project_path is not None:
        path = Path(project_path).expanduser().resolve()
        if not path.is_dir() or not (path / "draft_content.json").is_file():
            raise JianyingError("DRAFT_NOT_FOUND", "Select a draft directory containing draft_content.json.")
        configured_root = Path(installation["draft_root"]).resolve()
        if path == configured_root or configured_root in path.parents:
            raise JianyingError(
                "JIANYING_DRAFT_ROOT_PROTECTED",
                "Refusing to launch Jianying against the active draft root as if it were a single project.",
            )
        # There is no verified public command-line project-open contract in 11.8.6.
        subprocess.Popen([executable], close_fds=True)
        return {"launched": True, "opened_project_verified": False, "project_path": str(path),
                "code": "MANUAL_TAKEOVER_REQUIRED",
                "message": "Jianying is open. Import/open this independent draft through its home screen and verify the timeline."}
    subprocess.Popen([executable], close_fds=True)
    return {"launched": True, "opened_project_verified": False}


def export_native(*_args: Any, **_kwargs: Any) -> dict:
    raise JianyingError("MANUAL_TAKEOVER_REQUIRED",
                       "Native export is not verified for this Jianying version. Use the native export dialog or the independent FFmpeg export engine.")



