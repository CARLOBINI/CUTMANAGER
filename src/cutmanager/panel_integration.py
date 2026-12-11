from pathlib import Path

from paneltools.dialog import PanelDialog
from paneltools.pdf import Readers
from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QDialog

from .formats import SOURCE_FILTERS, is_vector, raster_source, vector_source
from .layout import Asset, label_space, row_constraints
from .licensing import LicenseProvider
from .output import PDFIUM_LOCK
from .ui_state import remember_dialog


def panel_assets(outputs):
    assets = []
    previous_row = 0
    for result in outputs:
        size = result.panel.outer
        row_break = bool(result.roll_row and result.roll_row != previous_row)
        assets.append(Asset(str(result.path), 0, size.w, size.h, rotation=result.rotation,
                            rotation_locked=True, manual_row_start=row_break, panel_ready=True))
        previous_row = result.roll_row
    return assets


def choose_panels(window, selected):
    settings = window.settings()
    left, right, gap_x, columns = row_constraints(settings)
    gap_y = max(settings.gap_y, 14) if settings.marks == "Fotoba" else settings.gap_y
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    default = Path(documents) / "CutManager" / "Pannelli"
    output = window.prefs.value("dialogs/panelOutput", str(default))
    language = window.language.code
    dialog = PanelDialog(
        window, language=language, output=output, source=selected.path if selected else None,
        page=selected.page if selected else 0, roll_width=max(1, settings.width - left - right),
        gap_x=gap_x, gap_y=gap_y + label_space(settings), max_columns=columns,
        height_tolerance=(settings.tolerance if settings.mode == "Tolleranza" else 1)
        if settings.marks == "Fotoba" else None,
        readers=Readers(is_vector, lambda path: vector_source(path, settings.normalize_pdf), raster_source, PDFIUM_LOCK),
        source_filter=SOURCE_FILTERS, authorize=lambda: LicenseProvider().verify(language),
    )
    remember_dialog(dialog, window.prefs, "panelTools")
    if dialog.exec() == QDialog.DialogCode.Accepted:
        window.prefs.setValue("dialogs/panelOutput", str(dialog.output))
        return panel_assets(dialog.results)
    return []
