from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import QDate, QEvent, QLocale, QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QRadioButton, QSizePolicy, QStyle, QVBoxLayout, QWidget,
)

from .i18n import tr
from .licensing import MAX_SIZE, LicenseError, LicenseProvider
from .ui_state import remember_dialog
from .updates import check_update, download_update
from .version import VERSION


CARD_STYLE = """
QFrame#licenseChoice {background:white; border:2px solid #c5cbd3; border-radius:8px;}
QFrame#licenseChoice:hover {border-color:#7799b8;}
QFrame#licenseChoice[selected="true"] {background:#edf6ff; border:2px solid #1674b8;}
QRadioButton {background:transparent; color:#23303d; padding:5px; font-size:16px; spacing:10px;}
QRadioButton:checked {font-weight:700; color:#125787;}
QRadioButton::indicator {width:22px; height:22px; border:2px solid #8494a5; border-radius:13px; background:white;}
QRadioButton::indicator:checked {border-color:#1674b8;
 background:qradialgradient(cx:0.5,cy:0.5,radius:0.5,stop:0 #1674b8,stop:0.55 #1674b8,stop:0.6 white,stop:1 white);}
"""
START_STYLE = """
QPushButton {background:#0878c9; color:white; font-size:16px; font-weight:600;
 border:1px solid #0564a9; border-radius:6px; padding:8px 22px;}
QPushButton:hover {background:#006bb4;}
QPushButton:pressed {background:#044e85;}
QPushButton:disabled {background:#b8c5d0; border-color:#a1afbb;}
"""


class ProtectionCard(QFrame):
    def __init__(self, label, picture, group):
        super().__init__(objectName="licenseChoice")
        self.setStyleSheet(CARD_STYLE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        contents = QVBoxLayout(self)
        contents.setContentsMargins(14, 12, 14, 12)
        contents.setSpacing(8)
        image = QLabel()
        image.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        image.setFixedHeight(84)
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setPixmap(picture)
        contents.addWidget(image)
        self.radio = QRadioButton(label)
        group.addButton(self.radio)
        contents.addWidget(self.radio, alignment=Qt.AlignmentFlag.AlignCenter)
        self.radio.toggled.connect(self.update_selection)

    def update_selection(self, selected):
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.radio.click()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


def internet_picture():
    picture = QPixmap(112, 70)
    picture.fill(Qt.GlobalColor.transparent)
    with QPainter(picture) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#2878b8"), 2.5))
        painter.setBrush(QColor("#e6f4fc"))
        painter.drawEllipse(QRectF(28, 7, 56, 56))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(43, 7, 26, 56))
        for left, right, y in ((28, 84, 35), (32, 80, 21), (32, 80, 49)):
            painter.drawLine(QPointF(left, y), QPointF(right, y))
    return picture


