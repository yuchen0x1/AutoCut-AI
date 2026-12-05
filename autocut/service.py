"""Shared business facade for the desktop app, CLI and MCP server."""

from __future__ import annotations

import copy
import importlib.metadata
import os
import platform
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid
from typing import Any

from . import __version__
from . import agent as edit_agent
from .errors import AutoCutError
from .jianying import generate_draft, open_jianying
from .jianying import detect_jianying as detect_jianying_installation
from .media import MediaError, analyze_media as analyze_media_file, check_cancelled, probe_media, scan_media
from .render import export_timeline, quality_check, validate_project
from .store import Store, canonical_path
from .tasks import TaskManager
from .transcription import transcribe_audio as transcribe_media
from .updates import UpdateError, check_for_update


def _error(exc: Exception) -> AutoCutError:
    code = getattr(exc, "code", type(exc).__name__)
    details = getattr(exc, "details", None)
    return AutoCutError(code, str(exc), details)


def _safe_name(value: str) -> str:
    result = re.sub(r"[<>:\"/\\|?*\x00-\x1f]+", "_", str(value)).strip(" .")
    return result[:80] or "autocut"


class AutoCutService:
    """The only business entry point used by all front ends."""

    def __init__(self, home: str | Path | None = None, store: Store | None = None):
        self.store = store or Store(home)
        self.tasks = TaskManager(self.store)
        self._register_handlers()
        self.tasks.start()

    # ------------------------------------------------------------------
    # System and projects
    # ------------------------------------------------------------------
    def system_info(self) -> dict[str, Any]:
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        versions = {}
        for package in ("PySide6", "mcp", "faster-whisper", "pyJianYingDraft", "pywinauto", "uiautomation"):
            try:
                versions[package] = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:
                versions[package] = None
        memory = None
        cpu = None
        try:
            import psutil
            memory = {
                "total_bytes": int(psutil.virtual_memory().total),
                "available_bytes": int(psutil.virtual_memory().available),
            }
            cpu = {"logical": psutil.cpu_count(logical=True), "physical": psutil.cpu_count(logical=False)}
        except Exception:
            pass
        usage = shutil.disk_usage(self.store.home)
        return {
            "app": {"name": "AutoCut AI", "version": __version__},
            "runtime": {
                "python": sys.version.split()[0], "platform": platform.platform(),
                "windows": os.name == "nt", "executable": sys.executable,
            },
            "hardware": {"cpu": cpu, "memory": memory,
                         "home_disk": {"total_bytes": usage.total, "free_bytes": usage.free}},
            "dependencies": {"ffmpeg": ffmpeg, "ffprobe": ffprobe, "packages": versions},
            "ai": {
                "offline_rules": True,
                "local_asr": versions.get("faster-whisper") is not None,
                "semantic_video_model": False,
                "cloud_provider": self.store.get_settings().get("provider"),
            },
            "jianying": self.check_jianying(),
            "capabilities": {
                "local_media_pipeline": True,
                "persistent_tasks": True,
                "plaintext_jianying_draft": True,
                "native_jianying_export": False,
                "subject_tracking": False,
                "speaker_diarization": False,
            },
            "home": str(self.store.home),
        }

    def check_jianying(self) -> dict[str, Any]:
        try:
            return detect_jianying_installation()
        except Exception as exc:
            raise _error(exc) from exc

    def list_projects(self) -> list[dict]:
        return self.store.list_projects()

    def create_project(self, name: str) -> dict:
        return self.store.create_project(name)

    def get_project(self, project_id: str) -> dict:
        return self.store.get_project(project_id)

    def save_project(self, project: dict) -> dict:
        if not isinstance(project, dict):
            raise AutoCutError("INVALID_PROJECT", "项目必须是对象。")
        return self.store.save_project(project)

    def restore_project(self, project_id: str, revision: int) -> dict:
        return self.store.restore(project_id, int(revision))

    def get_settings(self) -> dict:
        return self.store.get_settings()

    def save_settings(self, values: dict) -> dict:
        return self.store.save_settings(values)

    # ------------------------------------------------------------------
    # Media import and analysis
    # ------------------------------------------------------------------
    def import_media(self, project_id: str, paths: list[str]) -> list[dict]:
        project = self.store.get_project(project_id)
        try:
            imported = scan_media(list(paths))
        except Exception as exc:
            raise _error(exc) from exc
        media = {item["id"]: item for item in project.get("media", [])}
        for item in imported:
            media[item["id"]] = item
        project["media"] = sorted(media.values(), key=lambda item: item["name"].casefold())
        self.store.save_project(project)
        return imported

    def _media_targets(self, project: dict, media_id: str | None, paths: list[str] | None = None) -> list[dict]:
        if paths:
            imported = scan_media(list(paths))
            existing = {item["id"]: item for item in project.get("media", [])}
            for item in imported:
                existing[item["id"]] = item
            project["media"] = sorted(existing.values(), key=lambda item: item["name"].casefold())
            candidates = imported
        elif media_id:
            candidates = [item for item in project.get("media", []) if item["id"] == media_id]
            if not candidates:
                raise AutoCutError("MEDIA_NOT_FOUND", "项目中找不到指定媒体。")
        else:
            candidates = list(project.get("media", []))
        if not candidates:
            raise AutoCutError("NO_MEDIA", "项目没有可分析的媒体。")
        return candidates

    def analyze_media(self, project_id: str, media_id: str | None = None,
                      paths: list[str] | None = None) -> dict:
        return self.tasks.submit("analyze_media", {"project_id": project_id, "media_id": media_id,
                                                   "paths": paths}, project_id=project_id,
                                 message="等待分析媒体")

    def analyze_video(self, project_id: str, media_id: str | None = None,
                      transcribe: bool = False) -> dict:
        return self.tasks.submit("analyze_video", {"project_id": project_id, "media_id": media_id,
                                                    "transcribe": transcribe}, project_id=project_id,
                                 message="等待分析视频")

    def transcribe_audio(self, project_id: str, media_id: str | None = None,
                         path: str | None = None, language: str | None = None,
                         model: str | None = None, allow_download: bool = False) -> dict:
        return self.tasks.submit("transcribe_audio", {
            "project_id": project_id, "media_id": media_id, "path": path,
            "language": language, "model": model, "allow_download": allow_download,
        }, project_id=project_id, message="等待语音识别")

    def detect_scenes(self, project_id: str, media_id: str | None = None) -> dict:
        project = self.store.get_project(project_id)
        analysis = project.get("analysis", {})
        candidates = self._media_targets(project, media_id)
        missing = [item["id"] for item in candidates if not analysis.get(item["id"], {}).get("scenes")]
        if missing:
            raise AutoCutError("ANALYSIS_REQUIRED", "请先分析这些媒体，再检测场景。", {"media_ids": missing})
        result = {}
        for item in candidates:
            result[item["id"]] = {"name": item["name"], "scenes": analysis[item["id"]]["scenes"]}
        return {"project_id": project_id, "media": result, "source": "ffmpeg-analysis-cache"}

    def find_highlights(self, project_id: str, media_id: str | None = None,
                        limit: int | None = None) -> dict:
        project = self.store.get_project(project_id)
        analysis = project.get("analysis", {})
        candidates = self._media_targets(project, media_id)
        highlights = []
        for item in candidates:
            evidence = analysis.get(item["id"], {})
            if not evidence.get("scenes"):
                continue
            transcript = evidence.get("transcript", {}).get("segments", [])
            for scene in evidence["scenes"]:
                start, end = float(scene["start"]), float(scene["end"])
                text = " ".join(segment.get("text", "").strip() for segment in transcript
                                if float(segment.get("end", 0)) > start and float(segment.get("start", 0)) < end)
                # Content density and speech presence are observable evidence,
                # not a claim about subjective quality or story importance.
                score = min(1.0, (end - start) / max(8.0, float(item.get("duration", 8))))
                score += min(.35, len(text) / 120)
                highlights.append({
                    "media_id": item["id"], "name": item["name"], "start": start, "end": end,
                    "score": round(min(1.0, score), 4), "speech_text": text,
                    "evidence": ["scene-boundary", "duration-density"] + (["speech-content"] if text else []),
                })
        highlights.sort(key=lambda item: item["score"], reverse=True)
        if limit is not None:
            highlights = highlights[:max(1, int(limit))]
        return {"project_id": project_id, "highlights": highlights,
                "semantic_understanding": False,
                "warning": "候选片段按可观察的镜头、时长和语音密度排序，不等同于主观精彩程度。"}

    # ------------------------------------------------------------------
    # Planning and timeline editing
    # ------------------------------------------------------------------
    def generate_edit_plan(self, project_id: str, instruction: str,
                           options: dict[str, Any] | None = None) -> dict:
        project = self.store.get_project(project_id)
        try:
            return edit_agent.generate_edit_plan(project, instruction, options, self.store.get_settings())
        except Exception as exc:
            raise _error(exc) from exc

    def create_timeline(self, project_id: str, plan: dict | None = None,
                        instruction: str | None = None) -> dict:
        project = self.store.get_project(project_id)
        if plan is None:
            if not instruction:
                raise AutoCutError("PLAN_REQUIRED", "请提供剪辑计划或自然语言要求。")
            plan = self.generate_edit_plan(project_id, instruction)
        try:
            updated = edit_agent.apply_plan(project, plan)
            validation = validate_project(updated)
            if not validation["valid"]:
                raise AutoCutError("INVALID_TIMELINE", "生成的剪辑计划未通过时间线验证。", validation["issues"])
            return self.store.save_project(updated)
        except AutoCutError:
            raise
        except Exception as exc:
            raise _error(exc) from exc

    def _timeline_duration(self, project: dict) -> float:
        timeline = project.get("timeline", {})
        return max((float(clip.get("start", 0)) + float(clip.get("duration", 0)) / float(clip.get("speed", 1))
                    for clip in timeline.get("clips", [])), default=0.0)

    def add_subtitles(self, project_id: str, subtitles: list[dict] | None = None,
                      transcribe: bool = False) -> dict:
        if transcribe:
            return self.tasks.submit("add_subtitles_from_transcript", {"project_id": project_id},
                                     project_id=project_id, message="等待识别并添加字幕")
        project = self.store.get_project(project_id)
        value = subtitles or []
        if not isinstance(value, list) or not value:
            raise AutoCutError("SUBTITLES_REQUIRED", "请提供至少一条字幕。")
        total = self._timeline_duration(project)
        cleaned = []
        for index, subtitle in enumerate(value):
            if not isinstance(subtitle, dict):
                raise AutoCutError("INVALID_SUBTITLE", f"字幕 {index} 格式无效。")
            try:
                start, end = float(subtitle["start"]), float(subtitle["end"])
            except (KeyError, TypeError, ValueError) as exc:
                raise AutoCutError("INVALID_SUBTITLE", f"字幕 {index} 缺少有效时间。") from exc
            text = str(subtitle.get("text", "")).strip()
            if not text or not 0 <= start < end <= total + .08:
                raise AutoCutError("INVALID_SUBTITLE", f"字幕 {index} 的文字或时间范围无效。")
            cleaned.append({"start": start, "end": end, "text": text})
        project.setdefault("timeline", {})["subtitles"] = cleaned
        return self.store.save_project(project)

    def add_music(self, project_id: str, path: str, start: float = 0,
                  duration: float | None = None, volume: float = .15,
                  loop: bool = False) -> dict:
        project = self.store.get_project(project_id)
        total = self._timeline_duration(project)
        if total <= 0:
            raise AutoCutError("EMPTY_TIMELINE", "请先创建时间线再添加配乐。")
        try:
            info = probe_media(path)
        except Exception as exc:
            raise _error(exc) from exc
        if not info.get("has_audio"):
            raise AutoCutError("MUSIC_WITHOUT_AUDIO", "所选文件没有音轨。")
        length = float(duration or min(float(info["duration"]), total))
        if start < 0 or length <= 0 or start + length > total + .08 or not 0 <= float(volume) <= 4:
            raise AutoCutError("INVALID_MUSIC_RANGE", "配乐的时间范围或音量无效。")
        if length > float(info["duration"]) + .08 and not loop:
            raise AutoCutError("MUSIC_RANGE_EXCEEDED", "配乐短于请求时长；请缩短范围或启用循环。")
        project.setdefault("timeline", {})["music"].append({
            "path": info["path"], "start": float(start), "duration": length,
            "volume": float(volume), "loop": bool(loop), "role": "music",
        })
        return self.store.save_project(project)

    def add_sound_effects(self, project_id: str, path: str, start: float,
                          duration: float | None = None, volume: float = .35) -> dict:
        project = self.store.get_project(project_id)
        total = self._timeline_duration(project)
        try:
            info = probe_media(path)
        except Exception as exc:
            raise _error(exc) from exc
        if not info.get("has_audio"):
            raise AutoCutError("SOUND_EFFECT_WITHOUT_AUDIO", "所选文件没有音轨。")
        length = float(duration or min(float(info["duration"]), max(0.05, total - float(start))))
        if start < 0 or length <= 0 or start + length > total + .08 or not 0 <= float(volume) <= 4:
            raise AutoCutError("INVALID_SOUND_EFFECT", "音效的时间范围或音量无效。")
        project.setdefault("timeline", {})["music"].append({
            "path": info["path"], "start": float(start), "duration": length,
            "volume": float(volume), "loop": False, "role": "sound_effect",
        })
        return self.store.save_project(project)

    def add_transition(self, project_id: str, after_clip_id: str,
                       effect: str = "crossfade", duration: float = .5) -> dict:
        if effect.lower() not in ("fade", "fade_to_black", "cut"):
            raise AutoCutError("UNSUPPORTED_TRANSITION",
                               "当前独立渲染引擎只实现淡出/淡入；剪映专有转场需要原生工程适配。")
        project = self.store.get_project(project_id)
        clips = project.get("timeline", {}).get("clips", [])
        index = next((i for i, clip in enumerate(clips) if clip.get("id") == after_clip_id), None)
        if index is None:
            raise AutoCutError("CLIP_NOT_FOUND", "找不到指定片段。")
        if index + 1 >= len(clips):
            raise AutoCutError("TRANSITION_REQUIRES_NEXT_CLIP", "转场必须位于两个片段之间。")
        if not 0 < float(duration) <= 2:
            raise AutoCutError("INVALID_TRANSITION_DURATION", "转场时长必须在 0 到 2 秒之间。")
        current, following = clips[index], clips[index + 1]
        if effect.lower() == "cut":
            current.pop("fade_out", None)
            following.pop("fade_in", None)
        else:
            current["fade_out"] = min(float(duration), float(current["duration"]) / 2)
            following["fade_in"] = min(float(duration), float(following["duration"]) / 2)
        project["plan"] = {**project.get("plan", {}), "last_transition": {
            "after_clip_id": after_clip_id, "effect": effect, "duration": float(duration),
            "implementation": "fade-to-black" if effect.lower() != "cut" else "hard-cut",
        }}
        return self.store.save_project(project)

    def apply_effects(self, project_id: str, clip_id: str | None = None,
                      effects: list[dict] | None = None) -> dict:
        values = effects or []
        if not values:
            raise AutoCutError("EFFECTS_REQUIRED", "请提供至少一个效果。")
        for effect in values:
            if not isinstance(effect, dict):
                raise AutoCutError("INVALID_EFFECT", "效果必须是对象。")
            kind = str(effect.get("type", effect.get("name", ""))).lower()
            if kind not in ("speed", "volume", "fade_in", "fade_out"):
                raise AutoCutError("UNSUPPORTED_EFFECT",
                                   "当前支持 speed、volume、fade_in、fade_out；其它效果未实现。")
        project = self.store.get_project(project_id)
        clips = project.get("timeline", {}).get("clips", [])
        targets = clips if clip_id is None else [clip for clip in clips if clip.get("id") == clip_id]
        if not targets:
            raise AutoCutError("CLIP_NOT_FOUND", "找不到指定片段。")
        applied = []
        for effect in values:
            kind = str(effect.get("type", effect.get("name", ""))).lower()
            value = float(effect.get("value", effect.get("amount", 0)))
            for clip in targets:
                if kind == "speed" and .25 <= value <= 4:
                    clip["speed"] = value
                elif kind == "volume" and 0 <= value <= 4:
                    clip["volume"] = value
                elif kind in ("fade_in", "fade_out") and 0 <= value <= float(clip["duration"]) / 2:
                    clip[kind] = value
                else:
                    raise AutoCutError("UNSUPPORTED_EFFECT",
                                       "当前支持 speed、volume、fade_in、fade_out；其它效果未实现。")
            applied.append({"type": kind, "value": value, "clip_ids": [clip["id"] for clip in targets]})
        return self.store.save_project(project)

    def apply_color_grading(self, project_id: str, brightness: float | None = None,
                             contrast: float | None = None,
                             saturation: float | None = None,
                             gamma: float | None = None) -> dict:
        project = self.store.get_project(project_id)
        color = project.setdefault("timeline", {}).setdefault("color", {})
        values = {"brightness": brightness, "contrast": contrast,
                  "saturation": saturation, "gamma": gamma}
        limits = {"brightness": (-1, 1), "contrast": (0, 3),
                  "saturation": (0, 3), "gamma": (.1, 3)}
        for key, value in values.items():
            if value is None:
                continue
            number = float(value)
            low, high = limits[key]
            if not low <= number <= high:
                raise AutoCutError("INVALID_COLOR_SETTING", f"{key} 超出支持范围。")
            color[key] = number
        return self.store.save_project(project)

    def reframe_video(self, project_id: str, width: int, height: int,
                      mode: str = "fit") -> dict:
        if mode.lower() != "fit":
            raise AutoCutError("UNSUPPORTED_REFRAME_MODE",
                               "当前实现 fit 等比缩放；自动主体跟踪、裁切和智能重构尚未实现。")
        if int(width) < 64 or int(height) < 64 or int(width) > 7680 or int(height) > 7680:
            raise AutoCutError("INVALID_DIMENSIONS", "输出尺寸必须介于 64 和 7680 像素之间。")
        project = self.store.get_project(project_id)
        timeline = project.setdefault("timeline", {})
        timeline["width"], timeline["height"] = int(width), int(height)
        timeline["framing"] = "fit"
        return self.store.save_project(project)

    def validate_project(self, project_id: str) -> dict:
        project = self.store.get_project(project_id)
        result = validate_project(project)
        result["project_id"] = project_id
        result["revision"] = project.get("revision")
        return result

    # ------------------------------------------------------------------
    # Rendering and Jianying
    # ------------------------------------------------------------------
    def cut_video(self, project_id: str, clips: list[dict] | None = None,
                  output: str | None = None) -> dict:
        return self.tasks.submit("cut_video", {"project_id": project_id, "clips": clips,
                                                "output": output}, project_id=project_id,
                                 message="等待渲染片段")

    def preview_project(self, project_id: str, output: str | None = None) -> dict:
        return self.tasks.submit("preview_project", {"project_id": project_id, "output": output},
                                 project_id=project_id, message="等待生成预览")

    def export_video(self, project_id: str, output: str | None = None,
                     quality_check: bool = True) -> dict:
        return self.tasks.submit("export_video", {"project_id": project_id, "output": output,
                                                   "quality_check": quality_check},
                                 project_id=project_id, message="等待导出视频")

    def edit_jianying_project(self, project_id: str, destination: str) -> dict:
        return self.tasks.submit("edit_jianying_project", {"project_id": project_id,
                                                           "destination": destination},
                                 project_id=project_id, message="等待生成剪映工程")

    def open_jianying(self, project_path: str | None = None) -> dict:
        try:
            return open_jianying(project_path)
        except Exception as exc:
            raise _error(exc) from exc

    # ------------------------------------------------------------------
    # Task and update APIs
    # ------------------------------------------------------------------
    def get_task_status(self, task_id: str) -> dict:
        return self.tasks.get(task_id)

    def list_tasks(self) -> list[dict]:
        return self.tasks.list()

    def cancel_task(self, task_id: str) -> dict:
        return self.tasks.cancel(task_id)

    def pause_task(self, task_id: str) -> dict:
        return self.tasks.pause(task_id)

    def resume_task(self, task_id: str) -> dict:
        return self.tasks.resume(task_id)

    def retry_task(self, task_id: str) -> dict:
        return self.tasks.retry(task_id)

    def update_check(self) -> dict[str, Any]:
        try:
            return check_for_update(current_version=__version__)
        except UpdateError as exc:
            return {"status": "unavailable", "code": exc.code, "message": str(exc),
                    "current_version": __version__, "update_available": False}

    # ------------------------------------------------------------------
    # Task handlers
    # ------------------------------------------------------------------
    def _register_handlers(self) -> None:
        handlers = {
            "analyze_media": self._handle_analyze_media,
            "analyze_video": self._handle_analyze_video,
            "transcribe_audio": self._handle_transcribe_audio,
            "add_subtitles_from_transcript": self._handle_add_transcript_subtitles,
            "cut_video": self._handle_cut_video,
            "preview_project": self._handle_preview_project,
            "export_video": self._handle_export_video,
            "edit_jianying_project": self._handle_jianying_draft,
        }
        for name, handler in handlers.items():
            self.tasks.register(name, handler)

    def _handle_analyze_media(self, arguments: dict, progress, cancel) -> dict:
        project = self.store.get_project(arguments["project_id"])
        targets = self._media_targets(project, arguments.get("media_id"), arguments.get("paths"))
        results = {}
        for index, item in enumerate(targets):
            check_cancelled(cancel)
            result = analyze_media_file(item["path"], str(self.store.home / "cache"), 
                                        progress=lambda value, message, i=index: progress(
                                            (i + value) / len(targets), message), cancel=cancel)
            results[item["id"]] = result
        project.setdefault("analysis", {}).update(results)
        if arguments.get("paths"):
            project["media"] = sorted({item["id"]: item for item in project.get("media", [])}.values(),
                                      key=lambda item: item["name"].casefold())
        self.store.save_project(project)
        return {"project_id": project["id"], "analysis": results}

    def _handle_analyze_video(self, arguments: dict, progress, cancel) -> dict:
        analysis = self._handle_analyze_media({**arguments, "paths": None}, progress, cancel)
        if arguments.get("transcribe"):
            project = self.store.get_project(arguments["project_id"])
            candidates = self._media_targets(project, arguments.get("media_id"))
            settings = self.store.get_settings()
            transcripts = {}
            for index, item in enumerate(candidates):
                if item.get("kind") not in ("video", "audio") or not item.get("has_audio"):
                    continue
                transcript = transcribe_media(
                    item["path"], model=settings.get("asr_model", "tiny"),
                    language=settings.get("asr_language") or None,
                    model_dir=str(self.store.home / "models"),
                    progress=lambda value, message, i=index: progress(.7 + .3 * value / len(candidates), message),
                    cancel=cancel,
                    allow_download=bool(settings.get("download_models", False)),
                )
                transcripts[item["id"]] = transcript
            if transcripts:
                project.setdefault("analysis", {}).update({mid: {**project["analysis"].get(mid, {}), "transcript": transcript}
                                                           for mid, transcript in transcripts.items()})
                self.store.save_project(project)
            analysis["transcripts"] = transcripts
        return analysis

    def _handle_transcribe_audio(self, arguments: dict, progress, cancel) -> dict:
        project = self.store.get_project(arguments["project_id"])
        path = arguments.get("path")
        if not path:
            candidates = self._media_targets(project, arguments.get("media_id"))
            candidates = [item for item in candidates if item.get("has_audio")]
            if not candidates:
                raise AutoCutError("NO_AUDIO_STREAM", "指定媒体没有音轨。")
            item = candidates[0]
        else:
            info = probe_media(path)
            item = {"id": info["id"], "path": info["path"], "name": info["name"]}
        settings = self.store.get_settings()
        transcript = transcribe_media(
            item["path"], model=arguments.get("model") or settings.get("asr_model", "tiny"),
            language=arguments.get("language") or settings.get("asr_language") or None,
            model_dir=str(self.store.home / "models"), progress=progress, cancel=cancel,
            allow_download=bool(arguments.get("allow_download", settings.get("download_models", False))),
        )
        project.setdefault("analysis", {}).setdefault(item["id"], {})["transcript"] = transcript
        self.store.save_project(project)
        return transcript

    def _handle_add_transcript_subtitles(self, arguments: dict, progress, cancel) -> dict:
        project = self.store.get_project(arguments["project_id"])
        candidates = self._media_targets(project, None)
        settings = self.store.get_settings()
        subtitles = []
        for index, item in enumerate(candidates):
            if not item.get("has_audio"):
                continue
            transcript = transcribe_media(
                item["path"], model=settings.get("asr_model", "tiny"),
                language=settings.get("asr_language") or None,
                model_dir=str(self.store.home / "models"),
                progress=lambda value, message, i=index: progress(value / len(candidates), message),
                cancel=cancel, allow_download=bool(settings.get("download_models", False)),
            )
            project.setdefault("analysis", {}).setdefault(item["id"], {})["transcript"] = transcript
            for clip in project.get("timeline", {}).get("clips", []):
                if clip.get("media_id") != item["id"]:
                    continue
                source_end = float(clip.get("source_start", 0)) + float(clip.get("duration", 0))
                for segment in transcript.get("segments", []):
                    start, end = float(segment["start"]), float(segment["end"])
                    start, end = max(start, float(clip.get("source_start", 0))), min(end, source_end)
                    if end > start and segment.get("text", "").strip():
                        speed = float(clip.get("speed", 1))
                        subtitles.append({"start": float(clip["start"]) + (start - float(clip.get("source_start", 0))) / speed,
                                          "end": float(clip["start"]) + (end - float(clip.get("source_start", 0))) / speed,
                                          "text": segment["text"].strip()})
        if not subtitles:
            raise AutoCutError("NO_TRANSCRIPT_SUBTITLES", "未识别到可映射到时间线的语音字幕。")
        project.setdefault("timeline", {})["subtitles"] = subtitles
        self.store.save_project(project)
        return {"project_id": project["id"], "subtitle_count": len(subtitles)}

    def _output_path(self, project: dict, output: str | None, suffix: str) -> Path:
        if output:
            path = canonical_path(output)
        else:
            path = canonical_path(self.store.home / "exports" /
                                  f"{_safe_name(project.get('name', 'project'))}-{suffix}-{uuid.uuid4().hex[:8]}.mp4")
        if path.suffix.lower() != ".mp4":
            raise AutoCutError("UNSUPPORTED_OUTPUT", "输出文件必须使用 .mp4 扩展名。")
        return path

    def _selected_project(self, project: dict, clips: list[dict] | None) -> dict:
        selected = copy.deepcopy(project)
        if not clips:
            return selected
        original = selected.get("timeline", {}).get("clips", [])
        by_id = {clip.get("id"): clip for clip in original}
        output = []
        for index, item in enumerate(clips):
            clip_id = item if isinstance(item, str) else item.get("clip_id", item.get("id"))
            if clip_id not in by_id:
                raise AutoCutError("CLIP_NOT_FOUND", f"找不到待渲染片段：{clip_id}")
            clip = copy.deepcopy(by_id[clip_id])
            if isinstance(item, dict):
                if "source_start" in item:
                    clip["source_start"] = float(item["source_start"])
                if "duration" in item:
                    clip["duration"] = float(item["duration"])
            clip["id"] = f"cut-{index + 1:04d}"
            clip["start"] = sum(float(value["duration"]) / float(value.get("speed", 1)) for value in output)
            output.append(clip)
        selected.setdefault("timeline", {})["clips"] = output
        selected["timeline"]["subtitles"] = []
        return selected

    def _handle_cut_video(self, arguments: dict, progress, cancel) -> dict:
        project = self.store.get_project(arguments["project_id"])
        selected = self._selected_project(project, arguments.get("clips"))
        output = self._output_path(project, arguments.get("output"), "cut")
        result = export_timeline(selected, str(output), progress=progress, cancel=cancel)
        result["project_id"] = project["id"]
        return result

    def _handle_preview_project(self, arguments: dict, progress, cancel) -> dict:
        project = self.store.get_project(arguments["project_id"])
        output = self._output_path(project, arguments.get("output"), "preview")
        result = export_timeline(project, str(output), progress=progress, cancel=cancel)
        result["project_id"] = project["id"]
        result["preview"] = True
        return result

    def _handle_export_video(self, arguments: dict, progress, cancel) -> dict:
        project = self.store.get_project(arguments["project_id"])
        output = self._output_path(project, arguments.get("output"), "export")
        result = export_timeline(project, str(output), progress=progress, cancel=cancel)
        result["project_id"] = project["id"]
        if arguments.get("quality_check", True):
            report = quality_check(str(output), {"timeline": project.get("timeline", {})},
                                   progress=lambda value, message: progress(.9 + value * .1, message),
                                   cancel=cancel)
            result["quality_check"] = report
            if not report["passed"]:
                raise AutoCutError("OUTPUT_QUALITY_FAILED", "成片未通过独立质检。", report["issues"])
        return result

    def _handle_jianying_draft(self, arguments: dict, progress, cancel) -> dict:
        project = self.store.get_project(arguments["project_id"])
        destination = canonical_path(arguments["destination"])
        check_cancelled(cancel)
        progress(.1, "生成独立剪映工程")
        result = generate_draft(project, destination)
        check_cancelled(cancel)
        progress(1.0, "剪映工程已生成")
        return {"project_id": project["id"], **result}
