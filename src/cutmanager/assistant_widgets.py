from math import cos, sin, tau

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from .i18n import tr


def assistant_icon():
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        steel = QColor("#5b6b7d")
        painter.setPen(QPen(steel, 3))
        painter.drawLine(32, 14, 32, 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ef2525"))
        painter.drawEllipse(QPointF(32, 5), 4, 4)
        gradient = QLinearGradient(0, 14, 0, 58)
        gradient.setColorAt(0, QColor("#f6f8fb"))
        gradient.setColorAt(1, QColor("#b0bdcc"))
        painter.setPen(QPen(steel, 2.5))
        painter.setBrush(gradient)
        painter.drawRoundedRect(QRectF(6, 14, 52, 42), 13, 13)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1c2634"))
        painter.drawRoundedRect(QRectF(13, 22, 38, 25), 8, 8)
        painter.setBrush(QColor("#5fe1ff"))
        for x in (20, 36):
            painter.drawRoundedRect(QRectF(x, 28, 8, 9), 3, 3)
    return QIcon(pixmap)



def settings_icon():
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.GlobalColor.transparent)
    points = []
    for tooth in range(8):
        for offset, radius in ((0, 10), (0.25, 14), (0.75, 14), (1, 10)):
            angle = tau * (tooth + offset) / 8
            points.append(QPointF(16 + radius * cos(angle), 16 + radius * sin(angle)))
    path = QPainterPath()
    path.addPolygon(QPolygonF(points))
    path.closeSubpath()
    path.addEllipse(QPointF(16, 16), 5, 5)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillPath(path, QColor("#243248"))
    return QIcon(pixmap)


class Composer(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.submitted.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class AssistantChat(QDialog):
    def __init__(self, assistant):
        owner = assistant.window
        super().__init__(owner, Qt.WindowType.Window)
        self.setObjectName("assistantChat")
        self.setWindowTitle("Assistente · CutManager")
        self.setWindowIcon(assistant_icon())
        self.setMinimumSize(340, 420)
        self.setStyleSheet("""
            QDialog#assistantChat {background:#f2f4f7;}
            QScrollArea {border:0; background:transparent;}
            QWidget#assistantTranscript {background:transparent;}
            QToolButton[header="true"] {border:0; border-radius:6px; padding:4px 7px; color:#243248;}
            QToolButton[header="true"]:hover {background:#e1e7ee;}
            QPlainTextEdit#assistantInput {background:white; border:1px solid #c6d0db;
                                           border-radius:9px; padding:6px; font-size:10pt;}
            QPushButton#assistantSend {background:#ef2525; color:white; border:0;
                                       border-radius:9px; padding:7px 14px; font-weight:600;}
            QPushButton#assistantSend:disabled {background:#e9a3a3;}
            QPushButton#assistantStop {background:#e1e7ee; border:0; border-radius:9px; padding:7px 12px;}
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(2)
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(28, 28))
        header.addWidget(logo)
        header.addStretch()
        for caption, tip, action in (
            ("Presentazione", "Dimostrazione Fotoba XLA", lambda: assistant.menu().exec(QCursor.pos())),
            ("Nuova", "Nuova conversazione", assistant.clear),
            ("Segnala problema", "Segnala problema", assistant.report),
            (None, "Impostazioni assistente", assistant.configure),
        ):
            button = QToolButton()
            button.setProperty("header", True)
            if caption is None:
                button.setIcon(settings_icon())
                button.setIconSize(QSize(16, 16))
                button.setAccessibleName(tr(tip))
            else:
                button.setText(caption)
            button.setToolTip(tip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda checked=False, perform=action: perform())
            header.addWidget(button)
        root.addLayout(header)

        transcript = QWidget(objectName="assistantTranscript")
        self.messages = QVBoxLayout(transcript)
        self.messages.setContentsMargins(2, 2, 6, 2)
        self.messages.setSpacing(10)
        self.messages.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(transcript)
        root.addWidget(self.scroll, 1)
        self.status = QLabel()
        self.status.setStyleSheet("color:#5a6573; font-style:italic;")
        self.status.hide()
        root.addWidget(self.status)
        self.thinking = QTimer(self, interval=400)
        self.thinking.timeout.connect(self.animate_status)
        self.dots = 0

        self.question = Composer(objectName="assistantInput")
        self.question.setPlaceholderText("Scrivi una domanda… (Invio per inviare, Maiusc+Invio per andare a capo)")
        self.question.setFixedHeight(76)
        self.question.submitted.connect(assistant.send)
        root.addWidget(self.question)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel_button = QPushButton("Interrompi", objectName="assistantStop")
        self.cancel_button.clicked.connect(assistant.cancel)
        self.cancel_button.hide()
        actions.addWidget(self.cancel_button)
        self.send_button = QPushButton("Invia", objectName="assistantSend")
        self.send_button.clicked.connect(assistant.send)
        actions.addWidget(self.send_button)
        root.addLayout(actions)

        saved = assistant.prefs.value("assistant/chatGeometry")
        if not saved or not self.restoreGeometry(saved):
            self.resize(420, 620)
            bounds = owner.frameGeometry()
            self.move(bounds.right() - self.width() - 40, bounds.top() + 110)
        self.finished.connect(lambda: assistant.prefs.setValue("assistant/chatGeometry", self.saveGeometry()))

    def appear(self):
        if QGuiApplication.screenAt(self.frameGeometry().center()) is None:
            bounds = self.parentWidget().frameGeometry()
            self.move(bounds.right() - self.width() - 40, bounds.top() + 110)
        self.show()
        self.raise_()
        self.activateWindow()
        self.question.setFocus()

    def message(self, who, content):
        user, error = who == "Tu", who == "Errore"
        text = QLabel(wordWrap=True)
        text.setProperty("_no_translate", True)
        text.setTextFormat(Qt.TextFormat.PlainText if user or error else Qt.TextFormat.MarkdownText)
        text.setText(content)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text.setAccessibleName(tr(who))
        text.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if error:
            text.setStyleSheet("color:#a12b2b; font-size:9pt; padding:2px 6px;")
            row.addWidget(text)
        elif user:
            text.setStyleSheet("background:#245d96; color:white; border-radius:12px; padding:8px 11px; font-size:10pt;")
            row.addStretch(1)
            row.addWidget(text, 5)
        else:
            text.setStyleSheet("background:white; color:#1f2d3d; border:1px solid #d5dde6;"
                               "border-radius:12px; padding:8px 11px; font-size:10pt;")
            row.addWidget(text, 6)
            row.addStretch(1)
        self.messages.insertLayout(self.messages.count() - 1, row)
        QTimer.singleShot(30, self.scroll_end)

    def scroll_end(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear_messages(self):
        while self.messages.count() > 1:
            row = self.messages.takeAt(0).layout()
            while row.count():
                item = row.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
            row.deleteLater()

    def animate_status(self):
        self.status.setText(tr("Sto pensando") + "." * self.dots)
        self.dots = (self.dots + 1) % 4

    def set_busy(self, busy):
        self.send_button.setEnabled(not busy)
        self.cancel_button.setVisible(busy)
        self.status.setVisible(busy)
        if busy:
            self.dots = 0
            self.animate_status()
            self.thinking.start()
        else:
            self.thinking.stop()
