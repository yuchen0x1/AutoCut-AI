"""Native PySide6 editing workstation backed by the shared AutoCut service."""

from __future__ import annotations

import copy
import json
import sys
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QRunnable, QThreadPool, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QFontMetrics, QPainter
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QStyle,
)

from . import __version__
from .service import AutoCutService
from .transcription import SUPPORTED_MODELS


NAV_ITEMS = (
    ("ai", "AI 剪辑", QStyle.StandardPixmap.SP_ComputerIcon),
    ("media", "素材中心", QStyle.StandardPixmap.SP_DirOpenIcon),
    ("projects", "剪辑项目", QStyle.StandardPixmap.SP_FileDialogDetailedView),
    ("timeline", "时间线工作区", QStyle.StandardPixmap.SP_MediaPlay),
    ("preview", "视频预览", QStyle.StandardPixmap.SP_MediaVolume),
    ("tasks", "任务中心", QStyle.StandardPixmap.SP_BrowserReload),
    ("plugins", "插件中心", QStyle.StandardPixmap.SP_FileDialogContentsView),
    ("models", "模型管理", QStyle.StandardPixmap.SP_DriveHDIcon),
    ("settings", "系统设置", QStyle.StandardPixmap.SP_FileDialogInfoView),
)

RATIOS = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:3": (1440, 1080),
    "21:9": (2560, 1080),
}

MEDIA_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".mp3", ".wav", ".aac",
    ".m4a", ".flac", ".jpg", ".jpeg", ".png", ".webp",
}


class WorkerSignals(QObject):
    done = Signal(object)
    finished = Signal(str)


class Worker(QRunnable):
    def __init__(self, identifier: str, function):
        super().__init__()
        self.identifier = identifier
        self.function = function
        self.signals = WorkerSignals()

    def run(self):
        try:
            self.signals.done.emit((True, self.function()))
        except Exception as exc:
            self.signals.done.emit((False, {
                "code": getattr(exc, "code", type(exc).__name__),
                "message": str(exc),
                "details": getattr(exc, "details", None),
            }))
        finally:
            self.signals.finished.emit(self.identifier)


