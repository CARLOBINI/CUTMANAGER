from __future__ import annotations

from dataclasses import asdict
import json
import math
from time import monotonic
from pathlib import Path
import re
import sys
import unicodedata

from PySide6.QtCore import QAbstractAnimation, QEvent, QEasingCurve, QObject, QPoint, QPointF, QProcess, QPropertyAnimation, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QToolButton, QVBoxLayout, QWidget,
)

from .assistant_service import AssistantService, CLIENT, Conversation
from .assistant_widgets import AssistantChat
from .i18n import tr
from .xla_demo import STEPS as XLA_DEMO_STEPS, TITLE as XLA_DEMO_TITLE, TOUR_ID as XLA_DEMO_ID, XlaDemo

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
    tool_definition("get_app_state", "Legge area, layout, foglio continuo e marche del lavoro CutManager, senza nomi dei file."),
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


def requests_xla_demo(question):
    text = unicodedata.normalize("NFKC", question).casefold()
    if not re.search(r"xla|fotoba", text):
        return False
    if re.search(r"\b(demo\w*|dimostra\w*|presentazione|simulazione|simulación|démonstration|vorführung)\b|演示|デモ", text):
        return True
    show = re.search(r"mostra|vedere|vediamo|show|teach|enseña|muestra|zeige|zeigen|montre|mostrar|見せ|展示", text)
    layout = re.search(r"impagin|imaginaz|montaggio|layout|maqueta|anordnung|imposition|montagem|面付|排版", text)
    return bool(show and layout)


