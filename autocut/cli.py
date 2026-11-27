"""Command line entry point for the local AutoCut service."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .service import AutoCutService
from .updates import check_for_update, UpdateError


def _dump(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _wait(service: AutoCutService, task_id: str, interval: float = 0.25) -> dict:
    while True:
        task = service.get_task_status(task_id)
        if task.get("status") in {"completed", "failed", "cancelled", "interrupted"}:
            return task
        time.sleep(interval)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autocut", description="Local-first AutoCut AI video editing")
    parser.add_argument("--home", help="Application data directory")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("system-info")
    sub.add_parser("check-jianying")
    create = sub.add_parser("create-project")
    create.add_argument("name")
    projects = sub.add_parser("list-projects")
    projects.set_defaults(command="list-projects")
    imp = sub.add_parser("import-media")
    imp.add_argument("project_id")
    imp.add_argument("paths", nargs="+")
    analyze = sub.add_parser("analyze-media")
    analyze.add_argument("project_id")
    analyze.add_argument("--media-id")
    analyze.add_argument("paths", nargs="*")
    plan = sub.add_parser("plan")
    plan.add_argument("project_id")
    plan.add_argument("instruction")
    timeline = sub.add_parser("create-timeline")
    timeline.add_argument("project_id")
    timeline.add_argument("instruction")
    validate = sub.add_parser("validate")
    validate.add_argument("project_id")
    export = sub.add_parser("export")
    export.add_argument("project_id")
    export.add_argument("--output")
    export.add_argument("--no-quality-check", action="store_true")
    draft = sub.add_parser("jianying-draft")
    draft.add_argument("project_id")
    draft.add_argument("destination")
    task = sub.add_parser("task")
    task.add_argument("task_id")
    update = sub.add_parser("check-update")
    update.add_argument("--repository")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    service = AutoCutService(args.home)
    try:
        if args.command == "system-info":
            _dump(service.system_info())
        elif args.command == "check-jianying":
            _dump(service.check_jianying())
        elif args.command == "create-project":
            _dump(service.create_project(args.name))
        elif args.command == "list-projects":
            _dump(service.list_projects())
        elif args.command == "import-media":
            _dump(service.import_media(args.project_id, args.paths))
        elif args.command == "analyze-media":
            task = service.analyze_media(args.project_id, args.media_id, args.paths or None)
            _dump(_wait(service, task["id"]))
        elif args.command == "plan":
            _dump(service.generate_edit_plan(args.project_id, args.instruction))
        elif args.command == "create-timeline":
            _dump(service.create_timeline(args.project_id, instruction=args.instruction))
        elif args.command == "validate":
            _dump(service.validate_project(args.project_id))
        elif args.command == "export":
            task = service.export_video(args.project_id, args.output, not args.no_quality_check)
            _dump(_wait(service, task["id"]))
        elif args.command == "jianying-draft":
            task = service.edit_jianying_project(args.project_id, str(Path(args.destination).resolve()))
            _dump(_wait(service, task["id"]))
        elif args.command == "task":
            _dump(service.get_task_status(args.task_id))
        elif args.command == "check-update":
            try:
                _dump(check_for_update(repository=args.repository) if args.repository else service.update_check())
            except UpdateError as exc:
                _dump({"status": "unavailable", "code": exc.code, "message": str(exc), "update_available": False})
        return 0
    except Exception as exc:
        payload = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc),
                   "details": getattr(exc, "details", None)}
        _dump(payload)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
