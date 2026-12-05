from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from .i18n import tr
from .licensing import MAX_SIZE, LicenseProvider


class ProtectionDialog(QDialog):
    def __init__(self, owner, splash, startup=False):
        super().__init__(owner)
        self.owner = owner
        self.startup = startup
        self.busy = False
        self.setWindowTitle(tr("CutManager · Protezione DevStudio"))
        layout = QVBoxLayout(self)
        banner = QLabel()
        banner.setPixmap(QPixmap(str(splash)))
        layout.addWidget(banner, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.status = QLabel(wordWrap=True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        label = QLabel(tr("Seriale della licenza Internet"))
        self.serial = QLineEdit()
        self.serial.setMaxLength(24)
        label.setBuddy(self.serial)
        layout.addWidget(label)
        layout.addWidget(self.serial)
        self.register = QPushButton(tr("Registrazione Internet…"))
        self.register.clicked.connect(self.begin)
        self.serial.returnPressed.connect(self.begin)
        self.import_file = QPushButton(tr("Importa file di licenza…"))
        self.import_file.clicked.connect(self.import_license)
        row = QHBoxLayout()
        row.addWidget(self.register)
        row.addWidget(self.import_file)
        layout.addLayout(row)
        buttons = QHBoxLayout()
        cancel = QPushButton(tr("Esci"))
        cancel.clicked.connect(self.reject)
        cancel.setVisible(startup)
        self.continue_button = QPushButton(tr("Continua in demo" if startup else "Chiudi"))
        self.continue_button.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addStretch()
        buttons.addWidget(self.continue_button)
        layout.addLayout(buttons)

    def set_busy(self, busy):
        self.busy = busy
        self.serial.setEnabled(not busy)
        self.register.setEnabled(not busy)
        self.import_file.setEnabled(not busy)

    def verify_existing(self):
        self.set_busy(True)
        self.status.setText(tr("Verifica della licenza…"))
        self.owner.check_license(self.existing_active, self.show_failure)

    def existing_active(self, active):
        if not self.isVisible():
            return
        self.set_busy(False)
        self.status.setText(tr("Licenza USB DevStudio attiva" if active.hardware else "Licenza Internet DevStudio attiva"))
        self.continue_button.setText(tr("Avvia" if self.startup else "Chiudi"))
        if self.startup:
            self.accept()

    def show_failure(self, error):
        if self.isVisible():
            self.set_busy(False)
            self.status.setText(tr(str(error)))

    def begin(self):
        if self.busy:
            return
        self.set_busy(True)
        self.status.setText(tr("Apertura della registrazione Internet…"))
        serial = self.serial.text()
        language = self.owner.language.code
        self.owner.run_job(None, lambda: LicenseProvider().registration_url(serial, language),
                           self.open_browser, self.show_failure)

    def open_browser(self, address):
        if not self.isVisible():
            return
        if QDesktopServices.openUrl(QUrl(address)):
            self.set_busy(False)
            self.status.setText(tr("Completa la registrazione su devstudio.it. Scarica il file e seleziona «Importa file di licenza…» in questa finestra."))
            self.import_file.setFocus()
        else:
            self.show_failure(tr("Impossibile aprire la registrazione nel browser."))

    def import_license(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Seleziona il file ricevuto dalla registrazione"), "",
                                            "File licenza (*.dsk *.json *.fci);;Tutti i file (*)")
        if not path:
            return
        self.set_busy(True)
        serial = self.serial.text()

        def save():
            with Path(path).open("rb") as stream:
                return LicenseProvider().register_internet(stream.read(MAX_SIZE + 1), serial)

        self.owner.run_job(None, save, self.saved, self.show_failure)

    def saved(self, active):
        self.owner.active_license = active
        self.owner.license_problem = ""
        if self.isVisible():
            self.set_busy(False)
            self.continue_button.setText(tr("Avvia" if self.startup else "Chiudi"))
            self.status.setText(tr("Licenza Internet attiva. File JSON salvato."))
            self.serial.clear()