class Assistant:
    def __init__(self, window):
        self.window, self.prefs = window, window.prefs
        self.service = AssistantService(window)
        self.chat = None
        self.demo = None
        self.license_request = None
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
            if self.guide.confirming:
                self.guide.update_confirmation()
            else:
                self.guide.show_step()

    def launch(self):
        if not self.prefs.value("assistant/xlaTableDemoSeen", False, type=bool):
            self.open_xla_demo()

    def open_xla_demo(self):
        stack = self.window.table_stack
        if self.demo is None:
            self.demo = XlaDemo(stack)
            stack.addWidget(self.demo)
        if self.chat is not None and self.chat.isVisible():
            self.chat.hide()
        if not self.guide.demo:
            self.guide.play_demo(self.demo)
            self.prefs.setValue("assistant/xlaTableDemoSeen", True)
            self.prefs.sync()
        else:
            self.guide.card.raise_()
        return True

    def record_activity(self, action):
        self.activity = [*self.activity[-14:], action]

    def record_error(self, message):
        self.errors.append(redact(str(message), self.active_code()))
        if len(self.errors) > 10:
            self.errors.pop(0)

    def menu(self, menu=None):
        menu = menu or QMenu(self.window)
        menu.addAction(tr(XLA_DEMO_TITLE), self.open_xla_demo)
        menu.addAction(tr("Apri la chat"), self.open_chat)
        menu.addAction(tr("Ripeti presentazione"), lambda: self.guide.start("presentazione"))
        features = menu.addMenu(tr("Funzionalità"))
        for tour in self.tours:
            if tour["id"] != "presentazione":
                features.addAction(self.localized(tour["titolo"]), lambda key=tour["id"]: self.guide.start(key))
        menu.addSeparator()
        menu.addAction(tr("Impostazioni assistente"), self.configure)
        menu.addAction(tr("Segnala problema"), self.report)
        menu.addSeparator()
        menu.addAction(tr("Chiudi"), self.close_from_menu)
        return menu

    def close_from_menu(self):
        self.guide.close_robot()
        if self.chat is not None:
            self.chat.close()

    def localized(self, values):
        return values.get(self.window.language.code) or values.get("en") or values.get("it", "")

    def open_chat(self):
        if self.prefs.value("assistant/robot", True, type=bool) and not self.guide.robot.isVisible():
            self.guide.show_robot()
        if self.chat is None:
            self.chat = AssistantChat(self)
            self.question = self.chat.question
            self.send_button = self.chat.send_button
        self.chat.appear()

    def cancel(self):
        self.license_request = None
        self.conversation.cancel()

    def clear(self):
        self.cancel()
        self.conversation.history.clear()
        if self.chat:
            self.chat.clear_messages()

    def chat_line(self, who, content):
        if self.chat:
            self.chat.message(who, content)

    def active_code(self):
        active = self.window.active_license
        return active.serial if active else ""

    def send(self):
        question = self.question.toPlainText().strip()
        if not question or not self.send_button.isEnabled():
            return
        if requests_xla_demo(question):
            self.chat_line("Tu", redact(question, self.active_code()))
            self.question.clear()
            self.open_xla_demo()
            self.reply(tr("Ho aperto la dimostrazione Fotoba XLA."))
            return
        request = self.license_request = object()
        self.set_busy(True)

        def allowed(active):
            if self.license_request is not request:
                return
            self.license_request = None
            text = redact(question, active.serial)
            self.chat_line("Tu", text)
            self.question.clear()
            self.conversation.send(active.serial, self.prompt(), text)

        def failed(message):
            if self.license_request is not request:
                return
            self.license_request = None
            self.set_busy(False)
            self.failed(message)

        self.window.check_license(allowed, failed)

    def set_busy(self, active):
        if self.chat:
            self.chat.set_busy(active)

    def reply(self, answer):
        answer = redact(answer, self.active_code())
        self.chat_line("Assistente IA", answer)
        if self.prefs.value("assistant/speak", False, type=bool):
            self.speak(answer)

    def failed(self, error):
        self.chat_line("Errore", redact(error, self.active_code()))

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
                "soggetti": len(w.assets), "altezza_foglio_mm": w.sheets[0].height if w.sheets else 0, "hot_folder": w.monitor.isActive(),
                "condizioni_hot_folder": {
                    "inattivita_secondi": w.hot_delay, "numero_immagini": w.hot_count,
                    "lunghezza_cm": w.hot_length, "priorita_secondi": w.hot_priority,
                    "in_esportazione": w.hot_exporting, "da_riprovare": bool(w.hot_error),
                },
                "impostazioni_mm": {key: settings[key] for key in fields}}

    def prompt(self):
        languages = dict(self.window.language.choices)
        language = languages.get(self.window.language.code, "English")
        tours = ", ".join([XLA_DEMO_ID, *(t["id"] for t in self.tours)])
        return (
            f"Sei l'assistente di CutManager di DevStudio. Rispondi in {language}, con termini dell'interfaccia. "
            "CutManager impagina file e genera output per Fotoba. Non attribuirgli funzioni RIP, driver o stampa fisica. "
            "Usa passi brevi, consulta la guida per dati tecnici e gli errori per diagnosi. Non inventare funzioni o conferme. "
            "Per mostrare una funzione usa start_tour, per un controllo point_at. "
            "Per Hot Folder e aggiornamenti consulta le sezioni hotfolder e aggiornamenti. "
            f"Quando l'utente vuole vedere una dimostrazione di impaginazione Fotoba XLA o del trascinamento manuale, usa start_tour con id {XLA_DEMO_ID}. "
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
            tour = str(args.get("id", ""))
            return {"ok": self.open_xla_demo() if tour == XLA_DEMO_ID else self.guide.start(tour)}
        if name == "prepare_problem_report":
            self.report(redact(str(args.get("summary", ""))))
            return {"bozza_aperta": True, "inviata": False}
        return {"error": "Unsupported tool"}

    def configure(self):
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Impostazioni assistente")
        form = QFormLayout(dialog)
        robot = QCheckBox("Mostra la testa robot")
        robot.setChecked(self.prefs.value("assistant/robot", True, type=bool))
        form.addRow(robot)
        voice = QCheckBox("Leggi le risposte ad alta voce")
        voice.setChecked(self.prefs.value("assistant/speak", False, type=bool))
        form.addRow(voice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        if dialog.exec():
            self.prefs.setValue("assistant/robot", robot.isChecked())
            self.prefs.setValue("assistant/speak", voice.isChecked())
            if robot.isChecked():
                self.guide.show_robot()
            else:
                self.guide.close()
                self.guide.robot.hide()

    def report(self, summary=""):
        dialog = QDialog(self.window, Qt.WindowType.Tool)
        self.report_dialog = dialog
        dialog.setWindowTitle("Segnala problema")
        dialog.resize(565, 440)
        layout = QVBoxLayout(dialog)
        content = redact(summary, self.active_code()) if isinstance(summary, str) else ""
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
            send.setEnabled(False)

            def failed(message):
                if dialog.isVisible():
                    send.setEnabled(True)
                    status.setText(message)

            def authorized(active):
                if not dialog.isVisible():
                    return
                preview = redact(editor.toPlainText(), active.serial)
                if preview != editor.toPlainText():
                    editor.setPlainText(preview)
                    send.setEnabled(True)
                    status.setText(tr("Controlla il testo anonimizzato e premi di nuovo Invia."))
                    return

                def done(data, error):
                    if dialog.isVisible():
                        send.setEnabled(bool(error))
                        status.setText(error or tr("Segnalazione inviata. Riferimento %1", data.get("id", "")))

                payload = {"tipo": "segnalazione", "titolo": "CutManager", "testo": preview,
                           "versione": CLIENT.split("/")[1], "lingua": self.window.language.code}
                self.service.request("report", active.serial, payload, done)

            self.window.check_license(authorized, failed)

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
        self.setFixedSize(136, 122)
        self.started = monotonic()
        self.frame_timer = QTimer(self, interval=33)
        self.frame_timer.timeout.connect(self.update)
        self.setToolTip("Assistente IA")
        self.drag_origin = None

    def showEvent(self, event):
        super().showEvent(event)
        self.frame_timer.start()

    def hideEvent(self, event):
        self.frame_timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        elapsed = monotonic() - self.started
        hover = math.sin(elapsed * 2.4) * 4
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for spread, alpha in ((0, 15), (3, 18), (6, 18), (8, 24)):
            p.setBrush(QColor(21, 28, 38, alpha))
            p.drawEllipse(QRectF(22 + spread, 103 + spread / 3, 92 - 2*spread, 13 - spread / 2))
        p.translate(0, hover)
        red, edge = QColor("#ee3c32"), QColor("#697888")
        p.setPen(QPen(edge, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(68, 34), QPointF(68 + math.sin(elapsed * 2) * 4, 17))
        bulb = QPointF(68 + math.sin(elapsed * 2) * 4, 15)
        glow = QRadialGradient(bulb, 13)
        glow.setColorAt(0, QColor(238, 60, 50, round(165+65*math.sin(elapsed*3))))
        glow.setColorAt(1, Qt.GlobalColor.transparent)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(bulb, 13, 13)
        p.setBrush(red)
        p.drawEllipse(bulb, 4.5, 4.5)
        p.setPen(QPen(edge, 2))
        p.setBrush(QColor("#aebfce"))
        for x in (11, 110):
            p.drawRoundedRect(QRectF(x, 54, 15, 25), 6, 6)
        shell = QLinearGradient(0, 31, 0, 101)
        shell.setColorAt(0, QColor("#f9fcff"))
        shell.setColorAt(.55, QColor("#d7e2ee"))
        shell.setColorAt(1, QColor("#a7b6c8"))
        p.setBrush(shell)
        p.drawRoundedRect(QRectF(19, 32, 99, 69), 22, 22)
        face = QLinearGradient(0, 47, 0, 88)
        face.setColorAt(0, QColor("#19232f"))
        face.setColorAt(1, QColor("#2e4255"))
        p.setBrush(face)
        p.setPen(QPen(QColor("#475a6d"), 1.5))
        p.drawRoundedRect(QRectF(30, 45, 77, 42), 13, 13)
        blink = max(.13, min(1., abs((elapsed % 4.8)-4.5) / .11))
        eye = QColor("#7deaff")
        p.setPen(Qt.PenStyle.NoPen)
        for x in (51, 84):
            center = QPointF(x + math.sin(elapsed * 1.3) * 2, 61)
            light = QRadialGradient(center, 13)
            light.setColorAt(0, QColor(91, 226, 255, 135))
            light.setColorAt(1, Qt.GlobalColor.transparent)
            p.setBrush(light)
            p.drawEllipse(center, 13, 13)
            p.setBrush(eye)
            p.drawRoundedRect(QRectF(center.x()-4.5, 61-6*blink, 9, 12*blink), 4, 4)
        if self.guide.typer.isActive() or self.guide.assistant.voice.state() != QProcess.ProcessState.NotRunning:
            p.setBrush(eye)
            for column in range(5):
                height = 3 + abs(math.sin(elapsed * 15 + column * 1.3)) * 7
                p.drawRoundedRect(QRectF(54 + column * 6, 76 - height / 2, 4, height), 1.5, 1.5)
            return
        p.setPen(QPen(eye, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        smile = QPainterPath(QPointF(61, 74))
        smile.quadTo(68, 81, 76, 74)
        p.drawPath(smile)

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


class SpeechBubble(QDialog):
    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet("QLabel {color:#212b39; background:transparent; font-size:14px;}")

    def eventFilter(self, source, event):
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize) and getattr(self, "host", None):
            if source is self.parentWidget():
                QTimer.singleShot(0, self.host.reposition_demo)
        return super().eventFilter(source, event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for spread, alpha in ((0, 17), (2, 18), (4, 23), (6, 25)):
            p.setBrush(QColor(22, 31, 45, alpha))
            p.drawRoundedRect(QRectF(14+spread, 9+spread, self.width()-18-2*spread,
                                      self.height()-11-2*spread), 16, 16)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(16, 4, self.width()-25, self.height()-14), 14, 14)
        tail = QPainterPath(QPointF(17, 44))
        tail.lineTo(3, 58)
        tail.lineTo(17, 63)
        tail.closeSubpath()
        p.setBrush(QColor("#ffffff"))
        p.setPen(QPen(QColor("#d0dbe8"), 1))
        p.drawPath(shape.united(tail))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ef2525"))
        p.drawRoundedRect(QRectF(30, 10, 28, 3), 1.5, 1.5)


class Guide(QObject):
    def __init__(self, assistant):
        super().__init__(assistant.window)
        self.assistant = assistant
        self.window = assistant.window
        self.robot = Robot(self)
        self.steps, self.index = [], 0
        self.demo = None
        self.robot_before_demo = None
        self.confirming = False
        self.paused_for_confirmation = ()
        self.highlight = QFrame(self.window)
        self.highlight.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.highlight.setStyleSheet("QFrame {border: 3px solid #ee3930; border-radius: 4px; background: transparent;}")
        self.highlight.hide()
        self.card = SpeechBubble(self.window)
        self.card.setWindowTitle("Presentazione")
        self.card.resize(380, 150)
        self.card.finished.connect(self.close)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(30, 17, 24, 21)
        layout.setSpacing(7)
        self.caption = QLabel(wordWrap=True)
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setProperty("_no_translate", True)
        self.caption.setFixedWidth(320)
        self.typer = QTimer(self.card, interval=16)
        self.typer.timeout.connect(self.type_caption)
        self.caption_text = ""
        self.caption_position = 0
        layout.addWidget(self.caption)
        self.count = QLabel()
        self.count.setStyleSheet("QLabel {color:#5a6573; font-size:9pt;}")
        layout.addWidget(self.count)
        buttons = QHBoxLayout()
        self.back = QPushButton("Indietro")
        self.back.clicked.connect(lambda: self.move_step(-1))
        self.next = QPushButton("Avanti")
        self.next.clicked.connect(self.advance)
        self.stop = QPushButton("Chiudi")
        self.stop.clicked.connect(self.close)
        self.replay = QPushButton("Ripeti")
        self.replay.setToolTip("Ripeti animazione")
        self.replay.clicked.connect(self.replay_demo)
        self.replay.hide()
        self.step_buttons = (self.back, self.replay, self.next, self.stop)
        self.confirm_close = QPushButton("Sì, chiudi")
        self.confirm_close.clicked.connect(self.close_robot)
        self.confirm_no = QPushButton("No")
        self.confirm_no.clicked.connect(self.resume)
        for button in (*self.step_buttons, self.confirm_close, self.confirm_no):
            buttons.addWidget(button)
        self.confirm_close.hide()
        self.confirm_no.hide()
        self.next.setStyleSheet("QPushButton:enabled{background:#ef2525;color:white;border:0;"
                                "border-radius:11px;padding:5px 12px;font-weight:600;}"
                                "QPushButton:enabled:hover{background:#d41c1c;}")
        layout.addLayout(buttons)
        self.animation = QPropertyAnimation(self.robot, b"pos", self.window)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.card.host = self
        self.window.installEventFilter(self.card)
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, source, event):
        if event.type() != QEvent.Type.KeyPress or event.key() != Qt.Key.Key_Escape:
            return False
        if QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return False
        if not (self.robot.isVisible() or self.card.isVisible()) or self.window.view.press_point is not None:
            return False
        if not isinstance(source, QWidget) or source.window() not in (
            self.window, self.robot, self.card, self.assistant.chat,
        ):
            return False
        if not event.isAutoRepeat():
            if self.confirming:
                self.close_robot()
            else:
                self.ask_close()
        return True

    def ask_close(self):
        self.confirming = True
        self.paused_for_confirmation = tuple(
            animation for animation in (self.animation, self.demo.animation if self.demo else None)
            if animation is not None and animation.state() == QAbstractAnimation.State.Running
        )
        for animation in self.paused_for_confirmation:
            animation.pause()
        self.typer.stop()
        self.update_confirmation()
        if not self.card.isVisible():
            bounds = self.robot.screen().availableGeometry()
            robot = self.robot.frameGeometry()
            self.card.adjustSize()
            x = robot.right() if robot.right() + self.card.width() <= bounds.right() else robot.left() - self.card.width()
            y = min(robot.top(), bounds.bottom() - self.card.height())
            self.card.move(max(bounds.left(), x), max(bounds.top(), y))
        self.card.show()
        self.card.raise_()

    def update_confirmation(self):
        self.caption.setMinimumHeight(0)
        self.caption.setText(tr("Vuoi chiudermi?"))
        self.count.hide()
        for button in self.step_buttons:
            button.hide()
        self.confirm_close.show()
        self.confirm_no.show()
        self.card.adjustSize()

    def resume(self):
        self.reset_confirmation()
        if not self.steps:
            self.card.hide()
            return
        self.caption.setText(self.caption_text)
        self.caption.setMinimumHeight(self.caption.heightForWidth(self.caption.width()))
        self.replay.setVisible(self.demo is not None and self.index == 6)
        self.card.adjustSize()
        for animation in self.paused_for_confirmation:
            animation.resume()
        self.paused_for_confirmation = ()

    def reset_confirmation(self):
        self.confirming = False
        self.confirm_close.hide()
        self.confirm_no.hide()
        self.count.show()
        for button in (self.back, self.next, self.stop):
            button.show()

    def close_robot(self):
        self.close()
        self.robot.hide()

    def reposition_demo(self):
        if self.demo is not None and self.card.isVisible() and not self.confirming:
            self.highlight_target(self.demo.canvas)
            self.place_card(self.demo.canvas, animate=False)

    def play_demo(self, demo):
        self.close()
        self.demo = demo
        self.robot_before_demo = (self.robot.isVisible(), self.robot.pos())
        self.window.table_stack.setCurrentWidget(demo)
        self.steps = [{"zona": "preview_demo", "titolo": title, "testo": {"it": text}}
                      for title, text in XLA_DEMO_STEPS]
        self.index = 0
        self.show_step()

    def replay_demo(self):
        if self.demo is not None:
            self.demo.replay_manual()

    def advance(self):
        if self.demo is not None and self.index == len(self.steps) - 1:
            self.close()
        else:
            self.move_step(1)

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
        self.close()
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
        self.close()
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
        self.highlight_target(target)
        if self.demo is not None:
            self.demo.show_step(self.index)
        self.caption_text = tr(step["testo"]["it"]) if self.demo is not None else self.assistant.localized(step["testo"])
        self.caption.setText(self.caption_text)
        self.caption.setMinimumHeight(self.caption.heightForWidth(self.caption.width()))
        self.caption_position = 0
        self.caption.setText("")
        self.typer.start()
        count = f"{self.index+1} / {len(self.steps)}"
        self.count.setText(f"{tr(step['titolo'])} · {count}" if self.demo is not None else count)
        self.back.setEnabled(self.index > 0)
        self.next.setEnabled(self.demo is not None or self.index + 1 < len(self.steps))
        self.next.setText(tr("Fine" if self.demo is not None and self.index + 1 == len(self.steps) else "Avanti"))
        self.replay.setVisible(self.demo is not None and self.index == 6)
        self.place_card(target)
        if self.demo is not None:
            QTimer.singleShot(0, self.reposition_demo)

    def highlight_target(self, target):
        top_left = target.mapTo(self.window, QPoint())
        self.highlight.setGeometry(top_left.x() - 2, top_left.y() - 2, target.width() + 4, target.height() + 4)
        self.highlight.show()
        self.highlight.raise_()

    def place_card(self, target, animate=True):
        self.card.adjustSize()
        screen = target.screen().availableGeometry()
        if self.demo is not None:
            corner = self.window.table.mapToGlobal(QPoint(self.window.table.width(), 18))
            x, y = corner.x() - self.card.width() - 8, corner.y()
        else:
            pos = target.mapToGlobal(QPoint(min(target.width(), 240), min(35, target.height())))
            x, y = pos.x() + 72, pos.y()
        x = min(max(x, screen.left()), screen.right() - self.card.width())
        y = min(max(y, screen.top()), screen.bottom() - self.card.height() - 30)
        self.card.move(x, y)
        self.card.show()
        if self.demo is not None or self.assistant.prefs.value("assistant/robot", True, type=bool):
            if not self.robot.isVisible():
                self.show_robot()
            self.animation.stop()
            target_position = QPoint(max(screen.left(), x-132), y-15)
            if not animate:
                self.robot.move(target_position)
                self.card.raise_()
                return
            self.animation.setStartValue(self.robot.pos())
            distance = (target_position - self.robot.pos()).manhattanLength()
            self.animation.setDuration(max(350, min(950, distance)))
            self.animation.setEndValue(target_position)
            self.animation.start()

    def type_caption(self):
        self.caption_position += 3
        self.caption.setText(self.caption_text[:self.caption_position])
        if self.caption_position >= len(self.caption_text):
            self.typer.stop()

    def move_step(self, delta):
        self.index = min(max(0, self.index + delta), len(self.steps)-1)
        self.show_step()

    def close(self):
        self.reset_confirmation()
        self.paused_for_confirmation = ()
        self.steps = []
        self.typer.stop()
        self.animation.stop()
        self.card.hide()
        self.highlight.hide()
        if self.demo is not None:
            self.demo.animation.stop()
            self.demo = None
            self.window.table_stack.setCurrentIndex(0)
            was_visible, position = self.robot_before_demo
            self.robot.move(position)
            self.robot.setVisible(was_visible)
            self.robot_before_demo = None
