"""Transactional state with project revision history and no media ownership."""

from __future__ import annotations

import copy
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .errors import AutoCutError


def default_home() -> Path:
    value = os.environ.get("AUTOCUT_HOME")
    if value:
        return Path(value).expanduser().resolve()
    return (Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "AutoCutAI").resolve()


def canonical_path(value: str | Path) -> Path:
    path = Path(value).expanduser().resolve()
    if str(path).startswith("\\\\"):
        raise AutoCutError("UNSAFE_PATH", "首版不对网络共享执行工程或导出写入。")
    return path


class Store:
    def __init__(self, home: str | Path | None = None):
        self.home = canonical_path(home or default_home())
        self.home.mkdir(parents=True, exist_ok=True)
        for name in ("cache", "exports", "backups", "models", "logs"):
            (self.home / name).mkdir(exist_ok=True)
        self.db_path = self.home / "state.sqlite3"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS revisions(project_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL, PRIMARY KEY(project_id,revision));
                CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, payload TEXT NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, project_id TEXT, kind TEXT NOT NULL, message TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA busy_timeout=30000")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_project(self, name: str) -> dict:
        name = str(name).strip()
        if not name or len(name) > 150:
            raise AutoCutError("INVALID_NAME", "项目名称必须为 1 到 150 个字符。")
        project = {"id": str(uuid.uuid4()), "name": name, "revision": 0, "created": time.time(), "media": [], "analysis": {}, "timeline": {"width": 1920, "height": 1080, "fps": 30, "clips": [], "subtitles": [], "music": [], "effects": []}, "plan": {}}
        return self.save_project(project, create=True)

    def save_project(self, project: dict, *, create=False) -> dict:
        value = copy.deepcopy(project)
        identifier = str(value.get("id", ""))
        try:
            uuid.UUID(identifier)
        except ValueError as exc:
            raise AutoCutError("INVALID_PROJECT", "项目标识不是有效 UUID。") from exc
        old_revision = int(value.get("revision", 0))
        value["revision"] = old_revision + 1
        value["updated"] = time.time()
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT revision FROM projects WHERE id=?", (identifier,)).fetchone()
            if row and row["revision"] != old_revision:
                raise AutoCutError("REVISION_CONFLICT", "项目已在其他窗口更新，请重新加载后再保存。")
            if not row and not create:
                raise AutoCutError("PROJECT_NOT_FOUND", "项目不存在。")
            db.execute("INSERT OR REPLACE INTO projects VALUES(?,?,?,?,?)", (identifier, value["name"], value["revision"], encoded, value["updated"]))
            db.execute("INSERT INTO revisions VALUES(?,?,?,?)", (identifier, value["revision"], encoded, value["updated"]))
        self.event(identifier, "save", f"保存项目版本 {value['revision']}")
        return value

    def get_project(self, identifier: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM projects WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise AutoCutError("PROJECT_NOT_FOUND", "找不到指定项目。")
        return json.loads(row["payload"])

    def list_projects(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM projects ORDER BY updated DESC").fetchall()
        return [json.loads(r["payload"]) for r in rows]

    def revisions(self, identifier: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT revision,created FROM revisions WHERE project_id=? ORDER BY revision DESC", (identifier,)).fetchall()
        return [dict(r) for r in rows]

    def restore(self, identifier: str, revision: int) -> dict:
        current = self.get_project(identifier)
        with self.connect() as db:
            row = db.execute("SELECT payload FROM revisions WHERE project_id=? AND revision=?", (identifier, revision)).fetchone()
        if not row:
            raise AutoCutError("REVISION_NOT_FOUND", "指定项目版本不存在。")
        value = json.loads(row["payload"])
        value["revision"] = current["revision"]
        return self.save_project(value)

    def event(self, project_id: str | None, kind: str, message: str):
        with self.connect() as db:
            db.execute("INSERT INTO events(created,project_id,kind,message) VALUES(?,?,?,?)", (time.time(), project_id, kind, message[:2000]))

    def events(self, project_id=None, limit=100):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM events WHERE (? IS NULL OR project_id=?) ORDER BY id DESC LIMIT ?", (project_id, project_id, min(500, max(1, limit)))).fetchall()
        return [dict(r) for r in rows]

    def put_task(self, task: dict):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO tasks VALUES(?,?,?)", (task["id"], json.dumps(task, ensure_ascii=False, allow_nan=False), time.time()))

    def get_task(self, identifier: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM tasks WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise AutoCutError("TASK_NOT_FOUND", "任务不存在。")
        return json.loads(row["payload"])

    def patch_task(self, identifier: str, values: dict):
        return self.patch_task_if(identifier, values)

    def patch_task_if(self, identifier: str, values: dict, *, statuses=None, owner=None):
        """Apply a task transition only while its expected state still owns it."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM tasks WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise AutoCutError("TASK_NOT_FOUND", "任务不存在。")
            value = json.loads(row["payload"])
            if statuses is not None and value.get("status") not in statuses:
                return None
            if owner is not None and value.get("owner") != owner:
                return None
            value.update(values)
            value["updated"] = time.time()
            db.execute("UPDATE tasks SET payload=?,updated=? WHERE id=?", (json.dumps(value, ensure_ascii=False, allow_nan=False), value["updated"], identifier))
        return value

    def claim_next_task(self, owner: dict, operations: set[str], *, max_running: int = 1):
        """Atomically claim one task and enforce a store-wide worker limit."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT payload FROM tasks ORDER BY updated ASC").fetchall()
            tasks = [json.loads(row["payload"]) for row in rows]
            active = {"running", "pausing", "paused", "cancelling"}
            if sum(task.get("status") in active for task in tasks) >= max_running:
                return None
            task = next((task for task in tasks if task.get("status") == "queued"
                         and task.get("operation") in operations), None)
            if task is None:
                return None
            task.update(status="running", owner=owner, message="任务开始执行", updated=time.time())
            db.execute("UPDATE tasks SET payload=?,updated=? WHERE id=?",
                       (json.dumps(task, ensure_ascii=False, allow_nan=False), task["updated"], task["id"]))
        return task

    def has_queued_tasks(self, operations: set[str]) -> bool:
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM tasks").fetchall()
        return any(task.get("status") == "queued" and task.get("operation") in operations
                   for task in (json.loads(row["payload"]) for row in rows))

    def put_retry_task(self, identifier: str, task: dict):
        """Create at most one retry when multiple clients retry the same task."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM tasks WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise AutoCutError("TASK_NOT_FOUND", "任务不存在。")
            original = json.loads(row["payload"])
            if original.get("status") not in {"failed", "cancelled", "interrupted"}:
                raise AutoCutError("TASK_NOT_RETRYABLE", "只有失败、取消或中断任务可以重试。")
            original.update(status="retried", message="任务已创建新的重试实例",
                            retry_task_id=task["id"], updated=time.time())
            db.execute("UPDATE tasks SET payload=?,updated=? WHERE id=?",
                       (json.dumps(original, ensure_ascii=False, allow_nan=False), original["updated"], identifier))
            db.execute("INSERT INTO tasks VALUES(?,?,?)",
                       (task["id"], json.dumps(task, ensure_ascii=False, allow_nan=False), task["updated"]))

    def list_tasks(self):
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM tasks ORDER BY updated DESC LIMIT 500").fetchall()
        return [json.loads(r["payload"]) for r in rows]

    def get_settings(self):
        defaults = {"provider": "offline", "endpoint": "http://127.0.0.1:11434/v1", "model": "", "key_env": "AUTOCUT_API_KEY", "asr_model": "tiny", "asr_language": "", "encoder": "auto", "export_dir": str(self.home / "exports"), "download_models": False}
        with self.connect() as db:
            rows = db.execute("SELECT key,payload FROM settings").fetchall()
        defaults.update({r["key"]: json.loads(r["payload"]) for r in rows})
        return defaults

    def save_settings(self, values: dict):
        allowed = self.get_settings()
        unknown = set(values) - set(allowed)
        if unknown:
            raise AutoCutError("INVALID_SETTING", "不支持的设置字段；不要将 API key 放入设置。", sorted(unknown))
        merged = {**allowed, **values}
        if merged["provider"] not in ("offline", "openai-compatible"):
            raise AutoCutError("INVALID_SETTING", "不支持的模型提供器。")
        with self.connect() as db:
            for key, value in values.items():
                db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))
        return self.get_settings()
