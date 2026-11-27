"""Explainable offline editing plans with an optional structured LLM provider.

The planner never invents semantic media understanding. Every generated clip
comes from the project's media inventory and, when present, FFmpeg/ASR analysis.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from .errors import AutoCutError


RATIOS = {
    "16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080),
    "4:3": (1440, 1080), "21:9": (2560, 1080),
}
PLATFORMS = ("抖音", "快手", "小红书", "b站", "bilibili", "youtube", "tiktok", "视频号")


def parse_instruction(instruction: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Extract only explicit user preferences and conservative defaults."""
    options = options or {}
    text = str(instruction or "").strip()
    if not text:
        raise AutoCutError("INVALID_INSTRUCTION", "请提供剪辑要求。")
    if len(text) > 20000:
        raise AutoCutError("INVALID_INSTRUCTION", "剪辑要求过长，请限制在 20000 个字符以内。")
    intent: dict[str, Any] = {
        "instruction": text, "target_duration": None, "ratio": None,
        "platform": None, "style": "balanced", "pace": "normal",
        "remove_silence": "删除" in text or "去掉" in text or "去停顿" in text,
        "subtitles": any(word in text for word in ("字幕", "识别语音", "转录")),
        "storytelling": any(word in text for word in ("完整故事", "剧情", "叙事")),
    }
    if not any(word in text for word in ("保留停顿", "保留静音", "不要删停顿")):
        intent["remove_silence"] = intent["remove_silence"] or "停顿" in text or "废话" in text
    else:
        intent["remove_silence"] = False
    duration = re.search(r"(?:(\d+(?:\.\d+)?)\s*小时)?\s*(?:(\d+(?:\.\d+)?)\s*分(?:钟)?)?\s*(?:(\d+(?:\.\d+)?)\s*秒)?", text)
    # Only parse an explicitly time-related expression; isolated counts such as
    # "10 条短视频" must not be interpreted as ten seconds.
    match = re.search(
        r"(?:(?P<h>\d+(?:\.\d+)?)\s*小时)?"
        r"(?:(?P<m>\d+(?:\.\d+)?)\s*分(?:钟)?)?"
        r"(?:(?P<s>\d+(?:\.\d+)?)\s*秒)?"
        r"(?=\s*(?:的|视频|短片|成片|以内|左右|$))", text,
    )
    if match and any(match.groupdict().values()):
        hours = float(match.group("h") or 0)
        minutes = float(match.group("m") or 0)
        seconds = float(match.group("s") or 0)
        intent["target_duration"] = hours * 3600 + minutes * 60 + seconds
    if intent["target_duration"] is None:
        match = re.search(r"(?:时长|控制在|剪成|压缩到|目标)\s*(?:为|到|成)?\s*(\d+(?:\.\d+)?)\s*(分钟|分|秒|s|m)", text, re.I)
        if match:
            unit = match.group(2).lower()
            intent["target_duration"] = float(match.group(1)) * (60 if unit in ("分钟", "分", "m") else 1)
    for ratio in RATIOS:
        if ratio in text or ratio.replace(":", "：") in text:
            intent["ratio"] = ratio
            break
    if intent["ratio"] is None:
        if any(word in text for word in ("竖屏", "竖版", "手机竖屏")):
            intent["ratio"] = "9:16"
        elif "横屏" in text or "横版" in text:
            intent["ratio"] = "16:9"
        elif "方形" in text:
            intent["ratio"] = "1:1"
    for platform in PLATFORMS:
        if platform.lower() in text.lower():
            intent["platform"] = platform
            break
    if intent["platform"] in ("抖音", "快手", "小红书", "tiktok", "视频号"):
        intent["ratio"] = intent["ratio"] or "9:16"
    if any(word in text for word in ("快节奏", "快一点", "节奏快", "卡点", "燃", "动感")):
        intent["pace"] = "fast"
    elif any(word in text for word in ("慢节奏", "舒缓", "缓慢", "抒情")):
        intent["pace"] = "slow"
    if "电影感" in text or "电影风" in text:
        intent["style"] = "cinematic"
    elif any(word in text for word in ("抖音风", "短视频风", "快闪")):
        intent["style"] = "short-form"
    elif any(word in text for word in ("纪录片", "纪实")):
        intent["style"] = "documentary"
    elif "解说" in text:
        intent["style"] = "commentary"
    for key in ("target_duration", "ratio", "platform", "style", "pace", "subtitles"):
        if key in options and options[key] is not None:
            intent[key] = options[key]
    if intent["target_duration"] is not None:
        try:
            target = float(intent["target_duration"])
        except (TypeError, ValueError) as exc:
            raise AutoCutError("INVALID_DURATION", "目标时长必须是有限正数。") from exc
        if not math.isfinite(target) or not 0.2 <= target <= 24 * 3600:
            raise AutoCutError("INVALID_DURATION", "目标时长必须在 0.2 秒到 24 小时之间。")
        intent["target_duration"] = target
    if intent["ratio"] is not None and intent["ratio"] not in RATIOS:
        raise AutoCutError("INVALID_RATIO", f"不支持的输出比例：{intent['ratio']}")
    if intent["style"] not in ("balanced", "cinematic", "short-form", "documentary", "commentary"):
        raise AutoCutError("INVALID_STYLE", "不支持的剪辑风格。")
    if intent["pace"] not in ("fast", "normal", "slow"):
        raise AutoCutError("INVALID_PACE", "不支持的剪辑节奏。")
    return intent


