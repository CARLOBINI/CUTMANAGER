from __future__ import annotations

from dataclasses import asdict
from html import escape
import json
from pathlib import Path
import re
import sys
import unicodedata

from PySide6.QtCore import QPoint, QProcess, QPropertyAnimation, QTimer, Qt
from PySide6.QtGui import QCursor, QIcon
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QTextBrowser,
    QToolButton, QVBoxLayout, QWidget,
)

from .assistant_service import AssistantService, CLIENT, Conversation, access_code, save_code
from .i18n import tr

ASSETS = Path(__file__).with_name("assets")
ASSISTANT = ASSETS / "assistant"
ZONES = {
    "open": "Apri file", "sidebar": "Impostazioni del montaggio", "preview": "Anteprima",
    "images": "Immagini del lavoro", "xla": "Marche Fotoba XLA", "export": "Esporta",
    "hotfolder": "Hot Folder", "assistant": "Assistente IA",
}
SENSITIVE = re.compile(
    r'''(?i)\b(?:[a-z]:[\\/]|\\\\|/(?:home|users|mnt|tmp)/)[^\n<>"]*|'''
    r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|\b(?:password|token|api[_ -]?key|licenza|license|codice di accesso)\s*[:=]\s*\S+|"
    r"\bsk-[a-z0-9_-]+\b|\b[\w.-]+\.(?:pdf|tiff?|jpe?g|png|svgz?|ai|eps|psd|webp|heic|avif|jxl)\b|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b"
)


def redact(text, code=""):
    if code:
        text = re.sub(r"(?<!\w)" + re.escape(code) + r"(?!\w)", "[…]", text)
    return SENSITIVE.sub("[…]", text)[:12000]


def tool_definition(name, description, required=(), **properties):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "required": list(required), "additionalProperties": False,
                           "properties": {k: {"type": "string", "description": v} for k, v in properties.items()}}}}


TOOLS = [
    tool_definition("get_app_state", "Legge area, layout, pagine e marche del lavoro CutManager, senza nomi dei file."),
    tool_definition("get_settings", "Legge impostazioni sicure di CutManager."),
    tool_definition("get_errors", "Legge gli ultimi errori di CutManager in forma anonimizzata."),
    tool_definition("get_activity_log", "Legge le ultime attività di montaggio ed esportazione, senza nomi dei file."),
    tool_definition("search_knowledge", "Cerca nella guida tecnica CutManager.", ("query",), query="Parole chiave"),
    tool_definition("read_knowledge", "Legge una sezione della guida CutManager.", ("document",), document="ID sezione"),
    tool_definition("point_at", "Evidenzia un controllo CutManager.", ("zone", "text"), zone="ID zona", text="Breve spiegazione"),
    tool_definition("start_tour", "Avvia la presentazione guidata richiesta dall'utente.", ("id",), id="ID presentazione"),
    tool_definition("prepare_problem_report", "Apre una bozza locale di segnalazione per l'utente.", summary="Riassunto"),
]


def parse_knowledge(text):
    result = {}
    for part in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        head, _, body = part.partition("\n")
        key, _, title = head.partition(" | ")
        result[key.strip()] = f"{title.strip() or key.strip()}\n{body.strip()}"
    return result


