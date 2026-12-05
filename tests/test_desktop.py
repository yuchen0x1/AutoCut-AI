from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
import pytest

from autocut.desktop import AutoCutWindow, DataTable, NAV_ITEMS
from autocut.service import AutoCutService


@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])


def test_native_window_exposes_nine_workspaces_and_real_project_selector(qt_app, tmp_path):
    service = AutoCutService(home=tmp_path / "state")
    first = service.create_project("Interview")
    window = AutoCutWindow(service=service, check_updates=False)
    try:
        assert window.stack.count() == 9
        assert tuple(window.nav_buttons) == tuple(key for key, _title, _icon in NAV_ITEMS)
        assert window.project["id"] == first["id"]

        second = service.create_project("Travel film")
        window._refresh_projects()
        window._select_project(second["id"])
        assert window.project["id"] == second["id"]
    finally:
        window.close()


def test_timeline_split_and_delete_write_revisioned_project(qt_app, tmp_path):
    source = tmp_path / "frame.png"
    image = QImage(160, 90, QImage.Format.Format_RGB32)
    image.fill(0x336699)
    assert image.save(str(source))

    service = AutoCutService(home=tmp_path / "state")
    project = service.create_project("Timeline smoke")
    media = service.import_media(project["id"], [str(source)])[0]
    project = service.get_project(project["id"])
    project["timeline"]["clips"] = [{
        "id": "clip-1", "media_id": media["id"], "start": 0,
        "source_start": 0, "duration": 2, "speed": 1, "volume": 1,
    }]
    project = service.save_project(project)
    window = AutoCutWindow(service=service, check_updates=False)
    try:
        window._set_project(project)
        window.timeline_table.selectRow(0)
        window._split_clip()

        saved = service.get_project(project["id"])
        assert len(saved["timeline"]["clips"]) == 2
        assert saved["timeline"]["clips"][1]["source_start"] == pytest.approx(1)
        assert saved["timeline"]["clips"][1]["start"] == pytest.approx(1)

        window.timeline_table.selectRow(1)
        window._delete_clip()
        final = service.get_project(project["id"])
        assert len(final["timeline"]["clips"]) == 1
        assert final["revision"] > project["revision"]
    finally:
        window.close()


def test_empty_tables_draw_their_own_guidance(qt_app, tmp_path):
    """A header-only grid reads as a broken page; every empty table must explain itself."""
    from PySide6.QtGui import QPainter

    service = AutoCutService(home=tmp_path / "state")
    window = AutoCutWindow(service=service, check_updates=False)
    try:
        window.resize(1200, 820)
        tables = {
            "media": window.media_table,
            "projects": window.projects_table,
            "revisions": window.revisions_table,
            "timeline": window.timeline_table,
            "tasks": window.tasks_table,
        }
        for name, table in tables.items():
            assert isinstance(table, DataTable), name
            assert table.rowCount() == 0, name
            assert table.empty_title, name

        table = tables["media"]
        canvas = QImage(table.viewport().size(), QImage.Format.Format_RGB32)
        canvas.fill(0)
        painter = QPainter(canvas)
        try:
            table.viewport().render(painter, QPoint(0, 0))
        finally:
            painter.end()
        bright = 0
        for y in range(0, canvas.height(), 3):
            for x in range(0, canvas.width(), 3):
                color = canvas.pixelColor(x, y)
                if color.red() > 200 and color.green() > 200 and color.blue() > 200:
                    bright += 1
        assert bright > 20, f"empty-state text was not painted (bright pixels={bright})"
    finally:
        window.close()
