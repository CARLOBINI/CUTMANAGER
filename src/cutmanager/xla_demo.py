from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QListWidget,
    QPushButton, QVBoxLayout,
)

from .i18n import tr
from .layout import (
    Asset, Settings, XLA_BARCODE_HEIGHT, XLA_BARCODE_WIDTH, impose, marks_for, row_constraints,
)
from .table_drag import SheetDrag
from .ui_state import remember_dialog

ASSETS = Path(__file__).with_name("assets")
TOUR_ID = "dimostrazione_xla"
TITLE = "Dimostrazione Fotoba XLA"
STEPS = (
    ("Area di lavoro", "Il rotolo ha una larghezza fissa. CutManager calcola l’altezza del foglio unico in base alle righe, ai margini e alle marche."),
    ("Come da originale", "Ogni ingombro parte dalle dimensioni originali. CutManager compone righe compatibili e apre una nuova riga quando serve."),
    ("Personalizzato", "Qui il formato è 205 × 240 mm. Gli ingombri prendono la stessa larghezza e altezza e formano righe regolari."),
    ("Tolleranza", "Con una tolleranza di 12 mm, altezze vicine possono entrare nella stessa riga. Osserva i soggetti A e B."),
    ("Elenco formati", "CutManager sceglie, tra i formati compatibili nell’elenco, quello più vicino alle dimensioni del soggetto."),
    ("Marche e lame XLA", "Nelle due prime righe le posizioni di taglio coincidono e le lame possono restare ferme. Quando la geometria cambia, entra in gioco un nuovo barcode. I barcode qui sono simulati."),
    ("Montaggio manuale", "Segui il soggetto C. Il tasto destro lo ruota, il rettangolo indica l’aggancio e le righe si spostano. Al rilascio gli altri soggetti mantengono le loro dimensioni."),
    ("Controllo finale", "Sul lavoro reale controlla le marche e risolvi gli eventuali soggetti fuori area prima di esportare il foglio in PDF o TIFF."),
)
COLORS = ("#d5eaff", "#ffe4be", "#d0eee0", "#eddcf7")


def demo_case(step):
    settings = Settings(width=780, top=17, bottom=17, max_columns=3, keep_orientation=True,
                        insertion_order=True, cmyk_marks=False, marks="Fotoba", barcode=True)
    subjects = tuple(Asset(key, 0, width, height, copies) for key, width, height, copies in (
        ("A", 170, 230, 2), ("B", 215, 224, 2), ("C", 240, 250, 2), ("D", 150, 260, 2),
    ))
    if step == 2:
        settings = replace(settings, mode="Formato fisso", format_width=205, format_height=240)
    elif step == 3:
        settings = replace(settings, mode="Tolleranza", tolerance=12)
    elif step == 4:
        settings = replace(settings, mode="Lista formati", formats=((190, 240), (230, 245), (265, 270)))
    elif step in (5, 7):
        subjects = (Asset("A", 0, 220, 235, 6), Asset("B", 0, 185, 248, 3))
    elif step == 6:
        subjects = tuple(Asset(key, 0, width, height) for key, width, height in (
            ("A", 170, 220), ("B", 190, 220), ("C", 270, 225), ("D", 190, 225),
        ))
    return subjects, settings


def manual_example(sheet, settings):
    source = next(frame for frame in sheet.frames if frame.asset.path == "C")
    start = QPointF(source.x + source.w / 2, source.y + source.h / 2)
    drag = SheetDrag(sheet, source, settings, start.x(), start.y())
    drag.turn()
    last = sheet.rows[0][-1]
    x, y = last.x + last.w + row_constraints(settings)[2] + drag.width / 2, last.y + drag.height / 2
    slot = drag.snap(x, y, 20)
    subjects, selected = drag.assets_for(slot)
    planned, = impose(subjects, settings)
    destination = next(frame for frame in planned.frames
                       if (frame.source_index, frame.copy_index) == selected)
    return source, start, planned, destination


