"""Real FFmpeg integration tests for media analysis and timeline rendering."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

import pytest

from autocut.media import (
    MediaError,
    TaskCancelled,
    _remove_partial_outputs,
    analyze_media,
    executable,
    probe_media,
    run_process,
    scan_media,
)
from autocut.render import export_timeline, quality_check, validate_project
from autocut.transcription import classify_worker_error


def _ffmpeg(arguments: list[str]) -> None:
    result = subprocess.run(
        [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", *arguments],
        capture_output=True,
        timeout=45,
    )
    if result.returncode:
        raise AssertionError(result.stderr.decode("utf-8", errors="replace"))


def _rgb_frame(path: Path, timestamp: float, width: int, height: int) -> bytes:
    result = subprocess.run(
        [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-ss", str(timestamp),
         "-i", str(path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        timeout=30,
    )
    if result.returncode:
        raise AssertionError(result.stderr.decode("utf-8", errors="replace"))
    assert len(result.stdout) == width * height * 3
    return result.stdout


@pytest.fixture(scope="module")
def ffmpeg_available() -> None:
    if not shutil.which(os.environ.get("AUTOCUT_FFMPEG", "ffmpeg")):
        pytest.skip("FFmpeg is required for the real media integration tests")


@pytest.fixture
def media_assets(tmp_path: Path, ffmpeg_available: None) -> dict[str, Path]:
    video = tmp_path / "source.mp4"
    music = tmp_path / "music.m4a"
    red = tmp_path / "red.mp4"
    blue = tmp_path / "blue.mp4"
    black = tmp_path / "black.mp4"
    tone = tmp_path / "tone.m4a"
    silence = tmp_path / "silence.m4a"

    _ffmpeg(["-f", "lavfi", "-i", "color=c=red:s=320x180:r=24:d=0.7",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(red)])
    _ffmpeg(["-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=0.7",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(blue)])
    _ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=320x180:r=24:d=0.7",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(black)])
    _ffmpeg(["-f", "lavfi", "-i", "color=c=red:s=320x180:r=24:d=0.7",
             "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=0.7",
             "-f", "lavfi", "-i", "color=c=black:s=320x180:r=24:d=0.7",
             "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
             "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)])
    _ffmpeg(["-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=0.7",
             "-c:a", "aac", str(tone)])
    _ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=0.7",
             "-c:a", "aac", str(silence)])
    _ffmpeg(["-i", str(tone), "-i", str(silence), "-i", str(tone),
             "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]",
             "-map", "[a]", "-c:a", "aac", str(music)])
    return {"video": video, "music": music}


def test_real_media_analysis_finds_scene_black_silence_and_reuses_cache(
    tmp_path: Path, media_assets: dict[str, Path]
) -> None:
    source = media_assets["video"]
    audio = media_assets["music"]
    combined = tmp_path / "combined.mp4"
    _ffmpeg(["-i", str(source), "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
             "-c:v", "copy", "-c:a", "copy", "-shortest", str(combined)])

    cache = tmp_path / "analysis-cache"
    first = analyze_media(str(combined), str(cache))
    second = analyze_media(str(combined), str(cache))

    assert second["cached"] is True
    assert first["cache_key"] == second["cache_key"]
    assert len(first["scenes"]) >= 2
    assert any(interval["end"] > interval["start"] for interval in first["black"])
    assert any(interval["end"] > interval["start"] for interval in first["silence"])
    assert first["peak_db"] is not None
    assert first["semantic_understanding"] is False


def test_scan_media_indexes_multiple_real_formats(
    tmp_path: Path, media_assets: dict[str, Path]
) -> None:
    scanned = scan_media([str(tmp_path)])
    by_name = {item["name"]: item for item in scanned}
    assert by_name["source.mp4"]["kind"] == "video"
    assert by_name["source.mp4"]["has_audio"] is False
    assert by_name["music.m4a"]["kind"] == "audio"
    assert by_name["music.m4a"]["has_audio"] is True


def test_real_export_burns_subtitle_mixes_music_and_decodes(
    tmp_path: Path, media_assets: dict[str, Path]
) -> None:
    source = media_assets["video"]
    music = media_assets["music"]
    output = tmp_path / "final.mp4"
    info = probe_media(str(source))
    project = {
        "media": [{"id": info["id"], "path": str(source), "kind": info["kind"],
                   "duration": info["duration"], "fingerprint": info["fingerprint"]}],
        "timeline": {
            "width": 320, "height": 180, "fps": 24, "encoder": "libx264",
            "clips": [{"id": "main", "media_id": info["id"], "source_start": 0.0,
                       "duration": 2.0, "start": 0.0, "speed": 1.0, "volume": 1.0}],
            "subtitles": [{"start": 0.2, "end": 1.0, "text": "AutoCut integration subtitle"}],
            "music": [{"path": str(music), "start": 0.0, "duration": 2.0,
                       "volume": 0.15, "loop": False}],
        },
    }
    assert validate_project(project)["valid"] is True

    result = export_timeline(project, str(output))
    exported = probe_media(str(result["path"]))
    assert result["decoded"] is True
    assert exported["width"] == 320
    assert exported["height"] == 180
    assert exported["has_audio"] is True
    assert abs(exported["duration"] - 2.0) < 0.2

    # The source is a solid red frame with no audio. White pixels in the lower
    # half prove that the subtitle was actually burned into the video, and the
    # output audio stream proves that the supplied music was mixed in.
    frame = _rgb_frame(output, 0.5, 320, 180)
    lower_half = frame[320 * 90 * 3:]
    white_pixels = sum(
        1
        for index in range(0, len(lower_half), 3)
        if min(lower_half[index:index + 3]) >= 220
    )
    assert white_pixels >= 20

    # Re-run FFmpeg over every packet and frame; a successful probe alone is insufficient.
    decoded = subprocess.run(
        [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-xerror",
         "-i", str(output), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
        capture_output=True,
        timeout=45,
    )
    assert decoded.returncode == 0, decoded.stderr.decode("utf-8", errors="replace")

    report = quality_check(str(output), project)
    assert report["passed"] is True
    assert report["metadata"]["has_audio"] is True
    assert "BLACK_INTERVAL" in {issue["code"] for issue in report["issues"]}


def test_quality_check_detects_an_unexpected_duration(tmp_path: Path, media_assets: dict[str, Path]) -> None:
    source = media_assets["video"]
    output = tmp_path / "short.mp4"
    info = probe_media(str(source))
    rendered_project = {
        "media": [{"id": info["id"], "path": str(source), "kind": info["kind"],
                   "duration": info["duration"], "fingerprint": info["fingerprint"]}],
        "timeline": {
            "width": 320, "height": 180, "fps": 24, "encoder": "libx264",
            "clips": [{"id": "main", "media_id": info["id"], "source_start": 0.0,
                       "duration": 2.0, "start": 0.0, "speed": 1.0, "volume": 1.0}],
            "subtitles": [], "music": [],
        },
    }
    expected_project = {
        **rendered_project,
        "timeline": {
            **rendered_project["timeline"],
            "clips": [{**rendered_project["timeline"]["clips"][0], "duration": 1.0}],
        },
    }
    export_timeline(rendered_project, str(output))
    report = quality_check(str(output), expected_project)
    assert report["passed"] is False
    assert "WRONG_DURATION" in {issue["code"] for issue in report["issues"]}


def test_run_process_cancellation_terminates_owned_ffmpeg(tmp_path: Path) -> None:
    cancel = threading.Event()
    timer = threading.Timer(0.5, cancel.set)
    timer.start()

    began = time.monotonic()
    try:
        with pytest.raises(TaskCancelled) as raised:
            run_process(
                [executable("ffmpeg"), "-hide_banner", "-loglevel", "error",
                 "-re", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
                 "-t", "20", "-c:v", "libx264", str(tmp_path / "cancelled.mp4")],
                duration=20,
                cancel=cancel,
                timeout=30,
            )
    finally:
        timer.cancel()
    assert raised.value.code == "CANCELLED"
    assert time.monotonic() - began < 10
    # Windows 的杀毒/索引扫描会短暂占住刚写出的文件，删除是「最终一致」的：
    # 给清理逻辑一点时间，超时仍未消失才算真的残留。
    output = tmp_path / "cancelled.mp4"
    for _ in range(40):
        if not output.exists():
            break
        time.sleep(0.25)
    assert not output.exists()


def test_analysis_cache_is_not_written_after_cancellation(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(TaskCancelled):
        analyze_media(str(tmp_path / "missing.mp4"), str(tmp_path / "cache"), cancel=cancel)
    assert not (tmp_path / "cache").exists() or not list((tmp_path / "cache").glob("*.json"))


def test_failed_process_never_removes_a_preexisting_output(tmp_path: Path) -> None:
    sentinel = tmp_path / "keep.mp4"
    sentinel.write_bytes(b"existing user data")
    with pytest.raises(MediaError) as raised:
        run_process(
            [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
             "-t", "0.1", "-invalid-option", str(sentinel)],
            timeout=10,
        )
    assert raised.value.code == "MEDIA_PROCESS_FAILED"
    assert sentinel.read_bytes() == b"existing user data"


def test_failed_process_removes_only_a_new_partial_output(tmp_path: Path) -> None:
    output = tmp_path / "partial.mp4"
    with pytest.raises(MediaError) as raised:
        run_process(
            [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
             "-t", "0.1", "-invalid-option", str(output)],
            timeout=10,
        )
    assert raised.value.code == "MEDIA_PROCESS_FAILED"
    assert not output.exists()


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Model files not found in the local model directory", "MODEL_NOT_AVAILABLE"),
        ("LocalEntryNotFoundError: model does not exist", "MODEL_NOT_AVAILABLE"),
        ("CUDA initialization failed", "TRANSCRIPTION_FAILED"),
        ("Invalid audio stream", "TRANSCRIPTION_FAILED"),
    ],
)
def test_transcription_worker_error_classification(message: str, expected: str) -> None:
    assert classify_worker_error(RuntimeError(message)) == expected


def test_partial_output_removal_retries_through_a_transient_lock(tmp_path, monkeypatch):
    """TerminateProcess releases file handles slightly later on Windows; one EPERM must not win."""
    target = tmp_path / "locked.mp4"
    target.write_bytes(b"partial")
    original = Path.unlink
    attempts = {"count": 0}

    def flaky(self, missing_ok=False):
        if self == target and attempts["count"] < 2:
            attempts["count"] += 1
            raise PermissionError(32, "The process cannot access the file")
        return original(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", flaky)
    _remove_partial_outputs([target])
    assert not target.exists()
    assert attempts["count"] == 2


def test_partial_output_removal_never_masks_the_cancellation(tmp_path, monkeypatch):
    """A permanently locked file must not turn a cancelled task into a permission error."""
    monkeypatch.setattr("autocut.media.PARTIAL_REMOVAL_DELAYS", (0.0, 0.0))
    target = tmp_path / "stuck.mp4"
    target.write_bytes(b"partial")

    def always_locked(self, missing_ok=False):
        raise PermissionError(32, "still in use")

    monkeypatch.setattr(Path, "unlink", always_locked)
    _remove_partial_outputs([target])
    assert target.exists()
