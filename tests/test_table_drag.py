import unittest

from cutmanager.layout import Asset, Settings, impose, marks_for
from cutmanager.table_drag import SheetDrag


def start_drag(sheet, source, settings):
    return SheetDrag(sheet, source, settings, source.x + source.w / 2, source.y + source.h / 2)


class TableDragTest(unittest.TestCase):
    def test_move_one_copy_without_changing_the_other_copies(self):
        assets = [
            Asset("copies.png", 0, 100, 140, copies=3),
            Asset("large.png", 0, 110, 210),
        ]
        settings = Settings(width=400, insertion_order=True)
        sheet, = impose(assets, settings)
        first, second = sheet.rows
        drag = start_drag(sheet, first[1], settings)
        target = second[-1]
        slot = drag.snap(target.x + target.w + 4 + drag.width / 2, target.y + drag.height / 2, 20)
        self.assertEqual(slot, (1, 1, False))
        self.assertIsNone(drag.snap(10000, 10000, 20))
        dragged, selected = drag.assets_for(slot)
        self.assertEqual([(a.path, a.copies) for a in dragged],
                         [("copies.png", 2), ("large.png", 1), ("copies.png", 1)])
        self.assertEqual(selected, (2, 0))

    def test_turn_only_the_dragged_copy_and_keep_its_orientation(self):
        asset = Asset("copies.png", 0, 220, 125, copies=2)
        settings = Settings(width=380, insertion_order=True)
        sheet, = impose([asset], settings)
        drag = start_drag(sheet, sheet.frames[0], settings)
        drag.turn()
        assets, selected = drag.assets_for((1, 0, False))
        self.assertEqual([(a.rotation, a.copies) for a in assets], [(90, 1), (0, 1)])
        self.assertEqual(selected, (0, 0))
        moved, = impose(assets, settings)
        frame = next(frame for frame in moved.frames if (frame.source_index, frame.copy_index) == selected)
        self.assertEqual((frame.w, frame.h, frame.rotation), (125, 220, 90))

    def test_drop_grows_the_destination_row_without_stretching_images(self):
        assets = [Asset("tall.png", 0, 100, 250), Asset("short.png", 0, 100, 120),
                  Asset("bottom.png", 0, 105, 150)]
        settings = Settings(width=350, insertion_order=True, mode="Tolleranza", tolerance=20,
                            auto_tolerance=False, keep_orientation=True)
        sheet, = impose(assets, settings)
        drag = start_drag(sheet, sheet.frames[0], settings)
        result, selected = drag.assets_for((1, 1, False))
        moved, = impose(result, settings)
        self.assertEqual([len(row) for row in moved.rows], [2, 1])
        self.assertEqual([(f.asset.path, f.w, f.h) for f in moved.frames],
                         [("short.png", 100, 120), ("tall.png", 100, 250), ("bottom.png", 105, 150)])
        self.assertEqual(moved.rows[1][0].y, moved.rows[0][0].y + 250 + 14)
        marks, _ = marks_for(moved, settings)
        self.assertTrue(any(mark.y == moved.rows[0][0].y and mark.h == 250 for mark in marks))
        self.assertEqual(selected, (1, 0))
