import unittest

from cutmanager.layout import Asset, Settings, image_tiles, impose


class ImportedPanelTests(unittest.TestCase):
    def test_imported_panel_keeps_print_size_and_optimized_rows(self):
        panels = [
            Asset("panel-1.pdf", 0, 100, 220, rotation=90, rotation_locked=True,
                  manual_row_start=True, panel_ready=True),
            Asset("panel-2.pdf", 0, 100, 220, rotation=90, rotation_locked=True,
                  panel_ready=True),
            Asset("panel-3.pdf", 0, 240, 280, rotation_locked=True,
                  manual_row_start=True, panel_ready=True),
        ]
        settings = Settings(width=600, mode="Formato fisso", format_width=80, format_height=80,
                            marks="Nessuna", bleed=2, insertion_order=False)
        sheet, = impose(panels, settings)
        self.assertEqual([[f.asset.path for f in row] for row in sheet.rows],
                         [["panel-1.pdf", "panel-2.pdf"], ["panel-3.pdf"]])
        first = sheet.frames[0]
        self.assertEqual((first.w, first.h, first.rotation), (220, 100, 90))
        area = first.x, first.y, first.w, first.h
        self.assertEqual(list(image_tiles(first, settings)), [(area, area, False, False)])
