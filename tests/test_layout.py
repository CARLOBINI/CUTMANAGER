from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from dataclasses import replace

from PIL import Image
from pikepdf import Pdf

from cutmanager.layout import Asset, Settings, image_tiles, impose, marks_for
from cutmanager.output import export, export_job, inspect, thumbnail


class LayoutTest(unittest.TestCase):
    def test_equal_fotoba_rows_reuse_barcode(self):
        assets = [Asset("test.png", 0, 100, 200, copies=4)]
        s = Settings(width=260, max_columns=2, keep_orientation=True)
        page, = impose(assets, s)
        marks, barcodes = marks_for(page, s)
        self.assertEqual(len(page.rows), 2)
        self.assertEqual(barcodes[0].query(22), "Cut1=30&Cut2=1070&Cut3=2110&Jobcode=22")
        self.assertEqual(len(barcodes), 1)
        self.assertIn((5, 2), [(m.y, m.h) for m in marks if m.color == "black"])
        self.assertTrue(all(0 <= m.x < m.x + m.w <= page.width for m in marks))

    def test_roll_and_fixed_pages(self):
        a = Asset("test.png", 0, 100, 120, copies=4)
        s = Settings(width=140, height=180, automatic_height=False, keep_orientation=True)
        pages = impose([a], s)
        self.assertEqual([len(page.frames) for page in pages], [1, 1, 1, 1])
        self.assertTrue(all(page.height == 180 for page in pages))

    def test_automatic_roll_over_ten_metres_exports_as_one_sheet(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "subject.png"
            Image.new("RGB", (20, 32)).save(source)
            subject = Asset(str(source), 0, 100, 160, copies=80)
            settings = Settings(width=145, height=180, keep_orientation=True, barcode=False)
            sheet, = impose([subject], settings)
            self.assertEqual(len(sheet.rows), 80)
            self.assertEqual(len(sheet.frames), 80)
            self.assertGreater(sheet.height, 10000)
            self.assertAlmostEqual(sheet.height, sheet.rows[-1][0].y + 160 + settings.bottom + 14)
            output = root / "roll.pdf"
            export(output, [sheet], settings)
            with Pdf.open(output) as doc:
                page, = doc.pages
                self.assertAlmostEqual(float(page.MediaBox[3]) * float(page.UserUnit) * 25.4 / 72,
                                       sheet.height, places=2)

    def test_oversize_stays_on_continuous_roll_in_its_own_row(self):
        normal = Asset("regular.png", 0, 340, 310)
        wide = Asset("bokeh-791131.jpg", 0, 1763.89, 1175.81)
        settings = Settings(width=1000, bleed=2)
        sheet, = impose([normal, wide, normal], settings)
        self.assertEqual(sheet.width, 1000)
        self.assertEqual([len(row) for row in sheet.rows], [1, 1, 1])
        first, overflow, last = sheet.frames
        self.assertEqual([frame.outside for frame in sheet.frames], [False, True, False])
        self.assertAlmostEqual(overflow.w, wide.width + 4)
        self.assertAlmostEqual(overflow.h, wide.height + 4)
        self.assertGreater(last.y, overflow.y + overflow.h)
        self.assertGreater(sheet.height, first.h + overflow.h + last.h)
        self.assertTrue(all(max(code.cuts) < 10000 for code in marks_for(sheet, settings)[1]))
        resized, = impose([normal, wide, normal], replace(settings, width=1900))
        self.assertTrue(all(not frame.outside for frame in resized.frames))
        rotated, = impose([Asset("rotate.png", 0, 1500, 820)], settings)
        self.assertFalse(rotated.frames[0].outside)
        self.assertEqual(rotated.frames[0].rotation, 90)

        with TemporaryDirectory() as folder:
            for extension in ("pdf", "tiff"):
                path = Path(folder) / ("roll." + extension)
                with self.assertRaisesRegex(ValueError, "fuori larghezza"):
                    export(path, [sheet], settings)
                self.assertFalse(path.exists())

    def test_native_pdf_forms_spot_and_raster(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "CMYK.tiff"
            Image.new("CMYK", (120, 180), (0, 255, 0, 0)).save(src, dpi=(72, 72))
            original, = inspect(src)
            settings = Settings(reverse=True, white_spot="Spot white", marks="Fotoba + CutContour", barcode=False)
            self.assertEqual(settings.marks, "Fotoba")
            pdf = root / "with_spot.pdf"
            export(pdf, impose([original], settings), settings)
            with Pdf.open(pdf) as doc:
                page = doc.pages[0]
                self.assertEqual(page.Rotate, 180)
                self.assertNotIn("/CutContour", page.Resources.ColorSpace)
                self.assertEqual(page.Resources.ColorSpace.SpotWhite[1], "/Spot white")
                self.assertEqual(page.Resources.XObject.Im0.ColorSpace, "/DeviceCMYK")
            target = root / "vector.pdf"
            regular = Settings(width=1200, barcode=False)
            export(target, impose(inspect(pdf), regular), regular)
            with Pdf.open(target) as doc:
                self.assertEqual(doc.pages[0].Resources.XObject.Im0.Subtype, "/Form")
            self.assertTrue(thumbnail(str(target), 0).width > 0)

    def test_jpeg_and_multiframe_tiff_in_same_job(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            jpg = root / "rotated.jpg"
            im = Image.new("RGB", (72, 144), "orange")
            exif = im.getexif()
            exif[274] = 6
            im.save(jpg, dpi=(72, 144), exif=exif)
            tif = root / "pages.tiff"
            im.save(tif, save_all=True, append_images=[Image.new("RGB", (144, 72), "blue")])
            jpeg, = inspect(jpg)
            self.assertAlmostEqual(jpeg.width, 25.4)
            self.assertAlmostEqual(jpeg.height, 25.4)
            self.assertEqual(len(inspect(tif)), 2)
            s = Settings(width=200, barcode=False)
            dest = root / "mixed.pdf"
            export(dest, impose([jpeg, *inspect(tif)], s), s)
            with Pdf.open(dest) as doc:
                self.assertEqual(len(doc.pages[0].Resources.XObject), 3)

    def test_auto_tolerance_and_gera_change_frame_geometry(self):
        a, b = Asset("a.png", 0, 100, 160), Asset("b.png", 0, 100, 183)
        manual = Settings(width=280, tolerance=0, mode="Tolleranza", keep_orientation=True)
        normal, = impose([a, b], manual)
        auto, = impose([a, b], replace(manual, auto_tolerance=True))
        self.assertEqual(len(normal.rows), 2)
        self.assertEqual(len(auto.rows), 1)
        s = Settings(width=400, marks="Gera", gera_size=300)
        gera, = impose([a], s)
        self.assertEqual((gera.frames[0].w, gera.frames[0].h), (300, 300))
        self.assertEqual(len(marks_for(gera, s)[0]), 5)

    def test_duplex_leaves_both_references_and_reverses_cut_list(self):
        s = Settings(width=400, duplex=True, keep_orientation=True)
        a = Asset("a.png", 0, 160, 240)
        sheet, = impose([a], s)
        marks, barcodes = marks_for(sheet, s)
        rails = [mark for mark in marks if mark.h == sheet.height and mark.color == "black"]
        self.assertEqual(len(rails), 2)
        self.assertEqual([code.rotation for code in barcodes], [0, 180])
        self.assertTrue(all(c >= 0 for code in barcodes for c in code.cuts))

    def test_bleed_modes_keep_inner_scale_and_pdf_copies_split(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "source.png"
            Image.new("RGB", (100, 160), "blue").save(src, dpi=(72, 72))
            a, = inspect(src)
            s = Settings(width=200, minimum_height=100, bleed=2, bleed_fit="Mirror",
                         multiple=True, close_order=True, run_copies=12, label=True,
                         label_outside=True, index_band=True, barcode=False)
            sheet, = impose([a], s)
            f, = sheet.frames
            tiles = list(image_tiles(f, s))
            self.assertEqual(len(tiles), 9)
            self.assertGreater(len(list(image_tiles(f, replace(s, bleed_fit="Pixel")))), 1)
            self.assertEqual(len(list(image_tiles(f, replace(s, bleed_fit="Fit")))), 1)
            files = export_job(root / "order.pdf", [a], s)
            self.assertEqual([p.name for p in files], ["order_cpy12.pdf", "order_End_of_Order.pdf"])
            with Pdf.open(files[0]) as copies, Pdf.open(files[1]) as closing:
                self.assertGreater(len(closing.pages[0].Contents.read_bytes()),
                                   len(copies.pages[0].Contents.read_bytes()))
            with self.assertRaises(FileExistsError):
                export_job(root / "order.pdf", [a], s)

    def test_xla_notches_indicate_next_row_and_keep_trailing_copy(self):
        a, b = Asset("a.png", 0, 100, 240, copies=2), Asset("b.png", 0, 120, 240)
        s = Settings(width=250, max_columns=1, keep_orientation=True)
        sheet, = impose([a, b], s)
        marks, codes = marks_for(sheet, s)
        self.assertEqual([code.cuts for code in codes], [(30, 1070), (30, 1270)])
        self.assertEqual([(code.x, code.y) for code in codes], [(46, 2), (46, 510)])
        expected = [([183, 198], 0), ([183], 1), ([183], 2)]
        for offsets, i in expected:
            frame = sheet.rows[i][0]
            for offset in (183, 198):
                point = (frame.x - 3, frame.y + frame.h - offset)
                self.assertEqual(any((m.x, m.y) == point and (m.w, m.h) == (2, 3) and m.color == "white"
                                     for m in marks), offset in offsets)
        copies = replace(s, continuous_xla=True, omit_last=True)
        repeated, = impose([a], copies)
        last = repeated.rows[-1][0]
        marks, _ = marks_for(repeated, copies)
        self.assertTrue(any(m.y == last.y + last.h - 198 and m.h == 3 and m.color == "white" for m in marks))

    def test_xla_cache_barcode_written_without_interpolation(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "image.png"
            Image.new("RGB", (100, 240), "orange").save(src, dpi=(254, 254))
            a = replace(inspect(src)[0], width=100, height=240)
            s = Settings(width=250, keep_orientation=True, order_id=12, barcode_cache=str(root))
            sheet, = impose([a], s)
            code, = marks_for(sheet, s)[1]
            fixture = Image.new("RGB", (100, 15), "white")
            fixture.paste("black", (3, 0, 10, 15))
            fixture.save(root / (code.query(s.order_id).replace("&", "_") + ".png"))
            out = root / "out.pdf"
            export(out, [sheet], s)
            with Pdf.open(out) as pdf:
                barcode = pdf.pages[0].Resources.XObject.Im1
                self.assertEqual((barcode.Width, barcode.Height), (100, 15))
                self.assertFalse(barcode.Interpolate)

    def test_tiff_dpi(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "sample.png"
            Image.new("RGB", (72, 72), "orange").save(src, dpi=(72, 72))
            settings = Settings(width=100, minimum_height=100, dpi=72, barcode=False)
            out = root / "montage.tiff"
            export(out, impose(inspect(src), settings), settings)
            with Image.open(out) as image:
                self.assertEqual(image.info["dpi"], (72, 72))
                self.assertLessEqual(abs(image.width - 283), 1)