def _segments(project: dict, intent: dict) -> list[dict]:
    analysis = project.get("analysis", {})
    target = intent["target_duration"]
    pace_length = {"fast": 2.5, "normal": 5.0, "slow": 8.0}[intent["pace"]]
    segments = []
    for item in project.get("media", []):
        if item.get("kind") not in ("video", "image"):
            continue
        evidence = analysis.get(item["id"], {})
        duration = float(item.get("duration", 0))
        if item.get("kind") == "image":
            duration = min(duration or 5.0, pace_length)
        candidates = evidence.get("scenes") or [{"start": 0.0, "end": duration}]
        for scene in candidates:
            start, end = float(scene["start"]), min(float(scene["end"]), duration)
            while end - start > 0.04:
                length = min(pace_length if item.get("kind") == "video" else duration, end - start)
                if intent["remove_silence"]:
                    silence = evidence.get("silence", [])
                    if any(start >= float(s["start"]) - .01 and end <= float(s["end"]) + .01 for s in silence):
                        break
                if not any(start >= float(b["start"]) - .01 and end <= float(b["end"]) + .01 for b in evidence.get("black", [])):
                    segments.append({"media_id": item["id"], "source_start": start, "duration": length, "speed": 1.0, "volume": 1.0})
                start += length
                if item.get("kind") == "image":
                    break
    if target:
        selected, total = [], 0.0
        for segment in segments:
            if total >= target - .001:
                break
            segment = dict(segment)
            segment["duration"] = min(segment["duration"], target - total)
            if segment["duration"] >= .04:
                selected.append(segment)
                total += segment["duration"]
        segments = selected
    return segments