def normalized_words(value):
    return set(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


class Assistant:
    def __init__(self, window):
        self.window, self.prefs = window, window.prefs
        self.service = AssistantService(window)
        self.chat = None
        self.errors = []
        self.activity = []
        self.documents = parse_knowledge((ASSISTANT / "guida.md").read_text(encoding="utf-8"))
        self.tours = json.loads((ASSISTANT / "tours/cutmanager.json").read_text(encoding="utf-8"))
        self.conversation = Conversation(self.service, self.tool, TOOLS, window)
        self.conversation.text.connect(self.reply)
        self.conversation.error.connect(self.failed)
        self.conversation.busy.connect(self.set_busy)
        self.guide = Guide(self)
        self.voice = QProcess(window)
        self.voice.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.window.language.changed.connect(self.language_changed)

    def language_changed(self):
        if self.guide.card.isVisible():
            self.guide.show_step()

    def launch(self):
        if self.prefs.value("assistant/robot", True, type=bool):
            self.guide.show_robot()
            if not self.prefs.value("assistant/intro", False, type=bool):
                self.prefs.setValue("assistant/intro", True)
                self.guide.start("presentazione")

    def record_activity(self, action):
        self.activity = [*self.activity[-14:], action]

    def record_error(self, message):
        self.errors.append(redact(str(message), access_code(self.prefs)))
        if len(self.errors) > 10:
            self.errors.pop(0)

    def menu(self, menu=None):
        menu = menu or QMenu(self.window)
        menu.addAction(tr("Apri la chat"), self.open_chat)
        menu.addAction(tr("Ripeti presentazione"), lambda: self.guide.start("presentazione"))
        features = menu.addMenu(tr("Funzionalità"))
        for tour in self.tours:
            if tour["id"] != "presentazione":
                features.addAction(self.localized(tour["titolo"]), lambda key=tour["id"]: self.guide.start(key))
        menu.addSeparator()
        menu.addAction(tr("Impostazioni assistente"), self.configure)
        menu.addAction(tr("Cosa viene inviato?"), self.show_context)
        menu.addAction(tr("Segnala problema"), self.report)
        return menu

    def localized(self, values):
        return values.get(self.window.language.code) or values.get("en") or values.get("it", "")

    def open_chat(self):
        if self.chat is None:
            self.chat = QDialog(self.window, Qt.WindowType.Tool)
            self.chat.setWindowTitle("Assistente IA")
            self.chat.resize(510, 480)
            saved = self.prefs.value("assistant/chatGeometry")
            if saved:
                self.chat.restoreGeometry(saved)
            self.chat.finished.connect(lambda: self.prefs.setValue("assistant/chatGeometry", self.chat.saveGeometry()))
            layout = QVBoxLayout(self.chat)
            top = QHBoxLayout()
            for title, action in (("Presentazione", lambda: self.menu().exec(QCursor.pos())),
                                  ("Impostazioni assistente", self.configure), ("Nuova chat", self.clear)):
                button = QPushButton(title)
                button.clicked.connect(action)
                top.addWidget(button)
            layout.addLayout(top)
            self.transcript = QTextBrowser()
            self.transcript.setOpenExternalLinks(False)
            self.transcript.setProperty("_no_translate", True)
            layout.addWidget(self.transcript, 1)
            self.question = QLineEdit(placeholderText="Scrivi una domanda su CutManager…")
            self.question.returnPressed.connect(self.send)
            row = QHBoxLayout()
            row.addWidget(self.question, 1)
            self.send_button = QPushButton("Invia")
            self.send_button.clicked.connect(self.send)
            row.addWidget(self.send_button)
            self.cancel_button = QPushButton("Interrompi")
            self.cancel_button.clicked.connect(self.conversation.cancel)
            self.cancel_button.setEnabled(False)
            row.addWidget(self.cancel_button)
            layout.addLayout(row)
        self.chat.show()
        self.chat.raise_()
        self.chat.activateWindow()
        self.question.setFocus()

    def clear(self):
        self.conversation.cancel()
        self.conversation.history.clear()
        if self.chat:
            self.transcript.clear()

    def chat_line(self, who, content):
        if self.chat:
            self.transcript.append(f"<b>{escape(tr(who))}</b><br>{escape(content).replace(chr(10), '<br>')}<br>")
            self.transcript.verticalScrollBar().setValue(self.transcript.verticalScrollBar().maximum())

    def send(self):
        question = self.question.text().strip()
        if not question or not self.send_button.isEnabled():
            return
        code = access_code(self.prefs)
        if not code:
            self.failed(tr("Configura il codice di accesso DevStudio prima di inviare una domanda."))
            return
        question = redact(question, code)
        self.chat_line("Tu", question)
        self.question.clear()
        self.conversation.send(code, self.prompt(), question)

    def set_busy(self, active):
        if self.chat:
            self.send_button.setEnabled(not active)
            self.cancel_button.setEnabled(active)

    def reply(self, answer):
        answer = redact(answer, access_code(self.prefs))
        self.chat_line("Assistente IA", answer)
        if self.prefs.value("assistant/speak", False, type=bool):
            self.speak(answer)

    def failed(self, error):
        self.chat_line("Errore", redact(error, access_code(self.prefs)))

    def speak(self, answer):
        if sys.platform != "win32" or self.voice.state() != QProcess.ProcessState.NotRunning:
            return
        cultures = {"it": "it-IT", "en": "en-US", "es": "es-ES", "de": "de-DE", "fr": "fr-FR",
                    "pt": "pt-PT", "zh_CN": "zh-CN", "ja": "ja-JP"}
        culture = cultures.get(self.window.language.code, "en-US")
        script = ("Add-Type -AssemblyName System.Speech; "
                  "$v=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  f"try{{$v.SelectVoiceByHints(0,0,0,[cultureinfo]'{culture}')}}catch{{}}; "
                  "[Console]::InputEncoding=[Text.Encoding]::UTF8; $v.Speak([Console]::In.ReadToEnd())")
        self.voice.start("powershell.exe", ["-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script])
        self.voice.write(answer[:5000].encode("utf-8"))
        self.voice.closeWriteChannel()

    def state(self):
        w = self.window
        settings = asdict(w.settings())
        fields = ("width", "height", "automatic_height", "minimum_height", "top", "bottom", "left", "right",
                  "gap_x", "gap_y", "marks", "barcode", "duplex", "mode", "fit", "bleed", "multiple", "run_copies")
        return {"software": "CutManager", "lingua": w.language.code,
                "soggetti": len(w.assets), "pagine": len(w.sheets), "hot_folder": w.monitor.isActive(),
                "impostazioni_mm": {key: settings[key] for key in fields}}

    def prompt(self):
        languages = dict(self.window.language.choices)
        language = languages.get(self.window.language.code, "English")
        tours = ", ".join(t["id"] for t in self.tours)
        return (
            f"Sei l'assistente di CutManager di DevStudio. Rispondi in {language}, con termini dell'interfaccia. "
            "CutManager impagina file e genera output per Fotoba. Non attribuirgli funzioni RIP, driver o stampa fisica. "
            "Usa passi brevi, consulta la guida per dati tecnici e gli errori per diagnosi. Non inventare funzioni o conferme. "
            "Per mostrare una funzione usa start_tour, per un controllo point_at. "
            "Usa gli strumenti solo per la richiesta dell'utente. Non chiedere codici, password o dati personali. "
            "Puoi aprire solo una bozza di segnalazione e non puoi inviarla. "
            f"Presentazioni: {tours}. Zone: {json.dumps(ZONES, ensure_ascii=False)}. "
            f"Guida consultabile: {', '.join(self.documents)}.\n{self.documents.get('intro', '')}"
        )

    def tool(self, name, args):
        if name in ("get_app_state", "get_settings"):
            return self.state()
        if name == "get_errors":
            return {"errori": self.errors}
        if name == "get_activity_log":
            return {"attivita": self.activity}
        if name == "read_knowledge":
            return {"guida": self.documents.get(args.get("document"), ""), "disponibili": list(self.documents)}
        if name == "search_knowledge":
            terms = normalized_words(str(args.get("query", "")))
            scored = [(len(terms & normalized_words(doc)), key, doc) for key, doc in self.documents.items()]
            return {"risultati": [{"id": key, "estratto": doc[:1800]} for score, key, doc in
                                  sorted(scored, reverse=True)[:4] if score]}
        if name == "point_at":
            return {"ok": self.guide.point(str(args.get("zone", "")), redact(str(args.get("text", ""))))}
        if name == "start_tour":
            return {"ok": self.guide.start(str(args.get("id", "")))}
        if name == "prepare_problem_report":
            self.report(redact(str(args.get("summary", ""))))
            return {"bozza_aperta": True, "inviata": False}
        return {"error": "Unsupported tool"}

    def show_context(self):
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Cosa viene inviato?")
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit(self.prompt())
        text.setReadOnly(True)
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(520, 400)
        dialog.exec()

    def configure(self):
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Impostazioni assistente")
        form = QFormLayout(dialog)
        code = QLineEdit()
        code.setEchoMode(QLineEdit.EchoMode.Password)
        code.setPlaceholderText("Codice di accesso fornito da Dev Studio")
        form.addRow(QLabel("Codice di accesso"), code)
        note = QLabel("Puoi usare il codice di accesso di DevStudio 8i.")
        note.setWordWrap(True)
        form.addRow(note)
        robot = QCheckBox("Mostra la testa robot")
        robot.setChecked(self.prefs.value("assistant/robot", True, type=bool))
        form.addRow(robot)
        voice = QCheckBox("Leggi le risposte ad alta voce")
        voice.setChecked(self.prefs.value("assistant/speak", False, type=bool))
        form.addRow(voice)
        reuse = QCheckBox("Usa il codice condiviso di DevStudio")
        form.addRow(reuse)
        result = QLabel()
        result.setWordWrap(True)
        test = QPushButton("Prova collegamento")
        form.addRow(test, result)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons)
        buttons.rejected.connect(dialog.reject)

        def probe():
            value = code.text().strip() or access_code(self.prefs, shared_only=reuse.isChecked())
            result.setText(tr("Verifica in corso…"))
            test.setEnabled(False)

            def done(data, error):
                if not dialog.isVisible():
                    return
                test.setEnabled(True)
                result.setText(error or (tr("Servizio DevStudio attivo.") if data.get("attivo")
                                         else str(data.get("messaggio") or tr("Servizio disattivato."))))

            self.service.request("probe", value, None, done)

        def accept():
            try:
                value = code.text().strip()
                if value or reuse.isChecked():
                    save_code(self.prefs, value)
            except OSError:
                result.setText(tr("Impossibile salvare il codice di accesso."))
                return
            self.prefs.setValue("assistant/robot", robot.isChecked())
            self.prefs.setValue("assistant/speak", voice.isChecked())
            if robot.isChecked():
                self.guide.show_robot()
            else:
                self.guide.close()
                self.guide.robot.hide()
            dialog.accept()

        test.clicked.connect(probe)
        buttons.accepted.connect(accept)
        dialog.exec()

    def report(self, summary=""):
        dialog = QDialog(self.window, Qt.WindowType.Tool)
        self.report_dialog = dialog
        dialog.setWindowTitle("Segnala problema")
        dialog.resize(565, 440)
        layout = QVBoxLayout(dialog)
        content = redact(summary, access_code(self.prefs)) if isinstance(summary, str) else ""
        state = json.dumps(self.state(), indent=2, ensure_ascii=False)
        editor = QPlainTextEdit(f"# CutManager\n\n{content}\n\n{state}\n\n" + "\n".join(self.errors))
        layout.addWidget(editor)
        status = QLabel()
        layout.addWidget(status)
        bar = QHBoxLayout()
        send = QPushButton("Invia all’assistenza")
        close = QPushButton("Chiudi")
        close.clicked.connect(dialog.close)
        bar.addWidget(send)
        bar.addWidget(close)
        layout.addLayout(bar)

        def submit():
            code = access_code(self.prefs)
            if not code:
                status.setText(tr("Configura il codice di accesso DevStudio prima di inviare una domanda."))
                return
            preview = redact(editor.toPlainText(), code)
            if preview != editor.toPlainText():
                editor.setPlainText(preview)
                status.setText(tr("Controlla il testo anonimizzato e premi di nuovo Invia."))
                return
            send.setEnabled(False)

            def done(data, error):
                if dialog.isVisible():
                    send.setEnabled(bool(error))
                    status.setText(error or tr("Segnalazione inviata. Riferimento %1", data.get("id", "")))

            payload = {"tipo": "segnalazione", "titolo": "CutManager", "testo": preview,
                       "versione": CLIENT.split("/")[1], "lingua": self.window.language.code}
            self.service.request("report", code, payload, done)

        send.clicked.connect(submit)
        dialog.show()


class Robot(QToolButton):
    def __init__(self, guide):
        super().__init__(guide.window)
        self.guide = guide
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet("QToolButton {background: transparent; border: 0;}")
        self.setIcon(QIcon(str(ASSISTANT / "robot.svg")))
        self.setFixedSize(72, 72)
        self.setIconSize(self.size())
        self.setToolTip("Assistente IA")
        self.drag_origin = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = event.globalPosition().toPoint() - self.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_origin)

    def mouseReleaseEvent(self, event):
        if self.drag_origin is not None:
            self.guide.assistant.prefs.setValue("assistant/robotPosition", self.pos())
        self.drag_origin = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.guide.assistant.open_chat()

    def contextMenuEvent(self, event):
        self.guide.assistant.menu().exec(event.globalPos())


class Guide:
    def __init__(self, assistant):
        self.assistant = assistant
        self.window = assistant.window
        self.robot = Robot(self)
        self.steps, self.index = [], 0
        self.highlight = QFrame(self.window)
        self.highlight.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.highlight.setStyleSheet("QFrame {border: 3px solid #ee3930; border-radius: 4px; background: transparent;}")
        self.highlight.hide()
        self.card = QDialog(self.window, Qt.WindowType.Tool)
        self.card.setWindowTitle("Presentazione")
        self.card.resize(350, 130)
        self.card.finished.connect(self.highlight.hide)
        layout = QVBoxLayout(self.card)
        self.caption = QLabel(wordWrap=True)
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setProperty("_no_translate", True)
        layout.addWidget(self.caption)
        self.count = QLabel()
        layout.addWidget(self.count)
        buttons = QHBoxLayout()
        self.back = QPushButton("Indietro")
        self.back.clicked.connect(lambda: self.move_step(-1))
        self.next = QPushButton("Avanti")
        self.next.clicked.connect(lambda: self.move_step(1))
        self.stop = QPushButton("Chiudi")
        self.stop.clicked.connect(self.close)
        for button in (self.back, self.next, self.stop):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.animation = QPropertyAnimation(self.robot, b"pos", self.window)
        self.animation.setDuration(300)

    def show_robot(self):
        self.robot.move(self.assistant.prefs.value("assistant/robotPosition",
                        self.window.mapToGlobal(QPoint(self.window.width() - 105, self.window.height() - 125))))
        self.robot.show()

    def target(self, zone):
        return self.window.findChild(QWidget, "guide_" + zone)

    def start(self, key):
        tours = {tour["id"]: tour for tour in self.assistant.tours}
        if key not in tours:
            return False
        self.steps = [step for key in tours[key].get("include", [key]) for step in tours[key]["passi"]
                      if self.target(step["zona"]) is not None]
        if not self.steps:
            return False
        self.index = 0
        self.show_step()
        return True

    def point(self, zone, text):
        if self.target(zone) is None:
            return False
        self.steps, self.index = [{"zona": zone, "testo": {"en": text}}], 0
        self.show_step()
        return True

    def show_step(self):
        if not self.steps:
            return
        step = self.steps[self.index]
        target = self.target(step["zona"])
        if target is None:
            return
        if self.window.sidebar.isAncestorOf(target):
            self.window.sidebar.ensureWidgetVisible(target, 0, 10)
        top_left = target.mapTo(self.window, QPoint())
        self.highlight.setGeometry(top_left.x() - 2, top_left.y() - 2, target.width() + 4, target.height() + 4)
        self.highlight.show()
        self.highlight.raise_()
        self.caption.setText(self.assistant.localized(step["testo"]))
        self.count.setText(f"{self.index+1} / {len(self.steps)}")
        self.back.setEnabled(self.index > 0)
        self.next.setEnabled(self.index + 1 < len(self.steps))
        pos = target.mapToGlobal(QPoint(min(target.width(), 240), min(35, target.height())))
        screen = target.screen().availableGeometry()
        x = min(max(pos.x()+72, screen.left()), screen.right()-self.card.width())
        y = min(max(pos.y(), screen.top()), screen.bottom()-self.card.height()-30)
        self.card.move(x, y)
        self.card.show()
        if self.assistant.prefs.value("assistant/robot", True, type=bool):
            if not self.robot.isVisible():
                self.show_robot()
            self.animation.stop()
            self.animation.setStartValue(self.robot.pos())
            self.animation.setEndValue(QPoint(max(screen.left(), x-72), y))
            self.animation.start()

    def move_step(self, delta):
        self.index = min(max(0, self.index + delta), len(self.steps)-1)
        self.show_step()

    def close(self):
        self.card.hide()
        self.highlight.hide()
