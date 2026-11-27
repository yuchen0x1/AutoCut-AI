"""Native PySide6 workstation for the shared AutoCut service."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import __version__
from .service import AutoCutService


def main() -> int:
    from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal
    from PySide6.QtGui import QAction, QFont
    from PySide6.QtWidgets import (
        QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
        QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
        QStatusBar, QTabWidget, QVBoxLayout, QWidget,
    )

    class ResultSignals(QObject):
        done = Signal(object)

    class Worker(QRunnable):
        def __init__(self, function):
            super().__init__()
            self.function = function
            self.signals = ResultSignals()

        def run(self):
            try:
                self.signals.done.emit((True, self.function()))
            except Exception as exc:
                self.signals.done.emit((False, {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}))

    class MainWindow(QMainWindow):
        def __init__(self):
            super().__init__()
            self.service = AutoCutService()
            self.pool = QThreadPool.globalInstance()
            self.project = None
            self.setWindowTitle(f"AutoCut AI {__version__}")
            self.resize(1440, 900)
            self.setMinimumSize(1100, 700)
            self.setStatusBar(QStatusBar())
            self.setStyleSheet("""
                QWidget { background:#10141b; color:#dce5ef; font-family:'Segoe UI'; }
                QLineEdit, QPlainTextEdit, QListWidget { background:#171e27; border:1px solid #2b3948; padding:8px; }
                QPushButton { background:#1d7a8c; border:0; padding:9px 14px; font-weight:600; }
                QPushButton:hover { background:#2599aa; }
                QTabWidget::pane { border:1px solid #2b3948; }
                QTabBar::tab { padding:10px 18px; background:#151b24; }
                QTabBar::tab:selected { background:#1d7a8c; }
            """)
            self._build()
            QTimer.singleShot(800, self._check_update)

        def _build(self):
            root = QWidget()
            layout = QVBoxLayout(root)
            header = QHBoxLayout()
            title = QLabel("AUTOCUT AI  /  EDITING CONTROL")
            title.setFont(QFont("Segoe UI", 15, QFont.Weight.Bold))
            header.addWidget(title)
            header.addStretch()
            self.project_label = QLabel("未选择项目")
            header.addWidget(self.project_label)
            layout.addLayout(header)
            tabs = QTabWidget()
            tabs.addTab(self._editor_tab(), "AI 剪辑")
            tabs.addTab(self._media_tab(), "素材中心")
            tabs.addTab(self._task_tab(), "任务中心")
            layout.addWidget(tabs)
            self.setCentralWidget(root)

        def _editor_tab(self):
            page = QWidget(); outer = QVBoxLayout(page)
            split = QSplitter(); left = QWidget(); right = QWidget()
            ll = QVBoxLayout(left); rl = QVBoxLayout(right)
            self.instruction = QPlainTextEdit(); self.instruction.setPlaceholderText("描述你想要的成片：时长、平台、节奏、字幕和风格")
            ll.addWidget(QLabel("剪辑指令")); ll.addWidget(self.instruction)
            row = QHBoxLayout()
            for text, slot in (("新建项目", self._create_project), ("生成计划", self._plan), ("生成时间线", self._timeline), ("导出成片", self._export)):
                button = QPushButton(text); button.clicked.connect(slot); row.addWidget(button)
            ll.addLayout(row)
            self.plan_view = QPlainTextEdit(); self.plan_view.setReadOnly(True); ll.addWidget(self.plan_view)
            self.timeline_view = QPlainTextEdit(); self.timeline_view.setReadOnly(True); rl.addWidget(QLabel("时间线与验证")); rl.addWidget(self.timeline_view)
            validate = QPushButton("验证当前项目"); validate.clicked.connect(self._validate); rl.addWidget(validate)
            split.addWidget(left); split.addWidget(right); split.setSizes([760, 520]); outer.addWidget(split)
            return page

        def _media_tab(self):
            page = QWidget(); layout = QVBoxLayout(page)
            self.media_list = QListWidget(); layout.addWidget(self.media_list)
            row = QHBoxLayout(); import_button = QPushButton("导入素材"); import_button.clicked.connect(self._import_media); analyze = QPushButton("分析素材"); analyze.clicked.connect(self._analyze); row.addWidget(import_button); row.addWidget(analyze); row.addStretch(); layout.addLayout(row)
            return page

        def _task_tab(self):
            page = QWidget(); layout = QVBoxLayout(page)
            self.task_view = QPlainTextEdit(); self.task_view.setReadOnly(True); layout.addWidget(self.task_view)
            refresh = QPushButton("刷新任务"); refresh.clicked.connect(self._refresh_tasks); layout.addWidget(refresh)
            return page

        def _run(self, function, callback):
            worker = Worker(function); worker.signals.done.connect(callback); self.pool.start(worker)

        def _handle(self, result):
            ok, value = result
            if not ok: QMessageBox.critical(self, "操作失败", value["code"] + ": " + value["message"]); return None
            return value

        def _create_project(self):
            name = "未命名剪辑"
            self._run(lambda: self.service.create_project(name), self._created)

        def _created(self, result):
            value = self._handle(result)
            if value: self.project = value; self.project_label.setText(value["name"]); self._show(value)

        def _import_media(self):
            if not self.project: self._create_project(); return
            paths, _ = QFileDialog.getOpenFileNames(self, "选择素材", "", "Media (*.mp4 *.mov *.mkv *.avi *.webm *.mp3 *.wav *.m4a *.jpg *.png *.webp)")
            if paths: self._run(lambda: self.service.import_media(self.project["id"], paths), self._imported)

        def _imported(self, result):
            value = self._handle(result)
            if value:
                self.media_list.clear(); [self.media_list.addItem(f'{item["name"]}  {item["duration"]:.2f}s') for item in value]; self._show(value)

        def _analyze(self):
            if self.project: self._run(lambda: self.service.analyze_media(self.project["id"]), self._task_started)

        def _plan(self):
            if self.project: self._run(lambda: self.service.generate_edit_plan(self.project["id"], self.instruction.toPlainText()), lambda r: self._planned(r))

        def _planned(self, result):
            value = self._handle(result)
            if value: self.plan_view.setPlainText(json.dumps(value, ensure_ascii=False, indent=2)); self._show(value)

        def _timeline(self):
            if self.project: self._run(lambda: self.service.create_timeline(self.project["id"], instruction=self.instruction.toPlainText()), self._project_updated)

        def _validate(self):
            if self.project: self._run(lambda: self.service.validate_project(self.project["id"]), lambda r: self._shown_validation(r))

        def _shown_validation(self, result):
            value = self._handle(result)
            if value: self.timeline_view.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))

        def _project_updated(self, result):
            value = self._handle(result)
            if value: self.project = value; self._show(value)

        def _export(self):
            if self.project:
                path, _ = QFileDialog.getSaveFileName(self, "导出成片", "autocut-export.mp4", "MP4 Video (*.mp4)")
                if path: self._run(lambda: self.service.export_video(self.project["id"], path), self._task_started)

        def _task_started(self, result):
            value = self._handle(result)
            if value: self.task_view.setPlainText(json.dumps(value, ensure_ascii=False, indent=2)); QTimer.singleShot(500, self._refresh_tasks)

        def _refresh_tasks(self): self.task_view.setPlainText(json.dumps(self.service.list_tasks(), ensure_ascii=False, indent=2))
        def _show(self, value): self.timeline_view.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
        def _check_update(self):
            self._run(self.service.update_check, self._update_result)
        def _update_result(self, result):
            value = self._handle(result)
            if value and value.get("update_available"): self.statusBar().showMessage(f"发现新版本 {value['version']}：{value.get('release_url', '')}", 10000)

    app = QApplication(sys.argv)
    app.setApplicationName("AutoCut AI")
    window = MainWindow(); window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
