from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QStyle, QStyleOptionFocusRect, QToolButton, QWidget


class ArtworkButton(QToolButton):
    def __init__(self, path, key, label, action):
        super().__init__(objectName="guide_" + key)
        self.artwork = {state: QPixmap(str(path / f"{key}-{state}.png"))
                        for state in ("normal", "roll", "press")}
        self.setFixedSize(78, 70)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if action is None:
            self.setEnabled(False)
        else:
            self.clicked.connect(action)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event):
        state = "normal"
        if self.isEnabled():
            if self.isDown():
                state = "press"
            elif self.underMouse():
                state = "roll"
        image = self.artwork[state]
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), image, QRect(0, 0, self.width(), self.height()))
        if self.hasFocus() and self.testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
            focus = QStyleOptionFocusRect()
            focus.initFrom(self)
            focus.rect = self.rect().adjusted(3, 3, -3, -3)
            self.style().drawPrimitive(QStyle.PrimitiveElement.PE_FrameFocusRect, focus, painter, self)


class XojoToolbar(QWidget):
    def __init__(self, path, left, right, assistant, assistant_menu):
        super().__init__()
        self.background = QPixmap(str(path / "toolUp.png"))
        self.setFixedHeight(85)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 2, 15)
        layout.setSpacing(3)
        for key, label, action in left:
            layout.addWidget(ArtworkButton(path, key, label, action))
        help_button = QPushButton("[Click for Help]", objectName="guide_assistant")
        help_button.setCursor(Qt.CursorShape.PointingHandCursor)
        help_button.setStyleSheet("QPushButton {color:white; background:transparent; border:0; padding:2px 6px;}"
                                  "QPushButton:hover {text-decoration:underline;}")
        help_button.clicked.connect(assistant)
        help_button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        help_button.customContextMenuRequested.connect(lambda point: assistant_menu(help_button.mapToGlobal(point)))
        layout.addSpacing(20)
        layout.addWidget(help_button, alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addStretch()
        for key, label, action in right:
            layout.addWidget(ArtworkButton(path, key, label, action))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawTiledPixmap(self.rect(), self.background)
