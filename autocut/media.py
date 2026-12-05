"""Read-only media inspection and cancellable FFmpeg analysis."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Callable


Progress = Callable[[float, str], None] | None
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".opus"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
ANALYSIS_VERSION = "ffmpeg-preanalysis-v3"


class MediaError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class TaskCancelled(MediaError):
    def __init__(self):
        super().__init__("CANCELLED", "The operation was cancelled.")


def check_cancelled(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise TaskCancelled()


def notify(progress: Progress, value: float, message: str) -> None:
    if progress:
        progress(max(0.0, min(1.0, value)), message)


def executable(name: str) -> str:
    override = os.environ.get(f"AUTOCUT_{name.upper()}")
    found = shutil.which(override or name)
    if not found:
        raise MediaError("DEPENDENCY_MISSING", f"{name} was not found. Install FFmpeg or set AUTOCUT_{name.upper()}.")
    return str(Path(found).resolve())


def _creationflags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _terminate_process_tree(process: subprocess.Popen) -> None:
    """Stop the media process and every child it spawned.

    On Windows the ffmpeg on PATH is often a shim that launches the real encoder as a
    child. Terminating only the shim leaves that encoder running: the cancel looks
    instant, but the output file keeps growing and stays locked, so a cancelled render
    burns CPU and leaves an undeletable partial file behind. taskkill /T kills the tree.
    """
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_creationflags(), check=False,
            )
        except OSError:
            pass
        if process.poll() is None:
            process.terminate()
    else:
        process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def run_process(
    arguments: list[str],
    *,
    duration: float | None = None,
    progress: Progress = None,
    cancel: threading.Event | None = None,
    timeout: float = 600,
    message: str = "Processing media",
    cwd: str | None = None,
) -> tuple[str, str]:
    """Spool logs to disk to avoid pipe deadlocks; kill the owned process on cancel."""
    check_cancelled(cancel)
    started = time.monotonic()
    # 取消时子进程刚被 TerminateProcess，Windows 上句柄释放比进程退出慢一拍，
    # 临时目录清理会拿到 WinError 32 并盖掉真正的 TaskCancelled。
    # 这里只关心日志内容，清理失败交给系统临时目录回收，不能让取消变成一个「权限错误」。
    with tempfile.TemporaryDirectory(prefix="autocut-process-", ignore_cleanup_errors=True) as folder:
        stdout_path = Path(folder) / "stdout.log"
        stderr_path = Path(folder) / "stderr.log"
        created_outputs = _created_output_candidates(arguments, cwd=cwd)
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            process = subprocess.Popen(
                arguments,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                shell=False,
                creationflags=_creationflags(),
                cwd=cwd,
            )
            completed = False
            try:
                last_progress = 0.0
                while process.poll() is None:
                    check_cancelled(cancel)
                    if time.monotonic() - started > timeout:
                        raise MediaError("PROCESS_TIMEOUT", f"Media process exceeded {timeout:.0f} seconds.")
                    if duration and time.monotonic() - last_progress > 0.25:
                        last_progress = time.monotonic()
                        with stdout_path.open("rb") as stream:
                            stream.seek(max(0, stdout_path.stat().st_size - 8192))
                            recent = stream.read().decode("utf-8", errors="replace")
                        times = re.findall(r"out_time_us=(\d+)", recent)
                        if times:
                            notify(progress, min(0.99, int(times[-1]) / 1_000_000 / duration), message)
                    time.sleep(0.08)
                check_cancelled(cancel)
                completed = process.returncode == 0
            finally:
                if process.poll() is None:
                    _terminate_process_tree(process)
                if not completed:
                    _remove_partial_outputs(created_outputs)
        check_cancelled(cancel)
        out = stdout_path.read_bytes()[-4_000_000:].decode("utf-8", errors="replace")
        err = stderr_path.read_bytes()[-4_000_000:].decode("utf-8", errors="replace")
        if process.returncode:
            raise MediaError("MEDIA_PROCESS_FAILED", f"Media process failed ({process.returncode}): {err[-5000:]}")
        notify(progress, 1.0, message)
        return out, err


PARTIAL_REMOVAL_DELAYS = (0.0, 0.1, 0.25, 0.5, 1.0, 2.0, 3.5)


def _remove_partial_outputs(paths: list[Path]) -> None:
    """Best-effort removal of outputs written by a failed or cancelled process.

    Windows 在 TerminateProcess 之后还会短暂占住句柄，杀毒/索引扫描也可能插一脚，
    立刻 unlink 会拿到 WinError 32，把正常的 TaskCancelled 变成权限错误。
    这里退避重试，仍然失败就保留文件交给用户处理 —— 绝不能因为清理失败改变任务结果。
    """
    for path in paths:
        for delay in PARTIAL_REMOVAL_DELAYS:
            if delay:
                time.sleep(delay)
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue
            break
        else:
            _defer_partial_output_removal(path)


def _defer_partial_output_removal(path: Path) -> None:
    """Keep trying in the background so a cancelled render never leaves debris behind.

    The daemon thread only touches files this process already decided to delete, so a
    slow antivirus scan cannot turn "cancelled" into either a crash or a leftover.
    """
    def worker() -> None:
        for delay in (1, 2, 4, 8, 15, 30):
            time.sleep(delay)
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue
            return

    threading.Thread(target=worker, name="autocut-partial-cleanup", daemon=True).start()


def _created_output_candidates(arguments: list[str], *, cwd: str | None = None) -> list[Path]:
    """Only remove new files named by a failed media command, never pre-existing files."""
    if not arguments:
        return []
    candidate = Path(arguments[-1])
    if not candidate.is_absolute():
        candidate = Path(cwd or Path.cwd()) / candidate
    output_extensions = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS | {".mkv", ".m4v"}
    if candidate.suffix.lower() in output_extensions and not candidate.exists():
        return [candidate]
    return []


def media_fingerprint(path: str | Path) -> str:
    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise MediaError("INVALID_MEDIA_PATH", "Media path must be a file.")
    stat = source.stat()
    digest = hashlib.sha256()
    digest.update(os.path.normcase(str(source)).encode("utf-8"))
    digest.update(f"\0{stat.st_size}\0{stat.st_mtime_ns}".encode("ascii"))
    # Sample bytes make accidental preserved-mtime substitutions less likely.
    with source.open("rb") as stream:
        digest.update(stream.read(65536))
        if stat.st_size > 65536:
            stream.seek(max(0, stat.st_size - 65536))
            digest.update(stream.read(65536))
    return digest.hexdigest()


def _number(value, fallback=0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else fallback
    except (TypeError, ValueError):
        return fallback


def _rate(value: str | None) -> float:
    try:
        numerator, denominator = (value or "0/1").split("/")
        return float(numerator) / float(denominator) if float(denominator) else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe_media(path: str) -> dict:
    source = Path(path).expanduser().resolve(strict=True)
    fingerprint = media_fingerprint(source)
    result = subprocess.run(
        [executable("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(source)],
        capture_output=True,
        timeout=45,
        creationflags=_creationflags(),
    )
    if result.returncode:
        raise MediaError("MEDIA_PROBE_FAILED", f"Cannot read {source.name}: {result.stderr.decode('utf-8', errors='replace')[-2000:]}")
    try:
        data = json.loads(result.stdout)
    except (ValueError, UnicodeError) as exc:
        raise MediaError("INVALID_PROBE_RESULT", "ffprobe returned invalid JSON.") from exc
    streams = data.get("streams", [])
    videos = [stream for stream in streams if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic")]
    audio = [stream for stream in streams if stream.get("codec_type") == "audio"]
    video = videos[0] if videos else {}
    if source.suffix.lower() in IMAGE_EXTENSIONS and videos:
        kind = "image"
    elif videos:
        kind = "video"
    elif audio:
        kind = "audio"
    else:
        raise MediaError("UNSUPPORTED_MEDIA", f"No decodable audio/video stream in {source.name}.")
    duration = _number(data.get("format", {}).get("duration"))
    if duration <= 0:
        duration = max((_number(stream.get("duration")) for stream in streams), default=0.0)
    if kind == "image":
        duration = 5.0
    if duration <= 0:
        raise MediaError("UNKNOWN_DURATION", f"Could not determine a positive duration for {source.name}.")
    rotation = _number(video.get("tags", {}).get("rotate"))
    for side in video.get("side_data_list", []):
        rotation = _number(side.get("rotation"), rotation)
    width, height = int(video.get("width", 0)), int(video.get("height", 0))
    if abs(rotation) % 180 == 90:
        width, height = height, width
    stat = source.stat()
    return {
        "id": fingerprint[:24],
        "fingerprint": fingerprint,
        "path": str(source),
        "name": source.name,
        "kind": kind,
        "duration": duration,
        "duration_basis": "default_still_duration" if kind == "image" else "container_or_stream",
        "width": width,
        "height": height,
        "fps": _rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")),
        "has_audio": bool(audio),
        "codec": video.get("codec_name") or (audio[0].get("codec_name") if audio else None),
        "audio_codec": audio[0].get("codec_name") if audio else None,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "rotation": rotation,
        "streams": streams,
    }


def scan_media(paths: list[str], progress: Progress = None, cancel: threading.Event | None = None) -> list[dict]:
    candidates: dict[str, Path] = {}
    extensions = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS
    for raw in paths:
        check_cancelled(cancel)
        path = Path(raw).expanduser().resolve(strict=True)
        if path.is_dir():
            for child in path.rglob("*"):
                check_cancelled(cancel)
                if child.is_file() and child.suffix.lower() in extensions:
                    candidates[os.path.normcase(str(child.resolve()))] = child.resolve()
        elif path.suffix.lower() in extensions:
            candidates[os.path.normcase(str(path))] = path
        else:
            raise MediaError("UNSUPPORTED_MEDIA", f"Unsupported media extension: {path.suffix}")
    results = []
    for index, source in enumerate(sorted(candidates.values(), key=lambda item: str(item).casefold())):
        check_cancelled(cancel)
        notify(progress, index / max(1, len(candidates)), f"Reading {source.name}")
        results.append(probe_media(str(source)))
    notify(progress, 1.0, f"Indexed {len(results)} media files")
    return results


def _parse_intervals(log: str, kind: str, duration: float) -> list[dict]:
    if kind == "black":
        return [
            {"start": max(0.0, float(start)), "end": min(duration, float(end))}
            for start, end in re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)", log)
            if float(end) > float(start)
        ]
    intervals = []
    start = None
    for label, raw in re.findall(r"silence_(start|end):\s*([\d.eE+-]+)", log):
        value = max(0.0, min(duration, float(raw)))
        if label == "start":
            start = value
        elif start is not None:
            if value > start:
                intervals.append({"start": start, "end": value})
            start = None
    if start is not None and duration > start:
        intervals.append({"start": start, "end": duration})
    return intervals


def analyze_media(path: str, cache_dir: str, progress: Progress = None, cancel: threading.Event | None = None) -> dict:
    check_cancelled(cancel)
    media = probe_media(path)
    version = subprocess.run([executable("ffmpeg"), "-version"], capture_output=True, timeout=15, creationflags=_creationflags()).stdout.splitlines()[0].decode("utf-8", errors="replace")
    key = hashlib.sha256(f"{media['fingerprint']}|{ANALYSIS_VERSION}|{version}".encode("utf-8")).hexdigest()
    cache = Path(cache_dir).expanduser().resolve()
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"{key}.json"
    if target.is_file():
        try:
            cached = json.loads(target.read_text(encoding="utf-8"))
            if cached.get("cache_key") == key:
                cached["cached"] = True
                notify(progress, 1.0, "Using unchanged media analysis cache")
                return cached
        except (OSError, ValueError):
            pass
    duration = media["duration"]
    if media["kind"] == "image":
        result = {"media_id": media["id"], "path": media["path"], "duration": duration, "scenes": [{"start": 0.0, "end": duration}], "black": [], "silence": [], "analysis_mode": "still_image_metadata", "semantic_understanding": False}
    else:
        args = [executable("ffmpeg"), "-hide_banner", "-nostdin", "-i", media["path"], "-progress", "pipe:1", "-nostats"]
        if media["kind"] == "video":
            # Downscale spatially, retain source timestamps for usable cut points.
            args += ["-vf", "scale=320:-2,blackdetect=d=0.25:pix_th=0.08,select='gt(scene,0.30)',showinfo"]
        else:
            args += ["-vn"]
        if media["has_audio"]:
            args += ["-af", "silencedetect=n=-40dB:d=0.45,volumedetect"]
        args += ["-f", "null", "-"]
        _, log = run_process(args, duration=duration, progress=progress, cancel=cancel, timeout=max(180, duration * 6), message="Detecting scene changes, black frames and silence")
        points = sorted({0.0, duration, *[max(0.0, min(duration, float(value))) for value in re.findall(r"pts_time:\s*([\d.eE+-]+)", log)]})
        scenes = [{"start": start, "end": end} for start, end in zip(points, points[1:]) if end - start >= 0.04]
        maximum = re.findall(r"max_volume:\s*(-?[\d.]+) dB", log)
        average = re.findall(r"mean_volume:\s*(-?[\d.]+) dB", log)
        result = {
            "media_id": media["id"], "path": media["path"], "duration": duration,
            "scenes": scenes or [{"start": 0.0, "end": duration}],
            "black": _parse_intervals(log, "black", duration),
            "silence": _parse_intervals(log, "silence", duration),
            "peak_db": float(maximum[-1]) if maximum else None,
            "mean_db": float(average[-1]) if average else None,
            "analysis_mode": "scene_black_silence_heuristics", "semantic_understanding": False,
        }
    result.update({"cache_key": key, "cached": False, "algorithm": ANALYSIS_VERSION, "ffmpeg_version": version})
    check_cancelled(cancel)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache, suffix=".tmp", delete=False) as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        temporary = Path(stream.name)
    try:
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    notify(progress, 1.0, "Media analysis complete")
    return result
