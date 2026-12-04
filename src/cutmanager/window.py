from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys

from PIL.ImageQt import ImageQt
from PySide6.QtCore import QMarginsF, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QSplitter, QTabWidget, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from .layout import Asset, Settings, content_rect, formats_from_text, impose, marks_for
from .output import SUPPORTED, export, inspect, thumbnail

ASSETS = Path(__file__).with_name("assets")
STYLE = """
QMainWindow { background:#e1e1e1; }
QFrame#toolbar { background:#c7c7c7; border-bottom:1px solid #969696; }
QToolButton { color:#202020; padding:2px; }
QToolButton:hover { background:#e6e6e6; }
QHeaderView::section { background:#dedede; border:0; border-right:1px solid #bbb; padding:6px; }
QTableWidget { background:#fff; alternate-background-color:#f0f0f0; }
QLabel#sheetInfo { padding:5px; background:#ddd; }
"""


class Preview(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#858585"))
        self.setRenderHints(QPainter.RenderHint.Antialiasing |
                            QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.auto_fit = True

    def fit_page(self):
        self.auto_fit = True
        self.setTransform(QTransform().rotate(180 if self.property("reverse") else 0))
        if not self.sceneRect().isEmpty():
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.auto_fit:
            self.fit_page()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.auto_fit = False
            factor = 1.18 if event.angleDelta().y() > 0 else 1 / 1.18
            if 0.02 < self.transform().m11() * factor < 80:
                self.scale(factor, factor)
            event.accept()
        else:
            super().wheelEvent(event)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.prefs = QSettings("DevStudio", "CutManager")
        self.assets, self.sheets, self.jobs = [], [], []
        self.cache = OrderedDict()
        self.controls = {}
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="CutManager")
        self.thumb_busy = False
        self.project_path = None
        self.hot_folder = ""
        self.hot_seen = {}
        self.hot_done = set()
        self.revision = 0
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
        self.statusBar().showMessage("Apri immagini e PDF oppure trascinali nella finestra.")
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.toolbar())
        splitter = QSplitter()
        layout.addWidget(splitter, 1)
        splitter.addWidget(self.options())
        splitter.addWidget(self.center())
        splitter.addWidget(self.file_panel())
        splitter.setSizes([295, 790, 390])
        splitter.setStretchFactor(1, 1)
        splitter.setCollapsible(1, False)
        self.make_menu()
        try:
            self.apply_settings(Settings(**json.loads(self.prefs.value("settings", "{}"))))
        except (TypeError, ValueError):
            self.apply_settings(Settings())

    def toolbar(self):
        frame = QFrame(objectName="toolbar")
        row = QHBoxLayout(frame)
        row.setContentsMargins(9, 3, 10, 4)
        row.setSpacing(4)
        for icon, label, action in (
            ("open", "Apri file", self.choose_files), ("hotfolder", "Hot folder", self.configure_hot_folder),
            ("destination", "Destinazione", self.choose_destination), ("tile", "Impagina", self.rebuild),
            ("preview", "Anteprima", self.zoom_fit), ("export", "Esporta", self.choose_export),
            ("report", "Rapporto", self.show_report),
        ):
            if icon == "report":
                row.addStretch()
            button = QToolButton()
            button.setIcon(QIcon(str(ASSETS / (icon + ".png"))))
            button.setIconSize(QSize(78, 64))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setText(label)
            button.setToolTip(label)
            button.clicked.connect(action)
            row.addWidget(button)
        return frame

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
        edit = self.menuBar().addMenu("&Modifica")
        edit.addAction("Duplica selezione", self.duplicate)
        edit.addAction("Ruota selezione", self.rotate)
        edit.addAction("Rimuovi selezione", self.remove)
        edit.addAction("Ripristina impostazioni", self.reset)

    def options(self):
        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(275)
        area = self.option_page("Area")
        for label, field in (("Larghezza", "width"), ("Altezza", "height"),
                             ("Altezza minima", "minimum_height")):
            self.number(area, label, field, 10, 10000)
        self.check(area, "Altezza automatica", "automatic_height")
        for label, field in (("Margine alto", "top"), ("Margine basso", "bottom"),
                             ("Margine sinistro", "left"), ("Margine destro", "right"),
                             ("Step X", "gap_x"), ("Step Y", "gap_y")):
            self.number(area, label, field, 0, 1000)

        order = self.option_page("Imponi")
        self.combo(order, "Metodo", "mode", ["Originale", "Tolleranza", "Formato fisso", "Lista formati"])
        self.number(order, "Tolleranza", "tolerance", 0, 100)
        self.number(order, "Larghezza formato", "format_width", 1, 10000)
        self.number(order, "Altezza formato", "format_height", 1, 10000)
        self.number(order, "Immagini per riga", "max_columns", 1, 100, integer=True)
        self.combo(order, "Scala contenuto", "fit", ["Adatta", "Riempi", "Originale"])
        self.check(order, "Mantieni orientamento", "keep_orientation")
        self.check(order, "Ordine di inserimento", "insertion_order")
        self.check(order, "Inverti direzione", "reverse")
        self.check(order, "Consenti formato più piccolo", "allow_overflow")
        self.formats = QPlainTextEdit()
        self.formats.setMaximumHeight(78)
        self.formats.setPlaceholderText("210 × 297\n300 × 400")
        self.formats.textChanged.connect(self.changed)
        order.addRow("Formati (mm)", self.formats)

        marks = self.option_page("Marche")
        self.combo(marks, "Tipo", "marks", ["Fotoba", "Fotoba + CutContour", "Crocini", "Nessuna"])
        self.number(marks, "White Gap", "white_gap", 0, 100)
        self.check(marks, "Ometti ultima marca", "omit_last")
        self.check(marks, "Marche in CMYK", "cmyk_marks")
        self.line(marks, "Spot White", "white_spot")
        self.number(marks, "Abbondanza per lato", "bleed", 0, 20)
        self.number(marks, "Spessore bordo", "border", 0, 20)
        self.border_color = QPushButton()
        self.border_color.clicked.connect(self.pick_color)
        marks.addRow("Colore bordo", self.border_color)
        self.check(marks, "Nome immagine", "label")
        self.check(marks, "Inserisci barcode Fotoba", "barcode")
        self.number(marks, "ID ordine", "order_id", 0, 65535, integer=True)
        self.line(marks, "Cache PNG", "barcode_cache")
        self.line(marks, "URL servizio", "barcode_url")

        out = self.option_page("Output")
        self.number(out, "Risoluzione TIFF (dpi)", "dpi", 36, 720, integer=True)
        self.output_dir = QLineEdit(self.prefs.value("output", ""))
        self.output_dir.setPlaceholderText("Cartella di destinazione")
        out.addRow(self.output_dir)
        button = QPushButton("Scegli cartella…")
        button.clicked.connect(self.choose_destination)
        out.addRow(button)
        self.hot_export = QCheckBox("Esporta dalla hot folder")
        self.hot_export.setChecked(self.prefs.value("hotExport", False, type=bool))
        self.hot_export.toggled.connect(lambda value: self.prefs.setValue("hotExport", value))
        out.addRow(self.hot_export)
        self.hot_format = QComboBox()
        self.hot_format.addItems(["PDF", "TIFF"])
        self.hot_format.setCurrentText(self.prefs.value("hotFormat", "PDF"))
        self.hot_format.currentTextChanged.connect(lambda value: self.prefs.setValue("hotFormat", value))
        out.addRow("Formato automatico", self.hot_format)
        return self.tabs

    def option_page(self, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        form = QFormLayout(page)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, title)
        return form

    def number(self, form, label, field, low, high, integer=False):
        w = QSpinBox() if integer else QDoubleSpinBox()
        if not integer:
            w.setDecimals(2)
            w.setSuffix(" mm")
        w.setRange(low, high)
        w.valueChanged.connect(self.changed)
        self.controls[field] = w
        form.addRow(label, w)

    def combo(self, form, label, field, values):
        w = QComboBox()
        w.addItems(values)
        w.currentTextChanged.connect(self.changed)
        self.controls[field] = w
        form.addRow(label, w)

    def check(self, form, label, field):
        w = QCheckBox(label)
        w.toggled.connect(self.changed)
        self.controls[field] = w
        form.addRow(w)

    def line(self, form, label, field):
        w = QLineEdit()
        w.editingFinished.connect(self.changed)
        self.controls[field] = w
        form.addRow(label, w)

    def apply_settings(self, s):
        for key, w in self.controls.items():
            w.blockSignals(True)
            value = getattr(s, key)
            if isinstance(w, QCheckBox):
                w.setChecked(value)
            elif isinstance(w, QComboBox):
                w.setCurrentText(value)
            elif isinstance(w, QLineEdit):
                w.setText(value)
            else:
                w.setValue(value)
            w.blockSignals(False)
        self.formats.blockSignals(True)
        self.formats.setPlainText("\n".join(f"{w:g} × {h:g}" for w, h in s.formats))
        self.formats.blockSignals(False)
        self.set_color(s.border_color)

    def set_color(self, color):
        self.border_color.setText(color)
        self.border_color.setStyleSheet(f"border: 2px solid {QColor(color).name()}; padding: 3px;")

    def pick_color(self):
        color = QColorDialog.getColor(QColor(self.border_color.text()), self)
        if color.isValid():
            self.set_color(color.name())
            self.changed()

    def settings(self):
        values = {}
        for key, w in self.controls.items():
            if isinstance(w, QCheckBox):
                values[key] = w.isChecked()
            elif isinstance(w, QComboBox):
                values[key] = w.currentText()
            elif isinstance(w, QLineEdit):
                values[key] = w.text().strip()
            else:
                values[key] = w.value()
        try:
            values["formats"] = formats_from_text(self.formats.toPlainText())
        except ValueError:
            if values["mode"] == "Lista formati":
                raise
        return Settings(**values, border_color=self.border_color.text())

    def reset(self):
        self.apply_settings(Settings())
        self.changed()



    def center(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(4, 4, 4, 4)
        self.view = Preview()
        layout.addWidget(self.view, 1)
        bar = QHBoxLayout()
        self.sheet_info = QLabel("Nessuna pagina", objectName="sheetInfo")
        bar.addWidget(self.sheet_info, 1)
        self.page_number = QSpinBox()
        self.page_number.setRange(1, 1)
        self.page_number.valueChanged.connect(self.zoom_fit)
        bar.addWidget(QLabel("Pagina"))
        bar.addWidget(self.page_number)
        zoom = QPushButton("Adatta")
        zoom.clicked.connect(self.zoom_fit)
        bar.addWidget(zoom)
        layout.addLayout(bar)
        return widget

    def file_panel(self):
        widget = QWidget()
        widget.setMinimumWidth(330)
        column = QVBoxLayout(widget)
        column.addWidget(QLabel("Immagini del lavoro"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Nome", "L mm", "H mm", "Copie", "°"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnWidth(0, 144)
        for n in range(1, 5):
            self.table.setColumnWidth(n, 54)
        self.table.verticalHeader().setVisible(False)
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
        paths, _ = QFileDialog.getOpenFileNames(self, "Apri sorgenti", "", "PDF e immagini (*.pdf *.jpg *.jpeg *.tif *.tiff *.png *.bmp *.webp)")
        if paths:
            self.import_files(paths)

    def import_files(self, paths):
        def scan():
            new, errors = [], []
            for path in paths:
                try:
                    new.extend(inspect(path))
                except Exception as exc:
                    errors.append(f"{Path(path).name}: {exc}")
            return new, errors

        def done(result):
            new, errors = result
            self.assets.extend(new)
            for asset in new:
                self.cache.pop((asset.path, asset.page), None)
            self.fill_table()
            self.changed()
            if errors:
                QMessageBox.warning(self, "Alcuni file non sono stati aperti", "\n".join(errors))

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
            elif path.suffix.lower() in SUPPORTED:
                paths.append(str(path))
        if paths:
            event.acceptProposedAction()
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
        self.total_info.setText(f"{len(self.assets)} soggetti · {sum(a.copies for a in self.assets)} copie")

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
            self.assets[index] = replace(self.assets[index], **{fields[col - 1]: value})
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
            self.assets[index] = replace(a, rotation=(a.rotation + 90) % 360)
        self.fill_table(selection[0] if selection else -1)
        self.changed()

    def move(self, offset):
        index = self.table.currentRow()
        target = index + offset
        if 0 <= index < len(self.assets) and 0 <= target < len(self.assets):
            self.assets[index], self.assets[target] = self.assets[target], self.assets[index]
            self.fill_table(target)
            self.changed()

    def changed(self, *_):
        self.revision += 1
        self.debounce.start()

    def rebuild(self):
        self.revision += 1
        version = self.revision
        try:
            s = self.settings()
        except ValueError as exc:
            self.statusBar().showMessage(str(exc))
            return
        assets = tuple(self.assets)
        self.run_job("Calcolo impaginazione…", lambda: impose(assets, s),
                     lambda sheets: self.show_plan(version, sheets, s),
                     on_error=lambda exc: self.statusBar().showMessage(str(exc)) if version == self.revision else None)

    def show_plan(self, version, sheets, settings):
        if version != self.revision:
            return
        self.sheets, self.shown_settings = sheets, settings
        self.page_number.blockSignals(True)
        self.page_number.setMaximum(max(1, len(sheets)))
        self.page_number.blockSignals(False)
        self.zoom_fit()
        self.statusBar().showMessage(f"{len(sheets)} pagine impaginate." if sheets else "Apri file per iniziare.")

    def paint_sheet(self):
        scene = self.view.scene()
        scene.clear()
        if not self.sheets:
            self.sheet_info.setText("Nessuna pagina")
            scene.setSceneRect(QRectF())
            return
        s = self.shown_settings
        sheet = self.sheets[self.page_number.value() - 1]
        self.view.setProperty("reverse", s.reverse)
        rect = QRectF(0, 0, sheet.width, sheet.height)
        none = QPen(Qt.PenStyle.NoPen)
        scene.addRect(rect, none, QBrush(Qt.GlobalColor.white))
        scene.setSceneRect(rect.marginsAdded(QMarginsF(9, 9, 9, 9)))
        selected = {self.assets[i] for i in self.selection() if i < len(self.assets)}
        for frame in sheet.frames:
            key = (frame.asset.path, frame.asset.page)
            clip = scene.addRect(frame.x, frame.y, frame.w, frame.h, none, QBrush(QColor("#ededed")))
            clip.setFlag(clip.GraphicsItemFlag.ItemClipsChildrenToShape)
            pix = self.cache.get(key)
            if pix is not None and not pix.isNull():
                display = pix.transformed(QTransform().rotate(frame.rotation))
                x, y, w, h = content_rect(frame, s)
                item = scene.addPixmap(display)
                item.setParentItem(clip)
                item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                item.setPos(x, y)
                item.setTransform(QTransform.fromScale(w / display.width(), h / display.height()))
            if frame.asset in selected or s.border:
                pen = QPen(QColor("#367bd8" if frame.asset in selected else s.border_color))
                pen.setWidthF(0 if frame.asset in selected else 2 * s.border)
                scene.addRect(frame.x, frame.y, frame.w, frame.h, pen)
        marks, barcodes = marks_for(sheet, s)
        for mark in marks:
            if mark.color == "contour":
                scene.addRect(mark.x, mark.y, mark.w, mark.h, QPen(QColor("#d00085"), 0))
            else:
                scene.addRect(mark.x, mark.y, mark.w, mark.h, none, QBrush(QColor(mark.color)))
        if s.barcode:
            for code in barcodes:
                if 0 <= code.x <= sheet.width - 121:
                    pen = QPen(QColor("#56768b"), 0, Qt.PenStyle.DashLine)
                    scene.addRect(code.x, code.y, 121, 12, pen, QBrush())
        self.sheet_info.setText(f"{sheet.width:g} × {sheet.height:g} mm  ·  {len(sheet.rows)} righe  ·  {len(sheet.frames)} copie")

    def load_previews(self):
        if not self.sheets or self.thumb_busy:
            return
        sheet = self.sheets[self.page_number.value() - 1]
        current = sorted({(f.asset.path, f.asset.page) for f in sheet.frames})[:160]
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
                    result.append((key, thumbnail(*key)))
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

    def zoom_fit(self, *_):
        self.paint_sheet()
        self.load_previews()
        self.view.fit_page()



    def choose_destination(self):
        folder = QFileDialog.getExistingDirectory(self, "Cartella di destinazione", self.output_dir.text())
        if folder:
            self.output_dir.setText(folder)
            self.prefs.setValue("output", folder)

    def choose_export(self):
        if not self.assets:
            self.statusBar().showMessage("Aggiungi almeno un’immagine.", 4500)
            return
        try:
            settings = self.settings()
        except ValueError as exc:
            QMessageBox.warning(self, "Impostazioni non valide", str(exc))
            return
        name = Path(self.project_path).stem if self.project_path else "Montaggio"
        path, selected = QFileDialog.getSaveFileName(
            self, "Esporta", str(Path(self.output_dir.text()) / name), "PDF (*.pdf);;TIFF (*.tiff)")
        if not path:
            return
        if Path(path).suffix.lower() not in (".pdf", ".tif", ".tiff"):
            path += ".tiff" if selected.startswith("TIFF") else ".pdf"
        assets = tuple(self.assets)
        self.run_job("Esportazione in corso…", lambda: export(path, impose(assets, settings), settings),
                     lambda _: self.statusBar().showMessage(f"Salvato {path}", 12000))

    def save_project(self):
        path, _ = QFileDialog.getSaveFileName(self, "Salva lavoro", self.project_path or "", "Lavoro CutManager (*.cutmanager)")
        if not path:
            return
        if not path.lower().endswith(".cutmanager"):
            path += ".cutmanager"
        try:
            doc = {"version": 1, "assets": [asdict(a) for a in self.assets],
                   "settings": asdict(self.settings()), "destination": self.output_dir.text()}
            Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
            self.project_path = path
            self.statusBar().showMessage(f"Lavoro salvato: {path}", 7000)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Salvataggio lavoro", str(exc))

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Apri lavoro", "", "Lavoro CutManager (*.cutmanager)")
        if not path:
            return
        if self.assets and QMessageBox.question(self, "Apri lavoro", "Sostituire il lavoro corrente?") != QMessageBox.StandardButton.Yes:
            return
        try:
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
            if doc["version"] != 1:
                raise ValueError("Versione del lavoro non supportata.")
            s = Settings(**doc["settings"])
            assets = [Asset(**a) for a in doc["assets"]]
            missing = [a.title for a in assets if not Path(a.path).is_file()]
            if missing:
                raise ValueError("File sorgenti mancanti:\n" + "\n".join(missing))
            self.assets = assets
            self.output_dir.setText(doc.get("destination", ""))
            self.apply_settings(s)
            self.project_path = path
            self.fill_table()
            self.changed()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Apertura lavoro", str(exc))

    def show_report(self):
        if not self.sheets:
            return
        lines = []
        for i, sheet in enumerate(self.sheets, 1):
            lines.append(f"Pagina {i} · {sheet.width:g} × {sheet.height:g} mm")
            for row, frames in enumerate(sheet.rows, 1):
                lines.append(f"  Riga {row} · " + " / ".join(f.asset.title for f in frames))
        message = QMessageBox(self)
        message.setWindowTitle("Rapporto montaggio")
        message.setText(f"{len(self.sheets)} pagine · {sum(len(s.frames) for s in self.sheets)} copie")
        message.setDetailedText("\n".join(lines))
        message.exec()

    def configure_hot_folder(self):
        if self.monitor.isActive():
            self.monitor.stop()
            self.statusBar().showMessage("Hot folder disattivata.", 5500)
            return
        directory = QFileDialog.getExistingDirectory(self, "Scegli cartella da monitorare", self.hot_folder)
        if directory:
            if self.hot_export.isChecked():
                try:
                    self.hot_destination(Path(directory))
                except ValueError as exc:
                    QMessageBox.warning(self, "Hot folder", str(exc))
                    return
            self.hot_folder = directory
            self.hot_done.clear()
            self.hot_seen.clear()
            self.monitor.start()
            self.statusBar().showMessage(f"Hot folder attiva: {directory}", 5500)

    def scan_hot_folder(self):
        pending = []
        auto = self.hot_export.isChecked()
        try:
            if auto:
                destination = self.hot_destination(Path(self.hot_folder))
                settings = self.settings()
                suffix = ".tiff" if self.hot_format.currentText() == "TIFF" else ".pdf"
            for path in sorted(Path(self.hot_folder).iterdir()):
                if not path.is_file() or path.suffix.lower() not in SUPPORTED:
                    continue
                stat = path.stat()
                token = (stat.st_size, stat.st_mtime_ns)
                key = str(path)
                if token == self.hot_seen.get(key) and (key, token) not in self.hot_done:
                    pending.append(key)
                    self.hot_done.add((key, token))
                self.hot_seen[key] = token
        except (OSError, ValueError) as exc:
            self.statusBar().showMessage(f"Hot folder: {exc}")
            return
        if pending and auto:
            self.run_job("Elaborazione hot folder…", lambda: self.export_hot(pending, destination, suffix, settings),
                         lambda result: self.statusBar().showMessage(result, 15000))
        elif pending:
            self.import_files(pending)

    def hot_destination(self, source):
        path = self.output_dir.text().strip()
        if not path or not Path(path).is_dir():
            raise ValueError("Scegli una cartella di destinazione per l’esportazione automatica.")
        destination = Path(path).resolve()
        if destination == source.resolve():
            raise ValueError("Le cartelle di ingresso e destinazione devono essere distinte.")
        return destination

    @staticmethod
    def export_hot(paths, destination, suffix, settings):
        saved, errors = 0, []
        for path in paths:
            original = Path(path).stem
            try:
                sheets = impose(inspect(path), settings)
                attempt = 1
                while True:
                    name = original if attempt == 1 else f"{original}-{attempt}"
                    target = destination / (name + suffix)
                    try:
                        target.touch(exist_ok=False)
                        break
                    except FileExistsError:
                        attempt += 1
                try:
                    export(target, sheets, settings)
                except Exception:
                    target.unlink(missing_ok=True)
                    raise
                saved += 1
            except Exception as exc:
                errors.append(f"{original}: {exc}")
        return f"Hot folder: {saved} file esportati." + (" " + " | ".join(errors) if errors else "")

    def run_job(self, status, operation, done, on_error=None):
        if status:
            self.statusBar().showMessage(status)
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
        except ValueError:
            pass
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
    window.show()
    if len(sys.argv) > 1:
        window.import_files(sys.argv[1:])
    sys.exit(app.exec())
