"""Optional faster-whisper transcription isolated in a cancellable worker."""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import threading
import time

from .media import MediaError, Progress, check_cancelled, notify, probe_media


TRANSCRIPTION_VERSION = "faster-whisper-cpu-int8-v2"
SUPPORTED_MODELS = {"tiny", "tiny.en", "base", "base.en", "small", "small.en", "medium", "medium.en", "large-v3", "turbo"}


def classify_worker_error(exc: Exception) -> str:
    """Map common model lookup failures without hiding other inference errors."""
    message = str(exc)
    identity = f"{type(exc).__name__} {message}".casefold()
    missing_model = type(exc).__name__ in {
        "LocalEntryNotFoundError", "EntryNotFoundError", "RepositoryNotFoundError", "FileNotFoundError",
    } or any(marker in identity for marker in (
        "localentrynotfounderror",
        "entrynotfounderror",
        "repositorynotfounderror",
        "model not found",
        "model files not found",
        "no such file or directory",
        "offline mode",
        "couldn't find",
        "could not find",
        "cannot find",
    ))
    return "MODEL_NOT_AVAILABLE" if missing_model else "TRANSCRIPTION_FAILED"


def _worker(connection, path: str, model: str, language: str | None, model_dir: str | None, allow_download: bool):
    try:
        from faster_whisper import WhisperModel

        connection.send({"type": "progress", "progress": 0.02, "message": "Loading local speech model" if not allow_download else "Preparing speech model (download allowed)"})
        recognizer = WhisperModel(
            model,
            device="cpu",
            compute_type="int8",
            cpu_threads=max(1, min(8, (os.cpu_count() or 4) // 2)),
            num_workers=1,
            download_root=model_dir,
            local_files_only=not allow_download,
        )
        connection.send({"type": "progress", "progress": 0.10, "message": "Transcribing speech with word timestamps"})
        segments, info = recognizer.transcribe(path, language=language, beam_size=3, word_timestamps=True, vad_filter=True)
        result = []
        for segment in segments:
            result.append({
                "start": float(segment.start), "end": float(segment.end), "text": segment.text.strip(),
                "words": [{"start": float(word.start), "end": float(word.end), "word": word.word, "probability": float(word.probability)} for word in (segment.words or [])],
                "avg_logprob": float(segment.avg_logprob), "no_speech_prob": float(segment.no_speech_prob),
            })
            connection.send({"type": "progress", "progress": min(.98, .10 + .88 * float(segment.end) / max(.1, float(info.duration))), "message": f"Transcribed {segment.end:.1f}/{info.duration:.1f} seconds"})
        connection.send({"type": "result", "result": {"segments": result, "language": info.language, "language_probability": float(info.language_probability), "duration": float(info.duration), "model": model, "device": "cpu", "compute_type": "int8", "speaker_diarization": False, "translation": False}})
    except Exception as exc:
        message = str(exc)
        error_code = classify_worker_error(exc)
        connection.send({"type": "error", "error_code": error_code,
                         "error_type": type(exc).__name__, "message": message[-2000:]})
    finally:
        connection.close()


def transcribe_audio(
    path: str,
    model: str = "tiny",
    language: str | None = None,
    model_dir: str | None = None,
    progress: Progress = None,
    cancel: threading.Event | None = None,
    allow_download: bool = False,
) -> dict:
    check_cancelled(cancel)
    media = probe_media(path)
    if not media["has_audio"]:
        raise MediaError("NO_AUDIO_STREAM", "The selected media has no audio stream to transcribe.")
    if model not in SUPPORTED_MODELS and not Path(model).expanduser().is_dir():
        raise MediaError("UNSUPPORTED_MODEL", "Choose a supported Whisper model name or an existing local model directory.")
    if language is not None and (not isinstance(language, str) or len(language) > 12):
        raise MediaError("INVALID_LANGUAGE", "Language must be an ISO language code such as zh or en.")
    try:
        import importlib.util
        if importlib.util.find_spec("faster_whisper") is None:
            raise MediaError("DEPENDENCY_MISSING", "Install the optional faster-whisper package to enable transcription.")
    except ModuleNotFoundError as exc:
        raise MediaError("DEPENDENCY_MISSING", "Install the optional faster-whisper package to enable transcription.") from exc
    root = Path(model_dir).expanduser().resolve() if model_dir else Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".cache"))) / "AutoCutAI" / "models"
    root.mkdir(parents=True, exist_ok=True)
    cache_dir = root.parent / "transcripts"
    cache_dir.mkdir(parents=True, exist_ok=True)
    model_identity = model
    if Path(model).expanduser().is_dir():
        local = Path(model).expanduser().resolve()
        model = str(local)
        model_identity = "|".join(str(candidate.stat().st_mtime_ns) for candidate in (local / "model.bin", local / "config.json") if candidate.is_file()) + str(local)
    key = hashlib.sha256(f"{media['fingerprint']}|{model_identity}|{language}|{TRANSCRIPTION_VERSION}".encode("utf-8")).hexdigest()
    cached_path = cache_dir / f"{key}.json"
    if cached_path.is_file():
        try:
            result = json.loads(cached_path.read_text(encoding="utf-8"))
            result["cached"] = True
            notify(progress, 1, "Using unchanged transcript cache")
            return result
        except (OSError, ValueError):
            pass
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    process = context.Process(target=_worker, args=(child, media["path"], model, language, str(root), allow_download), name="AutoCut-Speech")
    process.start()
    child.close()
    started = time.monotonic()
    timeout = max(600, media["duration"] * 30) if allow_download else max(180, media["duration"] * 30)
    result = None
    try:
        while process.is_alive() or parent.poll():
            check_cancelled(cancel)
            if time.monotonic() - started > timeout:
                raise MediaError("TRANSCRIPTION_TIMEOUT", "Speech recognition exceeded its time limit; try a smaller model or shorter media.")
            if parent.poll(.1):
                try:
                    event = parent.recv()
                except EOFError:
                    break
                if event["type"] == "progress":
                    notify(progress, event["progress"], event["message"])
                elif event["type"] == "error":
                    code = event.get("error_code") or ("MODEL_NOT_AVAILABLE" if not allow_download else "TRANSCRIPTION_FAILED")
                    raise MediaError(code, f"{event['error_type']}: {event['message']}. Model download is {'allowed' if allow_download else 'disabled; enable it explicitly in model management'}.")
                elif event["type"] == "result":
                    result = event["result"]
        process.join(timeout=3)
        if result is None:
            raise MediaError("TRANSCRIPTION_WORKER_FAILED", f"Speech worker exited without a result (exit {process.exitcode}).")
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
            process.join(timeout=3)
            if process.is_alive():
                process.kill()
                process.join(timeout=3)
    check_cancelled(cancel)
    result.update({"media_id": media["id"], "path": media["path"], "cache_key": key, "cached": False, "algorithm": TRANSCRIPTION_VERSION})
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache_dir, suffix=".tmp", delete=False) as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        temporary = Path(stream.name)
    try:
        os.replace(temporary, cached_path)
    finally:
        temporary.unlink(missing_ok=True)
    notify(progress, 1, "Speech transcription complete")
    return result
