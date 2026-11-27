"""Validated timeline rendering and independent output quality checks."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import uuid

from .media import (
    MediaError, Progress, _creationflags, analyze_media, check_cancelled,
    executable, notify, probe_media, run_process,
)


def _finite(value, default: float | None = None) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def timeline_duration(timeline: dict) -> float:
    return max((float(clip.get("start", 0)) + float(clip["duration"]) / float(clip.get("speed", 1)) for clip in timeline.get("clips", [])), default=0.0)


def validate_project(project: dict) -> dict:
    issues = []

    def issue(code: str, message: str, **extra):
        issues.append({"code": code, "severity": "error", "message": message, **extra})

    timeline = project.get("timeline")
    if not isinstance(timeline, dict):
        return {"valid": False, "issues": [{"code": "TIMELINE_MISSING", "severity": "error", "message": "Project has no timeline."}]}
    for key in ("width", "height"):
        value = _finite(timeline.get(key))
        if value is None or value < 64 or value > 7680 or value % 2 or value != int(value):
            issue("INVALID_DIMENSIONS", f"{key} must be an even integer between 64 and 7680.")
    fps = _finite(timeline.get("fps", 30))
    if fps is None or not 1 <= fps <= 120:
        issue("INVALID_FPS", "Frame rate must be between 1 and 120.")
    media = {}
    for item in project.get("media", []):
        if not isinstance(item, dict) or not item.get("id") or not item.get("path"):
            issue("INVALID_MEDIA", "Media entries require id and path.")
            continue
        if item["id"] in media:
            issue("DUPLICATE_MEDIA_ID", f"Duplicate media id: {item['id']}")
        media[item["id"]] = item
    clips = timeline.get("clips", [])
    if not isinstance(clips, list) or not clips:
        issue("TIMELINE_EMPTY", "At least one video or image clip is required.")
        clips = []
    clip_ids = set()
    intervals = []
    probed = {}
    for index, clip in enumerate(clips):
        if not isinstance(clip, dict):
            issue("INVALID_CLIP", f"Clip {index} is not an object.")
            continue
        if not clip.get("id") or clip["id"] in clip_ids:
            issue("DUPLICATE_CLIP_ID", f"Clip {index} requires a unique id.")
        clip_ids.add(clip.get("id"))
        source = media.get(clip.get("media_id"))
        if source is None:
            issue("MISSING_MEDIA", f"Clip {index} refers to missing media.", clip_id=clip.get("id"))
            continue
        if source["id"] not in probed:
            try:
                actual = probe_media(source["path"])
                probed[source["id"]] = actual
                if source.get("fingerprint") and source["fingerprint"] != actual["fingerprint"]:
                    issue("MEDIA_CHANGED", f"Media changed since import: {Path(source['path']).name}")
            except (OSError, MediaError, subprocess.SubprocessError) as exc:
                probed[source["id"]] = None
                issue("MEDIA_UNREADABLE", f"Source cannot be read: {exc}")
        actual = probed[source["id"]]
        if actual and actual["kind"] not in {"video", "image"}:
            issue("VISUAL_MEDIA_REQUIRED", "Audio files belong on music/sound tracks, not the visual clip track.")
        start = _finite(clip.get("start", 0))
        duration = _finite(clip.get("duration"))
        source_start = _finite(clip.get("source_start", 0))
        speed = _finite(clip.get("speed", 1))
        volume = _finite(clip.get("volume", 1))
        if start is None or start < 0 or source_start is None or source_start < 0 or duration is None or duration <= 0 or speed is None or not 0.25 <= speed <= 4:
            issue("INVALID_CLIP_RANGE", f"Clip {index} has invalid timing or speed (supported 0.25..4).")
            continue
        target_duration = duration / speed
        if volume is None or not 0 <= volume <= 4:
            issue("INVALID_VOLUME", f"Clip {index} volume must be between 0 and 4.")
        if actual and actual["kind"] != "image" and source_start + duration > actual["duration"] + 0.08:
            issue("SOURCE_RANGE_EXCEEDED", f"Clip {index} extends past its source duration.")
        intervals.append((start, start + target_duration, index))
        for fade in ("fade_in", "fade_out"):
            amount = _finite(clip.get(fade, 0))
            if amount is None or not 0 <= amount <= target_duration / 2:
                issue("INVALID_FADE", f"Clip {index} {fade} must be within half the clip duration.")
    previous_end = 0.0
    for start, end, index in sorted(intervals):
        if start < previous_end - 0.02:
            issue("CLIP_OVERLAP", f"Clip {index} overlaps another visual clip; compositing requires a dedicated supported track.")
        elif start > previous_end + 0.02:
            issue("TIMELINE_GAP", f"Gap before clip {index}; remove the gap to avoid accidental black video.")
        previous_end = max(previous_end, end)
    total = previous_end
    for index, subtitle in enumerate(timeline.get("subtitles", [])):
        start, end = _finite(subtitle.get("start")), _finite(subtitle.get("end"))
        if start is None or end is None or not 0 <= start < end <= total + 0.08 or not isinstance(subtitle.get("text"), str) or not subtitle["text"].strip():
            issue("INVALID_SUBTITLE", f"Subtitle {index} has missing text or invalid timing.")
    for index, music in enumerate(timeline.get("music", [])):
        path = music.get("path")
        start = _finite(music.get("start", 0))
        length = _finite(music.get("duration", total))
        volume = _finite(music.get("volume", 0.15))
        if start is None or length is None or volume is None or start < 0 or length <= 0 or start + length > total + 0.08 or not 0 <= volume <= 4:
            issue("INVALID_MUSIC_RANGE", f"Audio overlay {index} has invalid duration, start or volume.")
        try:
            info = probe_media(path or "")
            if not info["has_audio"]:
                issue("MUSIC_WITHOUT_AUDIO", f"Audio overlay {index} has no audio stream.")
            if length and length > info["duration"] + 0.08 and not music.get("loop", False):
                issue("MUSIC_RANGE_EXCEEDED", f"Audio overlay {index} is shorter than its requested duration; choose loop or a shorter segment.")
        except (OSError, MediaError, subprocess.SubprocessError) as exc:
            issue("MUSIC_UNREADABLE", f"Audio overlay {index} cannot be read: {exc}")
    supported_colors = {"brightness": (-1, 1), "contrast": (0, 3), "saturation": (0, 3), "gamma": (0.1, 3)}
    for key, value in timeline.get("color", {}).items():
        limits = supported_colors.get(key)
        numeric = _finite(value)
        if not limits or numeric is None or not limits[0] <= numeric <= limits[1]:
            issue("UNSUPPORTED_COLOR_SETTING", f"Unsupported or out-of-range color value: {key}")
    if timeline.get("effects"):
        issue("UNSUPPORTED_EFFECT", "This renderer does not implement arbitrary effect objects. Use supported color and clip fade settings.")
    return {"valid": not issues, "issues": issues, "duration": total, "clip_count": len(clips)}


_ENCODERS = {}


def _encoder(requested: str = "auto") -> str:
    if requested not in {"auto", "libx264", "h264_nvenc", "h264_amf", "h264_qsv"}:
        raise MediaError("UNSUPPORTED_ENCODER", f"Unsupported encoder: {requested}")
    candidate = "h264_nvenc" if requested == "auto" else requested
    key = (executable("ffmpeg"), candidate)
    if key not in _ENCODERS:
        test = subprocess.run(
            [key[0], "-v", "error", "-f", "lavfi", "-i", "color=s=128x128:r=24", "-t", "0.1", "-c:v", candidate, "-f", "null", "-"],
            capture_output=True, timeout=30, creationflags=_creationflags(),
        )
        _ENCODERS[key] = test.returncode == 0
    if not _ENCODERS[key]:
        if requested == "auto":
            return "libx264"
        raise MediaError("ENCODER_UNAVAILABLE", f"{requested} failed its real initialization test.")
    return candidate


def _encode_options(encoder: str, intermediate=False) -> list[str]:
    if encoder == "libx264":
        return ["-c:v", encoder, "-preset", "fast", "-crf", "17" if intermediate else "20"]
    if encoder == "h264_nvenc":
        return ["-c:v", encoder, "-preset", "p4", "-rc", "vbr", "-cq", "17" if intermediate else "20", "-b:v", "0"]
    return ["-c:v", encoder, "-b:v", "12M" if intermediate else "8M"]


def _atempo(speed: float) -> str:
    stages = []
    while speed < 0.5:
        stages.append("atempo=0.5")
        speed /= 0.5
    while speed > 2:
        stages.append("atempo=2")
        speed /= 2
    stages.append(f"atempo={speed:.8f}")
    return ",".join(stages)


def _ass_time(seconds: float) -> str:
    centiseconds = max(0, round(seconds * 100))
    hours, remainder = divmod(centiseconds, 360_000)
    minutes, remainder = divmod(remainder, 6000)
    whole, fraction = divmod(remainder, 100)
    return f"{hours}:{minutes:02}:{whole:02}.{fraction:02}"


def _subtitle_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\r", "").replace("\n", "\\N")


def _write_subtitles(path: Path, timeline: dict) -> list[dict]:
    width, height = int(timeline["width"]), int(timeline["height"])
    style = timeline.get("subtitle_style", {})
    fontsize = max(14, min(120, int(style.get("font_size", max(20, height * 0.045)))))
    margin = max(12, int(height * 0.08))
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,{fontsize},&H00FFFFFF,&H0000FFFF,&H00101010,&H80000000,0,0,0,0,100,100,0,0,1,2,1,2,{margin},{margin},{margin},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    warnings = []
    lines = [header]
    for index, subtitle in enumerate(timeline.get("subtitles", [])):
        text = subtitle["text"].strip()
        # ASS wraps inside margins; report extreme density for human review.
        if len(text) / (subtitle["end"] - subtitle["start"]) > 18:
            warnings.append({"code": "SUBTITLE_DENSITY", "severity": "warning", "message": f"Subtitle {index} may be too dense for comfortable reading."})
        lines.append(f"Dialogue: 0,{_ass_time(subtitle['start'])},{_ass_time(subtitle['end'])},Default,,0,0,0,,{_subtitle_text(text)}\n")
    path.write_text("".join(lines), encoding="utf-8-sig")
    return warnings


def export_timeline(project: dict, output: str, progress: Progress = None, cancel: threading.Event | None = None) -> dict:
    check_cancelled(cancel)
    validation = validate_project(project)
    if not validation["valid"]:
        raise MediaError("INVALID_PROJECT", json.dumps(validation["issues"], ensure_ascii=False))
    target = Path(output).expanduser().resolve()
    if target.suffix.lower() != ".mp4":
        raise MediaError("UNSUPPORTED_OUTPUT", "The current renderer exports .mp4 files.")
    sources = [Path(item["path"]).resolve() for item in project.get("media", [])]
    sources += [Path(item["path"]).resolve() for item in project["timeline"].get("music", [])]
    if target.exists() or any(os.path.normcase(str(target)) == os.path.normcase(str(source)) for source in sources):
        raise MediaError("OUTPUT_EXISTS", "Export refuses to overwrite existing files or source media. Choose a new output filename.")
    target.parent.mkdir(parents=True, exist_ok=True)
    total = validation["duration"]
    if shutil.disk_usage(target.parent).free < max(64 * 1024**2, int(total * 3_000_000)):
        raise MediaError("INSUFFICIENT_SPACE", "Insufficient free disk space for temporary rendering and output.")
    timeline = project["timeline"]
    encoder = _encoder(timeline.get("encoder", "auto"))
    width, height = int(timeline["width"]), int(timeline["height"])
    fps = float(timeline.get("fps", 30))
    media = {item["id"]: item for item in project["media"]}
    clips = sorted(timeline["clips"], key=lambda item: float(item.get("start", 0)))
    partial = target.parent / f".{target.stem}.{uuid.uuid4().hex}.partial.mp4"
    warnings = []
    notify(progress, 0.0, "Validating and rendering timeline")
    try:
        with tempfile.TemporaryDirectory(prefix=".autocut-render-", dir=target.parent) as temporary:
            working = Path(temporary)
            rendered = []
            for index, clip in enumerate(clips):
                check_cancelled(cancel)
                source = probe_media(media[clip["media_id"]]["path"])
                speed = float(clip.get("speed", 1))
                length = float(clip["duration"]) / speed
                source_start = float(clip.get("source_start", 0))
                segment = working / f"clip-{index:04d}.mkv"
                args = [executable("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-y"]
                if source["kind"] == "image":
                    args += ["-loop", "1", "-framerate", str(fps), "-t", str(length), "-i", source["path"]]
                else:
                    args += ["-ss", str(source_start), "-t", str(clip["duration"]), "-i", source["path"]]
                if not source["has_audio"]:
                    args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
                visual = f"setpts=(PTS-STARTPTS)/{speed:.8f},scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps},format=yuv420p"
                if source["kind"] == "image":
                    visual = visual.replace(f"setpts=(PTS-STARTPTS)/{speed:.8f}", "setpts=PTS-STARTPTS")
                if timeline.get("color"):
                    visual += ",eq=" + ":".join(f"{key}={float(value)}" for key, value in timeline["color"].items())
                audio_index = "0:a:0" if source["has_audio"] else "1:a:0"
                audio = f"asetpts=PTS-STARTPTS,{_atempo(speed if source['has_audio'] else 1)},aresample=48000,aformat=channel_layouts=stereo,volume={float(clip.get('volume', 1))},apad,atrim=duration={length}"
                for fade, kind in (("fade_in", "in"), ("fade_out", "out")):
                    amount = float(clip.get(fade, 0))
                    if amount > 0:
                        begin = 0 if kind == "in" else max(0, length - amount)
                        visual += f",fade=t={kind}:st={begin}:d={amount}"
                        audio += f",afade=t={kind}:st={begin}:d={amount}"
                graph = f"[0:v:0]{visual}[v];[{audio_index}]{audio}[a]"
                args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", str(length)]
                args += _encode_options(encoder, intermediate=True) + ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-progress", "pipe:1", "-nostats", str(segment)]
                callback = lambda value, message, i=index: notify(progress, 0.05 + 0.65 * (i + value) / len(clips), f"Rendering clip {i + 1}/{len(clips)}")
                run_process(args, duration=length, progress=callback, cancel=cancel, timeout=max(180, length * 15), message="Rendering clip")
                rendered.append(segment)
            concat = working / "concat.txt"
            concat.write_text("".join(f"file '{path.name}'\n" for path in rendered), encoding="utf-8")
            joined = working / "joined.mkv"
            run_process([executable("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-f", "concat", "-safe", "1", "-i", str(concat), "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-y", str(joined)], duration=total, cancel=cancel, timeout=max(120, total * 2), message="Joining normalized clips")
            notify(progress, 0.72, "Mixing audio and rendering timed subtitles")
            args = [executable("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-i", str(joined)]
            music = timeline.get("music", [])
            for item in music:
                if item.get("loop", False):
                    args += ["-stream_loop", "-1"]
                args += ["-i", str(Path(item["path"]).resolve())]
            graph = []
            if timeline.get("subtitles"):
                warnings += _write_subtitles(working / "subtitles.ass", timeline)
                graph.append("[0:v:0]subtitles=filename=subtitles.ass[vout]")
            labels = ["[0:a:0]"]
            for index, item in enumerate(music, start=1):
                length = float(item.get("duration", total))
                start = float(item.get("start", 0))
                fade = min(0.3, length / 4)
                graph.append(f"[{index}:a:0]atrim=duration={length},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,volume={float(item.get('volume', .15))},afade=t=in:d={fade},afade=t=out:st={max(0, length-fade)}:d={fade},adelay={round(start*1000)}:all=1,apad,atrim=duration={total}[music{index}]")
                labels.append(f"[music{index}]")
            if music:
                graph.append("".join(labels) + f"amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.95:latency=1[aout]")
            elif timeline.get("normalize_audio", False):
                graph.append("[0:a:0]loudnorm=I=-16:TP=-1.5:LRA=11[aout]")
            if graph:
                args += ["-filter_complex", ";".join(graph)]
            args += ["-map", "[vout]" if timeline.get("subtitles") else "0:v:0", "-map", "[aout]" if music or timeline.get("normalize_audio", False) else "0:a:0"]
            args += _encode_options(encoder) if timeline.get("subtitles") else ["-c:v", "copy"]
            args += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-t", str(total), "-movflags", "+faststart", "-metadata", "comment=Created by AutoCut AI", "-progress", "pipe:1", "-nostats", "-y", str(partial)]
            callback = lambda value, message: notify(progress, 0.73 + value * 0.20, message)
            run_process(args, duration=total, progress=callback, cancel=cancel, timeout=max(180, total * 15), message="Finalizing video and audio", cwd=str(working))
            check_cancelled(cancel)
            info = probe_media(str(partial))
            if info["width"] != width or info["height"] != height or abs(info["duration"] - total) > max(0.15, 2 / fps):
                raise MediaError("OUTPUT_VALIDATION_FAILED", "Rendered dimensions or duration do not match the timeline.")
            # Verify every encoded packet/frame before publishing the output filename.
            run_process([executable("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-i", str(partial), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"], duration=total, cancel=cancel, timeout=max(120, total * 6), message="Decoding rendered output")
            check_cancelled(cancel)
            if target.exists():
                raise MediaError("OUTPUT_EXISTS", "Output appeared while rendering; refusing to overwrite it.")
            # An exclusive hard link publishes the complete file in one filesystem operation.
            # Unlike replace(), it cannot overwrite a file created by another export.
            try:
                os.link(partial, target)
            except FileExistsError as exc:
                raise MediaError("OUTPUT_EXISTS", "Another process created the output; refusing to overwrite it.") from exc
            except OSError:
                if os.name != "nt":
                    raise MediaError("ATOMIC_PUBLISH_UNSUPPORTED", "The output filesystem does not support safe atomic publication.")
                # Windows rename is atomic and fails when the destination already exists.
                os.rename(partial, target)
            partial.unlink(missing_ok=True)
            info = probe_media(str(target))
            notify(progress, 1.0, "Playable video exported and decoded successfully")
            return {"path": str(target), "metadata": info, "duration": info["duration"], "encoder": encoder, "warnings": warnings, "subtitle_count": len(timeline.get("subtitles", [])), "audio_overlay_count": len(music), "decoded": True}
    finally:
        partial.unlink(missing_ok=True)


def quality_check(path: str, expected: dict | None = None, progress: Progress = None, cancel: threading.Event | None = None) -> dict:
    expected = expected or {}
    check_cancelled(cancel)
    info = probe_media(path)
    issues = []
    expected_timeline = expected.get("timeline", expected)
    duration = info["duration"]
    try:
        run_process([executable("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-i", info["path"], "-f", "null", "-"], duration=duration, progress=lambda v, m: notify(progress, v * .35, "Checking complete output decoding"), cancel=cancel, timeout=max(180, duration * 6))
    except MediaError as exc:
        if exc.code == "CANCELLED":
            raise
        issues.append({"code": "DECODE_ERROR", "severity": "error", "message": str(exc)})
    with tempfile.TemporaryDirectory(prefix="autocut-qc-") as cache:
        analysis = analyze_media(info["path"], cache, progress=lambda v, m: notify(progress, .35 + v * .55, "Inspecting black frames, silence and audio peaks"), cancel=cancel)
    for key in ("width", "height"):
        if key in expected_timeline and int(expected_timeline[key]) != info[key]:
            issues.append({"code": "WRONG_RESOLUTION", "severity": "error", "message": f"Expected {key} {expected_timeline[key]}, got {info[key]}."})
    expected_duration = expected_timeline.get("duration")
    if expected_timeline.get("clips"):
        expected_duration = timeline_duration(expected_timeline)
    if expected_duration is not None and abs(float(expected_duration) - duration) > max(0.15, 2 / max(1, info["fps"])):
        issues.append({"code": "WRONG_DURATION", "severity": "error", "message": f"Expected {float(expected_duration):.3f}s, got {duration:.3f}s."})
    for interval in analysis["black"]:
        issues.append({"code": "BLACK_INTERVAL", "severity": "warning", "message": "Black interval detected; review intentional fades or missing content.", **interval})
    for interval in analysis["silence"]:
        issues.append({"code": "SILENT_INTERVAL", "severity": "warning", "message": "Quiet interval detected; silence can be intentional.", **interval})
    if not info["has_audio"]:
        issues.append({"code": "NO_AUDIO_STREAM", "severity": "warning", "message": "Output has no audio stream; confirm this is intentional."})
    if analysis.get("peak_db") is not None and analysis["peak_db"] >= -0.1:
        issues.append({"code": "AUDIO_PEAK_RISK", "severity": "warning", "message": "Audio peak is close to full scale; inspect for clipping."})
    subtitles = expected_timeline.get("subtitles", [])
    previous = []
    for index, subtitle in enumerate(subtitles):
        start, end = float(subtitle.get("start", -1)), float(subtitle.get("end", -1))
        if start < 0 or start >= end or end > duration + .08:
            issues.append({"code": "SUBTITLE_OUT_OF_RANGE", "severity": "error", "message": f"Subtitle {index} falls outside the output timeline."})
        if any(start < old_end and end > old_start for old_start, old_end in previous):
            issues.append({"code": "SUBTITLE_OVERLAP", "severity": "warning", "message": f"Subtitle {index} overlaps another subtitle."})
        previous.append((start, end))
    notify(progress, 1, "Independent quality checks complete")
    return {"passed": not any(issue["severity"] == "error" for issue in issues), "issues": issues, "metadata": info, "analysis": analysis, "checked": ["full_decode", "duration", "resolution", "black_intervals", "silence_intervals", "audio_peak", "subtitle_timing"], "not_checked": ["semantic_order", "subject_cropping", "subtitle_pixel_bounds", "transition_naturalness", "duplicate_semantics"]}
