from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QLocale, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QToolButton,
    QVBoxLayout, QWidget,
)

from .config_dialogs import IndexPrintDialog
from .layout import Settings, formats_from_text
from .ui_state import remember_dialog

ASSETS = Path(__file__).with_name("assets")
CM_FIELDS = {"width", "minimum_height", "top", "bottom", "left", "right",
             "gap_x", "gap_y", "format_width", "format_height", "tolerance", "mark_size", "gera_size"}
INDEX_FIELDS = ("label", "label_height", "label_outside", "index_band", "index_side",
                "index_width", "order_in_name", "filename_suffix")
BARCODE_FIELDS = ("barcode", "barcode_cache", "barcode_url")
OUTPUT_FIELDS = ("dpi", "border", "border_color")
SIDE_STYLE = """
QWidget#sideContents, QWidget#sideBody { background: #5a5a5a; }
QWidget#sideBody { border-left:1px solid white; border-right:1px solid #939393; }
QWidget#sideBody QLabel, QWidget#sideBody QCheckBox, QWidget#sideBody QRadioButton {
    color: white; font-size: 11px;
}
QWidget#sideBody QSpinBox, QWidget#sideBody QDoubleSpinBox,
QWidget#sideBody QLineEdit, QWidget#sideBody QComboBox {
    color: #141414; background: white; min-height: 17px; padding: 0 2px;
}
QWidget#sideBody QPushButton { min-height: 17px; padding: 0 5px; }
QWidget#sideBody QDoubleSpinBox:disabled { background:#eee; color:#666; }
QWidget#sideBody QListWidget { background:white; color:#141414; }
"""


class PanelHeader(QToolButton):
    def __init__(self, title):
        super().__init__()
        self.setText(title)
        self.setAccessibleName(title)
        self.setCheckable(True)
        self.setFixedHeight(20)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.expanded = QPixmap(str(ASSETS / "label-active-up.png"))
        self.collapsed = QPixmap(str(ASSETS / "label-inactive-up.png"))

    def paintEvent(self, event):
        painter = QPainter(self)
        pix = self.expanded if self.isChecked() else self.collapsed
        painter.drawPixmap(self.rect(), pix)
        painter.setPen(Qt.GlobalColor.white)
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(11)
        painter.setFont(font)
        painter.drawText(QRect(30, 0, self.width() - 31, self.height()),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.text())
        if self.hasFocus():
            painter.drawRect(self.rect().adjusted(2, 1, -3, -2))


class PanelBody(QWidget):
    def __init__(self):
        super().__init__()
        self.edge = QPixmap(str(ASSETS / "label-active-down.png"))
        self.back = QPixmap(str(ASSETS / "label-active-background.png"))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self.back)
        painter.drawPixmap(QRect(0, self.height() - 3, self.width(), 3), self.edge)