def _offline_plan(project: dict, intent: dict) -> dict:
    segments = _segments(project, intent)
    if not segments:
        raise AutoCutError("NO_VISUAL_MEDIA", "请先导入可用的视频或图片素材；纯音频不能构成主画面。")
    ratio = intent["ratio"] or "16:9"
    width, height = RATIOS[ratio]
    clips = []
    cursor = 0.0
    for index, segment in enumerate(segments):
        clip = {"id": f"plan-{index + 1:04d}", **segment, "start": round(cursor, 6)}
        clips.append(clip)
        cursor += segment["duration"] / segment["speed"]
    subtitles = []
    if intent["subtitles"]:
        for item in project.get("media", []):
            for scene in project.get("analysis", {}).get(item["id"], {}).get("transcript", {}).get("segments", []):
                for clip in clips:
                    if clip["media_id"] != item["id"]:
                        continue
                    source_end = clip["source_start"] + clip["duration"]
                    start = max(float(scene["start"]), clip["source_start"])
                    end = min(float(scene["end"]), source_end)
                    if end > start and scene.get("text", "").strip():
                        subtitles.append({"start": clip["start"] + start - clip["source_start"], "end": clip["start"] + end - clip["source_start"], "text": scene["text"].strip()})
    timeline = {"width": width, "height": height, "fps": 30, "clips": clips,
                "subtitles": subtitles, "music": [], "effects": [],
                "framing": "fit", "normalize_audio": True}
    if intent["style"] == "cinematic":
        timeline["color"] = {"contrast": 1.08, "saturation": .92}
    warnings = [
        "规则规划依据真实媒体、场景、黑场、静音和已有转录，不具备人物身份、情绪或剧情语义理解。",
        "横竖屏适配当前使用完整画面等比缩放；未启用自动主体跟踪。",
    ]
    if intent["subtitles"] and not subtitles:
        warnings.append("尚未取得语音转录；请先执行语音识别，计划不会伪造字幕。")
    if intent["target_duration"] and cursor + .05 < intent["target_duration"]:
        warnings.append(f"可用候选片段仅 {cursor:.2f} 秒，未达到请求的 {intent['target_duration']:.2f} 秒；未复制素材填充。")
    summary = f"生成 {len(clips)} 个连续片段，预计 {cursor:.2f} 秒，{ratio}，{intent['pace']} 节奏。"
    return {"mode": "offline-rules", "intent": intent, "summary": summary,
            "timeline": timeline, "duration": round(cursor, 6), "warnings": warnings,
            "semantic_understanding": False, "steps": ["素材索引", "证据筛选", "连续时间线", "导出前验证"]}


