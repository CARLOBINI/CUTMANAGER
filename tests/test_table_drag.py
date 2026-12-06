from dataclasses import replace
import unittest

from cutmanager.layout import Asset, Settings, impose
from cutmanager.table_drag import SheetDrag


class TableDragTest(unittest.TestCase):
    def test_move_one_copy_without_changing_the_other_copies(self):
        assets = [
            Asset("copies.png", 0, 100, 140, copies=3),
            Asset("large.png", 0, 110, 210),
        ]
        settings = Settings(width=400, insertion_order=True)
        sheet, = impose(assets, settings)
        first, second = sheet.rows
        drag = SheetDrag(sheet, first[1])
        target = second[-1]
        slot = drag.slot(target.x + target.w * .8, target.y + target.h / 2)
        dragged, selected = drag.assets_for(slot)
        self.assertEqual([(a.path, a.copies) for a in dragged],
                         [("copies.png", 2), ("large.png", 1), ("copies.png", 1)])
        self.assertEqual(selected, (2, 0))

    def test_turn_only_the_dragged_copy_and_keep_its_orientation(self):
        asset = Asset("copies.png", 0, 220, 125, copies=2)
        settings = Settings(width=380, insertion_order=True)
        sheet, = impose([asset], settings)
        drag = SheetDrag(sheet, sheet.frames[0])
        drag.turn()
        assets, selected = drag.assets_for(1)
        self.assertEqual(assets[0], replace(asset, copies=1))
        self.assertEqual(assets[1], replace(asset, copies=1, rotation=90, rotation_locked=True))
        moved, = impose(assets, settings)
        frame = next(frame for frame in moved.frames if (frame.source_index, frame.copy_index) == selected)
        self.assertEqual((frame.w, frame.h, frame.rotation), (125, 220, 90))