class DataTable(QTableWidget):
    """Workspace table that explains itself while it has no rows.

    Empty tables were the first thing a new user saw on five of the nine pages,
    and a header-only grid reads as "broken" rather than "nothing imported yet".
    Drawing the guidance inside the viewport keeps the affordance attached to the
    table it belongs to, so it disappears the moment real data arrives.
    """

    def __init__(self, headers: list[str], empty_title: str = "", empty_hint: str = "") -> None:
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.horizontalHeader().setStretchLastSection(True)
        self.setSortingEnabled(False)
        self.empty_title = empty_title
        self.empty_hint = empty_hint

    def set_empty_state(self, title: str, hint: str = "") -> None:
        self.empty_title = title
        self.empty_hint = hint
        self.viewport().update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().paintEvent(event)
        if self.rowCount() or not self.empty_title:
            return
        painter = QPainter(self.viewport())
        try:
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            viewport = self.viewport().rect()
            width = max(220, min(520, viewport.width() - 80))
            title_font = QFont(self.font())
            title_font.setPointSizeF(min(16.0, self.font().pointSizeF() + 3.0))
            title_font.setWeight(QFont.Weight.DemiBold)
            hint_font = QFont(self.font())
            title_metrics = QFontMetrics(title_font)
            hint_metrics = QFontMetrics(hint_font)
            flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignHCenter)
            title_height = title_metrics.boundingRect(
                QRect(0, 0, width, 4000), flags, self.empty_title).height()
            hint_height = hint_metrics.boundingRect(
                QRect(0, 0, width, 4000), flags, self.empty_hint).height() if self.empty_hint else 0
            gap = 10 if self.empty_hint else 0
            marker = 4
            total = marker + 14 + title_height + gap + hint_height
            top = viewport.top() + max(28, int((viewport.height() - total) * 0.42))
            center = viewport.center().x()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#62beb4"))
            painter.drawRoundedRect(QRect(center - 18, top, 36, marker), marker / 2, marker / 2)
            title_rect = QRect(center - width // 2, top + marker + 14, width, title_height)
            painter.setFont(title_font)
            painter.setPen(QColor("#e7eaed"))
            painter.drawText(title_rect, flags, self.empty_title)
            if self.empty_hint:
                hint_rect = QRect(center - width // 2, title_rect.bottom() + 1 + gap, width, hint_height)
                painter.setFont(hint_font)
                painter.setPen(QColor("#8d959d"))
                painter.drawText(hint_rect, flags, self.empty_hint)
        finally:
            painter.end()


class AutoCutWindow(QMainWindow):
    """Nine connected workspaces; long media jobs use the persistent task queue."""

    def __init__(self, service: AutoCutService | None = None, *, check_updates: bool = True):
        super().__init__()
        if sys.platform == "win32":
            for font_path in (Path("C:/Windows/Fonts/msyh.ttc"), Path("C:/Windows/Fonts/msyhbd.ttc")):
                if font_path.is_file():
                    QFontDatabase.addApplicationFont(str(font_path))
        self.service = service or AutoCutService()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self._workers: dict[str, Worker] = {}
        self.project: dict | None = None
        self._plan: dict | None = None
        self._task_rows: dict[str, int] = {}
        self.setWindowTitle(f"AutoCut AI {__version__}")
        self.resize(1520, 960)
        self.setMinimumSize(1120, 720)
        self.setStatusBar(QStatusBar())
        self.setStyleSheet("""
            QWidget { background: #15191e; color: #e7eaed; font-family: 'Microsoft YaHei UI'; font-size: 10pt; }
            QMainWindow, QStackedWidget { background: #15191e; }
            QLabel#eyebrow { color: #81c8c1; font-size: 9pt; font-weight: 600; }
            QLabel#pageTitle { font-size: 18pt; font-weight: 650; }
            QLabel#muted { color: #a7afb7; }
            QWidget#sidebar { background: #1d2329; border-right: 1px solid #343c43; }
            QWidget#topbar { background: #1d2329; border-bottom: 1px solid #343c43; }
            QToolButton#navButton { text-align: left; background: transparent; color: #b9c0c6; padding: 10px 12px; border: 0; }
            QToolButton#navButton:hover { background: #293239; color: #ffffff; }
            QToolButton#navButton:checked { background: #223c3c; color: #a6e0d9; border-left: 3px solid #62beb4; padding-left: 9px; }
            QPushButton { background: #263139; border: 1px solid #46525a; padding: 8px 12px; min-height: 20px; }
            QPushButton:hover { background: #334149; border-color: #62beb4; }
            QPushButton:pressed { background: #1c3032; }
            QPushButton#primary { background: #167e78; border-color: #25988e; color: #ffffff; font-weight: 600; }
            QPushButton#primary:hover { background: #1c9188; }
            QPushButton#danger { background: #572c2a; border-color: #8d4540; }
            QLineEdit, QPlainTextEdit, QListWidget, QTableWidget, QComboBox, QDoubleSpinBox {
                background: #1b2228; border: 1px solid #39434b; selection-background-color: #276b68;
                padding: 6px; gridline-color: #303940;
            }
            QHeaderView::section { background: #252d33; color: #bac3ca; border: 0; border-right: 1px solid #39434b; padding: 7px; }
            QTableWidget { alternate-background-color: #20272d; }
            QTableWidget::item:selected { background: #285a58; }
            QComboBox QAbstractItemView { background: #20272d; selection-background-color: #276b68; }
            QCheckBox { spacing: 8px; }
            QProgressBar { background: #242c32; border: 1px solid #39434b; text-align: center; min-height: 16px; }
            QProgressBar::chunk { background: #27968d; }
            QSlider::groove:horizontal { height: 4px; background: #39434b; }
            QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: #62beb4; }
            QGroupBox { border: 1px solid #39434b; margin-top: 12px; padding: 12px 8px 8px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #bbc4cb; }
            QSplitter::handle { background: #343c43; }
            QStatusBar { background: #1d2329; color: #bac3ca; }
        """)
        self._build()
        self._refresh_projects()
        self._refresh_tasks()
        self.task_timer = QTimer(self)
        self.task_timer.setInterval(1200)
        self.task_timer.timeout.connect(self._refresh_tasks)
        self.task_timer.start()
        if check_updates:
            QTimer.singleShot(1600, self._check_updates)

    def _page(self, title: str, description: str = "") -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        eyebrow = QLabel("AUTOCUT AI  /  WORKSPACE")
        eyebrow.setObjectName("eyebrow")
        layout.addWidget(eyebrow)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
        if description:
            detail = QLabel(description)
            detail.setObjectName("muted")
            detail.setWordWrap(True)
            layout.addWidget(detail)
        return page, layout

    def _build(self) -> None:
        root = QWidget()
        shell = QVBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        topbar = QWidget()
        topbar.setObjectName("topbar")
        top_layout = QHBoxLayout(topbar)
        top_layout.setContentsMargins(20, 10, 18, 10)
        brand = QLabel("AutoCut AI")
        brand.setFont(QFont("Microsoft YaHei UI", 15, QFont.Weight.Bold))
        top_layout.addWidget(brand)
        version = QLabel(f"v{__version__}")
        version.setObjectName("muted")
        top_layout.addWidget(version)
        top_layout.addSpacing(26)
        self.status_indicator = QLabel("●  本地工作站")
        self.status_indicator.setStyleSheet("color: #83d1a6; font-weight: 600")
        top_layout.addWidget(self.status_indicator)
        top_layout.addStretch()
        top_layout.addWidget(QLabel("当前项目"))
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(220)
        self.project_combo.currentIndexChanged.connect(self._project_changed)
        top_layout.addWidget(self.project_combo)
        self.update_notice = QPushButton()
        self.update_notice.setObjectName("primary")
        self.update_notice.hide()
        self.update_notice.clicked.connect(self._open_release_page)
        top_layout.addWidget(self.update_notice)
        new_project = self._button("新建", self._create_project_dialog, "primary")
        new_project.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon))
        top_layout.addWidget(new_project)
        shell.addWidget(topbar)

        body = QHBoxLayout()
        body.setSpacing(0)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(206)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(10, 18, 10, 14)
        side_layout.setSpacing(3)
        label = QLabel("工作区")
        label.setObjectName("muted")
        label.setContentsMargins(9, 3, 0, 10)
        side_layout.addWidget(label)
        from PySide6.QtWidgets import QButtonGroup

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QToolButton] = {}
        self.stack = QStackedWidget()
        pages = (
            self._ai_page(), self._media_page(), self._projects_page(),
            self._timeline_page(), self._preview_page(), self._tasks_page(),
            self._plugins_page(), self._models_page(), self._settings_page(),
        )
        for index, ((key, title, icon_id), page) in enumerate(zip(NAV_ITEMS, pages, strict=True)):
            button = QToolButton()
            button.setObjectName("navButton")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setText(title)
            button.setIcon(self.style().standardIcon(icon_id))
            button.setCheckable(True)
            button.setMinimumHeight(42)
            button.clicked.connect(lambda checked=False, page_index=index: self.stack.setCurrentIndex(page_index))
            self.nav_group.addButton(button, index)
            self.nav_buttons[key] = button
            side_layout.addWidget(button)
            self.stack.addWidget(page)
        side_layout.addStretch()
        self.task_count_label = QLabel("任务 0")
        self.task_count_label.setObjectName("muted")
        side_layout.addWidget(self.task_count_label)
        body.addWidget(sidebar)
        body.addWidget(self.stack, 1)
        body_widget = QWidget()
        body_widget.setLayout(body)
        shell.addWidget(body_widget, 1)

        footer = QWidget()
        footer.setObjectName("topbar")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(14, 5, 14, 5)
        footer_layout.addWidget(QLabel("后台任务"))
        self.footer_progress = QProgressBar()
        self.footer_progress.setFixedWidth(190)
        self.footer_progress.setRange(0, 100)
        self.footer_progress.setValue(0)
        footer_layout.addWidget(self.footer_progress)
        self.footer_task_label = QLabel("空闲")
        self.footer_task_label.setObjectName("muted")
        footer_layout.addWidget(self.footer_task_label, 1)
        log_toggle = self._button("运行日志", self._toggle_log)
        footer_layout.addWidget(log_toggle)
        shell.addWidget(footer)
        self.setCentralWidget(root)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setMaximumHeight(118)
        self.log_view.hide()
        shell.addWidget(self.log_view)
        self.nav_buttons["ai"].setChecked(True)

    @staticmethod
    def _button(text: str, callback, role: str | None = None) -> QPushButton:
        button = QPushButton(text)
        if role:
            button.setObjectName(role)
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _table(headers: list[str], empty_title: str = "暂无数据", empty_hint: str = "") -> DataTable:
        return DataTable(headers, empty_title, empty_hint)

    def _ai_page(self) -> QWidget:
        page, layout = self._page("AI 剪辑", "用自然语言描述成片目标。计划只依据素材和可验证分析结果生成。")
        split = QSplitter(Qt.Orientation.Horizontal)
        left, right = QWidget(), QWidget()
        left_layout, right_layout = QVBoxLayout(left), QVBoxLayout(right)
        left_layout.setContentsMargins(0, 0, 10, 0)
        right_layout.setContentsMargins(10, 0, 0, 0)
        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        self.target_duration = QLineEdit()
        self.target_duration.setPlaceholderText("自动")
        self.target_duration.setMaximumWidth(150)
        self.ratio_combo = QComboBox()
        self.ratio_combo.addItem("自动画幅", "")
        for ratio in RATIOS:
            self.ratio_combo.addItem(ratio, ratio)
        self.style_combo = QComboBox()
        for name, value in (("自然", "balanced"), ("电影感", "cinematic"), ("短视频", "short-form"),
                            ("纪录片", "documentary"), ("解说", "commentary")):
            self.style_combo.addItem(name, value)
        self.pace_combo = QComboBox()
        for name, value in (("常规", "normal"), ("快节奏", "fast"), ("慢节奏", "slow")):
            self.pace_combo.addItem(name, value)
        # 同一行的下拉框与单行输入必须等高，否则「目标秒数」会比旁边的组合框矮一截
        for control in (self.target_duration, self.ratio_combo, self.style_combo, self.pace_combo):
            control.setFixedHeight(32)
        form.addWidget(QLabel("目标秒数"), 0, 0)
        form.addWidget(self.target_duration, 0, 1)
        form.addWidget(QLabel("画面比例"), 0, 2)
        form.addWidget(self.ratio_combo, 0, 3)
        form.addWidget(QLabel("风格"), 1, 0)
        form.addWidget(self.style_combo, 1, 1)
        form.addWidget(QLabel("节奏"), 1, 2)
        form.addWidget(self.pace_combo, 1, 3)
        left_layout.addLayout(form)
        left_layout.addWidget(QLabel("剪辑要求"))
        self.instruction = QPlainTextEdit()
        self.instruction.setPlaceholderText("例如：把采访剪成 90 秒的横屏电影感短片，保留重要对话并生成字幕。")
        left_layout.addWidget(self.instruction, 1)
        actions = QHBoxLayout()
        actions.addWidget(self._button("生成剪辑计划", self._generate_plan, "primary"))
        actions.addWidget(self._button("应用到时间线", self._apply_plan))
        actions.addWidget(self._button("字幕识别与添加", self._add_transcribed_subtitles))
        left_layout.addLayout(actions)
        right_layout.addWidget(QLabel("计划预览"))
        self.plan_summary = QLabel("尚未生成计划")
        self.plan_summary.setWordWrap(True)
        right_layout.addWidget(self.plan_summary)
        self.plan_view = QPlainTextEdit()
        self.plan_view.setReadOnly(True)
        right_layout.addWidget(self.plan_view, 1)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([760, 570])
        layout.addWidget(split, 1)
        return page

    def _media_page(self) -> QWidget:
        page, layout = self._page("素材中心", "扫描媒体元数据，使用 FFmpeg 生成场景、黑屏和静音证据。原始素材保持只读。")
        self.media_table = self._table(
            ["名称", "类型", "时长", "画面", "音轨", "路径"],
            "还没有导入素材",
            "点「添加文件」导入视频、音频或图片，或用「扫描文件夹」整目录导入。原始文件只读，不会被移动或改写。",
        )
        self.media_table.setColumnWidth(0, 220)
        self.media_table.setColumnWidth(5, 460)
        self.media_table.cellDoubleClicked.connect(self._play_selected_media)
        layout.addWidget(self.media_table, 1)
        actions = QHBoxLayout()
        for text, slot, role in (
            ("添加文件", self._import_files, None),
            ("扫描文件夹", self._import_folder, None),
            ("分析全部素材", self._analyze_media, "primary"),
            ("分析并识别语音", self._analyze_with_transcription, None),
            ("播放所选", self._play_selected_media, None),
        ):
            actions.addWidget(self._button(text, slot, role))
        actions.addStretch()
        layout.addLayout(actions)
        return page

    def _projects_page(self) -> QWidget:
        page, layout = self._page("剪辑项目", "管理独立项目和版本历史；切换项目不会修改其他项目素材。")
        split = QSplitter(Qt.Orientation.Horizontal)
        left, right = QWidget(), QWidget()
        left_layout, right_layout = QVBoxLayout(left), QVBoxLayout(right)
        left_layout.setContentsMargins(0, 0, 8, 0)
        right_layout.setContentsMargins(8, 0, 0, 0)
        self.projects_table = self._table(
            ["项目名称", "素材", "片段", "版本", "更新时间"],
            "还没有项目",
            "点「新建项目」开始，或在「AI 剪辑」页描述成片目标后生成计划。每个项目独立保存素材、时间线与版本历史。",
        )
        self.projects_table.setColumnWidth(0, 230)
        self.projects_table.cellDoubleClicked.connect(lambda row, _column: self._open_project_row(row))
        left_layout.addWidget(self.projects_table, 1)
        row = QHBoxLayout()
        row.addWidget(self._button("刷新项目", self._refresh_projects))
        row.addWidget(self._button("新建项目", self._create_project_dialog, "primary"))
        row.addWidget(self._button("打开选中", self._open_selected_project))
        left_layout.addLayout(row)
        right_layout.addWidget(QLabel("版本历史"))
        self.revisions_table = self._table(
            ["版本", "时间"],
            "暂无版本记录",
            "生成计划、保存时间线或应用画幅之后，每一次修订都会记在这里，可随时恢复。",
        )
        right_layout.addWidget(self.revisions_table, 1)
        right_layout.addWidget(self._button("恢复所选版本", self._restore_revision))
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([800, 410])
        layout.addWidget(split, 1)
        return page

    def _timeline_page(self) -> QWidget:
        page, layout = self._page("时间线工作区", "编辑主视频轨片段顺序、源区间与速度；字幕和音频轨仍保留独立绝对时间。")
        top = QHBoxLayout()
        self.timeline_ratio = QComboBox()
        for ratio, (width, height) in RATIOS.items():
            self.timeline_ratio.addItem(ratio, (width, height))
        top.addWidget(QLabel("输出比例"))
        top.addWidget(self.timeline_ratio)
        top.addWidget(self._button("应用画幅", self._apply_ratio))
        top.addSpacing(20)
        top.addWidget(self._button("验证时间线", self._validate_project, "primary"))
        top.addWidget(self._button("生成剪映草稿", self._generate_jianying_draft))
        top.addStretch()
        layout.addLayout(top)
        self.timeline_table = self._table(
            ["#", "素材", "开始", "源起点", "源时长", "速度", "音量"],
            "时间线还是空的",
            "在「AI 剪辑」生成计划后点「应用到时间线」，或用下方按钮逐段添加片段。",
        )
        for column, width in enumerate((48, 280, 100, 110, 110, 95, 95)):
            self.timeline_table.setColumnWidth(column, width)
        self.timeline_table.currentCellChanged.connect(self._timeline_selection_changed)
        layout.addWidget(self.timeline_table, 1)
        edit = QHBoxLayout()
        self.clip_source_start = self._spin(0, 999999, 3)
        self.clip_duration = self._spin(.04, 999999, 3)
        self.clip_speed = self._spin(.25, 4, 2)
        self.clip_speed.setSingleStep(.1)
        for text, control in (("源起点", self.clip_source_start), ("源时长", self.clip_duration), ("速度", self.clip_speed)):
            edit.addWidget(QLabel(text))
            edit.addWidget(control)
        edit.addWidget(self._button("更新片段", self._update_clip, "primary"))
        edit.addWidget(self._button("删除片段", self._delete_clip, "danger"))
        edit.addWidget(self._button("从中点拆分", self._split_clip))
        edit.addWidget(self._button("上移", lambda: self._move_clip(-1)))
        edit.addWidget(self._button("下移", lambda: self._move_clip(1)))
        layout.addLayout(edit)
        track_info = QLabel("主视频轨：片段连续排列　·　字幕与配乐：独立覆盖轨")
        track_info.setObjectName("muted")
        layout.addWidget(track_info)
        return page

    @staticmethod
    def _spin(minimum: float, maximum: float, decimals: int) -> QDoubleSpinBox:
        control = QDoubleSpinBox()
        control.setRange(minimum, maximum)
        control.setDecimals(decimals)
        control.setKeyboardTracking(False)
        control.setFixedWidth(106)
        return control

    def _preview_page(self) -> QWidget:
        page, layout = self._page("视频预览", "播放本地素材或已生成的预览成片。无法解码时会显示播放器错误，而不会静默通过。")
        self.video_widget = QVideoWidget()
        self.video_widget.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.video_widget.setMinimumHeight(300)
        self.video_widget.setStyleSheet("background: #090b0d")
        layout.addWidget(self.video_widget, 1)
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.video_widget)
        self.player.errorOccurred.connect(lambda _error, message: self._log(f"播放器错误：{message}"))
        controls = QHBoxLayout()
        self._icon_button("播放", QStyle.StandardPixmap.SP_MediaPlay, self.player.play, controls)
        self._icon_button("暂停", QStyle.StandardPixmap.SP_MediaPause, self.player.pause, controls)
        self._icon_button("停止", QStyle.StandardPixmap.SP_MediaStop, self.player.stop, controls)
        self.preview_position = QSlider(Qt.Orientation.Horizontal)
        self.preview_position.setRange(0, 0)
        self.preview_position.sliderMoved.connect(self.player.setPosition)
        self.player.positionChanged.connect(self.preview_position.setValue)
        self.player.durationChanged.connect(lambda value: self.preview_position.setRange(0, value))
        controls.addWidget(self.preview_position, 1)
        controls.addWidget(QLabel("音量"))
        self.preview_volume = QSlider(Qt.Orientation.Horizontal)
        self.preview_volume.setRange(0, 100)
        self.preview_volume.setValue(80)
        self.preview_volume.setFixedWidth(110)
        self.preview_volume.valueChanged.connect(lambda value: self.audio_output.setVolume(value / 100))
        controls.addWidget(self.preview_volume)
        controls.addWidget(self._button("打开文件", self._open_preview_file))
        controls.addWidget(self._button("生成项目预览", self._render_preview, "primary"))
        layout.addLayout(controls)
        self.preview_label = QLabel("未载入视频")
        self.preview_label.setObjectName("muted")
        layout.addWidget(self.preview_label)
        return page

    def _icon_button(self, text: str, icon: QStyle.StandardPixmap, callback, layout: QHBoxLayout) -> None:
        button = QPushButton(text)
        button.setIcon(self.style().standardIcon(icon))
        button.clicked.connect(callback)
        layout.addWidget(button)

    def _tasks_page(self) -> QWidget:
        page, layout = self._page("任务中心", "查看持久化后台任务进度，并在任务支持的安全检查点暂停或取消。")
        self.tasks_table = self._table(
            ["任务", "操作", "项目", "状态", "进度", "消息"],
            "暂无后台任务",
            "素材分析、字幕识别和渲染导出启动后会显示在这里，可暂停、继续、取消或重试，退出软件也不会丢失。",
        )
        self.tasks_table.setColumnWidth(0, 245)
        self.tasks_table.setColumnWidth(5, 420)
        layout.addWidget(self.tasks_table, 1)
        row = QHBoxLayout()
        row.addWidget(self._button("刷新", self._refresh_tasks))
        row.addWidget(self._button("暂停", lambda: self._task_action("pause")))
        row.addWidget(self._button("继续", lambda: self._task_action("resume"), "primary"))
        row.addWidget(self._button("取消", lambda: self._task_action("cancel"), "danger"))
        row.addWidget(self._button("重试", lambda: self._task_action("retry")))
        row.addStretch()
        layout.addLayout(row)
        return page

    def _plugins_page(self) -> QWidget:
        page, layout = self._page("插件中心", "查看仓库内的数据型剪辑策略及其能力边界；插件策略不会执行第三方代码。")
        self.plugin_list = QListWidget()
        self.plugin_detail = QPlainTextEdit()
        self.plugin_detail.setReadOnly(True)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.plugin_list)
        split.addWidget(self.plugin_detail)
        split.setSizes([330, 760])
        layout.addWidget(split, 1)
        self.plugin_list.currentRowChanged.connect(self._show_plugin)
        self._load_plugins()
        return page

    def _models_page(self) -> QWidget:
        page, layout = self._page("模型管理", "配置本地规则、OpenAI-compatible 规划器和可选 faster-whisper。模型只在用户启用下载后联网获取。")
        split = QSplitter(Qt.Orientation.Horizontal)
        settings_panel, models_panel = QWidget(), QWidget()
        settings_layout, models_layout = QVBoxLayout(settings_panel), QVBoxLayout(models_panel)
        settings_layout.setContentsMargins(0, 0, 10, 0)
        models_layout.setContentsMargins(10, 0, 0, 0)
        form = QFormLayout()
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("本地离线规则", "offline")
        self.provider_combo.addItem("OpenAI-compatible", "openai-compatible")
        self.model_name = QLineEdit()
        self.model_endpoint = QLineEdit()
        self.model_key_env = QLineEdit()
        self.model_key_env.setPlaceholderText("仅填写环境变量名，不填密钥")
        self.asr_model_combo = QComboBox()
        self.asr_model_combo.addItems(sorted(SUPPORTED_MODELS))
        self.asr_language = QLineEdit()
        self.asr_language.setPlaceholderText("自动识别")
        self.allow_model_download = QCheckBox("允许首次语音识别时下载模型")
        form.addRow("规划器", self.provider_combo)
        form.addRow("模型名称", self.model_name)
        form.addRow("兼容接口地址", self.model_endpoint)
        form.addRow("密钥环境变量", self.model_key_env)
        form.addRow("语音识别模型", self.asr_model_combo)
        form.addRow("语言代码", self.asr_language)
        form.addRow("下载权限", self.allow_model_download)
        settings_layout.addLayout(form)
        save_row = QHBoxLayout()
        save_row.addWidget(self._button("保存模型设置", self._save_model_settings, "primary"))
        save_row.addWidget(self._button("识别所选素材", self._transcribe_selected))
        settings_layout.addLayout(save_row)
        model_note = QLabel("网络模型调用只发送结构化素材摘要；密钥由环境变量提供。语音模型下载可能使用较多磁盘和带宽。")
        model_note.setObjectName("muted")
        model_note.setWordWrap(True)
        settings_layout.addWidget(model_note)
        settings_layout.addStretch()
        models_layout.addWidget(QLabel("本地模型目录"))
        self.model_files = QListWidget()
        models_layout.addWidget(self.model_files, 1)
        self._refresh_model_files()
        split.addWidget(settings_panel)
        split.addWidget(models_panel)
        split.setSizes([650, 420])
        layout.addWidget(split, 1)
        self._load_model_settings()
        return page

    def _settings_page(self) -> QWidget:
        page, layout = self._page("系统设置", "诊断本机依赖、剪映状态、数据目录和最近操作。")
        actions = QHBoxLayout()
        for text, slot in (
            ("刷新系统诊断", self._refresh_system_info),
            ("检测剪映", self._refresh_jianying),
            ("打开数据目录", lambda: self._open_directory(self.service.store.home)),
            ("打开导出目录", lambda: self._open_directory(self.service.store.home / "exports")),
            ("检查更新", self._check_updates),
        ):
            actions.addWidget(self._button(text, slot))
        actions.addStretch()
        layout.addLayout(actions)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.system_info_view = QPlainTextEdit()
        self.system_info_view.setReadOnly(True)
        self.events_view = QPlainTextEdit()
        self.events_view.setReadOnly(True)
        split.addWidget(self.system_info_view)
        split.addWidget(self.events_view)
        split.setSizes([650, 550])
        layout.addWidget(split, 1)
        self._refresh_system_info()
        self._refresh_events()
        return page

    def _log(self, message: str) -> None:
        self.log_view.appendPlainText(message)
        self.statusBar().showMessage(message, 7000)

    def _toggle_log(self) -> None:
        self.log_view.setVisible(not self.log_view.isVisible())

    def _run(self, function, callback, *, label: str = "正在处理") -> None:
        identifier = str(uuid.uuid4())
        worker = Worker(identifier, function)
        worker.signals.done.connect(lambda result: self._worker_result(result, callback))
        worker.signals.finished.connect(self._worker_finished)
        self._workers[identifier] = worker
        self.status_indicator.setText("●  正在处理")
        self.status_indicator.setStyleSheet("color: #f0c36b; font-weight: 600")
        self.statusBar().showMessage(label)
        self.pool.start(worker)

    def _worker_result(self, result, callback) -> None:
        ok, value = result
        if not ok:
            self.status_indicator.setText("●  需要处理")
            self.status_indicator.setStyleSheet("color: #e29a85; font-weight: 600")
            self._log(f"{value.get('code', 'ERROR')}: {value.get('message', '')}")
            QMessageBox.critical(self, "操作失败", f"{value.get('code', 'ERROR')}: {value.get('message', '')}")
            return
        self.status_indicator.setText("●  本地工作站")
        self.status_indicator.setStyleSheet("color: #83d1a6; font-weight: 600")
        self._log("操作已完成。")
        callback(value)

    def _worker_finished(self, identifier: str) -> None:
        self._workers.pop(identifier, None)

    def _refresh_projects(self) -> None:
        selected = self.project.get("id") if self.project else self.project_combo.currentData()
        projects = self.service.list_projects()
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        for project in projects:
            self.project_combo.addItem(f"{project['name']}  ·  v{project['revision']}", project["id"])
        index = self.project_combo.findData(selected) if selected else -1
        self.project_combo.setCurrentIndex(index if index >= 0 else (-1 if not projects else 0))
        self.project_combo.blockSignals(False)
        if self.project_combo.currentIndex() >= 0:
            self._set_project(self.service.get_project(self.project_combo.currentData()))
        else:
            self.project = None
            self._set_project_label("未选择项目")
        self._refresh_projects_table()
        self._refresh_media()
        self._refresh_timeline()
        self._refresh_revisions()

    def _set_project_label(self, name: str) -> None:
        if hasattr(self, "project_combo") and self.project_combo.currentIndex() < 0:
            self.statusBar().showMessage(name)

    def _project_changed(self, index: int) -> None:
        if index < 0:
            return
        project_id = self.project_combo.itemData(index)
        if project_id:
            try:
                self._set_project(self.service.get_project(project_id))
            except Exception as exc:
                self._log(str(exc))

    def _set_project(self, project: dict) -> None:
        self.project = project
        self._plan = None
        if hasattr(self, "project_combo") and self.project_combo.currentData() != project["id"]:
            index = self.project_combo.findData(project["id"])
            if index >= 0:
                self.project_combo.blockSignals(True)
                self.project_combo.setCurrentIndex(index)
                self.project_combo.blockSignals(False)
        self._refresh_projects_table()
        self._refresh_media()
        self._refresh_timeline()
        self._refresh_revisions()
        self._load_model_settings()

    def _create_project_dialog(self) -> None:
        name, accepted = QInputDialog.getText(self, "新建剪辑项目", "项目名称")
        if not accepted:
            return
        try:
            project = self.service.create_project(name)
            self._refresh_projects()
            self._select_project(project["id"])
            self._log(f"已创建项目：{project['name']}")
        except Exception as exc:
            self._log(str(exc))
            QMessageBox.critical(self, "创建项目失败", str(exc))

    def _select_project(self, project_id: str) -> None:
        index = self.project_combo.findData(project_id)
        if index >= 0:
            self.project_combo.setCurrentIndex(index)

    def _refresh_projects_table(self) -> None:
        if not hasattr(self, "projects_table"):
            return
        projects = self.service.list_projects()
        self.projects_table.setRowCount(0)
        for project in projects:
            row = self.projects_table.rowCount()
            self.projects_table.insertRow(row)
            clips = project.get("timeline", {}).get("clips", [])
            values = [project["name"], str(len(project.get("media", []))), str(len(clips)),
                      str(project.get("revision", 0)), self._format_time(project.get("updated"))]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, project["id"])
                self.projects_table.setItem(row, column, cell)

    def _open_project_row(self, row: int) -> None:
        cell = self.projects_table.item(row, 0)
        if cell:
            self._select_project(cell.data(Qt.ItemDataRole.UserRole))

    def _open_selected_project(self) -> None:
        row = self.projects_table.currentRow()
        if row >= 0:
            self._open_project_row(row)
            self.stack.setCurrentIndex(0)
            self.nav_buttons["ai"].setChecked(True)

    def _refresh_revisions(self) -> None:
        if not hasattr(self, "revisions_table"):
            return
        self.revisions_table.setRowCount(0)
        if not self.project:
            return
        for revision in self.service.store.revisions(self.project["id"]):
            row = self.revisions_table.rowCount()
            self.revisions_table.insertRow(row)
            number = QTableWidgetItem(str(revision["revision"]))
            number.setData(Qt.ItemDataRole.UserRole, revision["revision"])
            self.revisions_table.setItem(row, 0, number)
            self.revisions_table.setItem(row, 1, QTableWidgetItem(self._format_time(revision["created"])))

    def _restore_revision(self) -> None:
        if not self.project or self.revisions_table.currentRow() < 0:
            return self._log("请先选择项目版本。")
        revision = self.revisions_table.item(self.revisions_table.currentRow(), 0).data(Qt.ItemDataRole.UserRole)
        try:
            self._set_project(self.service.restore_project(self.project["id"], revision))
            self._refresh_projects()
            self._log(f"已恢复版本 {revision}，并生成新的历史版本。")
        except Exception as exc:
            self._log(str(exc))
            QMessageBox.critical(self, "恢复失败", str(exc))

    @staticmethod
    def _format_time(value) -> str:
        if value is None:
            return ""
        from datetime import datetime

        return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M")

    def _refresh_media(self) -> None:
        if not hasattr(self, "media_table"):
            return
        self.media_table.setRowCount(0)
        if not self.project:
            return
        for media in self.project.get("media", []):
            row = self.media_table.rowCount()
            self.media_table.insertRow(row)
            stream = "有" if media.get("has_audio") else "无"
            values = [media.get("name", ""), media.get("kind", ""),
                      f"{float(media.get('duration') or 0):.2f}s", self._resolution(media), stream,
                      media.get("path", "")]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, media.get("id"))
                self.media_table.setItem(row, column, cell)

    @staticmethod
    def _resolution(media: dict) -> str:
        if media.get("width") and media.get("height"):
            return f"{media['width']} × {media['height']}"
        return "—"

    def _import_files(self) -> None:
        if not self.project:
            return self._log("请先创建或选择一个剪辑项目。")
        paths, _ = QFileDialog.getOpenFileNames(
            self, "添加素材", "",
            "媒体 (*.mp4 *.mov *.mkv *.avi *.webm *.mp3 *.wav *.aac *.m4a *.flac *.jpg *.jpeg *.png *.webp)",
        )
        self._import_paths(paths)

    def _import_folder(self) -> None:
        if not self.project:
            return self._log("请先创建或选择一个剪辑项目。")
        folder = QFileDialog.getExistingDirectory(self, "扫描素材文件夹")
        if folder:
            paths = [str(path) for path in Path(folder).rglob("*") if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS]
            self._import_paths(paths)

    def _import_paths(self, paths: list[str]) -> None:
        if not paths or not self.project:
            return
        project_id = self.project["id"]
        self._run(lambda: self.service.import_media(project_id, paths), self._media_imported, label="正在读取媒体元数据")

    def _media_imported(self, _result) -> None:
        self._reload_current_project()
        self._log("素材索引已更新。")

    def _analyze_media(self) -> None:
        if not self.project:
            return self._log("请先选择剪辑项目。")
        self._submit_task(self.service.analyze_media(self.project["id"]), "素材分析")

    def _analyze_with_transcription(self) -> None:
        if not self.project:
            return self._log("请先选择剪辑项目。")
        selected = self._selected_media_id()
        self._submit_task(self.service.analyze_video(self.project["id"], selected, transcribe=True), "素材与语音分析")

    def _selected_media_id(self) -> str | None:
        row = self.media_table.currentRow() if hasattr(self, "media_table") else -1
        if row < 0 or self.media_table.item(row, 0) is None:
            return None
        return self.media_table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def _play_selected_media(self, *_args) -> None:
        row = self.media_table.currentRow()
        if row < 0:
            return self._log("请先选择一项素材。")
        path = self.media_table.item(row, 5).text()
        self._load_video(path)
        self.stack.setCurrentIndex(4)
        self.nav_buttons["preview"].setChecked(True)

    def _generate_plan(self) -> None:
        if not self.project:
            return self._log("请先创建或选择项目，再添加素材。")
        instruction = self.instruction.toPlainText().strip()
        options = {
            "ratio": self.ratio_combo.currentData() or None,
            "style": self.style_combo.currentData(),
            "pace": self.pace_combo.currentData(),
        }
        duration = self.target_duration.text().strip()
        if duration:
            try:
                options["target_duration"] = float(duration)
            except ValueError:
                QMessageBox.warning(self, "目标时长无效", "目标秒数必须是数字。")
                return
        project_id = self.project["id"]
        self._run(lambda: self.service.generate_edit_plan(project_id, instruction, options),
                  self._plan_ready, label="正在制定剪辑计划")

    def _plan_ready(self, plan: dict) -> None:
        self._plan = plan
        self.plan_summary.setText(plan.get("summary", "计划已生成"))
        self.plan_view.setPlainText(json.dumps(plan, ensure_ascii=False, indent=2))
        self._log(f"计划模式：{plan.get('mode', 'unknown')}；{len(plan.get('timeline', {}).get('clips', []))} 个片段。")

    def _apply_plan(self) -> None:
        if not self.project or not self._plan:
            return self._log("请先生成剪辑计划。")
        try:
            value = self.service.create_timeline(self.project["id"], plan=self._plan)
            self._set_project(value)
            self._refresh_projects()
            self._log("剪辑计划已写入新项目版本。")
        except Exception as exc:
            QMessageBox.critical(self, "时间线生成失败", str(exc))
            self._log(str(exc))

    def _add_transcribed_subtitles(self) -> None:
        if not self.project:
            return self._log("请先选择项目。")
        self._submit_task(self.service.add_subtitles(self.project["id"], transcribe=True), "语音字幕")

    def _refresh_timeline(self) -> None:
        if not hasattr(self, "timeline_table"):
            return
        self.timeline_table.setRowCount(0)
        if not self.project:
            return
        by_id = {item["id"]: item for item in self.project.get("media", [])}
        clips = self.project.get("timeline", {}).get("clips", [])
        for index, clip in enumerate(clips):
            row = self.timeline_table.rowCount()
            self.timeline_table.insertRow(row)
            media = by_id.get(clip.get("media_id"), {})
            values = [str(index + 1), media.get("name", clip.get("media_id", "?")),
                      f"{float(clip.get('start', 0)):.3f}", f"{float(clip.get('source_start', 0)):.3f}",
                      f"{float(clip.get('duration', 0)):.3f}", f"{float(clip.get('speed', 1)):.2f}×",
                      f"{float(clip.get('volume', 1)):.2f}"]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, clip.get("id"))
                self.timeline_table.setItem(row, column, cell)

    def _timeline_selection_changed(self, row: int, _column: int, _old_row: int, _old_column: int) -> None:
        if not self.project or row < 0 or row >= len(self.project.get("timeline", {}).get("clips", [])):
            return
        clip = self.project["timeline"]["clips"][row]
        self.clip_source_start.setValue(float(clip.get("source_start", 0)))
        self.clip_duration.setValue(float(clip.get("duration", .04)))
        self.clip_speed.setValue(float(clip.get("speed", 1)))

    def _selected_clip_index(self) -> int:
        return self.timeline_table.currentRow()

    @staticmethod
    def _reflow_clips(clips: list[dict]) -> None:
        cursor = 0.0
        for clip in clips:
            clip["start"] = round(cursor, 6)
            cursor += float(clip["duration"]) / float(clip.get("speed", 1))

    def _save_timeline_edit(self, operation: str) -> None:
        if not self.project:
            return self._log("请先选择项目。")
        try:
            project = self.service.get_project(self.project["id"])
            self._reflow_clips(project.get("timeline", {}).get("clips", []))
            from .render import validate_project

            validation = validate_project(project)
            if not validation["valid"]:
                raise ValueError("\n".join(issue["message"] for issue in validation["issues"]))
            saved = self.service.save_project(project)
            self._set_project(saved)
            self._refresh_projects()
            self._log(operation)
        except Exception as exc:
            QMessageBox.critical(self, "时间线修改失败", str(exc))
            self._log(str(exc))

    def _update_clip(self) -> None:
        row = self._selected_clip_index()
        if not self.project or row < 0:
            return self._log("请先选择一个片段。")
        project = self.service.get_project(self.project["id"])
        clip = project["timeline"]["clips"][row]
        clip["source_start"] = self.clip_source_start.value()
        clip["duration"] = self.clip_duration.value()
        clip["speed"] = self.clip_speed.value()
        self._reflow_clips(project["timeline"]["clips"])
        try:
            from .render import validate_project

            validation = validate_project(project)
            if not validation["valid"]:
                raise ValueError("\n".join(issue["message"] for issue in validation["issues"]))
            saved = self.service.save_project(project)
            self._set_project(saved)
            self._refresh_projects()
            self._log("片段区间与速度已更新。")
        except Exception as exc:
            QMessageBox.critical(self, "片段更新失败", str(exc))

    def _delete_clip(self) -> None:
        row = self._selected_clip_index()
        if not self.project or row < 0:
            return self._log("请先选择一个片段。")
        project = self.service.get_project(self.project["id"])
        project["timeline"]["clips"].pop(row)
        self._reflow_clips(project["timeline"]["clips"])
        try:
            saved = self.service.save_project(project)
            self._set_project(saved)
            self._refresh_projects()
            self._log("主视频轨片段已删除并重新排布；字幕和配乐仍使用原绝对时间。")
        except Exception as exc:
            QMessageBox.critical(self, "删除片段失败", str(exc))

    def _split_clip(self) -> None:
        row = self._selected_clip_index()
        if not self.project or row < 0:
            return self._log("请先选择一个片段。")
        project = self.service.get_project(self.project["id"])
        clips = project["timeline"]["clips"]
        clip = clips[row]
        half = float(clip["duration"]) / 2
        if half < .04:
            return self._log("片段太短，无法拆分。")
        second = copy.deepcopy(clip)
        second.update(id=str(uuid.uuid4()), source_start=float(clip.get("source_start", 0)) + half,
                      duration=float(clip["duration"]) - half)
        clip["duration"] = half
        for key in ("fade_out",):
            clip.pop(key, None)
        for key in ("fade_in",):
            second.pop(key, None)
        clips.insert(row + 1, second)
        self._reflow_clips(clips)
        try:
            saved = self.service.save_project(project)
            self._set_project(saved)
            self.timeline_table.selectRow(row + 1)
            self._refresh_projects()
            self._log("片段已从源素材中点拆分。")
        except Exception as exc:
            QMessageBox.critical(self, "拆分片段失败", str(exc))

    def _move_clip(self, offset: int) -> None:
        row = self._selected_clip_index()
        if not self.project or row < 0:
            return self._log("请先选择一个片段。")
        clips = self.service.get_project(self.project["id"])["timeline"]["clips"]
        destination = row + offset
        if not 0 <= destination < len(clips):
            return
        clips[row], clips[destination] = clips[destination], clips[row]
        project = self.service.get_project(self.project["id"])
        project["timeline"]["clips"] = clips
        self._reflow_clips(clips)
        try:
            saved = self.service.save_project(project)
            self._set_project(saved)
            self.timeline_table.selectRow(destination)
            self._refresh_projects()
            self._log("主视频轨片段顺序已更新。字幕和配乐仍使用原绝对时间。")
        except Exception as exc:
            QMessageBox.critical(self, "片段重排失败", str(exc))

    def _apply_ratio(self) -> None:
        if not self.project:
            return self._log("请先选择项目。")
        width, height = self.timeline_ratio.currentData()
        try:
            self._set_project(self.service.reframe_video(self.project["id"], width, height, mode="fit"))
            self._refresh_projects()
            self._log(f"时间线画幅已设为 {width} × {height}（等比适配，不含主体跟踪）。")
        except Exception as exc:
            QMessageBox.critical(self, "画幅设置失败", str(exc))

    def _validate_project(self) -> None:
        if not self.project:
            return self._log("请先选择项目。")
        self._run(lambda: self.service.validate_project(self.project["id"]), self._validation_ready,
                  label="正在检查项目")

    def _validation_ready(self, result: dict) -> None:
        issues = result.get("issues", [])
        self._log("时间线验证通过。" if result.get("valid") else f"时间线发现 {len(issues)} 个问题。")
        QMessageBox.information(self, "时间线验证", json.dumps(result, ensure_ascii=False, indent=2))

    def _generate_jianying_draft(self) -> None:
        if not self.project:
            return self._log("请先选择项目。")
        destination = QFileDialog.getExistingDirectory(self, "选择新的独立草稿目录")
        if not destination:
            return
        target = str(Path(destination) / f"AutoCut-{self.project['id'][:8]}")
        self._submit_task(self.service.edit_jianying_project(self.project["id"], target), "生成独立剪映草稿")

    def _open_preview_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "打开本地视频", "", "Video (*.mp4 *.mov *.mkv *.avi *.webm)")
        if path:
            self._load_video(path)

    def _load_video(self, path: str | Path) -> None:
        local = Path(path).expanduser().resolve()
        self.player.setSource(QUrl.fromLocalFile(str(local)))
        self.preview_label.setText(str(local))
        self.player.play()

    def _render_preview(self) -> None:
        if not self.project:
            return self._log("请先选择剪辑项目。")
        task = self.service.preview_project(self.project["id"])
        self._submit_task(task, "生成项目预览")
        self.stack.setCurrentIndex(4)
        self.nav_buttons["preview"].setChecked(True)

    def _submit_task(self, task: dict, title: str) -> None:
        task_id = task["id"]
        self.stack.setCurrentIndex(5)
        self.nav_buttons["tasks"].setChecked(True)
        self._refresh_tasks()
        self._log(f"{title}已排入任务队列：{task_id[:8]}")

    def _refresh_tasks(self) -> None:
        if not hasattr(self, "tasks_table"):
            return
        selected = None
        if self.tasks_table.currentRow() >= 0 and self.tasks_table.item(self.tasks_table.currentRow(), 0):
            selected = self.tasks_table.item(self.tasks_table.currentRow(), 0).data(Qt.ItemDataRole.UserRole)
        tasks = self.service.list_tasks()
        self._task_rows.clear()
        self.tasks_table.setRowCount(0)
        active = [task for task in tasks if task.get("status") in {"queued", "running", "pausing", "paused", "cancelling"}]
        for task in tasks:
            row = self.tasks_table.rowCount()
            self.tasks_table.insertRow(row)
            self._task_rows[task["id"]] = row
            progress = float(task.get("progress", 0))
            values = [task["id"], task.get("operation", task.get("kind", "")),
                      str(task.get("project_id") or "—")[:12], task.get("status", ""),
                      f"{progress * 100:.1f}%", task.get("message", "")]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, task["id"])
                self.tasks_table.setItem(row, column, cell)
        self.task_count_label.setText(
            f"后台任务 · {len(active)} 个运行中" if active else "后台任务 · 空闲")
        if active:
            current = active[0]
            self.footer_progress.setValue(round(float(current.get("progress", 0)) * 100))
            self.footer_task_label.setText(current.get("message", "正在处理"))
        else:
            self.footer_progress.setValue(0)
            self.footer_task_label.setText("空闲")
        if selected in self._task_rows:
            self.tasks_table.selectRow(self._task_rows[selected])
        completed_previews = [task for task in tasks if task.get("operation") == "preview_project" and task.get("status") == "completed"]
        latest = completed_previews[0] if completed_previews else None
        if latest and latest.get("result", {}).get("output"):
            output = latest["result"]["output"]
            if self.preview_label.text() != str(output):
                self._load_video(output)

    def _task_action(self, action: str) -> None:
        row = self.tasks_table.currentRow()
        if row < 0 or not self.tasks_table.item(row, 0):
            return self._log("请先选择一个任务。")
        task_id = self.tasks_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        operations = {
            "cancel": self.service.cancel_task,
            "pause": self.service.pause_task,
            "resume": self.service.resume_task,
            "retry": self.service.retry_task,
        }
        try:
            result = operations[action](task_id)
            self._log(f"任务操作 {action}：{result.get('status', 'accepted')}")
            self._refresh_tasks()
        except Exception as exc:
            self._log(str(exc))
            QMessageBox.warning(self, "任务操作失败", str(exc))

    def _load_plugins(self) -> None:
        root = getattr(sys, "_MEIPASS", None)
        candidates = ([Path(root) / "plugins"] if root else [])
        candidates.append(Path(__file__).resolve().parents[1] / "plugins")
        manifest_path = next((path / "strategies.json" for path in candidates if (path / "strategies.json").is_file()), None)
        if not manifest_path:
            self.plugin_detail.setPlainText("插件策略清单不可用。")
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.plugins = manifest.get("plugins", [])
            for plugin in self.plugins:
                self.plugin_list.addItem(QListWidgetItem(f"{plugin['name']}   ·   {plugin['id']}"))
            if self.plugins:
                self.plugin_list.setCurrentRow(0)
        except (OSError, ValueError, KeyError) as exc:
            self.plugin_detail.setPlainText(f"无法读取策略：{exc}")

    def _show_plugin(self, index: int) -> None:
        plugins = getattr(self, "plugins", [])
        if 0 <= index < len(plugins):
            self.plugin_detail.setPlainText(json.dumps(plugins[index], ensure_ascii=False, indent=2))

    def _load_model_settings(self) -> None:
        if not hasattr(self, "provider_combo"):
            return
        settings = self.service.get_settings()
        provider = self.provider_combo.findData(settings.get("provider"))
        self.provider_combo.setCurrentIndex(max(0, provider))
        self.model_name.setText(settings.get("model", ""))
        self.model_endpoint.setText(settings.get("endpoint", ""))
        self.model_key_env.setText(settings.get("key_env", "AUTOCUT_API_KEY"))
        model = self.asr_model_combo.findText(settings.get("asr_model", "tiny"))
        self.asr_model_combo.setCurrentIndex(max(0, model))
        self.asr_language.setText(settings.get("asr_language", ""))
        self.allow_model_download.setChecked(bool(settings.get("download_models", False)))

    def _save_model_settings(self) -> None:
        settings = {
            "provider": self.provider_combo.currentData(),
            "model": self.model_name.text().strip(),
            "endpoint": self.model_endpoint.text().strip(),
            "key_env": self.model_key_env.text().strip() or "AUTOCUT_API_KEY",
            "asr_model": self.asr_model_combo.currentText(),
            "asr_language": self.asr_language.text().strip(),
            "download_models": self.allow_model_download.isChecked(),
        }
        try:
            self.service.save_settings(settings)
            self._refresh_model_files()
            self._log("模型设置已保存；未保存或读取 API 密钥内容。")
        except Exception as exc:
            QMessageBox.critical(self, "保存模型设置失败", str(exc))

    def _refresh_model_files(self) -> None:
        if not hasattr(self, "model_files"):
            return
        self.model_files.clear()
        root = self.service.store.home / "models"
        files = [path for path in root.iterdir() if path.is_dir()]
        for path in files:
            self.model_files.addItem(path.name)
        if not files:
            self.model_files.addItem("尚无已下载的本地模型")

    def _transcribe_selected(self) -> None:
        if not self.project:
            return self._log("请先选择剪辑项目。")
        media_id = self._selected_media_id()
        if not media_id:
            return self._log("请在素材中心选择需要识别语音的媒体。")
        task = self.service.transcribe_audio(self.project["id"], media_id=media_id)
        self._submit_task(task, "语音识别")

    def _refresh_system_info(self) -> None:
        if not hasattr(self, "system_info_view"):
            return
        try:
            info = self.service.system_info()
            self.system_info_view.setPlainText(json.dumps(info, ensure_ascii=False, indent=2))
        except Exception as exc:
            self.system_info_view.setPlainText(f"系统诊断失败：{exc}")

    def _refresh_jianying(self) -> None:
        def received(value: dict) -> None:
            self.system_info_view.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
            self._log(f"剪映检测完成：{value.get('version') or '未安装'}；原生兼容性={value.get('native_compatibility', {}).get('status', 'unknown')}")

        self._run(self.service.check_jianying, received, label="正在检测本机剪映")

    def _refresh_events(self) -> None:
        if not hasattr(self, "events_view"):
            return
        events = self.service.store.events(limit=100)
        lines = [f"{self._format_time(item['created'])}  {item['kind']}  {item['message']}" for item in events]
        self.events_view.setPlainText("\n".join(lines) if lines else "暂无操作记录。")

    @staticmethod
    def _open_directory(path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _check_updates(self) -> None:
        self._run(self.service.update_check, self._update_result, label="正在检查版本")

    def _update_result(self, result: dict) -> None:
        if result.get("update_available"):
            version = result.get("version", "新版本")
            self.release_url = result.get("release_url", "")
            self.update_notice.setText(f"AutoCut AI {version}")
            self.update_notice.setToolTip("打开新版下载页面")
            self.update_notice.show()
            self.statusBar().showMessage(f"发现 AutoCut AI {version}，点击打开发行页。", 60000)
            self._log(f"发现新版本 {version}：{self.release_url}")
        elif result.get("status") == "unavailable":
            self._log(f"在线更新检查暂不可用：{result.get('code', '')}")

    def _open_release_page(self) -> None:
        release_url = getattr(self, "release_url", "")
        if release_url:
            QDesktopServices.openUrl(QUrl(release_url))

    def _reload_current_project(self) -> None:
        if self.project:
            self._set_project(self.service.get_project(self.project["id"]))


def capture_screenshots(destination: str | Path, *, service: AutoCutService | None = None) -> list[Path]:
    """Render each workspace through Qt's active screen and save PNG evidence."""
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("AutoCut AI")
    window = AutoCutWindow(service=service, check_updates=False)
    window.show()
    output = Path(destination).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    screenshots = []
    for index, (key, title, _icon) in enumerate(NAV_ITEMS):
        window.stack.setCurrentIndex(index)
        window.nav_buttons[key].setChecked(True)
        app.processEvents()
        image = app.primaryScreen().grabWindow(window.winId())
        target = output / f"{index + 1:02d}-{key}.png"
        if not image.save(str(target), "PNG"):
            window.close()
            raise OSError(f"Could not write screenshot: {target}")
        screenshots.append(target)
    window.close()
    app.processEvents()
    return screenshots


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--capture-screenshots":
        if len(argv) != 2:
            raise SystemExit("Usage: python -m autocut.desktop --capture-screenshots DIRECTORY")
        for path in capture_screenshots(argv[1]):
            print(path)
        return 0
    app = QApplication(sys.argv[:1])
    app.setApplicationName("AutoCut AI")
    window = AutoCutWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
