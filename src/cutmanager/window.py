from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
from math import ceil, isfinite, log2
from pathlib import Path
import sys
from time import monotonic

from PIL.ImageQt import ImageQt
from PySide6.QtCore import QMarginsF, QPointF, QRectF, QSettings, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QTransform, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QFrame, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QSlider, QSpinBox, QSplitter, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .layout import (
    Asset, Settings, XLA_BARCODE_HEIGHT, XLA_BARCODE_WIDTH, XLA_CONTROL_OFFSET,
    image_tiles, impose, index_for, marks_for, notes_for, xla_enabled, xla_placement_fits,
)
from .formats import SOURCE_FILTERS, SUPPORTED
from .output import barcode_image, barcode_key, export_job, inspect, job_outputs, thumbnail
from .sidebar import Sidebar
from .i18n import Language, tr
from .assistant import Assistant
from .licensing import LicenseProvider
from .protection import ProtectionDialog
from .toolbar import XojoToolbar
from .table_drag import SheetDrag
from .ui_state import remember_dialog

ASSETS = Path(__file__).with_name("assets")
STYLE = """
QMainWindow { background:#e1e1e1; }
QToolButton { color:#202020; padding:2px; }
QToolButton:hover { background:#e6e6e6; }
QHeaderView::section { background:#dedede; border:0; border-right:1px solid #bbb; padding:6px; }
QTableWidget { background:#fff; alternate-background-color:#f0f0f0; }
QLabel#sheetInfo { padding:5px; background:#ddd; }
"""


class Preview(QGraphicsView):
    zoom_changed = Signal()
    min_zoom = -200

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.press_point = None
        self.moving_image = False
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#bcbcbc"))
        self.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.setRenderHints(QPainter.RenderHint.Antialiasing |
                            QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.sheet_rect = QRectF()
        self.reverse = False
        self.fit_scale = 1.
        self.zoom = 0
        self.max_zoom = 400

    def set_sheet(self, rect, reverse=False):
        if rect == self.sheet_rect and reverse == self.reverse:
            return
        center = self.mapToScene(self.viewport().rect().center())
        self.sheet_rect, self.reverse = rect, reverse
        self.setSceneRect(rect)
        self.update_scale(center)

    def update_scale(self, center):
        if self.sheet_rect.isEmpty():
            self.zoom = 0
        else:
            size = self.maximumViewportSize()
            self.fit_scale = min(max(1, size.width() - 4) / self.sheet_rect.width(),
                                 max(1, size.height() - 4) / self.sheet_rect.height())
            # Tall rolls still need enough magnification to inspect individual marks.
            self.max_zoom = max(400, ceil(100 * log2(2 / self.fit_scale)))
            self.zoom = min(self.zoom, self.max_zoom)
            self.apply_transform(self.sheet_rect.center() if self.zoom == 0 else center)
        self.zoom_changed.emit()

    def apply_transform(self, center):
        scale = self.fit_scale * 2 ** (self.zoom / 100)
        self.setTransform(QTransform().scale(scale, scale).rotate(180 if self.reverse else 0))
        self.centerOn(center)

    def set_zoom(self, level, point=None):
        if self.sheet_rect.isEmpty():
            return
        level = max(self.min_zoom, min(self.max_zoom, level))
        if level == self.zoom:
            return
        middle = self.viewport().rect().center()
        center = self.mapToScene(middle)
        anchor = self.mapToScene(point) if point is not None else None
        self.zoom = level
        self.apply_transform(center if level else self.sheet_rect.center())
        if anchor is not None:
            self.centerOn(self.mapToScene(middle) + anchor - self.mapToScene(point))
        self.zoom_changed.emit()

    def fit_sheet(self):
        if not self.sheet_rect.isEmpty():
            self.zoom = 0
            self.update_scale(self.sheet_rect.center())

    def resizeEvent(self, event):
        center = self.mapToScene(self.viewport().rect().center())
        super().resizeEvent(event)
        self.update_scale(center)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            steps = event.angleDelta().y() or event.pixelDelta().y()
            if steps:
                delta = round(steps / 5) or (1 if steps > 0 else -1)
                self.set_zoom(self.zoom + delta, event.position().toPoint())
            event.accept()
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event):
        point = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton:
            if self.owner.begin_table_drag(self.mapToScene(point)):
                self.press_point = point
                self.setFocus()
                event.accept()
                return
        elif event.button() == Qt.MouseButton.RightButton and self.press_point is not None:
            self.moving_image = True
            self.owner.rotate_table_drag(self.mapToScene(point))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.press_point is None:
            super().mouseMoveEvent(event)
            return
        point = event.position().toPoint()
        if self.moving_image or (point - self.press_point).manhattanLength() >= QApplication.startDragDistance():
            self.moving_image = True
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            scroll = self.verticalScrollBar()
            if point.y() < 24:
                scroll.setValue(scroll.value() - 18)
            elif point.y() > self.viewport().height() - 24:
                scroll.setValue(scroll.value() + 18)
            self.owner.move_table_drag(self.mapToScene(point))
        event.accept()

    def mouseReleaseEvent(self, event):
        if self.press_point is None:
            super().mouseReleaseEvent(event)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            point = event.position().toPoint()
            if self.moving_image and self.viewport().rect().contains(point):
                self.owner.drop_table_drag(self.mapToScene(point))
            else:
                self.owner.cancel_table_drag()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.press_point is not None:
            self.owner.cancel_table_drag()
            event.accept()
            return
        super().keyPressEvent(event)

    def clear_drag_pointer(self):
        self.press_point = None
        self.moving_image = False
        self.viewport().unsetCursor()


