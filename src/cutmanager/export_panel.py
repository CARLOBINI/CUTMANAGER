from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QHBoxLayout, QLabel, QProgressBar, QPushButton,
    QStackedWidget, QStyle, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .i18n import tr


class ExportPanel(QWidget):
    reported = Signal(object, object, object, object)

    def __init__(self):
        super().__init__()
        self.rows = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 3)
        self.table.setObjectName("generatedFiles")
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.resizeSection(1, 130)
        header.resizeSection(2, 70)
        layout.addWidget(self.table)
        self.reported.connect(self.update_file)
        self.retranslate()

    def retranslate(self):
        self.table.setHorizontalHeaderLabels([tr("Nome file"), tr("Avanzamento"), ""])
        for row, bar, status in self.rows.values():
            bar.setToolTip(tr("Esportazione in corso…"))
            if message := status.property("outcome"):
                status.setText(tr(message))
            if button := self.table.cellWidget(row, 2):
                button.setText(tr("Apri"))
                button.setToolTip(tr("Apri cartella del file"))

    def update_file(self, run, path, value, error):
        key = (run, path)
        if key not in self.rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            cell = QTableWidgetItem(path.name)
            cell.setToolTip(str(path))
            self.table.setItem(row, 0, cell)

            stack = QStackedWidget()
            bar = QProgressBar()
            bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
            bar.setRange(0, 0)
            bar.setToolTip(tr("Esportazione in corso…"))
            stack.addWidget(bar)

            result = QWidget()
            layout = QHBoxLayout(result)
            layout.setContentsMargins(2, 0, 2, 0)
            layout.setSpacing(4)
            icon = QLabel(objectName="outcomeIcon")
            status = QLabel()
            layout.addStretch()
            layout.addWidget(icon)
            layout.addWidget(status)
            layout.addStretch()
            stack.addWidget(result)

            self.table.setCellWidget(row, 1, stack)
            self.rows[key] = row, bar, status
            self.table.scrollToItem(cell)

        row, bar, status = self.rows[key]
        if status.property("outcome"):
            return
        if error is not None or value == 100:
            success = error is None
            outcome = "Completato" if success else "Errore"
            status.setProperty("outcome", outcome)
            status.setText(tr(outcome))
            color = "#146b38" if success else "#a41d24"
            status.setStyleSheet(f"font-weight: bold; color: {color};")
            result = status.parentWidget()
            symbol = QStyle.StandardPixmap.SP_DialogApplyButton if success else QStyle.StandardPixmap.SP_MessageBoxCritical
            result.findChild(QLabel, "outcomeIcon").setPixmap(self.style().standardIcon(symbol).pixmap(15, 15))
            result.setToolTip(str(path) if success else str(error))
            self.table.cellWidget(row, 1).setCurrentWidget(result)
            if success:
                button = QPushButton(tr("Apri"))
                button.setToolTip(tr("Apri cartella del file"))
                button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent.absolute()))))
                self.table.setCellWidget(row, 2, button)
            else:
                self.table.item(row, 0).setToolTip(f"{path}\n{error}")
        elif value is not None:
            bar.setRange(0, 100)
            bar.setValue(value)
