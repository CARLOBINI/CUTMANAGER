from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
from itertools import count
from math import ceil, isfinite, log2
from pathlib import Path
import sys
from time import monotonic

from PIL.ImageQt import ImageQt
from PySide6.QtCore import QMarginsF, QPointF, QRectF, QSettings, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QTransform, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog,
    QFileDialog, QFrame, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QSizePolicy, QSlider, QSplitter, QStackedWidget, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .config_dialogs import HotFolderDialog
from .export_panel import ExportPanel
from .hot_folder import HotInbox, fingerprint
from .layout import (
    Asset, Settings, XLA_BARCODE_HEIGHT, XLA_BARCODE_WIDTH, XLA_CONTROL_OFFSET,
    image_tiles, impose, index_for, marks_for, notes_for, xla_enabled, xla_placement_fits,
)
from .formats import SOURCE_FILTERS, SUPPORTED
from .output import barcode_image, barcode_key, export_job, inspect, job_outputs, thumbnail
from .panel_integration import choose_panels
from .sidebar import Sidebar
from .i18n import Language, tr
from .assistant import Assistant
from .licensing import LicenseProvider
from .protection import ProtectionDialog
from .toolbar import ArtworkButton, XojoToolbar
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
        self.export_ids = count()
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
        self.hot_inbox = None
        self.hot_members = {}
        self.hot_since = 0.0
        self.hot_exporting = False
        self.hot_error = ""
        self.hot_notice = ""
        self.hot_last = None
        self.hot_subfolders = self.prefs.value("hotSubfolders", False, type=bool)
        self.hot_delay = self.prefs.value("hotDelay", 0, type=int)
        self.hot_count = self.prefs.value("hotCount", 0, type=int)
        self.hot_length = self.prefs.value("hotLength", 0, type=int)
        self.hot_priority = self.prefs.value("hotPriority", 0, type=int)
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
        self.monitor = QTimer(self, interval=1000)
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
            ("panels-open", "Pannellizzazione e Mosaico", self.open_panel_tools),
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
        menu.addAction("Pannellizzazione e Mosaico", self.open_panel_tools)
        menu.addAction("Rapporto", self.show_report)
        edit = self.edit_menu = self.menuBar().addMenu("&Modifica")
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
        self.show_hot_status()
        self.right_tabs.setTabText(0, tr("Immagini del lavoro"))
        self.right_tabs.setTabText(1, tr("File generati"))
        self.export_panel.retranslate()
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
        if self.hot_locked():
            return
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
        self.right_tabs = QTabWidget()
        self.right_tabs.setMinimumWidth(330)
        widget = QWidget()
        column = QVBoxLayout(widget)
        column.setContentsMargins(2, 4, 2, 2)
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("guide_images")
        self.image_edit_triggers = self.table.editTriggers()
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
        self.image_actions = []
        buttons.setSpacing(2)
        for key, name, label, action in (
            ("edit", "editImageData", "Modifica dati immagini", self.edit_selection),
            ("delete", "deleteAllImages", "Elimina tutte", self.remove_all),
            ("delete", "deleteSelectedImages", "Elimina selezione", self.remove),
        ):
            group = QHBoxLayout()
            group.setSpacing(1)
            caption = QLabel(label, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            caption.setWordWrap(True)
            caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            group.addWidget(caption, 1)
            button = ArtworkButton(ASSETS / "job-buttons", key, label, action, size=(43, 43), object_name=name)
            self.image_actions.append(button)
            group.addWidget(button)
            buttons.addLayout(group, 1)
        column.addLayout(buttons)
        for label, action in (("Modifica dati immagini", self.edit_selection), ("Sposta in alto", lambda: self.move(-1)),
                              ("Sposta in basso", lambda: self.move(1)), ("Ruota selezione", self.rotate),
                              ("Duplica selezione", self.duplicate), ("Elimina selezione", self.remove)):
            menu_item = QAction(label, self.table)
            menu_item.triggered.connect(action)
            self.table.addAction(menu_item)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.total_info = QLabel("0 immagini")
        column.addWidget(self.total_info)
        self.export_panel = ExportPanel()
        self.right_tabs.addTab(widget, tr("Immagini del lavoro"))
        self.right_tabs.addTab(self.export_panel, tr("File generati"))
        return self.right_tabs

    def edit_selection(self):
        selected = self.selection()
        if selected:
            row = self.table.currentRow()
            row = row if row in selected else selected[0]
            col = max(1, self.table.currentColumn())
            item = self.table.item(row, col)
            self.table.setCurrentCell(row, col)
            self.table.setFocus()
            self.table.editItem(item)

    def remove_all(self):
        if not self.assets:
            return
        answer = QMessageBox.question(self, tr("Elimina tutte"), tr("Eliminare tutte le immagini del lavoro?"))
        if answer == QMessageBox.StandardButton.Yes:
            self.assets.clear()
            self.fill_table()
            self.changed()

    def open_panel_tools(self):
        if self.hot_locked():
            return
        index = self.table.currentRow()
        selected = self.assets[index] if 0 <= index < len(self.assets) else None
        assets = choose_panels(self, selected)
        if assets:
            first = len(self.assets)
            self.assets.extend(assets)
            self.right_tabs.setCurrentIndex(0)
            self.fill_table(first)
            self.changed()
            self.assistant.record_activity({"azione": "pannelli e mosaico", "file": len(assets)})

    def choose_files(self):
        if self.hot_locked():
            return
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
            if new and self.monitor.isActive():
                self.hot_since = monotonic()
            for asset in new:
                self.cache.pop((asset.path, asset.page, False), None)
                self.cache.pop((asset.path, asset.page, True), None)
            self.fill_table()
            self.changed()
            if errors:
                QMessageBox.warning(self, tr("Alcuni file non sono stati aperti"), "\n".join(errors))

        self.run_job("Lettura file…", scan, done)

    def dragEnterEvent(self, event):
        if not self.hot_locked() and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        if self.hot_locked():
            return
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
        if self.hot_locked() or not self.sheets or self.shown_revision != self.revision:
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
        if self.hot_locked():
            return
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
                self.assets = [asset if asset.panel_ready else
                               replace(asset, manual_width=0, manual_height=0, manual_row_start=False)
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
        if self.monitor.isActive() and self.assets and not self.hot_exporting:
            self.hot_error = str(error)
            self.show_hot_status()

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
        if self.monitor.isActive() and self.hot_length:
            self.process_hot_table()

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
        if self.hot_locked():
            return
        folder = QFileDialog.getExistingDirectory(self, tr("Cartella di destinazione"), self.output_dir.text())
        if folder:
            self.output_dir.setText(folder)
            self.prefs.setValue("output", folder)

    def choose_export(self):
        if self.hot_locked():
            return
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
        path = Path(path)
        self.right_tabs.setCurrentWidget(self.export_panel)
        run = next(self.export_ids)
        report = self.export_panel.reported.emit
        try:
            targets = [target for target, _ in job_outputs(path, settings)]
        except ValueError as exc:
            self.assistant.record_error(exc)
            report(run, path, None, str(exc))
            self.statusBar().showMessage(tr(str(exc)), 12000)
            return
        for target in targets:
            report(run, target, None, None)
        assets = tuple(self.assets)
        language = self.language.code

        def licensed_export():
            LicenseProvider().verify(language)
            return export_job(path, assets, settings, lambda target, value: report(run, target, value, None))

        def saved(paths):
            for target in paths:
                report(run, target, 100, None)
            self.export_finished(paths)

        def failed(exc):
            for target in targets:
                report(run, target, None, str(exc))
            self.statusBar().showMessage(tr(str(exc)), 12000)

        self.run_job("Esportazione in corso…", licensed_export, saved, failed)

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
        if self.hot_locked():
            return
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

    def hot_locked(self):
        return self.monitor.isActive() or self.hot_exporting

    def update_hot_controls(self):
        active = self.monitor.isActive()
        locked = self.hot_locked()
        self.sidebar.set_hot_active(locked)
        self.sidebar.hot_enabled.setEnabled(active or not self.hot_exporting)
        self.sidebar.hot_run.setEnabled(not self.hot_exporting)
        self.edit_menu.setEnabled(not locked)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers if locked else self.image_edit_triggers)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu if locked else Qt.ContextMenuPolicy.ActionsContextMenu)
        for button in self.image_actions:
            button.setEnabled(not locked)

    def configure_hot_folder(self):
        if self.hot_locked():
            return False
        dialog = HotFolderDialog(self, self.hot_folder, self.output_dir.text(), self.hot_delay,
                                 self.hot_count, self.hot_length, self.hot_priority, self.hot_subfolders)
        remember_dialog(dialog, self.prefs, "hotFolderConfiguration")

        def save():
            source = Path(dialog.source.text().strip())
            target = Path(dialog.target.text().strip())
            if not dialog.source.text().strip() or not source.is_dir():
                QMessageBox.warning(dialog, "Hot Folder", tr("Seleziona una cartella di ingresso esistente."))
                return
            if not dialog.target.text().strip() or not target.is_dir() or target.resolve() == source.resolve():
                QMessageBox.warning(dialog, "Hot Folder", tr("Seleziona una destinazione distinta dalle cartelle monitorate."))
                return
            self.hot_folder = str(source.resolve())
            self.output_dir.setText(str(target.resolve()))
            self.hot_delay = dialog.delay.value() if dialog.after_delay.isChecked() else 0
            self.hot_count = dialog.count.value() if dialog.after_count.isChecked() else 0
            self.hot_length = dialog.length.value() if dialog.after_length.isChecked() else 0
            self.hot_priority = dialog.priority.value() if dialog.after_priority.isChecked() else 0
            self.hot_subfolders = dialog.subfolders.isChecked()
            for key, value in (("hotInput", self.hot_folder), ("output", self.output_dir.text()),
                               ("hotDelay", self.hot_delay), ("hotCount", self.hot_count),
                               ("hotLength", self.hot_length), ("hotPriority", self.hot_priority),
                               ("hotSubfolders", self.hot_subfolders)):
                self.prefs.setValue(key, value)
            dialog.accept()

        dialog.apply.clicked.connect(save)
        return dialog.exec() == QDialog.DialogCode.Accepted

    def toggle_hot_folder(self, enabled):
        if not enabled:
            self.monitor.stop()
            self.update_hot_controls()
            self.statusBar().showMessage(tr("Hot folder disattivata."), 5500)
            return
        if self.hot_folder or self.configure_hot_folder():
            try:
                self.start_hot_folder()
                return
            except ValueError as exc:
                self.statusBar().showMessage(tr(str(exc)), 10000)
        with QSignalBlocker(self.sidebar.hot_enabled):
            self.sidebar.hot_enabled.setChecked(False)

    def start_hot_folder(self):
        source = Path(self.hot_folder).resolve()
        target = Path(self.output_dir.text()).resolve()
        if not self.hot_folder or not source.is_dir():
            raise ValueError("La hot folder non è disponibile. Controlla Settings.")
        if not self.output_dir.text().strip() or not target.is_dir() or source == target:
            raise ValueError("Seleziona una destinazione distinta dalle cartelle monitorate.")
        self.settings()
        inbox = self.hot_inbox
        if inbox is None or (inbox.source, inbox.destination, inbox.subfolders) != (source, target, self.hot_subfolders):
            self.hot_inbox = HotInbox(source, target, self.hot_subfolders)
        table_paths = {Path(asset.path) for asset in self.assets}
        for path in self.hot_members.keys() - table_paths:
            self.hot_members.pop(path)
            self.hot_inbox.read.pop(path, None)
        self.hot_since = monotonic()
        self.hot_error = self.hot_notice = ""
        self.hot_last = None
        self.cancel_table_drag()
        self.monitor.start()
        self.update_hot_controls()
        self.show_hot_status()
        self.scan_hot_folder()

    def run_hot_now(self):
        if not self.monitor.isActive():
            self.sidebar.hot_enabled.setChecked(True)
        if self.monitor.isActive() and self.assets and not self.hot_exporting:
            self.right_tabs.setCurrentWidget(self.export_panel)
            self.start_hot_export()
        elif self.monitor.isActive() and not self.hot_exporting:
            self.statusBar().showMessage(tr("Nessuna immagine pronta sul tavolo."), 4000)

    def scan_hot_folder(self):
        inbox = self.hot_inbox
        self.show_hot_status()
        if inbox.busy or self.hot_exporting:
            return
        inbox.busy = True
        on_table = {Path(asset.path) for asset in self.assets}
        on_table.update(path for path, _, _ in inbox.ready)

        def scanned(result):
            inbox.busy = False
            inbox.seen, inbox.read, ready, errors = result
            inbox.ready.extend(ready)
            if inbox is not self.hot_inbox or not self.monitor.isActive():
                return
            if errors:
                self.hot_notice = errors[0]
                self.statusBar().showMessage(self.hot_notice, 10000)
            self.process_hot_table()

        def scan_failed(exc):
            inbox.busy = False
            if inbox is self.hot_inbox and self.monitor.isActive():
                self.hot_notice = str(exc)
                self.show_hot_status()

        self.run_job(None, lambda: inbox.scan(on_table), scanned, scan_failed)

    def hot_delay_limit(self):
        priority = self.hot_priority and any("_high" in Path(asset.path).stem.casefold() for asset in self.assets)
        return (self.hot_priority, True) if priority else (self.hot_delay, False)

    def process_hot_table(self):
        if self.hot_exporting or self.hot_error:
            self.show_hot_status()
            return
        inbox = self.hot_inbox
        if self.hot_length and self.assets and self.shown_revision != self.revision:
            self.show_hot_status()
            return
        if self.assets and self.hot_length and self.sheets:
            height = self.sheets[0].height / 10
            if height >= self.hot_length:
                if height > self.hot_length and self.hot_last:
                    first, item = self.hot_last
                    if first > 0:
                        path, _, assets = item
                        del self.assets[first:first + len(assets)]
                        self.hot_members.pop(path, None)
                        inbox.ready.appendleft(item)
                        self.fill_table()
                        self.schedule_rebuild()
                self.start_hot_export()
                return
        self.hot_last = None
        while inbox.ready and (not self.hot_count or len(self.assets) < self.hot_count):
            path, token, assets = item = inbox.ready.popleft()
            if inbox.seen.get(path) != token:
                continue
            first = len(self.assets)
            self.hot_members[path] = token
            self.assets.extend(assets)
            for asset in assets:
                self.cache.pop((asset.path, asset.page, False), None)
                self.cache.pop((asset.path, asset.page, True), None)
            self.hot_since = monotonic()
            if self.hot_length:
                self.hot_last = first, item
                break
        if self.table.rowCount() != len(self.assets):
            self.fill_table()
            self.schedule_rebuild()
        if self.hot_last is None and self.assets:
            delay, _ = self.hot_delay_limit()
            reached = self.hot_count and len(self.assets) >= self.hot_count
            idle = delay and not inbox.busy and not inbox.ready and monotonic() - self.hot_since >= delay
            if reached or idle:
                self.start_hot_export()
                return
        self.show_hot_status()

    def show_hot_status(self):
        if not self.hot_locked():
            return
        delay, priority = self.hot_delay_limit()
        items = []
        if delay:
            elapsed = min(delay, int(monotonic() - self.hot_since)) if self.assets else 0
            items.append(tr("Priorità: %1/%2 sec" if priority else "Inattività: %1/%2 sec", elapsed, delay))
        if self.hot_count:
            items.append(tr("Immagini: %1/%2", len(self.assets), self.hot_count))
        if self.hot_length:
            height = self.sheets[0].height / 10 if self.assets and self.sheets else 0
            items.append(tr("Lunghezza: %1/%2 cm", f"{height:g}", self.hot_length))
        if self.hot_priority and not priority:
            items.append(tr("Priorità: in attesa di un file _high"))
        if self.hot_exporting:
            items.insert(0, tr("Elaborazione PDF in corso…"))
        elif self.hot_error:
            items.insert(0, tr("Esportazione da riprovare con Avvia ora"))
        elif not self.assets:
            items.insert(0, tr("In attesa di immagini"))
        elif not items:
            items.append(tr("In attesa di Avvia ora"))
        if self.hot_notice:
            items.append(self.hot_notice)
        self.sidebar.hot_status.setText("\n".join(items))
        self.sidebar.hot_status.setToolTip(self.hot_error or self.hot_notice)

    def start_hot_export(self):
        inbox = self.hot_inbox
        batch = tuple(self.assets)
        self.hot_last = None
        paths = {Path(asset.path) for asset in batch}
        members = {path: token for path, token in self.hot_members.items()
                   if path in paths and path.is_relative_to(inbox.source)}
        run = next(self.export_ids)
        report = self.export_panel.reported.emit
        original = Path(batch[0].path).stem
        target = inbox.destination / (original + ".pdf")
        outputs = [target]

        def failed(exc):
            for path in outputs:
                report(run, path, None, str(exc))
            self.hot_exporting = False
            self.hot_error = str(exc)
            self.update_hot_controls()
            self.show_hot_status()
            self.statusBar().showMessage(tr(str(exc)), 15000)

        try:
            settings = self.settings()
            for sequence in count(1):
                name = original if sequence == 1 else f"{original}-{sequence}"
                target = inbox.destination / (name + ".pdf")
                outputs = [path for path, _ in job_outputs(target, settings)]
                if not any(path.exists() for path in outputs):
                    break
        except (OSError, ValueError) as exc:
            self.assistant.record_error(exc)
            failed(exc)
            return

        self.hot_exporting = True
        self.hot_error = self.hot_notice = ""
        self.update_hot_controls()
        self.show_hot_status()
        for path in outputs:
            report(run, path, None, None)
        language = self.language.code

        def generate():
            LicenseProvider().verify(language)
            for path, token in members.items():
                if fingerprint(path) != token:
                    raise ValueError(f"{path.name}: il file è cambiato dopo l’importazione.")
            reserved = len(outputs) == 1 and outputs[0] == target
            if reserved:
                target.touch(exist_ok=False)
            try:
                files = export_job(target, batch, settings, lambda path, value: report(run, path, value, None))
            except Exception:
                if reserved:
                    target.unlink(missing_ok=True)
                raise
            return files, inbox.archive(members)

        def saved(result):
            files, errors = result
            for path in files:
                report(run, path, 100, None)
            del self.assets[:len(batch)]
            for path in members:
                self.hot_members.pop(path, None)
            self.fill_table()
            self.edit_history.clear()
            self.edit_state = self.job_state()
            self.schedule_rebuild()
            self.hot_exporting = False
            if errors:
                self.hot_notice = tr("PDF salvato. Impossibile archiviare: %1", errors[0])
            self.hot_since = monotonic()
            self.update_hot_controls()
            self.show_hot_status()
            self.export_finished(files)
            if self.monitor.isActive():
                self.process_hot_table()

        self.run_job("Elaborazione hot folder…", generate, saved, failed)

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
    if window.sidebar.hot_start.isChecked() and window.hot_folder:
        window.sidebar.hot_enabled.setChecked(True)
    sys.exit(app.exec())