class Sidebar(QScrollArea):
    changed = Signal()
    reset_requested = Signal()
    destination_requested = Signal()
    hot_setup_requested = Signal()
    hot_toggled = Signal(bool)
    hot_run_requested = Signal()

    def __init__(self, prefs):
        super().__init__()
        self.prefs = prefs
        self.setObjectName("imposeSidebar")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(237)
        self.setFrameShape(self.Shape.NoFrame)
        self.setStyleSheet(SIDE_STYLE)
        contents = QWidget(objectName="sideContents")
        self.panels = QVBoxLayout(contents)
        self.panels.setContentsMargins(0, 0, 0, 0)
        self.panels.setSpacing(0)
        self.setWidget(contents)
        self.headers, self.inputs = [], {}
        self.default = Settings()
        self.dialog_values = {key: getattr(self.default, key) for key in (*INDEX_FIELDS, *BARCODE_FIELDS, *OUTPUT_FIELDS)}
        self.applying = False
        self.hot_panel_state = None
        self.area()
        self.impose()
        self.image_fit()
        self.cut_mark()
        self.multiple_copies()
        self.hot_folder()
        self.panels.addStretch()
        self.apply(Settings())

    def panel(self, title):
        header = PanelHeader(title)
        panel = PanelBody()
        panel.setObjectName("sideBody")
        body = QVBoxLayout(panel)
        body.setContentsMargins(10, 4, 8, 6)
        body.setSpacing(3)
        idx = len(self.headers)
        self.headers.append(header)
        self.panels.addWidget(header)
        self.panels.addWidget(panel)
        header.setChecked(str(self.prefs.value("StatoBarMO", "111111")).ljust(6, "1")[idx] == "1")
        panel.setVisible(header.isChecked())
        header.toggled.connect(panel.setVisible)
        header.toggled.connect(self.save_panels)
        return body

    def save_panels(self):
        if self.hot_panel_state is not None:
            return
        self.prefs.setValue("StatoBarMO", "".join("1" if h.isChecked() else "0" for h in self.headers))

    @staticmethod
    def strip(*items):
        row = QHBoxLayout()
        row.setSpacing(4)
        for item in items:
            if isinstance(item, str):
                row.addWidget(QLabel(item))
            elif item is None:
                row.addStretch()
            elif isinstance(item, QWidget):
                row.addWidget(item)
            else:
                row.addLayout(item)
        return row

    def row(self, layout, *items):
        layout.addLayout(self.strip(*items))

    @staticmethod
    def grid(layout):
        grid = QGridLayout()
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(4)
        layout.addLayout(grid)
        return grid

    def number(self, name, minimum, maximum, integer=False, width=52):
        widget = QSpinBox() if integer else QDoubleSpinBox()
        if not integer:
            widget.setDecimals(2)
        widget.setButtonSymbols(widget.ButtonSymbols.NoButtons)
        widget.setRange(minimum, maximum)
        if width is None:
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            widget.setMinimumWidth(38)
        else:
            widget.setFixedWidth(width)
        widget.setKeyboardTracking(False)
        widget.valueChanged.connect(self.notify)
        self.inputs[name] = widget
        return widget

    def check(self, name, label):
        widget = QCheckBox(label)
        self.inputs[name] = widget
        if name in ("normalize_pdf", "legacy_barcode", "cmyk_marks"):
            widget.toggled.connect(self.clear_crop_when_enabled)
        elif name == "multiple":
            widget.toggled.connect(self.special_margin)
        widget.toggled.connect(self.notify)
        return widget

    def button(self, text, callback, width=None):
        button = QPushButton(text)
        if width:
            button.setFixedWidth(width)
        button.clicked.connect(callback)
        return button

    def line(self, name):
        widget = QLineEdit()
        widget.setMinimumWidth(20)
        widget.editingFinished.connect(self.notify)
        self.inputs[name] = widget
        return widget

    def radios(self, key, values):
        group = QButtonGroup(self)
        buttons = {}
        for value, label in values:
            button = QRadioButton(label)
            group.addButton(button)
            buttons[value] = button
            button.toggled.connect(lambda checked: self.notify() if checked else None)
        self.inputs[key] = buttons
        return buttons

    def area(self):
        layout = self.panel("Image Filter")
        self.row(layout, "Work Area", None, self.button("Reset All", self.reset_requested.emit))
        browse_width = 25
        dimensions = self.grid(layout)
        dimensions.setColumnStretch(0, 1)
        dimensions.setColumnStretch(1, 1)
        width = self.number("width", 1, 1000, width=None)
        width.setAccessibleName("Larghezza")
        width.setSuffix(" cm")
        self.height_display = QLineEdit()
        self.height_display.setReadOnly(True)
        self.height_display.setAccessibleName("Altezza")
        self.height_display.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.height_display.setMinimumWidth(60)
        dimensions.addWidget(QLabel("Larghezza", buddy=width), 0, 0)
        dimensions.addWidget(QLabel("Altezza", buddy=self.height_display), 0, 1)
        dimensions.addWidget(width, 1, 0)
        dimensions.addWidget(self.height_display, 1, 1)
        dimensions.addWidget(self.button("…", self.area_formats, browse_width), 1, 2)
        self.shown_height(0)
        layout.addWidget(QLabel("Margins (cm)"))

        grid = self.grid(layout)
        for column, (field, caption) in enumerate((
                ("top", "High"), ("bottom", "Low"), ("left", "Left"), ("right", "Right"))):
            grid.setColumnStretch(column, 1)
            label = QLabel(caption)
            label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(label, 0, column)
            grid.addWidget(self.number(field, 0, 100, width=None), 1, column)
        grid.addWidget(self.number("gap_x", 0, 100, width=None), 2, 0)
        grid.addWidget(QLabel("Step X"), 2, 1)
        grid.addWidget(self.number("gap_y", 0, 100, width=None), 2, 2)
        grid.addWidget(QLabel("Step Y"), 2, 3)
        grid.addWidget(self.number("minimum_height", 1, 1000, width=None), 3, 0)
        grid.addWidget(QLabel("Min H."), 3, 1)
        grid.addWidget(self.check("normalize_pdf", "Normalize PDF"), 3, 2, 1, 2)

        layout.addWidget(QLabel("Out Folder"))
        self.output_dir = QLineEdit(self.prefs.value("output", ""))
        self.output_dir.setMinimumWidth(40)
        self.row(layout, self.output_dir, self.button("…", self.destination_requested.emit, browse_width))

    def impose(self):
        layout = self.panel("Impose")
        modes = self.radios("mode", [("Formato fisso", "Custom"), ("Originale", "As is"),
                                     ("Tolleranza", "Tolerance"), ("Lista formati", "List Format")])
        grid = self.grid(layout)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(modes["Formato fisso"], 0, 0)
        grid.addWidget(self.check("reverse", "Reverse Direction"), 0, 1)
        grid.addWidget(modes["Originale"], 1, 0)
        grid.addWidget(self.check("duplex", "Duplex"), 1, 1)
        grid.addLayout(self.strip(self.number("max_columns", 1, 100, integer=True, width=42),
                                  "Images for Row", None), 2, 1)
        grid.addWidget(modes["Tolleranza"], 3, 0)
        grid.addLayout(self.strip(self.number("tolerance", 0, 10, width=42), "cm", None), 3, 1)
        grid.addWidget(modes["Lista formati"], 4, 0)
        grid.addWidget(self.check("auto_tolerance", "Auto"), 4, 1)
        self.formats = QListWidget()
        self.formats.setFixedHeight(63)
        self.formats.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        column = QVBoxLayout()
        column.setSpacing(3)
        column.addWidget(self.button("…", self.add_format, 25))
        column.addWidget(self.button("×", self.remove_format, 25))
        column.addWidget(self.check("allow_overflow", "Overflow"))
        self.row(layout, self.formats, column)

        self.custom = QWidget()
        custom = QHBoxLayout(self.custom)
        custom.setContentsMargins(0, 0, 0, 0)
        custom.addWidget(self.number("format_width", .1, 1000))
        custom.addWidget(QLabel("×"))
        custom.addWidget(self.number("format_height", .1, 1000))
        custom.addWidget(QLabel("cm"))
        custom.addStretch()
        layout.addWidget(self.custom)
        self.bleed = QCheckBox("add bleed (2mm)")
        self.bleed.toggled.connect(self.notify)
        self.bleed_value = 2.
        self.bleed_fit = QComboBox()
        for title in ("Mirror", "Pixel", "Fit"):
            self.bleed_fit.addItem(title, title)
        self.bleed_fit.currentIndexChanged.connect(self.notify)
        self.row(layout, self.bleed, None)
        layout.addWidget(self.bleed_fit)

        white = self.grid(layout)
        white.setColumnStretch(0, 1)
        white.addWidget(QLabel("Spot White"), 0, 0)
        white.addWidget(QLabel("White Gap"), 0, 1)
        white.addWidget(self.line("white_spot"), 1, 0)
        white.addLayout(self.strip(self.number("white_gap", 0, 10), "mm"), 1, 1)

    def image_fit(self):
        layout = self.panel("Image FIT")
        for button in self.radios("fit", [("Adatta", "Fit To Area"), ("Riempi", "Fit Whole Area"),
                                          ("Originale", "Original Size")]).values():
            layout.addWidget(button)
        for name, label in (("keep_orientation", "Keep Orientation"), ("insertion_order", "insertion order"),
                            ("column_first", "Row/Col")):
            layout.addWidget(self.check(name, label))

    def cut_mark(self):
        layout = self.panel("Cut Mark")
        self.mark_group = QButtonGroup(self)
        self.mark_group.setExclusive(False)
        self.marks = {}
        for key, label in (("Crocini", "Cut Mark"), ("Fotoba", "Fotoba"), ("Gera", "Gera Mark")):
            mark = QCheckBox(label)
            self.mark_group.addButton(mark)
            self.marks[key] = mark
            mark.toggled.connect(lambda checked, choice=key: self.select_mark(choice, checked))
        grid = self.grid(layout)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self.marks["Crocini"], 0, 0)
        grid.addLayout(self.strip(self.marks["Fotoba"], self.check("legacy_barcode", "FTP")), 0, 1)
        grid.addLayout(self.strip(self.number("mark_size", .01, 10), "cm", None), 1, 0)
        grid.addWidget(self.check("mark_to_image", "To Image"), 1, 1)
        grid.addWidget(self.marks["Gera"], 2, 0)
        grid.addWidget(self.check("mark_margin", "Add To Margin"), 2, 1)
        grid.addLayout(self.strip(self.number("gera_size", .1, 1000), "cm", None), 3, 0)
        grid.addWidget(self.check("cmyk_marks", "CMYK Marks"), 3, 1)
        grid.addWidget(self.check("print_positions", "Write position"), 4, 1)
        grid.addWidget(self.button("Barcode XLA…", self.barcode_dialog), 5, 0)
        grid.addWidget(self.button("Index Print", self.index_dialog), 5, 1)
        self.order_enabled = QCheckBox("Order ID")
        self.order_enabled.toggled.connect(self.notify)
        grid.addWidget(self.order_enabled, 6, 0)
        grid.addWidget(self.number("order_id", 0, 65535, integer=True, width=None), 6, 1)
        layout.addWidget(self.check("omit_last", "Omit last mark"))

    def multiple_copies(self):
        layout = self.panel("Multiple copies special settings")
        layout.addWidget(self.check("multiple", "Multiple copies Enabled"))
        self.row(layout, self.number("run_copies", 1, 100000, integer=True), "Copies", None)
        layout.addWidget(self.check("close_order", "Close Order"))

    def hot_folder(self):
        layout = self.panel("Hot Folder")
        self.headers[-1].setObjectName("guide_hotfolder")
        self.hot_enabled = QCheckBox("Enabled Hot Folder")
        self.hot_enabled.toggled.connect(self.hot_toggled.emit)
        layout.addWidget(self.hot_enabled)
        self.hot_settings = self.button("Settings…", self.hot_setup_requested.emit)
        self.hot_run = self.button("Run now!", self.hot_run_requested.emit)
        self.row(layout, self.hot_settings, self.hot_run, None)
        self.hot_start = QCheckBox("Autostart")
        self.hot_start.setChecked(self.prefs.value("hotStart", False, type=bool))
        self.hot_start.toggled.connect(lambda value: self.prefs.setValue("hotStart", value))
        self.hot_preview = QCheckBox("Auto preview")
        self.hot_preview.setChecked(self.prefs.value("hotPreview", True, type=bool))
        self.hot_preview.toggled.connect(lambda value: self.prefs.setValue("hotPreview", value))
        self.row(layout, self.hot_start, self.hot_preview)
        self.hot_status = QLabel()
        self.hot_status.setProperty("_no_translate", True)
        self.hot_status.setWordWrap(True)
        self.hot_status.hide()
        layout.addWidget(self.hot_status)

    def set_hot_active(self, active):
        if active and self.hot_panel_state is None:
            self.hot_panel_state = [header.isChecked() for header in self.headers]
            for header in self.headers[:-1]:
                header.setChecked(False)
                header.setEnabled(False)
            self.headers[-1].setChecked(True)
            self.headers[-1].setEnabled(False)
            self.ensureWidgetVisible(self.hot_enabled)
        elif not active and self.hot_panel_state is not None:
            for header, expanded in zip(self.headers, self.hot_panel_state):
                header.setEnabled(True)
                header.setChecked(expanded)
            self.hot_panel_state = None
            self.sync()
        self.hot_settings.setEnabled(not active)
        self.hot_status.setVisible(active)

    def clear_crop_when_enabled(self, enabled):
        if enabled and not self.applying:
            self.applying = True
            self.marks["Crocini"].setChecked(False)
            self.applying = False

    def special_margin(self, enabled):
        if enabled and not self.applying:
            self.applying = True
            self.inputs["top"].setValue(1.4)
            self.applying = False

    def select_mark(self, key, checked):
        if self.applying:
            return
        self.applying = True
        if checked:
            for choice, widget in self.marks.items():
                if choice != key:
                    widget.setChecked(False)
        if key == "Gera":
            self.headers[1].setChecked(not checked)
        self.applying = False
        self.notify()

    def notify(self, *_):
        if self.applying:
            return
        self.sync()
        self.changed.emit()

    def sync(self):
        original = self.inputs
        self.custom.setVisible(original["mode"]["Formato fisso"].isChecked())
        auto = original["auto_tolerance"].isChecked()
        original["tolerance"].setEnabled(not auto and original["mode"]["Tolleranza"].isChecked())
        self.bleed_fit.setVisible(self.bleed.isChecked())
        original["order_id"].setEnabled(self.order_enabled.isChecked())
        original["run_copies"].setEnabled(original["multiple"].isChecked())
        original["close_order"].setEnabled(original["multiple"].isChecked())
        fotoba = self.marks["Fotoba"].isChecked()
        xla = fotoba and (self.dialog_values["barcode"] or original["legacy_barcode"].isChecked())
        gap = original["gap_x"]
        gap.setEnabled(not xla)
        if xla:
            gap.blockSignals(True)
            gap.setValue(.4)
            gap.blockSignals(False)
        columns = original["max_columns"]
        columns.blockSignals(True)
        columns.setMaximum(5 if xla else 100)
        columns.blockSignals(False)
        for name in ("duplex", "legacy_barcode"):
            original[name].setEnabled(fotoba)
        crop = self.marks["Crocini"].isChecked()
        original["mark_to_image"].setEnabled(crop)
        original["mark_margin"].setEnabled(crop)
        original["gera_size"].setEnabled(self.marks["Gera"].isChecked())
        self.headers[1].setEnabled(self.hot_panel_state is None and not self.marks["Gera"].isChecked())

    def apply(self, settings):
        was_gera = self.marks["Gera"].isChecked()
        self.default = replace(settings, automatic_height=True)
        self.applying = True
        self.inputs["max_columns"].setMaximum(100)
        for key, widget in self.inputs.items():
            value = getattr(settings, key)
            if isinstance(widget, dict):
                widget[value].setChecked(True)
            elif isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QLineEdit):
                widget.setText(value)
            else:
                widget.setValue(value / 10 if key in CM_FIELDS else value)
        for choice, widget in self.marks.items():
            widget.setChecked(choice == settings.marks)
        self.order_enabled.setChecked(bool(settings.order_id))
        self.bleed_value = settings.bleed or 2
        self.bleed.setChecked(settings.bleed > 0)
        self.bleed_fit.setCurrentIndex(max(0, self.bleed_fit.findData(settings.bleed_fit)))
        self.formats.clear()
        for w, h in settings.formats:
            self.append_format(w, h)
        self.dialog_values = {key: getattr(settings, key) for key in (*INDEX_FIELDS, *BARCODE_FIELDS, *OUTPUT_FIELDS)}
        if was_gera != (settings.marks == "Gera"):
            self.headers[1].setChecked(was_gera)
        self.applying = False
        self.sync()

    def settings(self):
        values = self.dialog_values.copy()
        for key, w in self.inputs.items():
            if isinstance(w, dict):
                values[key] = next(value for value, button in w.items() if button.isChecked())
            elif isinstance(w, QCheckBox):
                values[key] = w.isChecked()
            elif isinstance(w, QLineEdit):
                values[key] = w.text().strip()
            else:
                values[key] = w.value() * 10 if key in CM_FIELDS else w.value()
        values["formats"] = tuple(self.formats.item(i).data(Qt.ItemDataRole.UserRole)
                                  for i in range(self.formats.count()))
        values["marks"] = next((name for name, check in self.marks.items() if check.isChecked()), "Nessuna")
        values["bleed"] = self.bleed_value if self.bleed.isChecked() else 0
        values["bleed_fit"] = self.bleed_fit.currentData()
        if not self.order_enabled.isChecked():
            values["order_id"] = 0
        if values["marks"] != "Fotoba":
            values["legacy_barcode"] = False
            values["duplex"] = False
        return replace(self.default, **values)

    def shown_height(self, height):
        self.height_display.setText(f"{QLocale().toString(height / 10, 'f', 2)} cm" if height else "—")

    def append_format(self, w, h):
        name = f"{w / 10:g} × {h / 10:g} cm".replace(".", ",")
        self.formats.addItem(name)
        self.formats.item(self.formats.count() - 1).setData(Qt.ItemDataRole.UserRole, (w, h))

    def add_format(self):
        value, ok = QInputDialog.getText(self, "List Format", "Larghezza × altezza (cm)", text="21 × 29,7")
        if ok:
            try:
                (w, h), = formats_from_text(value)
                if max(w, h) > 1000:
                    raise ValueError
            except ValueError:
                QMessageBox.warning(self, "List Format", "Inserisci una coppia valida in cm, per esempio 21 × 29,7.")
                return
            self.append_format(w * 10, h * 10)
            self.notify()

    def remove_format(self):
        if self.formats.currentRow() >= 0:
            self.formats.takeItem(self.formats.currentRow())
            self.notify()

    def area_formats(self):
        formats = {"A4 — 21 × 29,7 cm": (21, 29.7), "A3 — 29,7 × 42 cm": (29.7, 42),
                   "A2 — 42 × 59,4 cm": (42, 59.4), "A1 — 59,4 × 84,1 cm": (59.4, 84.1),
                   "A0 — 84,1 × 118,9 cm": (84.1, 118.9)}
        name, ok = QInputDialog.getItem(self, "Work Area", "Formato", tuple(formats), editable=False)
        if ok:
            width, _ = formats[name]
            self.inputs["width"].setValue(width)

    def index_dialog(self):
        dialog = IndexPrintDialog(self, self.dialog_values, self.marks["Fotoba"].isChecked())
        remember_dialog(dialog, self.prefs, "indexPrintSettings")
        if dialog.exec():
            self.dialog_values.update(dialog.values())
            self.notify()

    def barcode_dialog(self):
        self.edit_options("Barcode Fotoba", (
            ("barcode", "Genera barcode XLA"), ("barcode_cache", "Cache PNG (opzionale)"),
            ("barcode_url", "URL alternativo (opzionale)")))

    def output_dialog(self):
        self.edit_options("Preferenze output", (
            ("dpi", "Risoluzione TIFF (dpi)"), ("border", "Spessore bordo (mm)"),
            ("border_color", "Colore bordo (es. #ffffff)")))

    def edit_options(self, title, labels):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        remember_dialog(dialog, self.prefs, title)
        form = QFormLayout(dialog)
        widgets = {}
        for key, label in labels:
            value = self.dialog_values[key]
            if isinstance(value, bool):
                w = QCheckBox()
                w.setChecked(value)
            elif key == "dpi":
                w = QSpinBox()
                w.setRange(36, 720)
                w.setValue(value)
            elif key == "border":
                w = QDoubleSpinBox()
                w.setRange(0, 20)
                w.setValue(value)
            else:
                w = QLineEdit(str(value))
            widgets[key] = w
            form.addRow(label, w)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            if "border_color" in widgets and not QColor(widgets["border_color"].text().strip()).isValid():
                QMessageBox.warning(self, title, "Inserisci un colore valido, per esempio #ffffff.")
                return
            for key, w in widgets.items():
                if isinstance(w, QCheckBox):
                    value = w.isChecked()
                elif isinstance(w, QSpinBox) or key == "border":
                    value = w.value()
                else:
                    value = w.text().strip()
                self.dialog_values[key] = value
            self.notify()