class DemoCanvas(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setMinimumSize(475, 390)
        self.setBackgroundBrush(QColor("#c8c8c8"))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        if not self.sceneRect().isEmpty():
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def draw(self, sheet, settings, *, omit=None, target=None, height=None, guide=None):
        scene = self.scene()
        scene.clear()
        extra = 300 if guide == "marks" else 0
        scene.setSceneRect(QRectF(-22, -22, sheet.width + 44 + extra, (height or sheet.height) + 44))
        scene.addRect(0, 0, sheet.width, sheet.height, QPen(QColor("#848484"), 1.5), QBrush(Qt.GlobalColor.white))
        for frame in sheet.frames:
            if frame is omit:
                continue
            self.subject(frame.asset.path, frame.x, frame.y, frame.w, frame.h)
        marks, codes = marks_for(sheet, settings)
        for mark in marks:
            scene.addRect(mark.x, mark.y, mark.w, mark.h, QPen(Qt.PenStyle.NoPen), QBrush(QColor(mark.color)))
        if target is not None:
            pen = QPen(QColor("#1379cb"), 3, Qt.PenStyle.DashLine)
            scene.addRect(target.x, target.y, target.w, target.h, pen, QBrush(QColor("#dbeeff")))
        for code in codes:
            self.training_barcode(code.x, code.y)
        if guide == "setup":
            left, right, _, _ = row_constraints(settings)
            pen = QPen(QColor("#1665a3"), 3, Qt.PenStyle.DashLine)
            scene.addRect(left, settings.top, sheet.width - left - right,
                          sheet.height - settings.top - settings.bottom, pen)
        elif guide == "marks":
            self.notch_detail(sheet.width + 22)
        self.fit()

    def notch_detail(self, x):
        scene = self.scene()
        scene.addRect(x, 12, 258, 298, QPen(QColor("#738396"), 2), QBrush(Qt.GlobalColor.white))
        font = QFont()
        font.setPixelSize(22)
        font.setBold(True)
        title = scene.addSimpleText(tr("Dettaglio dentini"), font)
        title.setPos(x + 16, 29)
        font.setPixelSize(18)
        font.setBold(False)
        for i, caption in enumerate(("Lame ferme", "Cambio posizione")):
            y = 81 + i * 104
            bar_x = x + 23
            scene.addRect(bar_x, y, 32, 83, QPen(Qt.PenStyle.NoPen), QBrush(Qt.GlobalColor.black))
            for notch in range(2 - i):
                scene.addRect(bar_x + 16, y + 23 + notch * 25, 16, 12,
                              QPen(Qt.PenStyle.NoPen), QBrush(Qt.GlobalColor.white))
            text = scene.addSimpleText(tr(caption), font)
            text.setScale(min(1., 175 / text.boundingRect().width()))
            text.setPos(x + 69, y + 27)

    def training_barcode(self, x, y):
        # Decorative stripes with an explicit centre gap. No encoded blade positions.
        scene = self.scene()
        scene.addRect(x, y, XLA_BARCODE_WIDTH, XLA_BARCODE_HEIGHT, QPen(QColor("#8b8b8b"), 1),
                      QBrush(Qt.GlobalColor.white))
        for edge in (x + 4, x + XLA_BARCODE_WIDTH - 29):
            for offset, width in ((0, 1.5), (4, 3), (10, 1.5), (15, 2.5), (22, 1.5)):
                scene.addRect(edge + offset, y + 2, width, XLA_BARCODE_HEIGHT - 4,
                              QPen(Qt.PenStyle.NoPen), QBrush(Qt.GlobalColor.black))

    def subject(self, name, x, y, w, h):
        color = QColor(COLORS[(ord(name) - ord("A")) % len(COLORS)])
        rect = self.scene().addRect(0, 0, w, h, QPen(color.darker(150), 1.5), QBrush(color))
        rect.setPos(x, y)
        font = QFont()
        font.setPixelSize(22)
        font.setBold(True)
        label = self.scene().addSimpleText(name, font)
        label.setParentItem(rect)
        bounds = label.boundingRect()
        label.setPos((w - bounds.width()) / 2, (h - bounds.height()) / 2)
        return rect


class XlaDemo(QDialog):
    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Window)
        self.setWindowTitle("Assistente CutManager · Fotoba XLA Series")
        self.setWindowIcon(QIcon(str(ASSETS / "assistant" / "robot.svg")))
        self.resize(1060, 670)
        remember_dialog(self, owner.prefs, "xlaDemo")
        self.setStyleSheet("""
            QDialog {background:#f4f4f4;}
            QListWidget {background:white; border:1px solid #c9c9c9;}
            QListWidget::item {padding:8px;}
            QListWidget::item:selected {background:#e2eefb; color:#152b44;}
            QLabel#demoHeading {font-size:21px; font-weight:700; color:#23272d;}
            QLabel#demoExplanation {background:white; border:1px solid #d5d5d5; border-radius:5px;
                                    padding:12px; color:#282c32;}
        """)
        root = QVBoxLayout(self)
        heading = QLabel("Fotoba XLA Series", objectName="demoHeading")
        root.addWidget(heading)
        root.addWidget(QLabel("Ingombri di esempio"))
        middle = QHBoxLayout()
        self.steps = QListWidget()
        self.steps.setFixedWidth(205)
        self.steps.setAccessibleName("Passi della dimostrazione")
        middle.addWidget(self.steps)
        self.canvas = DemoCanvas()
        middle.addWidget(self.canvas, 1)
        root.addLayout(middle, 1)
        self.explanation = QLabel(objectName="demoExplanation", wordWrap=True)
        self.explanation.setMinimumHeight(61)
        root.addWidget(self.explanation)
        bottom = QHBoxLayout()
        self.info = QLabel()
        bottom.addWidget(self.info)
        self.cue = QLabel()
        self.cue.setStyleSheet("color:#135688; font-weight:600; padding-left:8px;")
        bottom.addWidget(self.cue)
        bottom.addStretch()
        self.replay = QPushButton("Ripeti animazione")
        self.back = QPushButton("Indietro")
        self.next = QPushButton("Avanti")
        close = QPushButton("Chiudi")
        for control in (self.replay, self.back, self.next, close):
            bottom.addWidget(control)
        root.addLayout(bottom)

        self.animation = QVariantAnimation(self, duration=4450, startValue=0., endValue=1.)
        self.animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.animation.valueChanged.connect(self.animate_manual)
        self.replay.clicked.connect(self.replay_manual)
        self.back.clicked.connect(lambda: self.steps.setCurrentRow(self.steps.currentRow() - 1))
        self.next.clicked.connect(self.advance)
        close.clicked.connect(self.close)
        self.steps.currentRowChanged.connect(self.show_step)
        owner.language.changed.connect(self.localize)
        self.localize()

    def localize(self):
        current = max(0, self.steps.currentRow())
        self.steps.blockSignals(True)
        self.steps.clear()
        self.steps.addItems([tr(name) for name, _ in STEPS])
        self.steps.setCurrentRow(current)
        self.steps.blockSignals(False)
        self.show_step(current)

    def advance(self):
        if self.steps.currentRow() == len(STEPS) - 1:
            self.close()
        else:
            self.steps.setCurrentRow(self.steps.currentRow() + 1)

    def show_step(self, index):
        if not 0 <= index < len(STEPS):
            return
        self.animation.stop()
        self.back.setEnabled(index > 0)
        self.next.setText(tr("Fine" if index == len(STEPS) - 1 else "Avanti"))
        self.replay.setVisible(index == 6)
        self.cue.setVisible(index == 6)
        self.explanation.setText(tr(STEPS[index][1]))
        assets, self.settings = demo_case(index)
        self.sheet, = impose(assets, self.settings)
        self.canvas.draw(self.sheet, self.settings, guide={0: "setup", 5: "marks"}.get(index))
        self.show_dimensions(self.sheet)
        if index == 6:
            self.replay_manual()

    def show_dimensions(self, sheet):
        self.info.setText(tr("%1 × %2 mm · %3 righe", f"{sheet.width:g}", f"{sheet.height:g}", len(sheet.rows)))

    def replay_manual(self):
        self.animation.stop()
        self.source, self.start, self.planned, self.destination = manual_example(self.sheet, self.settings)
        self.stage = -1
        self.animate_manual(0.)
        self.animation.start()

    def animate_manual(self, value):
        stage = 0 if value < .77 else 1 if value < .95 else 2
        cue = ("Trascina con il sinistro" if value < .35 else "Tasto destro · 90°" if value < .52
               else "Avvicina il soggetto" if stage == 0 else
               "Rettangolo di aggancio" if stage == 1 else "Posizione confermata")
        self.cue.setText(tr(cue))
        if stage != self.stage:
            self.stage = stage
            scene = self.planned if stage else self.sheet
            self.canvas.draw(scene, self.settings, omit=self.source if stage == 0 else
                             self.destination if stage == 1 else None,
                             target=self.destination if stage == 1 else None,
                             height=max(self.sheet.height, self.planned.height))
            self.ghost = None
            self.show_dimensions(scene)
        if stage == 2:
            return

        center = QPointF(self.destination.x + self.destination.w / 2, self.destination.y + self.destination.h / 2)
        turning = .35 <= value < .52
        if value < .35:
            fraction = value / .35
            pivot = self.start + QPointF(108, -28) * fraction
        elif turning:
            pivot = self.start + QPointF(108, -28)
        else:
            fraction = min(1., (value - .52) / .32)
            pivot = (self.start + QPointF(108, -28)) * (1 - fraction) + center * fraction
        if self.ghost is None:
            self.ghost = self.canvas.subject(self.source.asset.path, 0, 0, self.source.w, self.source.h)
            self.ghost.setZValue(3)
            self.ghost.setOpacity(.68)
            self.ghost.setTransformOriginPoint(self.source.w / 2, self.source.h / 2)
        self.ghost.setPos(pivot.x() - self.source.w / 2, pivot.y() - self.source.h / 2)
        angle = 0. if value < .35 else min(90., (value - .35) / .17 * 90)
        self.ghost.setRotation(angle)

    def hideEvent(self, event):
        self.animation.stop()
        super().hideEvent(event)
