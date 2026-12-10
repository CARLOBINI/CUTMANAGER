from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QMenu, QStyle, QStyleOptionFocusRect, QToolButton, QWidget

from .assistant_widgets import assistant_icon


class ArtworkButton(QToolButton):
    def __init__(self, path, key, label, action, size=(78, 70), object_name=None):
        super().__init__(objectName=object_name or "guide_" + key)
        self.artwork = {state: QPixmap(str(path / f"{key}-{state}.png"))
                        for state in ("normal", "roll", "press")}
        self.setFixedSize(*size)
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
    def __init__(self, path, actions, assistant, assistant_menu):
        super().__init__()
        self.background = QPixmap(str(path / "toolUp.png"))
        self.setFixedHeight(85)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 2, 15)
        layout.setSpacing(3)
        for key, label, action in actions:
            layout.addWidget(ArtworkButton(path, key, label, action))
        help_button = QToolButton(objectName="guide_assistant")
        help_button.setText("Assistente IA")
        help_button.setAccessibleName("Assistente IA")
        help_button.setToolTip("Assistente IA (F1)")
        help_button.setIcon(assistant_icon())
        help_button.setIconSize(QSize(38, 38))
        help_button.setFixedSize(72, 70)
        help_button.setCursor(Qt.CursorShape.PointingHandCursor)
        help_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        help_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        help_button.setStyleSheet("QToolButton {color:#202020; background:transparent; padding:3px 7px;}"
                                  "QToolButton:hover {background:rgba(255,255,255,90);}"
                                  "QToolButton:pressed {background:rgba(0,0,0,30);}")
        help_button.clicked.connect(assistant)
        menu = QMenu(help_button)
        menu.aboutToShow.connect(lambda: assistant_menu(menu))
        help_button.setMenu(menu)
        help_button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        help_button.customContextMenuRequested.connect(lambda point: menu.exec(help_button.mapToGlobal(point)))
        layout.addSpacing(10)
        layout.addWidget(help_button)
        layout.addStretch()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawTiledPixmap(self.rect(), self.background)