def _remote_plan(project: dict, intent: dict, settings: dict) -> dict:
    """Request a constrained remote plan. Media paths/bytes are never uploaded."""
    endpoint = str(settings.get("endpoint", "")).strip().rstrip("/")
    parsed = urlparse(endpoint)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise AutoCutError("INVALID_MODEL_ENDPOINT", "模型地址必须是明确的 HTTP(S) /v1 地址。")
    if parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise AutoCutError("INSECURE_MODEL_ENDPOINT", "远程模型必须使用 HTTPS；HTTP 仅允许本机回环地址。")
    model = str(settings.get("model", "")).strip()
    if not model:
        raise AutoCutError("MODEL_NOT_CONFIGURED", "请先配置 OpenAI-compatible 模型名称。")
    key_name = str(settings.get("key_env", "AUTOCUT_API_KEY"))
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_name):
        raise AutoCutError("INVALID_KEY_ENV", "API key 环境变量名称无效。")
    import os
    key = os.environ.get(key_name)
    if not key and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise AutoCutError("API_KEY_MISSING", f"请通过环境变量 {key_name} 配置密钥，不要把密钥写入项目或设置。")
    inventory = [{"id": m["id"], "kind": m.get("kind"), "duration": m.get("duration"),
                  "width": m.get("width"), "height": m.get("height")}
                 for m in project.get("media", [])]
    evidence = {mid: {k: a.get(k) for k in ("scenes", "black", "silence", "transcript") if k in a}
                for mid, a in project.get("analysis", {}).items()}
    prompt = ("Return ONLY JSON with keys summary,warnings,clips. clips entries: "
              "media_id,source_start,duration,speed,volume. Use only supplied media ids and ranges; "
              "do not claim semantic facts absent from evidence. " + json.dumps({"intent": intent, "media": inventory, "analysis": evidence}, ensure_ascii=False))
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        response = httpx.post(endpoint + "/chat/completions", headers=headers, timeout=90,
                              json={"model": model, "temperature": 0, "response_format": {"type": "json_object"},
                                    "messages": [{"role": "system", "content": "You are a video edit planner. Output strict JSON."}, {"role": "user", "content": prompt}]})
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        result = json.loads(content)
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise AutoCutError("MODEL_PLAN_FAILED", f"模型未能返回有效剪辑计划：{exc}") from exc
    if not isinstance(result, dict) or not isinstance(result.get("clips"), list):
        raise AutoCutError("INVALID_MODEL_PLAN", "模型结果缺少 clips 数组。")
    # Offline planner supplies the complete validated timeline; remote clips are
    # checked against the same media/range constraints before applying them.
    media = {m["id"]: m for m in project.get("media", [])}
    clips, cursor = [], 0.0
    for index, clip in enumerate(result["clips"][:1000]):
        if not isinstance(clip, dict) or clip.get("media_id") not in media:
            raise AutoCutError("INVALID_MODEL_PLAN", "模型引用了未知素材。")
        item = media[clip["media_id"]]
        try:
            start, duration = float(clip.get("source_start", 0)), float(clip["duration"])
            speed, volume = float(clip.get("speed", 1)), float(clip.get("volume", 1))
        except (TypeError, ValueError, KeyError) as exc:
            raise AutoCutError("INVALID_MODEL_PLAN", "模型片段时间不是有效数字。") from exc
        if not all(map(math.isfinite, (start, duration, speed, volume))) or start < 0 or duration <= 0 or not .25 <= speed <= 4 or not 0 <= volume <= 4:
            raise AutoCutError("INVALID_MODEL_PLAN", "模型片段时间、速度或音量越界。")
        if item.get("kind") not in ("video", "image") or (item.get("kind") != "image" and start + duration > float(item.get("duration", 0)) + .08):
            raise AutoCutError("INVALID_MODEL_PLAN", "模型片段超出源素材范围。")
        if intent["target_duration"] and cursor >= intent["target_duration"]:
            break
        if intent["target_duration"]:
            duration = min(duration, (intent["target_duration"] - cursor) * speed)
        clips.append({"id": f"plan-{index + 1:04d}", "media_id": item["id"], "source_start": start, "duration": duration, "speed": speed, "volume": volume, "start": cursor})
        cursor += duration / speed
    if not clips:
        raise AutoCutError("INVALID_MODEL_PLAN", "模型没有生成可执行片段。")
    ratio = intent["ratio"] or "16:9"
    width, height = RATIOS[ratio]
    return {"mode": "openai-compatible", "intent": intent,
            "summary": str(result.get("summary", "模型剪辑计划"))[:2000],
            "warnings": [str(x)[:1000] for x in result.get("warnings", [])[:30]] + ["模型计划已通过本地素材范围检查；仍需导出质检与人工审片。"],
            "timeline": {"width": width, "height": height, "fps": 30, "clips": clips,
                         "subtitles": [], "music": [], "effects": [], "framing": "fit"},
            "duration": cursor, "semantic_understanding": "model-dependent"}


def generate_edit_plan(project: dict, instruction: str, options: dict[str, Any] | None = None, settings: dict | None = None) -> dict:
    settings = settings or {"provider": "offline"}
    intent = parse_instruction(instruction, options)
    if settings.get("provider") == "openai-compatible":
        plan = _remote_plan(project, intent, settings)
    else:
        plan = _offline_plan(project, intent)
    plan["plan_version"] = 1
    plan["project_revision"] = project.get("revision")
    plan["evidence_digest"] = hashlib.sha256(json.dumps({"media": project.get("media", []), "analysis": project.get("analysis", {})}, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return plan


def apply_plan(project: dict, plan: dict) -> dict:
    if not isinstance(plan, dict) or not isinstance(plan.get("timeline"), dict):
        raise AutoCutError("INVALID_PLAN", "剪辑计划必须包含 timeline。")
    if not plan["timeline"].get("clips"):
        raise AutoCutError("INVALID_PLAN", "剪辑计划没有可执行片段。")
    known = {item["id"] for item in project.get("media", [])}
    if any(clip.get("media_id") not in known for clip in plan["timeline"]["clips"]):
        raise AutoCutError("INVALID_PLAN", "剪辑计划包含不属于当前项目的素材。")
    result = copy.deepcopy(project)
    result["timeline"] = copy.deepcopy(plan["timeline"])
    result["plan"] = {key: copy.deepcopy(value) for key, value in plan.items() if key != "timeline"}
    return result
