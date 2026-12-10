from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFrame, QLabel, QLineEdit, QPushButton, QSpinBox,
)


class CentimeterField(QDoubleSpinBox):
    def textFromValue(self, value):
        locale = self.locale()
        return locale.toString(value, "f", self.decimals()).rstrip("0").rstrip(locale.decimalPoint())


class XojoDialog(QDialog):
    def __init__(self, parent, title, width, height, background):
        super().__init__(parent)
        self.setObjectName("xojoSettings")
        self.setWindowTitle(title)
        self.setFixedSize(width, height)
        self.setStyleSheet(f"""
            QDialog#xojoSettings {{ background-color: {background}; }}
            QDialog#xojoSettings QLabel, QDialog#xojoSettings QCheckBox {{
                color: white; font-size: 12px;
            }}
            QDialog#xojoSettings *[section="true"] {{ font-size: 14px; font-weight: bold; }}
            QDialog#xojoSettings QCheckBox:disabled {{ color: #bcbcbc; }}
            QDialog#xojoSettings QLineEdit, QDialog#xojoSettings QAbstractSpinBox {{
                color: #111; background: white; border: 1px solid #ccc;
                border-radius: 0; padding-left: 4px; font-size: 12px;
            }}
            QDialog#xojoSettings QAbstractSpinBox QLineEdit {{
                border: 0; padding-left: 0;
            }}
            QDialog#xojoSettings QLineEdit:disabled,
            QDialog#xojoSettings QAbstractSpinBox:disabled {{
                color: #555; background: #e4e4e4;
            }}
            QDialog#xojoSettings QPushButton {{
                color: #111; background: #fff; border: 1px solid #bababa;
                border-radius: 4px; font-size: 12px;
            }}
            QDialog#xojoSettings QPushButton:hover {{ background: #e7f2ff; border-color: #5c98cf; }}
            QDialog#xojoSettings QPushButton:pressed {{ background: #cce4fa; }}
            QDialog#xojoSettings QPushButton:focus {{ border-color: #3982c6; }}
            QDialog#xojoSettings QPushButton:disabled {{ color: #555; background: #e4e4e4; }}
        """)

    def place(self, widget, x, y, width, height):
        widget.setParent(self)
        widget.setGeometry(x, y, width, height)
        return widget

    def label(self, text, bounds, section=False):
        label = self.place(QLabel(text), *bounds)
        label.setProperty("section", section)
        return label

    def check(self, text, checked, bounds, section=False):
        check = self.place(QCheckBox(text), *bounds)
        check.setChecked(checked)
        check.setProperty("section", section)
        return check

    def number(self, value, maximum, bounds, decimals=None):
        field = QSpinBox() if decimals is None else CentimeterField()
        if decimals is not None:
            field.setDecimals(decimals)
        field.setRange(1 if decimals is None else 0.1, maximum)
        field.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        field.setValue(value)
        return self.place(field, *bounds)

    def rule(self, x, y, width):
        rule = self.place(QFrame(), x, y, width, 2)
        rule.setStyleSheet("background: #f3f3f3")

    def buttons(self, x, y, width, spacing):
        cancel = self.place(QPushButton("Cancel"), x, y, width, 20)
        cancel.clicked.connect(self.reject)
        self.apply = self.place(QPushButton("Apply"), x + width + spacing, y, width, 20)
        self.apply.setDefault(True)