class ProtectionDialog(QDialog):
    def __init__(self, owner, splash, startup=False):
        super().__init__(None if startup else owner)
        self.owner = owner
        self.provider = LicenseProvider()
        self.startup = startup
        self.automatic = startup
        self.active = None
        self.busy = False
        self.setWindowTitle("CutManager · Licenza")
        self.resize(740, 700)
        remember_dialog(self, owner.prefs, "license")
        layout = QVBoxLayout(self)
        banner = QLabel()
        banner.setPixmap(QPixmap(str(splash)).scaled(600, 180, Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
        layout.addWidget(banner, alignment=Qt.AlignmentFlag.AlignHCenter)

        heading = QHBoxLayout()
        question = QLabel("Che tipo di protezione utilizzi?", wordWrap=True)
        font = question.font()
        font.setPointSize(13)
        font.setBold(True)
        question.setFont(font)
        heading.addWidget(question, 1)
        language = QComboBox()
        language.setProperty("_fixed_labels", True)
        language.setAccessibleName("Lingua")
        language.setMinimumWidth(155)
        for code, name in owner.language.choices:
            language.addItem(name, code)
        language.setCurrentIndex(language.findData(owner.language.code))
        language.currentIndexChanged.connect(lambda: owner.language.set_language(language.currentData()))
        heading.addWidget(language)
        layout.addLayout(heading)

        choices = QHBoxLayout()
        choices.setSpacing(16)
        group = QButtonGroup(self)
        rockey = QPixmap(str(splash.with_name("rockey-cutout.png"))).scaled(
            112, 84, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        hardware = ProtectionCard("Chiave hardware Rockey", rockey, group)
        internet = ProtectionCard("Licenza Internet", internet_picture(), group)
        choices.addWidget(hardware, 1)
        choices.addWidget(internet, 1)
        self.hardware = hardware.radio
        self.internet = internet.radio
        self.hardware.toggled.connect(self.mode)
        layout.addLayout(choices)

        self.usb_row = QWidget()
        usb = QHBoxLayout(self.usb_row)
        usb.setContentsMargins(0, 0, 0, 0)
        self.keys = QComboBox()
        self.keys.setProperty("_fixed_labels", True)
        self.keys.currentIndexChanged.connect(lambda: self.clear_active() if not self.busy else None)
        self.find_usb = QPushButton("Cerca ID USB")
        self.find_usb.clicked.connect(self.discover)
        usb.addWidget(self.keys, 1)
        usb.addWidget(self.find_usb)
        layout.addWidget(self.usb_row)

        self.serial = QLineEdit()
        self.serial.setMaxLength(40)
        self.serial.textEdited.connect(self.clear_active)
        layout.addWidget(self.serial)
        self.status = QLabel(wordWrap=True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.summary = QWidget()
        summary = QVBoxLayout(self.summary)
        summary.setContentsMargins(0, 8, 0, 8)
        self.license_title = QLabel("Licenza CutManager attiva")
        title_font = self.license_title.font()
        title_font.setBold(True)
        title_font.setPointSize(16)
        self.license_title.setFont(title_font)
        summary.addWidget(self.license_title)
        cards = QHBoxLayout()
        self.kind_title, self.kind_value = self.summary_card(cards, "Tipo:")
        self.deadline_title, self.deadline_value = self.summary_card(cards, "Scadenza supporto:")
        self.module_title, self.module_value = self.summary_card(cards, "Modulo:")
        summary.addLayout(cards)
        layout.addWidget(self.summary)
        self.summary.hide()
        layout.addStretch()

        actions = QHBoxLayout()
        self.verify_button = QPushButton("Verifica")
        self.verify_button.clicked.connect(self.verify_existing)
        self.register = QPushButton("Registrazione Internet…")
        self.register.clicked.connect(self.begin)
        self.import_file = QPushButton("Importa file di licenza…")
        self.import_file.clicked.connect(self.import_license)
        for button in (self.verify_button, self.register, self.import_file):
            actions.addWidget(button)
        layout.addLayout(actions)

        buttons = QHBoxLayout()
        self.demo = QPushButton("Continua in demo")
        self.demo.setVisible(startup)
        self.demo.clicked.connect(self.accept)
        close = QPushButton("Esci" if startup else "Annulla")
        close.clicked.connect(self.reject)
        self.continue_button = QPushButton("Avvia" if startup else "Usa licenza")
        self.continue_button.setProperty("_no_translate", True)
        self.continue_button.setStyleSheet(START_STYLE)
        self.continue_button.setMinimumWidth(125)
        self.continue_button.clicked.connect(self.use_license)
        buttons.addWidget(self.demo)
        self.update_button = QPushButton("Controlla aggiornamenti")
        self.update_button.setObjectName("checkCutManagerUpdates")
        self.update_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
        self.update_button.setVisible(startup and sys.platform == "win32")
        self.update_button.clicked.connect(self.check_for_update)
        buttons.addWidget(self.update_button)
        buttons.addStretch()
        buttons.addWidget(close)
        buttons.addWidget(self.continue_button)
        layout.addLayout(buttons)

        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.verify_button.setDefault(True)

        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)
        self.finished.connect(self.timer.stop)
        self.seconds = 0
        self.auto_filter = False
        for control in (self, *self.findChildren(QWidget)):
            control.installEventFilter(self)
        self.auto_filter = True
        self.internet_serial = self.provider.remembered_internet_serial()
        self.hardware.setChecked(self.provider.preferred_hardware())
        self.internet.setChecked(not self.hardware.isChecked())
        self.mode()

    @staticmethod
    def summary_card(cards, title):
        frame = QFrame(objectName="licenseSummary")
        frame.setStyleSheet("QFrame#licenseSummary {background:palette(base); border:1px solid #d5dfe9; border-radius:8px;}")
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 14, 12, 14)
        caption = QLabel(title)
        caption.setStyleSheet("color:#536679")
        layout.addWidget(caption)
        value = QLabel()
        value.setProperty("_no_translate", True)
        font = value.font()
        font.setBold(True)
        font.setPointSize(12)
        value.setFont(font)
        layout.addWidget(value)
        cards.addWidget(frame, 1)
        return caption, value

    def eventFilter(self, obj, event):
        if getattr(self, "auto_filter", False) and self.automatic and event.type() in (
                QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.NonClientAreaMouseButtonPress):
            self.automatic = False
            if self.timer.isActive():
                self.timer.stop()
                self.continue_button.setText(tr("Avvia"))
                self.notice("Licenza CutManager attiva")
        if (getattr(self, "auto_filter", False) and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and (obj is self.serial or obj is self.keys or obj is self)):
            if not event.isAutoRepeat():
                self.verify_existing()
            return True
        return super().eventFilter(obj, event)

    def notice(self, value):
        self.status.setText(tr(str(value)))

    def clear_active(self):
        self.active = None
        self.timer.stop()
        self.summary.hide()
        self.continue_button.setText(tr("Avvia" if self.startup else "Usa licenza"))
        self.continue_button.setEnabled(False)

    def mode(self):
        self.clear_active()
        hardware = self.hardware.isChecked()
        self.usb_row.setVisible(hardware)
        self.serial.setReadOnly(hardware)
        self.serial.setPlaceholderText(tr("Seriale della chiave" if hardware else "Codice della licenza Internet"))
        self.register.setText("Registrazione USB…" if hardware else "Registrazione Internet…")
        self.serial.setText("" if hardware else self.internet_serial)
        self.notice("")
        if hardware and self.isVisible():
            self.discover()

    def set_busy(self, busy):
        self.busy = busy
        for widget in (self.hardware, self.internet, self.keys, self.serial, self.find_usb,
                       self.verify_button, self.register, self.import_file, self.update_button):
            widget.setEnabled(not busy)
        self.continue_button.setEnabled(not busy and self.active is not None)

    def check_for_update(self):
        if self.busy:
            return
        self.automatic = False
        self.timer.stop()
        self.continue_button.setText(tr("Avvia"))
        self.set_busy(True)
        self.notice("Controllo aggiornamenti in corso…")

        def failed(exc):
            if self.isVisible():
                self.set_busy(False)
                self.notice("Aggiornamento non riuscito. Riprova più tardi.")
                QMessageBox.warning(self, tr("Aggiornamenti CutManager"),
                                    tr("Aggiornamento non riuscito. Riprova più tardi.") + "\n\n" + str(exc))

        def launch(path):
            if not self.isVisible():
                path.unlink(missing_ok=True)
                path.parent.rmdir()
                return
            language = "it" if self.owner.language.code == "it" else "en"
            subprocess.Popen([str(path), f"/LANG={language}"], cwd=path.parent)
            self.reject()

        def checked(update):
            if not self.isVisible():
                return
            if update is None:
                self.set_busy(False)
                self.notice(tr("CutManager %1 è già aggiornato.", VERSION))
                return
            confirm = QMessageBox.question(self, tr("Aggiornamenti CutManager"),
                                           tr("È disponibile CutManager %1. Scaricare e aprire il setup?", update.version))
            if confirm != QMessageBox.StandardButton.Yes:
                self.set_busy(False)
                self.notice("")
                return
            self.notice("Scaricamento e verifica del setup firmato…")
            self.owner.run_job(None, lambda: download_update(update), launch, failed)

        self.owner.run_job(None, check_update, checked, failed)

    def discover(self, on_done=None):
        if self.busy:
            return
        self.set_busy(True)
        self.notice("Ricerca della chiave USB…")

        def found(keys):
            if not self.isVisible():
                return
            self.keys.clear()
            for code in keys:
                self.keys.addItem("ID USB · " + code, code)
            preferred = self.keys.findData(self.provider.selected_usb)
            if preferred >= 0:
                self.keys.setCurrentIndex(preferred)
            self.set_busy(False)
            if keys:
                self.notice("")
                if callable(on_done):
                    on_done()
            else:
                self.notice("Nessuna chiave USB rilevata")

        self.owner.run_job(None, self.provider.usb_ids, found, self.show_failure)

    def start(self):
        if self.hardware.isChecked():
            self.discover(self.verify_existing)
        elif self.internet_serial:
            self.verify_existing()

    def selection(self):
        hardware = self.hardware.isChecked()
        key_id = self.keys.currentData() if hardware else ""
        if hardware and not key_id:
            raise LicenseError("Cerca e seleziona la chiave USB DevStudio.")
        return hardware, key_id, "" if hardware else self.serial.text()

    def verify_existing(self):
        if self.busy:
            return
        try:
            hardware, key_id, serial = self.selection()
        except LicenseError as exc:
            self.show_failure(exc)
            return
        self.clear_active()
        self.set_busy(True)
        self.notice("Verifica della licenza…")
        language = self.owner.language.code
        self.owner.run_job(None, lambda: self.provider.verify(language, hardware_mode=hardware,
                                                             usb_id=key_id, serial=serial),
                           self.existing_active, self.show_failure)

    def existing_active(self, active):
        if not self.isVisible():
            return
        self.active = active
        self.set_busy(False)
        self.serial.setText(active.serial)
        self.kind_value.setText(tr("Full" if active.full else "A tempo"))
        self.deadline_title.setText(tr("Scadenza supporto:" if active.full else "Scadenza licenza:"))
        date = active.deadline.date()
        self.deadline_value.setText(QLocale().toString(QDate(date.year, date.month, date.day), QLocale.FormatType.ShortFormat))
        self.module_value.setText("15 · CutManager")
        self.summary.show()
        self.notice("Licenza CutManager attiva")
        if self.automatic:
            self.seconds = 5
            self.render_countdown()
            self.timer.start()

    def tick(self):
        self.seconds -= 1
        if self.seconds <= 0:
            self.timer.stop()
            self.use_license()
        else:
            self.render_countdown()

    def render_countdown(self):
        self.continue_button.setText(tr("Avvia (%1)", self.seconds))
        self.status.setText(tr("Accesso automatico tra %1 secondi. Fai clic per interrompere.", self.seconds))

    def use_license(self):
        if self.active is None or self.busy:
            return
        self.owner.active_license = self.active
        self.owner.license_problem = ""
        self.owner.prefs.setValue("licensing/activeKind", "hardware" if self.active.hardware else "internet")
        if self.active.hardware:
            self.owner.prefs.setValue("licensing/activeUsbId", self.keys.currentData())
        else:
            self.owner.prefs.setValue("licensing/internetSerial", self.active.serial)
        self.owner.prefs.sync()
        self.accept()

    def show_failure(self, error):
        if self.isVisible():
            self.set_busy(False)
            self.notice(error)

    def begin(self):
        if self.busy:
            return
        try:
            _, key_id, serial = self.selection()
        except LicenseError as exc:
            self.show_failure(exc)
            return
        self.set_busy(True)
        self.notice("Apertura della registrazione…")
        language = self.owner.language.code
        self.owner.run_job(None, lambda: self.provider.registration_url(serial, language, usb_id=key_id),
                           self.open_browser, self.show_failure)

    def open_browser(self, address):
        if not self.isVisible():
            return
        if QDesktopServices.openUrl(QUrl(address)):
            self.set_busy(False)
            self.notice("Completa la registrazione su devstudio.it, poi torna qui e premi Verifica. Puoi anche importare il file di licenza se KeyCBX è configurato.")
            self.import_file.setFocus()
        else:
            self.show_failure("Impossibile aprire la registrazione nel browser.")

    def import_license(self):
        if self.busy:
            return
        try:
            _, key_id, serial = self.selection()
        except LicenseError as exc:
            self.show_failure(exc)
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("Seleziona il file ricevuto dalla registrazione"), "",
                                            "File licenza (*.dsk *.json *.fci);;Tutti i file (*)")
        if not path:
            return
        self.set_busy(True)

        def save():
            with Path(path).open("rb") as stream:
                return self.provider.register(stream.read(MAX_SIZE + 1), serial, usb_id=key_id)

        self.owner.run_job(None, save, self.saved, self.show_failure)

    def saved(self, active):
        self.automatic = False
        self.existing_active(active)
        self.notice("Licenza attiva. File JSON salvato.")
