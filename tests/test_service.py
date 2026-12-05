"""Service and task state tests without simulated business success."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time

import pytest

from autocut.agent import parse_instruction
from autocut.errors import AutoCutError
from autocut.service import AutoCutService
from autocut.tasks import TaskManager


def test_parses_common_editing_intents():
    intent = parse_instruction("把素材剪成 90 秒的竖屏抖音视频，节奏快一点，带字幕")
    assert intent["target_duration"] == 90
    assert intent["ratio"] == "9:16"
    assert intent["platform"] == "抖音"
    assert intent["pace"] == "fast"
    assert intent["subtitles"] is True


def test_plan_is_explainable_and_does_not_modify_project(tmp_path: Path):
    service = AutoCutService(home=tmp_path)
    project = service.create_project("Fixture")
    project["media"] = [{
        "id": "m1", "path": str(tmp_path / "clip.mp4"), "name": "clip.mp4",
        "kind": "video", "duration": 12, "width": 1920, "height": 1080,
        "has_audio": True,
    }]
    project["analysis"] = {"m1": {"scenes": [{"start": 0, "end": 12}], "black": [], "silence": []}}
    saved = service.save_project(project)
    plan = service.generate_edit_plan(saved["id"], "剪成 6 秒横屏，节奏正常")
    assert plan["mode"] == "offline-rules"
    assert plan["semantic_understanding"] is False
    assert plan["timeline"]["clips"]
    assert service.get_project(saved["id"])["timeline"]["clips"] == []


def test_task_queue_runs_real_handler_and_reports_progress(tmp_path: Path):
    service = AutoCutService(home=tmp_path)
    def handler(arguments, progress, cancel):
        progress(.5, "half")
        return {"value": arguments["value"]}
    service.tasks.register("fixture", handler)
    task = service.tasks.submit("fixture", {"value": 7})
    for _ in range(50):
        current = service.get_task_status(task["id"])
        if current["status"] == "completed":
            break
        time.sleep(.02)
    assert current["status"] == "completed"
    assert current["result"] == {"value": 7}
    assert current["progress"] == 1


def test_task_failure_has_stable_error_code(tmp_path: Path):
    service = AutoCutService(home=tmp_path)
    def handler(arguments, progress, cancel):
        raise AutoCutError("REAL_FAILURE", "fixture failed")
    service.tasks.register("failure", handler)
    task = service.tasks.submit("failure", {})
    for _ in range(50):
        current = service.get_task_status(task["id"])
        if current["status"] == "failed":
            break
        time.sleep(.02)
    assert current["status"] == "failed"
    assert current["error"]["code"] == "REAL_FAILURE"


def test_unsupported_capability_is_explicit(tmp_path: Path):
    service = AutoCutService(home=tmp_path)
    project = service.create_project("No effects")
    with pytest.raises(AutoCutError) as raised:
        service.apply_effects(project["id"], effects=[{"type": "green-screen"}])
    assert raised.value.code == "UNSUPPORTED_EFFECT"


def test_api_key_setting_is_not_stored(tmp_path: Path):
    service = AutoCutService(home=tmp_path)
    with pytest.raises(AutoCutError):
        service.save_settings({"api_key": "not-allowed"})


def test_transcript_subtitles_follow_source_trim_and_speed(tmp_path: Path, monkeypatch):
    service = AutoCutService(home=tmp_path)
    project = service.create_project("Speed mapped captions")
    project["media"] = [{"id": "speech", "path": str(tmp_path / "speech.mp4"), "has_audio": True}]
    project["timeline"]["clips"] = [{
        "id": "clip", "media_id": "speech", "source_start": 4,
        "duration": 8, "speed": 2, "start": 0,
    }]
    service.save_project(project)
    monkeypatch.setattr("autocut.service.transcribe_media", lambda *args, **kwargs: {
        "segments": [{"start": 3, "end": 6, "text": "opening"},
                     {"start": 10, "end": 13, "text": "ending"}],
    })
    service._handle_add_transcript_subtitles({"project_id": project["id"]}, lambda *args: None, None)
    subtitles = service.get_project(project["id"])["timeline"]["subtitles"]
    assert subtitles == [{"start": 0, "end": 1, "text": "opening"},
                         {"start": 3, "end": 4, "text": "ending"}]