class IndexPrintDialog(XojoDialog):
    def __init__(self, parent, values, fotoba):
        super().__init__(parent, "Index Print Setting", 492, 282, "#666666")
        self.file_label = self.check("Put file name label", values["label"], (30, 15, 230, 26), True)
        self.font_height = self.number(values["label_height"] / 10, 10, (51, 46, 45, 22), 2)
        self.label("Font Height (cm.)", (108, 47, 150, 20))
        self.outside = self.check("Put the name outside the image", values["label_outside"], (51, 72, 230, 23))
        self.rule(20, 120, 452)
        self.index_print = self.check("Put Index Print", values["index_band"] or values["index_side"],
                                      (30, 129, 210, 26), True)
        self.band = self.check("Put over Fotoba Cutmark", values["index_band"], (51, 155, 225, 23))
        self.side = self.check("Put in the leftover line", values["index_side"], (51, 179, 225, 23))
        self.maximum = self.number(values["index_width"] / 10, 300, (289, 131, 45, 22), 2)
        self.label("Maximum width (cm.)", (338, 132, 147, 20))
        self.order = self.check("Order ID on file name", values["order_in_name"], (289, 167, 193, 24))
        self.suffix = self.place(QLineEdit(values["filename_suffix"]), 289, 194, 56, 21)
        self.label("Suffix", (349, 194, 100, 19))
        self.rule(20, 227, 452)
        self.buttons(290, 245, 83, 15)

        def enable_index(enabled):
            if enabled and not (self.band.isChecked() or self.side.isChecked()):
                (self.band if fotoba else self.side).setChecked(True)

        def update_index():
            self.index_print.setChecked(self.band.isChecked() or self.side.isChecked())

        self.index_print.toggled.connect(enable_index)
        self.band.toggled.connect(update_index)
        self.side.toggled.connect(update_index)
        self.apply.clicked.connect(self.accept)

    def values(self):
        return {
            "label": self.file_label.isChecked(),
            "label_height": 10 * self.font_height.value(),
            "label_outside": self.outside.isChecked(),
            "index_band": self.index_print.isChecked() and self.band.isChecked(),
            "index_side": self.index_print.isChecked() and self.side.isChecked(),
            "index_width": 10 * self.maximum.value(),
            "order_in_name": self.order.isChecked(),
            "filename_suffix": self.suffix.text().strip(),
        }


class HotFolderDialog(XojoDialog):
    def __init__(self, parent, source, target, delay, count, length, priority, subfolders):
        super().__init__(parent, "Hot Folder Configuration", 495, 432, "#292929")
        self.source = self.path_field("In Folder", source, 20)
        self.target = self.path_field("Out Folder", target, 76)
        self.rule(11, 133, 464)
        self.label("Close Job", (20, 142, 359, 20), section=True)
        self.after_delay = self.check("After inactivity of", delay > 0, (11, 180, 139, 25))
        self.delay = self.number(delay or 10, 3600, (156, 179, 56, 22))
        self.label("Second", (224, 180, 75, 20))
        self.after_count = self.check("After receiving", count > 0, (11, 214, 139, 25))
        self.count = self.number(count or 10, 1000, (156, 216, 56, 22))
        self.label("Image", (224, 217, 75, 20))
        self.subfolders = self.check("Check Sub Folder", subfolders, (303, 178, 160, 25))

        self.after_length = self.check("Lunghezza montaggio", length > 0, (11, 250, 143, 25))
        self.length = self.number(length or 100, 10000, (156, 256, 56, 22))
        self.label("Cm.", (224, 257, 75, 20))
        tiling = self.check("Auto Tiling", False, (303, 215, 160, 25))

        self.rule(11, 299, 464)
        mrk = self.check("Use .MRK file", False, (11, 322, 109, 25))
        self.label("Out Folder mrk:", (123, 303, 217, 20))
        mrk_path = self.place(QLineEdit(), 123, 325, 318, 22)
        mrk_browse = self.place(QPushButton("..."), 445, 326, 29, 20)
        self.after_priority = self.check("After priority", priority > 0, (11, 360, 109, 25))
        self.priority = self.number(priority or 10, 3600, (123, 361, 56, 22))
        self.after_priority.setToolTip("Attende questo tempo se nel lavoro c’è un file con _high nel nome.")
        self.label("Second", (191, 362, 100, 20))
        for widget in (tiling, mrk, mrk_path, mrk_browse):
            widget.setToolTip("Not available in CutManager")
            widget.setEnabled(False)

        for enabled, field in ((self.after_delay, self.delay), (self.after_count, self.count),
                               (self.after_length, self.length), (self.after_priority, self.priority)):
            field.setEnabled(enabled.isChecked())
            enabled.toggled.connect(field.setEnabled)
        self.buttons(304, 391, 78, 14)

    def path_field(self, label, value, y):
        self.label(label, (20, y, 150, 20))
        field = self.place(QLineEdit(value), 20, y + 22, 412, 22)
        browse = self.place(QPushButton("..."), 436, y + 23, 38, 20)

        def choose():
            path = QFileDialog.getExistingDirectory(self, label, field.text())
            if path:
                field.setText(path)

        browse.clicked.connect(choose)
        return field
