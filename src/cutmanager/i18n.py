from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QEvent, QLibraryInfo, QLocale, QObject, QSignalBlocker, QTranslator, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QComboBox, QGroupBox, QLabel, QLineEdit,
    QMenu, QPlainTextEdit, QTableWidget, QWidget,
)

LOCALES = Path(__file__).with_name("assets") / "locales"
_active = None


def normalize(text):
    return " ".join(text.replace("’", "'").replace("…", "...").replace("：", ":")
                    .replace("&", "").casefold().split())


def tr(source, *args):
    value = _active.lookup(source) if _active else source
    for i, arg in enumerate(args, 1):
        value = value.replace(f"%{i}", str(arg))
    return value


class Language(QObject):
    changed = Signal()

    def __init__(self, prefs, parent):
        super().__init__(parent)
        global _active
        _active = self
        snapshot = json.loads((LOCALES / "devstudio.json").read_text(encoding="utf-8"))
        self.choices = snapshot["languages"]
        self.shared = snapshot["catalog"]
        self.local = json.loads((LOCALES / "cutmanager.json").read_text(encoding="utf-8"))
        self.prefs = prefs
        self.native = QTranslator(self)
        self.app = QApplication.instance()
        self.app.installEventFilter(self)
        system = QLocale.system().name()
        code = "zh_CN" if system.startswith("zh") else system.split("_")[0]
        self.code = ""
        self.updating = False
        self.set_language(prefs.value("uiLanguage", code))

    def set_language(self, code):
        if code not in dict(self.choices):
            code = "en"
        if self.code == code:
            return
        self.code = code
        self.dictionary = dict(self.shared.get(code, {}))
        self.dictionary.update({normalize(k): v[code] for k, v in self.local.items() if v.get(code)})
        self.app.removeTranslator(self.native)
        root = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        for file in ("qtbase_" + code, "qtbase_" + {"pt": "pt_BR", "zh_CN": "zh_CN"}.get(code, code)):
            if code != "en" and self.native.load(file, root):
                self.app.installTranslator(self.native)
                break
        locale = QLocale(code)
        QLocale.setDefault(locale)
        self.prefs.setValue("uiLanguage", code)
        for widget in self.app.topLevelWidgets():
            widget.setLocale(locale)
            self.refresh(widget)
        self.changed.emit()

    def lookup(self, source):
        if not source or not isinstance(source, str):
            return source
        value = self.dictionary.get(normalize(source), source)
        return ("&" + value) if source.startswith("&") and not value.startswith("&") else value

    def eventFilter(self, obj, event):
        if isinstance(obj, QWidget) and event.type() == QEvent.Type.Show and not self.updating:
            if obj.isWindow():
                self.refresh(obj)
        return False

    def refresh(self, root):
        if self.updating:
            return
        self.updating = True
        try:
            self.translate(root)
            for obj in root.findChildren(QObject):
                self.translate(obj)
        finally:
            self.updating = False

    def translate(self, obj):
        if obj.property("_no_translate"):
            return

        def field(name, value, setter):
            before = obj.property("_langLast_" + name)
            source = obj.property("_langSource_" + name)
            if source is None or value != before:
                source = value
                obj.setProperty("_langSource_" + name, source)
            current = self.lookup(source)
            obj.setProperty("_langLast_" + name, current)
            if value != current:
                setter(current)

        if isinstance(obj, (QLabel, QAbstractButton, QAction)):
            field("text", obj.text(), obj.setText)
        if isinstance(obj, (QGroupBox, QMenu)):
            field("title", obj.title(), obj.setTitle)
        if isinstance(obj, QPlainTextEdit) or (isinstance(obj, QLineEdit) and obj.echoMode() != QLineEdit.EchoMode.Password):
            field("placeholder", obj.placeholderText(), obj.setPlaceholderText)
        if isinstance(obj, QWidget):
            field("tooltip", obj.toolTip(), obj.setToolTip)
            if obj.isWindow():
                field("window", obj.windowTitle(), obj.setWindowTitle)
        if isinstance(obj, QComboBox) and not obj.isEditable() and not obj.property("_fixed_labels"):
            with QSignalBlocker(obj):
                for i in range(obj.count()):
                    if obj.itemData(i) is None:
                        obj.setItemData(i, obj.itemText(i))
                    field(f"option{i}", obj.itemText(i), lambda value, i=i: obj.setItemText(i, value))
        if isinstance(obj, QTableWidget):
            for i in range(obj.columnCount()):
                header = obj.horizontalHeaderItem(i)
                if header:
                    field(f"column{i}", header.text(), header.setText)