class JobEdit(QUndoCommand):
    def __init__(self, window, before, after):
        super().__init__()
        self.window, self.before, self.after = window, before, after
        self.already_applied = True

    def undo(self):
        self.window.restore_edit(self.before)

    def redo(self):
        if self.already_applied:
            self.already_applied = False
        else:
            self.window.restore_edit(self.after)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.prefs = QSettings("DevStudio", "CutManager")
        self.language = Language(self.prefs, self)
        self.active_license = None
        self.license_problem = ""
        self.assets, self.sheets, self.jobs = [], [], []
        self.cache = OrderedDict()
        self.barcode_cache = OrderedDict()
        self.barcode_busy = False
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="CutManager")
        self.thumb_busy = False
        self.project_path = None
        self.project_generation = 0
        self.edit_history = QUndoStack(self)
        self.edit_history.setUndoLimit(100)
        self.edit_state = None
        self.hot_folder = self.prefs.value("hotInput", "")
        self.hot_pending = {}
        self.hot_since = 0.0
        self.hot_force = False
        self.hot_export = self.prefs.value("hotExport", False, type=bool)
        self.hot_format = self.prefs.value("hotFormat", "PDF")
        self.hot_subfolders = self.prefs.value("hotSubfolders", False, type=bool)
        self.hot_delay = self.prefs.value("hotDelay", 0, type=int)
        self.hot_count = self.prefs.value("hotCount", 0, type=int)
        self.hot_seen = {}
        self.hot_done = set()
        self.revision = 0
        self.shown_revision = -1
        self.table_drag = None
        self.drag_preview = None
        self.drag_signature = None
        self.drag_point = None
        self.drag_ghost = None
        self.drag_timer = QTimer(self, singleShot=True, interval=32)
        self.drag_timer.timeout.connect(self.simulate_table_drag)
        self.debounce = QTimer(self, singleShot=True, interval=200)
        self.debounce.timeout.connect(self.rebuild)
        self.poll = QTimer(self, interval=70)
        self.poll.timeout.connect(self.poll_jobs)
        self.poll.start()
        self.monitor = QTimer(self, interval=1800)
        self.monitor.timeout.connect(self.scan_hot_folder)

        self.setWindowTitle("CutManager — Impose for Fotoba")
        self.resize(1484, 800)
        self.setMinimumSize(980, 600)
        self.setAcceptDrops(True)
        self.statusBar().showMessage(tr("Apri immagini e PDF oppure trascinali nella finestra."))
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.toolbar())
        splitter = self.splitter = QSplitter()
        layout.addWidget(splitter, 1)
        self.sidebar = Sidebar(self.prefs)
        self.sidebar.changed.connect(self.changed)
        self.sidebar.reset_requested.connect(self.reset)
        self.sidebar.destination_requested.connect(self.choose_destination)
        self.sidebar.hot_setup_requested.connect(self.configure_hot_folder)
        self.sidebar.hot_toggled.connect(self.toggle_hot_folder)
        self.sidebar.hot_run_requested.connect(self.run_hot_now)
        self.output_dir = self.sidebar.output_dir
        splitter.addWidget(self.sidebar)
        splitter.addWidget(self.center())
        splitter.addWidget(self.file_panel())
        splitter.setSizes([238, 856, 390])
        splitter.setStretchFactor(1, 1)
        splitter.setCollapsible(1, False)
        self.sidebar.setObjectName("guide_sidebar")
        self.sidebar.headers[3].setObjectName("guide_xla")
        for header in self.sidebar.headers:
            header.toggled.connect(lambda _: QTimer.singleShot(0, self.fit_sidebar_language))
        self.assistant = Assistant(self)
        self.make_menu()
        self.language.changed.connect(self.language_changed)
        try:
            saved = json.loads(self.prefs.value("settings", "{}"))
            if not self.prefs.value("xlaSettingsV1", False, type=bool):
                saved = self.migrate_xla(saved)
            self.sidebar.apply(Settings(**saved))
        except (TypeError, ValueError, KeyError):
            self.sidebar.apply(Settings())
        self.edit_state = self.job_state()
        self.pending_camera = self.prefs.value("workspace/camera")
        self.pending_table_scroll = self.prefs.value("workspace/listScroll")
        self.restore_workspace()
        if self.sidebar.hot_start.isChecked() and self.hot_folder:
            self.sidebar.hot_enabled.setChecked(True)

    def restore_workspace(self):
        for key, restore in (
            ("mainGeometry", self.restoreGeometry),
            ("mainState", self.restoreState),
            ("splitter", self.splitter.restoreState),
            ("listHeader", self.table.horizontalHeader().restoreState),
        ):
            data = self.prefs.value("workspace/" + key)
            if data:
                restore(data)

    def save_workspace(self):
        for key, value in (
            ("mainGeometry", self.saveGeometry()),
            ("mainState", self.saveState()),
            ("splitter", self.splitter.saveState()),
            ("splitterSizes", self.splitter.sizes()),
            ("listHeader", self.table.horizontalHeader().saveState()),
            ("sidebarScroll", self.sidebar.verticalScrollBar().value()),
            ("listScroll", self.pending_table_scroll if self.pending_table_scroll is not None
             else [self.table.horizontalScrollBar().value(), self.table.verticalScrollBar().value()]),
        ):
            self.prefs.setValue("workspace/" + key, value)
        rect = self.view.sheet_rect
        if not rect.isEmpty():
            center = self.view.mapToScene(self.view.viewport().rect().center())
            self.prefs.setValue("workspace/camera", [
                self.view.zoom, (center.x() - rect.left()) / rect.width(),
                (center.y() - rect.top()) / rect.height(),
            ])
        self.prefs.setValue("output", self.output_dir.text())
        if self.assistant.chat is not None:
            self.prefs.setValue("assistant/chatGeometry", self.assistant.chat.saveGeometry())
        self.prefs.sync()

    def restore_camera(self):
        saved = self.pending_camera
        if not saved or self.view.sheet_rect.isEmpty():
            return
        self.pending_camera = None
        try:
            zoom, x, y = map(float, saved)
            if not all(map(isfinite, (zoom, x, y))):
                return
            self.view.set_zoom(int(zoom))
            if self.view.zoom:
                rect = self.view.sheet_rect
                self.view.centerOn(QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height()))
        except (ValueError, TypeError, OverflowError):
            return

    def restore_visible_workspace(self):
        self.fit_sidebar_language()
        try:
            sizes = list(map(int, self.prefs.value("workspace/splitterSizes", [])))
            if len(sizes) == self.splitter.count():
                self.splitter.setSizes(sizes)
        except (ValueError, TypeError):
            pass
        self.sidebar.verticalScrollBar().setValue(self.prefs.value("workspace/sidebarScroll", 0, type=int))

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "assistant_launched", False):
            self.assistant_launched = True
            QTimer.singleShot(0, self.restore_visible_workspace)
            QTimer.singleShot(350, self.assistant.launch)

    def check_license(self, ready, failed):
        language = self.language.code

        def accepted(active):
            self.active_license = active
            self.license_problem = ""
            ready(active)

        def denied(error):
            self.active_license = None
            self.license_problem = str(error)
            failed(tr(str(error)))

        self.run_job(None, lambda: LicenseProvider().verify(language), accepted, denied)

    def protection_dialog(self):
        dialog = ProtectionDialog(self, ASSETS / "CutManagerSplash.png")
        QTimer.singleShot(0, dialog.start)
        dialog.exec()

    def toolbar(self):
        return XojoToolbar(ASSETS / "toolbar", (
            ("open", "Apri file", self.choose_files),
            ("preview", "Anteprima", self.refresh_preview),
            ("export", "Esporta", self.choose_export),
        ), self.assistant_from_toolbar, self.assistant_menu_from_toolbar)

    def assistant_from_toolbar(self):
        self.assistant.open_chat()

    def assistant_menu_from_toolbar(self, menu):
        menu.clear()
        self.assistant.menu(menu)

    def make_menu(self):
        menu = self.menuBar().addMenu("&File")
        for label, shortcut, handler in (
            ("Apri immagini o PDF…", "Ctrl+O", self.choose_files),
            ("Apri lavoro…", "Ctrl+Shift+O", self.open_project),
            ("Salva lavoro…", "Ctrl+S", self.save_project),
            ("Esporta…", "Ctrl+E", self.choose_export),
        ):
            action = QAction(label, self)
            action.setShortcut(shortcut)
            action.triggered.connect(handler)
            menu.addAction(action)
        menu.addAction("Rapporto", self.show_report)
        edit = self.menuBar().addMenu("&Modifica")
        undo = edit.addAction("Annulla modifica", self.edit_history.undo)
        undo.setShortcuts(QKeySequence.StandardKey.Undo)
        undo.setEnabled(False)
        self.edit_history.canUndoChanged.connect(undo.setEnabled)
        redo = edit.addAction("Ripeti modifica", self.edit_history.redo)
        redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        redo.setEnabled(False)
        self.edit_history.canRedoChanged.connect(redo.setEnabled)
        edit.addSeparator()
        edit.addAction("Duplica selezione", self.duplicate)
        edit.addAction("Ruota selezione", self.rotate)
        edit.addAction("Rimuovi selezione", self.remove)
        edit.addAction("Preferenze output…", self.sidebar.output_dialog)
        edit.addAction("Ripristina impostazioni", self.reset)

        languages = self.menuBar().addMenu("Lingua")
        self.language_actions = {}
        for code, name in self.language.choices:
            action = languages.addAction(name)
            action.setCheckable(True)
            action.setProperty("_no_translate", True)
            action.triggered.connect(lambda checked=False, selected=code: self.language.set_language(selected))
            self.language_actions[code] = action
        self.language_actions[self.language.code].setChecked(True)
        help_menu = self.menuBar().addMenu("?")
        chat = help_menu.addAction("Assistente IA", self.assistant.open_chat)
        chat.setShortcut("F1")
        help_menu.addAction("Dimostrazione Fotoba XLA", self.assistant.open_xla_demo)
        tour = help_menu.addMenu("Presentazione")
        tour.aboutToShow.connect(lambda: (tour.clear(), self.assistant.menu(tour)))
        help_menu.addAction("Impostazioni assistente", self.assistant.configure)
        help_menu.addAction("Segnala problema", self.assistant.report)
        help_menu.addSeparator()
        help_menu.addAction("Protezione DevStudio", self.protection_dialog)

    def fit_sidebar_language(self):
        contents = self.sidebar.widget()
        contents.layout().activate()
        margin = self.sidebar.verticalScrollBar().sizeHint().width() + 8
        self.sidebar.setMinimumWidth(max(237, contents.minimumSizeHint().width() + margin))
        self.sidebar.horizontalScrollBar().setValue(0)

    def language_changed(self):
        QTimer.singleShot(0, self.fit_sidebar_language)
        for code, action in self.language_actions.items():
            action.setChecked(code == self.language.code)
        self.paint_sheet()
        self.total_info.setText(tr("%1 soggetti · %2 copie", len(self.assets), sum(a.copies for a in self.assets)))

    @staticmethod
    def migrate_xla(saved):
        if not saved.get("barcode_url") and not saved.get("barcode_cache"):
            saved = dict(saved, barcode=True)
        return saved

    def settings(self):
        return self.sidebar.settings()

    def reset(self):
        answer = QMessageBox.question(self, "Reset All", "Ripristinare le impostazioni del montaggio?")
        if answer == QMessageBox.StandardButton.Yes:
            self.sidebar.apply(Settings(fit="Originale", insertion_order=False, cmyk_marks=False))
            self.sidebar.hot_enabled.setChecked(False)
            self.changed()

    def center(self):
        self.table_stack = QStackedWidget(self)
        widget = QWidget()
        self.table_stack.addWidget(widget)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(4, 4, 4, 4)
        self.view = Preview(self)
        self.view.setObjectName("guide_preview")
        layout.addWidget(self.view, 1)
        bar = QHBoxLayout()
        self.sheet_info = QLabel("Nessun foglio", objectName="sheetInfo")
        bar.addWidget(self.sheet_info, 1)
        bar.addWidget(QLabel("Zoom"))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setAccessibleName("Zoom")
        self.zoom_slider.setFixedWidth(126)
        self.zoom_slider.setSingleStep(5)
        self.zoom_slider.setPageStep(25)
        self.zoom_timer = QTimer(self, singleShot=True, interval=16)
        self.zoom_timer.timeout.connect(lambda: self.view.set_zoom(self.zoom_slider.value()))
        self.zoom_slider.valueChanged.connect(self.queue_zoom)
        self.zoom_slider.sliderReleased.connect(self.apply_pending_zoom)
        bar.addWidget(self.zoom_slider)
        self.zoom_text = QLabel()
        self.zoom_text.setMinimumWidth(55)
        self.zoom_text.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bar.addWidget(self.zoom_text)
        zoom = QPushButton("Adatta")
        zoom.clicked.connect(self.zoom_fit)
        bar.addWidget(zoom)
        self.view.zoom_changed.connect(self.sync_zoom)
        self.sync_zoom()
        layout.addLayout(bar)
        return self.table_stack

    def queue_zoom(self, level):
        self.zoom_text.setText(f"{round(100 * 2 ** (level / 100))}%")
        if not self.zoom_timer.isActive():
            self.zoom_timer.start()

    def apply_pending_zoom(self):
        self.zoom_timer.stop()
        self.view.set_zoom(self.zoom_slider.value())

    def sync_zoom(self):
        present = not self.view.sheet_rect.isEmpty()
        if self.zoom_timer.isActive() and present:
            return
        with QSignalBlocker(self.zoom_slider):
            self.zoom_slider.setRange(self.view.min_zoom, self.view.max_zoom)
            self.zoom_slider.setValue(self.view.zoom)
        self.zoom_slider.setEnabled(present)
        self.zoom_text.setText(f"{round(100 * 2 ** (self.view.zoom / 100))}%" if present else "—")

    def file_panel(self):
        widget = QWidget()
        widget.setMinimumWidth(330)
        column = QVBoxLayout(widget)
        column.addWidget(QLabel("Immagini del lavoro"))
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("guide_images")
        self.table.setHorizontalHeaderLabels(["Nome", "L mm", "H mm", "Copie", "°"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnWidth(0, 144)
        for n in range(1, 5):
            self.table.setColumnWidth(n, 54)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionsMovable(True)
        self.table.itemChanged.connect(self.edit_row)
        self.table.itemSelectionChanged.connect(self.paint_sheet)
        column.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        for text, action in (("↑", lambda: self.move(-1)), ("↓", lambda: self.move(1)),
                             ("Ruota", self.rotate), ("Duplica", self.duplicate), ("Rimuovi", self.remove)):
            button = QPushButton(text)
            button.clicked.connect(action)
            buttons.addWidget(button)
        column.addLayout(buttons)
        self.total_info = QLabel("0 immagini")
        column.addWidget(self.total_info)
        return widget

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("Apri sorgenti"), self.prefs.value("dialogs/openFolder", ""), SOURCE_FILTERS)
        if paths:
            self.prefs.setValue("dialogs/openFolder", str(Path(paths[0]).parent))
            self.import_files(paths)

    def import_files(self, paths):
        generation = self.project_generation

        def scan():
            new, errors = [], []
            for path in paths:
                try:
                    new.extend(inspect(path))
                except Exception as exc:
                    errors.append(f"{Path(path).name}: {exc}")
            return new, errors

        def done(result):
            if generation != self.project_generation:
                return
            new, errors = result
            self.assets.extend(new)
            for asset in new:
                self.cache.pop((asset.path, asset.page, False), None)
                self.cache.pop((asset.path, asset.page, True), None)
            self.fill_table()
            self.changed()
            if errors:
                QMessageBox.warning(self, tr("Alcuni file non sono stati aperti"), "\n".join(errors))

        self.run_job("Lettura file…", scan, done)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = []
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            if path.is_dir():
                paths.extend(str(p) for p in sorted(path.iterdir()) if p.is_file() and p.suffix.lower() in SUPPORTED)
            elif path.is_file():
                paths.append(str(path))
        if paths:
            event.acceptProposedAction()
            self.prefs.setValue("dialogs/openFolder", str(Path(paths[0]).parent))
            self.import_files(paths)

    def fill_table(self, current=-1):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.assets))
        for row, asset in enumerate(self.assets):
            for col, value in enumerate((asset.title, f"{asset.width:.2f}", f"{asset.height:.2f}",
                                         str(asset.copies), str(asset.rotation))):
                item = QTableWidgetItem(value)
                if col == 0:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    item.setToolTip(asset.path)
                self.table.setItem(row, col, item)
        if 0 <= current < len(self.assets):
            self.table.selectRow(current)
        self.table.blockSignals(False)
        if self.assets and self.pending_table_scroll is not None:
            QTimer.singleShot(0, self.restore_list_scroll)
        self.total_info.setText(tr("%1 soggetti · %2 copie", len(self.assets), sum(a.copies for a in self.assets)))

    def restore_list_scroll(self):
        saved = self.pending_table_scroll
        self.pending_table_scroll = None
        try:
            horizontal, vertical = map(int, saved)
        except (ValueError, TypeError):
            return
        self.table.horizontalScrollBar().setValue(horizontal)
        self.table.verticalScrollBar().setValue(vertical)

    def edit_row(self, item):
        index, col = item.row(), item.column()
        if col == 0:
            return
        try:
            if col >= 3:
                value = int(item.text())
                if (col == 3 and not 1 <= value <= 1000) or (col == 4 and value not in (0, 90, 180, 270)):
                    raise ValueError
            else:
                value = float(item.text().replace(",", "."))
                if not 0 < value <= 10000:
                    raise ValueError
            fields = ("width", "height", "copies", "rotation")
            updates = {fields[col - 1]: value}
            if col in (1, 2, 4):
                updates.update(manual_width=0, manual_height=0)
            self.assets[index] = replace(self.assets[index], **updates)
        except ValueError:
            self.statusBar().showMessage("Valore non valido. Rotazioni ammesse: 0°, 90°, 180°, 270°.", 6500)
        self.fill_table(index)
        self.changed()

    def selection(self):
        return sorted(i.row() for i in self.table.selectionModel().selectedRows())

    def remove(self):
        for index in reversed(self.selection()):
            del self.assets[index]
        self.fill_table()
        self.changed()

    def duplicate(self):
        for index in reversed(self.selection()):
            self.assets.insert(index + 1, self.assets[index])
        self.fill_table()
        self.changed()

    def rotate(self):
        selection = self.selection()
        for index in selection:
            a = self.assets[index]
            self.assets[index] = replace(a, rotation=(a.rotation + 90) % 360,
                                         manual_width=a.manual_height, manual_height=a.manual_width)
        self.fill_table(selection[0] if selection else -1)
        self.changed()

    def move(self, offset):
        index = self.table.currentRow()
        target = index + offset
        if 0 <= index < len(self.assets) and 0 <= target < len(self.assets):
            self.assets[index], self.assets[target] = self.assets[target], self.assets[index]
            self.fill_table(target)
            self.changed()

    def begin_table_drag(self, point):
        if not self.sheets or self.shown_revision != self.revision:
            return False
        sheet = self.sheets[0]
        source = next((frame for frame in sheet.frames
                       if QRectF(frame.x, frame.y, frame.w, frame.h).contains(point)), None)
        if source is None or not 0 <= source.source_index < len(self.assets):
            return False
        self.table.selectRow(source.source_index)
        self.table_drag = SheetDrag(sheet, source, self.shown_settings, point.x(), point.y())
        return True

    def move_table_drag(self, point):
        if self.table_drag is None:
            return
        first = self.drag_point is None
        self.drag_point = point
        if first:
            self.paint_sheet()
        else:
            self.update_drag_ghost()
        if not self.drag_timer.isActive():
            self.drag_timer.start()

    def update_drag_ghost(self):
        drag = self.table_drag
        if drag is None or self.drag_point is None:
            return
        if self.drag_ghost is None:
            frame = replace(drag.source, x=0, y=0, w=drag.width, h=drag.height,
                            rotation=drag.rotation, outside=False)
            self.drag_ghost = self.draw_frame(self.view.scene(), frame, self.shown_settings, {})
            self.drag_ghost.setZValue(10)
            self.drag_ghost.setOpacity(.72)
        self.drag_ghost.setPos(*drag.position(self.drag_point.x(), self.drag_point.y()))

    def rotate_table_drag(self, point):
        if self.table_drag is not None:
            self.table_drag.turn()
            if self.drag_ghost is not None:
                self.view.scene().removeItem(self.drag_ghost)
                self.drag_ghost = None
            self.move_table_drag(point)

    def drag_target(self, point):
        drag = self.table_drag
        scale = max(abs(self.view.transform().m11()), .000001)
        radius = min(32 / scale, max(drag.width, drag.height) * .55)
        return drag.snap(point.x(), point.y(), radius)

    def simulate_table_drag(self):
        drag = self.table_drag
        if drag is None or self.drag_point is None:
            return
        target = self.drag_target(self.drag_point)
        signature = (target, drag.rotation)
        if signature == self.drag_signature:
            return
        self.drag_signature = signature
        if target is None or (target == (drag.origin_row, drag.origin_column, False)
                              and drag.rotation == drag.source.rotation):
            self.drag_preview = None
        else:
            assets, selected = drag.assets_for(target)
            settings = replace(self.shown_settings, insertion_order=True, column_first=False)
            try:
                sheets = impose(assets, settings)
            except ValueError as exc:
                self.drag_preview = None
                self.statusBar().showMessage(tr(str(exc)))
            else:
                self.drag_preview = (assets, selected, sheets, settings)
        self.paint_sheet()

    def reset_table_drag(self):
        self.drag_timer.stop()
        self.table_drag = self.drag_preview = self.drag_point = self.drag_signature = None
        self.view.clear_drag_pointer()

    def cancel_table_drag(self):
        if self.table_drag is not None:
            redraw = self.drag_point is not None
            self.reset_table_drag()
            if redraw:
                self.paint_sheet()
                self.statusBar().showMessage(tr("Spostamento annullato."), 4500)

    def drop_table_drag(self, point):
        drag = self.table_drag
        if drag is None or self.drag_preview is None or self.drag_signature != (self.drag_target(point), drag.rotation):
            self.cancel_table_drag()
            return
        assets, selected, sheets, settings = self.drag_preview
        self.reset_table_drag()
        self.assets = assets
        self.sidebar.apply(settings)
        self.fill_table(selected[0])
        self.changed(keep_manual=True)
        self.debounce.stop()
        self.show_plan(self.revision, sheets, settings)

    def job_state(self):
        return tuple(self.assets), self.settings()

    def restore_edit(self, state):
        assets, settings = state
        if tuple(self.assets) != assets:
            row = self.table.currentRow()
            self.assets = list(assets)
            self.fill_table(min(row, len(assets) - 1))
        if self.settings() != settings:
            self.sidebar.apply(settings)
        self.edit_state = state
        self.schedule_rebuild()

    def changed(self, keep_manual=False):
        state = self.job_state()
        if not keep_manual and self.edit_state is not None and any(asset.manual_width for asset in self.assets):
            previous, current = self.edit_state[1], state[1]
            shape_fields = ("mode", "format_width", "format_height", "formats", "tolerance", "auto_tolerance",
                            "gera_size", "allow_overflow", "marks", "insertion_order", "column_first")
            if any(getattr(previous, key) != getattr(current, key) for key in shape_fields):
                self.assets = [replace(asset, manual_width=0, manual_height=0, manual_row_start=False)
                               for asset in self.assets]
                state = self.job_state()
        if self.edit_state is not None and state != self.edit_state:
            self.edit_history.push(JobEdit(self, self.edit_state, state))
        self.edit_state = state
        self.schedule_rebuild()

    def schedule_rebuild(self):
        self.cancel_table_drag()
        self.revision += 1
        self.debounce.start()

    def rebuild(self):
        self.revision += 1
        version = self.revision
        try:
            s = self.settings()
        except ValueError as exc:
            self.plan_failed(version, exc)
            return
        assets = tuple(self.assets)
        self.run_job("Calcolo impaginazione…", lambda: impose(assets, s),
                     lambda sheets: self.show_plan(version, sheets, s),
                     on_error=lambda exc: self.plan_failed(version, exc))

    def plan_failed(self, version, error):
        if version != self.revision:
            return
        self.sheets = []
        self.sidebar.shown_height(0)
        self.paint_sheet()
        self.statusBar().showMessage(tr(str(error)))

    def show_plan(self, version, sheets, settings):
        if version != self.revision:
            return
        self.shown_revision = version
        self.sheets, self.shown_settings = sheets, settings
        self.assistant.record_activity({"azione": "impaginazione", "foglio": bool(sheets)})
        self.sidebar.shown_height(sheets[0].height if sheets else 0)
        self.paint_sheet()
        self.restore_camera()
        if not self.monitor.isActive() or self.sidebar.hot_preview.isChecked():
            self.load_previews()
            self.load_xla_preview()
        self.statusBar().showMessage(tr("Foglio impaginato.") if sheets else tr("Apri file per iniziare."))

    def paint_sheet(self):
        scene = self.view.scene()
        scene.clear()
        self.drag_ghost = None
        dragging = self.drag_point is not None
        if not self.sheets:
            self.sheet_info.setText(tr("Nessun foglio"))
            self.view.set_sheet(QRectF())
            return
        preview = self.drag_preview
        selected_copy = None
        if preview is not None:
            _, selected_copy, sheets, s = preview
            sheet = sheets[0]
        else:
            s = self.shown_settings
            sheet = self.sheets[0]
        frames = sheet.frames
        outside_count = sum(frame.outside for frame in frames)
        rect = QRectF(0, 0, sheet.width, sheet.height)
        none = QPen(Qt.PenStyle.NoPen)
        scene.addRect(rect, none, QBrush(Qt.GlobalColor.white))
        extent = max(sheet.width, max(frame.x + frame.w for frame in frames))
        view_rect = QRectF(0, 0, extent, sheet.height)
        view_rect = view_rect.marginsAdded(QMarginsF(9, 9, 9, 9))
        if preview is None:
            self.view.set_sheet(view_rect, s.reverse)
            if self.view.sceneRect() != view_rect:
                self.view.setSceneRect(view_rect)
        else:
            center = self.view.mapToScene(self.view.viewport().rect().center())
            self.view.setSceneRect(self.view.sheet_rect.united(view_rect))
            self.view.centerOn(center)
        selected = set(self.selection())
        rotated = {}
        for frame in frames:
            if selected_copy == (frame.source_index, frame.copy_index):
                pen = QPen(QColor("#1887e0"), 3, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                target = scene.addRect(frame.x, frame.y, frame.w, frame.h, pen, QBrush(QColor(24, 135, 224, 52)))
                target.setZValue(5)
                continue
            if dragging and preview is None and frame is self.table_drag.source:
                continue
            self.draw_frame(scene, frame, s, rotated)
            if frame.outside:
                self.draw_outside_warning(scene, frame, s.reverse)
            elif preview is None and (frame.source_index in selected or s.border):
                pen = QPen(QColor("#00d920" if frame.source_index in selected else s.border_color))
                pen.setWidthF(0 if frame.source_index in selected else 2 * s.border)
                scene.addRect(frame.x, frame.y, frame.w, frame.h, pen)
        if outside_count:
            pen = QPen(QColor("#737373"), 1, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            scene.addLine(sheet.width, 0, sheet.width, sheet.height, pen).setZValue(1)
        if dragging:
            self.update_drag_ghost()
            if preview is not None:
                self.sheet_info.setText(tr("Simulazione · %1 righe · %2 cm", len(sheet.rows), f"{sheet.height / 10:.2f}"))
                self.statusBar().showMessage(tr("Rilascia per posizionare l’immagine."))
            else:
                self.sheet_info.setText(tr("Avvicina l’immagine a una posizione valida."))
                self.statusBar().showMessage(tr("Sposta l’immagine · tasto destro per ruotare · Esc per annullare"))
            return
        marks, barcodes = marks_for(sheet, s)
        for mark in marks:
            if mark.color == "contour":
                scene.addRect(mark.x, mark.y, mark.w, mark.h, QPen(QColor("#d00085"), 0))
            else:
                scene.addRect(mark.x, mark.y, mark.w, mark.h, none, QBrush(QColor(mark.color)))
        for caption, x, y, w, h in notes_for(sheet, s, barcodes):
            if w > 0 and h > 0:
                clip = scene.addRect(x, y, w, h, none, QBrush(Qt.GlobalColor.white))
                clip.setFlag(clip.GraphicsItemFlag.ItemClipsChildrenToShape)
                text = scene.addSimpleText(caption)
                text.setParentItem(clip)
                text.setScale(h * .88 / text.boundingRect().height())
                text.setPos(x + .4, y)
        for asset, x, y, size in index_for(sheet, s):
            pix = self.cache.get((asset.path, asset.page, s.normalize_pdf))
            if pix is not None and not pix.isNull():
                item = scene.addPixmap(pix)
                scale = size / max(pix.width(), pix.height())
                item.setScale(scale)
                item.setPos(x + (size - scale * pix.width()) / 2, y + (size - scale * pix.height()) / 2)
        xla_status = ""
        if xla_enabled(s):
            ready = errors = 0
            for code in barcodes:
                if not xla_placement_fits(sheet, code):
                    errors += 1
                    continue
                key = barcode_key(code, s)
                pix = self.barcode_cache.get(key)
                if isinstance(pix, QPixmap):
                    item = scene.addPixmap(pix.transformed(QTransform().rotate(code.rotation)))
                    item.setPos(code.x, code.y)
                    item.setTransform(QTransform.fromScale(XLA_BARCODE_WIDTH / pix.width(),
                                                           XLA_BARCODE_HEIGHT / pix.height()))
                    ready += 1
                else:
                    color = QColor("#a83835" if isinstance(pix, str) else "#949494")
                    marker = scene.addRect(code.x, code.y, XLA_BARCODE_WIDTH, XLA_BARCODE_HEIGHT,
                                           none, QBrush(color))
                    marker.setToolTip(pix if isinstance(pix, str) else "Barcode Fotoba XLA in caricamento")
                    errors += isinstance(pix, str)
            xla_status = f" · XLA {ready}/{len(barcodes)} barcode"
            if errors:
                xla_status += " · " + tr("%1 non disponibili", errors)
            if any(row[0].h < XLA_CONTROL_OFFSET for row in sheet.rows):
                xla_status += " · " + tr("Righe corte: dentini parziali")
        warning = " · " + tr("Fuori area: %1", outside_count) if outside_count else ""
        self.sheet_info.setText(tr("%1 × %2 mm · %3 righe · %4 copie", f"{sheet.width:g}", f"{sheet.height:g}", len(sheet.rows), len(frames)) + warning + xla_status)

    def draw_frame(self, scene, frame, s, rotated):
        none = QPen(Qt.PenStyle.NoPen)
        key = (frame.asset.path, frame.asset.page, s.normalize_pdf)
        fill = "#d9d9d9" if frame.outside else "#ededed"
        clip = scene.addRect(frame.x, frame.y, frame.w, frame.h, none, QBrush(QColor(fill)))
        clip.setFlag(clip.GraphicsItemFlag.ItemClipsChildrenToShape)
        pix = self.cache.get(key)
        if pix is not None and not pix.isNull():
            rotation_key = (key, frame.rotation, frame.outside)
            if rotation_key not in rotated:
                display = pix.transformed(QTransform().rotate(frame.rotation)) if frame.rotation else pix
                if frame.outside:
                    color = display.toImage()
                    gray = color.convertToFormat(QImage.Format.Format_Grayscale8)
                    if color.hasAlphaChannel():
                        gray.setAlphaChannel(color.convertToFormat(QImage.Format.Format_Alpha8))
                    display = QPixmap.fromImage(gray)
                rotated[rotation_key] = display
            display = rotated[rotation_key]
            for rect, area, flip_x, flip_y in image_tiles(frame, s):
                x, y, w, h = rect
                container = scene.addRect(*area, none, QBrush())
                container.setParentItem(clip)
                container.setFlag(container.GraphicsItemFlag.ItemClipsChildrenToShape)
                item = scene.addPixmap(display)
                item.setParentItem(container)
                item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                item.setPos(x + (w if flip_x else 0), y + (h if flip_y else 0))
                sx = (-w if flip_x else w) / display.width()
                sy = (-h if flip_y else h) / display.height()
                item.setTransform(QTransform.fromScale(sx, sy))
                if frame.outside:
                    item.setOpacity(.63)
        return clip

    @staticmethod
    def draw_outside_warning(scene, frame, reverse):
        color = QColor("#c51c28")
        pen = QPen(color, 3)
        pen.setCosmetic(True)
        border = scene.addRect(frame.x, frame.y, frame.w, frame.h, pen)
        border.setZValue(2)
        font = QFont()
        font.setBold(True)
        font.setPointSize(16)
        text = scene.addSimpleText(tr("Fuori area"), font)
        text.setBrush(QBrush(color))
        text.setZValue(4)
        bounds = text.boundingRect()
        center_x, center_y = frame.x + frame.w / 2, frame.y + frame.h / 2
        scale = min(frame.w * .58 / bounds.width(), frame.h * .19 / bounds.height())
        width, height = bounds.width() * scale, bounds.height() * scale
        text.setScale(scale)
        text.setPos(center_x - width / 2, center_y - height / 2)
        if reverse:
            text.setTransformOriginPoint(bounds.center())
            text.setRotation(180)
        background = scene.addRect(center_x - width * .58, center_y - height * .63, width * 1.16, height * 1.26,
                                   QPen(Qt.PenStyle.NoPen), QBrush(QColor(255, 255, 255, 230)))
        background.setZValue(3)

    def load_xla_preview(self):
        if not self.sheets or self.barcode_busy or not xla_enabled(self.shown_settings):
            return
        s = self.shown_settings
        page = self.sheets[0]
        _, codes = marks_for(page, s)
        unique = {barcode_key(code, s): code for code in codes if xla_placement_fits(page, code)}
        incoming = [(key, code) for key, code in unique.items() if key not in self.barcode_cache][:6]
        if not incoming:
            return
        self.barcode_busy = True

        def load():
            results = []
            for key, code in incoming:
                try:
                    results.append((key, barcode_image(code, s)))
                except (OSError, ValueError) as exc:
                    results.append((key, str(exc)))
            return results

        def ready(results):
            self.barcode_busy = False
            for key, value in results:
                self.barcode_cache[key] = value if isinstance(value, str) else QPixmap.fromImage(ImageQt(value))
            # Keep barcodes for the visible page when trimming old preview assets.
            if len(unique) < 256:
                for key in unique:
                    if key in self.barcode_cache:
                        self.barcode_cache.move_to_end(key)
                while len(self.barcode_cache) > 256:
                    self.barcode_cache.popitem(last=False)
            self.paint_sheet()
            self.load_xla_preview()

        self.run_job(None, load, ready)

    def refresh_preview(self):
        for key in [key for key, value in self.barcode_cache.items() if isinstance(value, str)]:
            del self.barcode_cache[key]
        self.paint_sheet()
        self.load_previews()
        self.load_xla_preview()

    def load_previews(self):
        if not self.sheets or self.thumb_busy:
            return
        sheet = self.sheets[0]
        current = sorted({(f.asset.path, f.asset.page, self.shown_settings.normalize_pdf) for f in sheet.frames})[:160]
        keys = [key for key in current if key not in self.cache]
        if not keys:
            return
        for key in current:
            if key in self.cache:
                self.cache.move_to_end(key)
        self.thumb_busy = True

        def load():
            result = []
            for key in keys[:24]:
                try:
                    result.append((key, thumbnail(*key[:2], normalize_pdf=key[2])))
                except Exception:
                    result.append((key, None))
            return result

        self.run_job(None, load, self.previews_ready)

    def previews_ready(self, result):
        self.thumb_busy = False
        for key, image in result:
            self.cache[key] = QPixmap.fromImage(ImageQt(image)) if image is not None else QPixmap()
        while len(self.cache) > 160:
            self.cache.popitem(last=False)
        self.paint_sheet()
        self.load_previews()

    def zoom_fit(self):
        self.zoom_timer.stop()
        self.view.fit_sheet()



    def choose_destination(self):
        folder = QFileDialog.getExistingDirectory(self, tr("Cartella di destinazione"), self.output_dir.text())
        if folder:
            self.output_dir.setText(folder)
            self.prefs.setValue("output", folder)

    def choose_export(self):
        if not self.assets:
            self.statusBar().showMessage(tr("Aggiungi almeno un’immagine."), 4500)
            return
        try:
            settings = self.settings()
        except ValueError as exc:
            QMessageBox.warning(self, "Impostazioni non valide", str(exc))
            return
        name = Path(self.project_path).stem if self.project_path else "Montaggio"
        path, selected = QFileDialog.getSaveFileName(
            self, tr("Esporta"), str(Path(self.output_dir.text()) / name), "PDF (*.pdf);;TIFF (*.tiff)")
        if not path:
            return
        if Path(path).suffix.lower() not in (".pdf", ".tif", ".tiff"):
            path += ".tiff" if selected.startswith("TIFF") else ".pdf"
        assets = tuple(self.assets)
        language = self.language.code

        def licensed_export():
            LicenseProvider().verify(language)
            return export_job(path, assets, settings)

        self.run_job("Esportazione in corso…", licensed_export, self.export_finished)

    def export_finished(self, paths):
        self.assistant.record_activity({"azione": "esportazione", "file": len(paths)})
        self.statusBar().showMessage(tr("Salvato") + " " + ", ".join(p.name for p in paths), 12000)

    def save_project(self):
        path, _ = QFileDialog.getSaveFileName(self, tr("Salva lavoro"), self.project_path or self.prefs.value("dialogs/projectFolder", ""),
                                              "Lavoro CutManager (*.cutmanager)")
        if not path:
            return
        if not path.lower().endswith(".cutmanager"):
            path += ".cutmanager"
        try:
            doc = {"version": 2, "assets": [asdict(a) for a in self.assets],
                   "settings": asdict(self.settings()), "destination": self.output_dir.text()}
            Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
            self.project_path = path
            self.prefs.setValue("dialogs/projectFolder", str(Path(path).parent))
            self.statusBar().showMessage(f"Lavoro salvato: {path}", 7000)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Salvataggio lavoro", str(exc))

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Apri lavoro"), self.prefs.value("dialogs/projectFolder", ""),
                                             "Lavoro CutManager (*.cutmanager)")
        if not path:
            return
        if self.assets and QMessageBox.question(self, "Apri lavoro", "Sostituire il lavoro corrente?") != QMessageBox.StandardButton.Yes:
            return
        try:
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
            if doc["version"] not in (1, 2):
                raise ValueError("Versione del lavoro non supportata.")
            values = self.migrate_xla(doc["settings"]) if doc["version"] == 1 else doc["settings"]
            s = Settings(**values)
            assets = [Asset(**a) for a in doc["assets"]]
            missing = [a.title for a in assets if not Path(a.path).is_file()]
            if missing:
                raise ValueError("File sorgenti mancanti:\n" + "\n".join(missing))
            self.assets = assets
            self.output_dir.setText(doc.get("destination", ""))
            self.sidebar.apply(s)
            self.project_path = path
            self.prefs.setValue("dialogs/projectFolder", str(Path(path).parent))
            self.project_generation += 1
            self.fill_table()
            self.edit_history.clear()
            self.edit_state = self.job_state()
            self.schedule_rebuild()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Apertura lavoro", str(exc))

    def show_report(self):
        if not self.sheets:
            return
        lines = []
        for sheet in self.sheets:
            lines.append(f"Foglio · {sheet.width:g} × {sheet.height:g} mm")
            for row, frames in enumerate(sheet.rows, 1):
                lines.append(f"  Riga {row} · " + " / ".join(f.asset.title for f in frames))
        message = QMessageBox(self)
        message.setWindowTitle("Rapporto montaggio")
        message.setText(tr("Foglio · %1 copie", len(self.sheets[0].frames)))
        message.setDetailedText("\n".join(lines))
        message.exec()

    def configure_hot_folder(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Hot Folder Settings")
        remember_dialog(dialog, self.prefs, "hotFolder")
        form = QFormLayout(dialog)
        input_path = QLineEdit(self.hot_folder)
        output_path = QLineEdit(self.output_dir.text())

        def path_row(label, field):
            row = QHBoxLayout()
            button = QPushButton("…")

            def choose():
                path = QFileDialog.getExistingDirectory(dialog, label, field.text())
                if path:
                    field.setText(path)

            button.clicked.connect(choose)
            row.addWidget(field)
            row.addWidget(button)
            form.addRow(label, row)

        path_row("In Folder", input_path)
        path_row("Out Folder", output_path)
        automatic = QCheckBox("Esporta il lavoro dopo l’importazione")
        automatic.setChecked(self.hot_export)
        form.addRow(automatic)
        output_format = QComboBox()
        output_format.addItems(["PDF", "TIFF"])
        output_format.setCurrentText(self.hot_format)
        form.addRow("Formato automatico", output_format)
        delay = QSpinBox()
        delay.setRange(0, 3600)
        delay.setSpecialValueText("Disattivato")
        delay.setValue(self.hot_delay)
        form.addRow("Dopo inattività (s)", delay)
        files = QSpinBox()
        files.setRange(0, 1000)
        files.setSpecialValueText("Disattivato")
        files.setValue(self.hot_count)
        form.addRow("Dopo aver ricevuto file", files)
        subs = QCheckBox("Check Sub Folder")
        subs.setChecked(self.hot_subfolders)
        form.addRow(subs)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)

        def save():
            source = Path(input_path.text().strip())
            target = Path(output_path.text().strip())
            if not input_path.text().strip() or not source.is_dir():
                QMessageBox.warning(dialog, "Hot Folder", "Seleziona una cartella di ingresso esistente.")
                return
            if automatic.isChecked() and (not output_path.text().strip() or not target.is_dir()
               or target.resolve() == source.resolve()
               or (subs.isChecked() and target.resolve().is_relative_to(source.resolve()))):
                QMessageBox.warning(dialog, "Hot Folder", "Seleziona una destinazione distinta dalle cartelle monitorate.")
                return
            restart = self.monitor.isActive() and self.hot_folder != str(source.resolve())
            if restart:
                self.monitor.stop()
            self.hot_folder = str(source.resolve())
            self.output_dir.setText(output_path.text())
            self.hot_export = automatic.isChecked()
            self.hot_format = output_format.currentText()
            self.hot_delay, self.hot_count = delay.value(), files.value()
            self.hot_subfolders = subs.isChecked()
            for key, value in (("hotInput", self.hot_folder), ("output", self.output_dir.text()),
                               ("hotExport", self.hot_export), ("hotFormat", self.hot_format),
                               ("hotDelay", self.hot_delay), ("hotCount", self.hot_count),
                               ("hotSubfolders", self.hot_subfolders)):
                self.prefs.setValue(key, value)
            if restart:
                self.start_hot_folder()
            dialog.accept()

        buttons.accepted.connect(save)
        return dialog.exec() == QDialog.DialogCode.Accepted

    def toggle_hot_folder(self, enabled):
        if not enabled:
            self.hot_force = False
            self.monitor.stop()
            self.statusBar().showMessage("Hot folder disattivata.", 5500)
        elif self.hot_folder or self.configure_hot_folder():
            try:
                self.start_hot_folder()
                return
            except ValueError as exc:
                self.statusBar().showMessage(str(exc), 10000)
        if enabled:
            self.sidebar.hot_enabled.blockSignals(True)
            self.sidebar.hot_enabled.setChecked(False)
            self.sidebar.hot_enabled.blockSignals(False)

    def start_hot_folder(self):
        source = Path(self.hot_folder)
        if not source.is_dir():
            raise ValueError("La hot folder non è disponibile. Controlla Settings.")
        if self.hot_export:
            self.hot_destination(source)
        self.hot_done.clear()
        self.hot_seen.clear()
        self.hot_pending.clear()
        self.monitor.start()
        self.statusBar().showMessage(f"Hot folder attiva: {source}", 5500)

    def run_hot_now(self):
        if not self.monitor.isActive():
            self.sidebar.hot_enabled.setChecked(True)
        if self.monitor.isActive():
            self.hot_force = True
            self.scan_hot_folder()

    def scan_hot_folder(self):
        try:
            source = Path(self.hot_folder)
            paths = source.rglob("*") if self.hot_subfolders else source.iterdir()
            for path in sorted(paths):
                if not path.is_file() or path.suffix.lower() not in SUPPORTED:
                    continue
                stat = path.stat()
                token = (stat.st_size, stat.st_mtime_ns)
                key = str(path)
                if token == self.hot_seen.get(key) and (key, token) not in self.hot_done:
                    if self.hot_pending.get(key) != token:
                        self.hot_pending[key] = token
                        self.hot_since = monotonic()
                elif key in self.hot_pending:
                    self.hot_pending.pop(key)
                self.hot_seen[key] = token
            self.flush_hot_folder(source)
        except (OSError, ValueError) as exc:
            self.statusBar().showMessage(f"Hot folder: {exc}")

    def flush_hot_folder(self, source):
        wait = self.hot_delay or self.hot_count
        reached = self.hot_count and len(self.hot_pending) >= self.hot_count
        idle = self.hot_delay and monotonic() - self.hot_since >= self.hot_delay
        if not self.hot_pending or (wait and not (reached or idle or self.hot_force)):
            return
        if self.hot_export:
            destination = self.hot_destination(source)
            settings = self.settings()
            suffix = ".tiff" if self.hot_format == "TIFF" else ".pdf"
        pending = list(self.hot_pending)
        self.hot_force = False
        self.hot_done.update(self.hot_pending.items())
        self.hot_pending.clear()
        if self.hot_export:
            language = self.language.code

            def licensed_hot():
                LicenseProvider().verify(language)
                return self.export_hot(pending, destination, suffix, settings, bool(wait))

            def blocked(exc):
                self.hot_done.difference_update((path, self.hot_seen.get(path)) for path in pending)
                self.sidebar.hot_enabled.setChecked(False)
                self.statusBar().showMessage(tr(str(exc)), 15000)

            self.run_job("Elaborazione hot folder…", licensed_hot,
                         lambda result: self.statusBar().showMessage(result, 15000), blocked)
        else:
            self.import_files(pending)

    def hot_destination(self, source):
        path = self.output_dir.text().strip()
        if not path or not Path(path).is_dir():
            raise ValueError("Scegli una cartella di destinazione per l’esportazione automatica.")
        destination = Path(path).resolve()
        if destination == source.resolve() or (self.hot_subfolders and destination.is_relative_to(source.resolve())):
            raise ValueError("Le cartelle di ingresso e destinazione devono essere distinte.")
        return destination

    @staticmethod
    def export_hot(paths, destination, suffix, settings, batch=False):
        saved, errors = 0, []
        groups = [paths] if batch else ([path] for path in paths)
        for group in groups:
            original = Path(group[0]).stem
            try:
                assets = [asset for path in group for asset in inspect(path)]
                attempt = 1
                reserved = None
                while True:
                    name = original if attempt == 1 else f"{original}-{attempt}"
                    target = destination / (name + suffix)
                    outputs = job_outputs(target, settings)
                    if any(p.exists() for p, _ in outputs):
                        attempt += 1
                        continue
                    if len(outputs) == 1 and outputs[0][0] == target:
                        try:
                            target.touch(exist_ok=False)
                        except FileExistsError:
                            attempt += 1
                            continue
                        reserved = target
                    break
                try:
                    export_job(target, assets, settings)
                except Exception:
                    if reserved is not None:
                        reserved.unlink(missing_ok=True)
                    raise
                saved += 1
            except Exception as exc:
                errors.append(f"{original}: {exc}")
        return f"Hot folder: {saved} file esportati." + (" " + " | ".join(errors) if errors else "")

    def run_job(self, status, operation, done, on_error=None):
        if status:
            self.statusBar().showMessage(tr(status))
        self.jobs.append((self.pool.submit(operation), done, on_error))

    def poll_jobs(self):
        pending = self.jobs
        self.jobs = []
        for future, done, on_error in pending:
            if not future.done():
                self.jobs.append((future, done, on_error))
                continue
            try:
                done(future.result())
            except Exception as exc:
                self.assistant.record_error(exc)
                if on_error:
                    on_error(exc)
                else:
                    QMessageBox.warning(self, "CutManager", str(exc))

    def closeEvent(self, event):
        if any(not future.done() for future, _, _ in self.jobs):
            self.statusBar().showMessage("Attendi il completamento delle operazioni in corso.", 7500)
            event.ignore()
            return
        try:
            self.prefs.setValue("settings", json.dumps(asdict(self.settings())))
            self.prefs.setValue("xlaSettingsV1", True)
        except ValueError:
            pass
        self.cancel_table_drag()
        self.save_workspace()
        self.assistant.cancel()
        self.assistant.guide.close()
        self.assistant.guide.robot.hide()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("CutManager")
    app.setWindowIcon(QIcon(str(ASSETS / "CutManager.ico")))
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 9))
    app.setStyleSheet(STYLE)
    window = Window()
    app.setQuitOnLastWindowClosed(False)
    dialog = ProtectionDialog(window, ASSETS / "CutManagerSplash.png", startup=True)
    QTimer.singleShot(0, dialog.start)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        sys.exit(0)
    window.show()
    app.setQuitOnLastWindowClosed(True)
    if not window.active_license:
        window.statusBar().showMessage(tr("Modalità demo · Licenza DevStudio non disponibile"), 9000)
    if len(sys.argv) > 1:
        window.import_files(sys.argv[1:])
    sys.exit(app.exec())
