"""Persistent, cooperative background task queue.

Task payloads contain only JSON-serialisable operation names and arguments.
Handlers live in the service layer and are re-registered on process startup.
"""

from __future__ import annotations

import copy
import json
import threading
import time
import traceback
import uuid
from typing import Any, Callable

from .errors import AutoCutError
from .media import TaskCancelled
from .store import Store


TERMINAL = {"completed", "failed", "cancelled"}


class TaskManager:
    def __init__(self, store: Store, handlers: dict[str, Callable[..., Any]] | None = None):
        self.store = store
        self.handlers = dict(handlers or {})
        self._threads: dict[str, threading.Thread] = {}
        self._controls: dict[str, tuple[threading.Event, threading.Event]] = {}
        self._lock = threading.RLock()
        self._started = False
        self.recover_interrupted()

    def recover_interrupted(self) -> None:
        """Make an abrupt process exit visible and retryable."""
        for task in self.store.list_tasks():
            if task.get("status") == "running":
                self.store.patch_task(task["id"], {
                    "status": "interrupted",
                    "message": "上次进程在任务完成前退出；可使用 retry 恢复。",
                    "updated": time.time(),
                })

    def register(self, name: str, handler: Callable[..., Any]) -> None:
        self.handlers[name] = handler

    def start(self) -> None:
        """Dispatch persisted queued tasks after handlers have been registered."""
        with self._lock:
            if self._started:
                return
            self._started = True
            queued = [task for task in self.store.list_tasks() if task.get("status") == "queued"]
        for task in queued:
            self._start_thread(task)

    def submit(self, operation: str, arguments: dict[str, Any] | None = None, *, project_id: str | None = None, message: str | None = None) -> dict:
        if operation not in self.handlers:
            raise AutoCutError("UNKNOWN_TASK_OPERATION", f"未注册的任务操作：{operation}")
        arguments = arguments or {}
        try:
            json.dumps(arguments, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise AutoCutError("INVALID_TASK_INPUT", "任务参数必须可安全序列化。") from exc
        identifier = str(uuid.uuid4())
        now = time.time()
        task = {
            "id": identifier, "kind": operation, "operation": operation,
            "arguments": copy.deepcopy(arguments), "project_id": project_id,
            "status": "queued", "progress": 0.0, "message": message or "任务已排队",
            "result": None, "error": None, "created": now, "updated": now,
        }
        self.store.put_task(task)
        self._start_thread(task)
        return copy.deepcopy(task)

    def _start_thread(self, task: dict) -> None:
        identifier = task["id"]
        with self._lock:
            existing = self._threads.get(identifier)
            if existing and existing.is_alive():
                return
            cancel = threading.Event()
            pause = threading.Event()
            self._controls[identifier] = (cancel, pause)
            thread = threading.Thread(target=self._run, args=(copy.deepcopy(task), cancel, pause),
                                      name=f"AutoCut-{task.get('kind', 'task')}", daemon=True)
            self._threads[identifier] = thread
        thread.start()

    def _checkpoint(self, identifier: str, cancel: threading.Event, pause: threading.Event) -> None:
        while pause.is_set():
            if cancel.is_set():
                raise TaskCancelled()
            self.store.patch_task(identifier, {"status": "paused", "message": "任务已在安全检查点暂停",
                                               "updated": time.time()})
            time.sleep(.1)
        if cancel.is_set():
            raise TaskCancelled()

    def _progress(self, identifier: str, cancel: threading.Event, pause: threading.Event) -> Callable[[float, str], None]:
        def report(value: float, message: str) -> None:
            self._checkpoint(identifier, cancel, pause)
            self.store.patch_task(identifier, {
                "status": "running", "progress": max(0.0, min(1.0, float(value))),
                "message": str(message)[-2000:], "updated": time.time(),
            })
        return report

    def _run(self, task: dict, cancel: threading.Event, pause: threading.Event) -> None:
        identifier = task["id"]
        try:
            self._checkpoint(identifier, cancel, pause)
            self.store.patch_task(identifier, {"status": "running", "message": "任务开始执行",
                                               "updated": time.time()})
            handler = self.handlers.get(task["operation"])
            if handler is None:
                raise AutoCutError("UNKNOWN_TASK_OPERATION", f"未注册的任务操作：{task['operation']}")
            result = handler(task["arguments"], self._progress(identifier, cancel, pause), cancel)
            self._checkpoint(identifier, cancel, pause)
            self.store.patch_task(identifier, {
                "status": "completed", "progress": 1.0, "message": "任务完成",
                "result": result, "error": None, "updated": time.time(),
            })
        except TaskCancelled:
            self.store.patch_task(identifier, {"status": "cancelled", "message": "任务已取消",
                                               "error": {"code": "CANCELLED", "message": "任务已取消。"},
                                               "updated": time.time()})
        except Exception as exc:
            code = getattr(exc, "code", type(exc).__name__)
            details = getattr(exc, "details", None)
            self.store.patch_task(identifier, {
                "status": "failed", "message": str(exc)[-2000:],
                "error": {"code": code, "message": str(exc)[-2000:], "details": details},
                "traceback": traceback.format_exc()[-8000:], "updated": time.time(),
            })
        finally:
            with self._lock:
                self._controls.pop(identifier, None)

    def get(self, identifier: str) -> dict:
        return self.store.get_task(identifier)

    def list(self) -> list[dict]:
        return self.store.list_tasks()

    def cancel(self, identifier: str) -> dict:
        task = self.store.get_task(identifier)
        if task.get("status") in TERMINAL:
            return task
        with self._lock:
            controls = self._controls.get(identifier)
        if controls:
            controls[0].set()
        if task.get("status") == "queued":
            return self.store.patch_task(identifier, {"status": "cancelled", "message": "任务已取消",
                                                       "updated": time.time()})
        return self.store.patch_task(identifier, {"status": "cancelling", "message": "正在取消任务",
                                                   "updated": time.time()})

    def pause(self, identifier: str) -> dict:
        task = self.store.get_task(identifier)
        if task.get("status") in TERMINAL or task.get("status") == "interrupted":
            raise AutoCutError("TASK_NOT_PAUSABLE", "当前任务状态不能暂停。")
        with self._lock:
            controls = self._controls.get(identifier)
        if not controls:
            raise AutoCutError("TASK_NOT_RUNNING", "任务尚未进入可暂停状态。")
        controls[1].set()
        return self.store.patch_task(identifier, {"status": "paused", "message": "已请求在安全检查点暂停",
                                                   "updated": time.time()})

    def resume(self, identifier: str) -> dict:
        task = self.store.get_task(identifier)
        if task.get("status") != "paused":
            raise AutoCutError("TASK_NOT_RESUMABLE", "只有已暂停任务可以继续。")
        with self._lock:
            controls = self._controls.get(identifier)
        if not controls:
            # A paused task whose worker exited is safely retried from persisted input.
            return self.retry(identifier)
        controls[1].clear()
        return self.store.patch_task(identifier, {"status": "running", "message": "任务已继续",
                                                   "updated": time.time()})

    def retry(self, identifier: str) -> dict:
        task = self.store.get_task(identifier)
        if task.get("status") not in ("failed", "cancelled", "interrupted"):
            raise AutoCutError("TASK_NOT_RETRYABLE", "只有失败、取消或中断任务可以重试。")
        operation = task.get("operation")
        arguments = task.get("arguments", {})
        new_task = self.submit(operation, arguments, project_id=task.get("project_id"),
                               message=f"重试任务：{task.get('message', operation)}")
        self.store.patch_task(identifier, {"status": "retried", "message": "任务已创建新的重试实例",
                                           "retry_task_id": new_task["id"], "updated": time.time()})
        return new_task
