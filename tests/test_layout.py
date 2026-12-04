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

    def test_native_pdf_forms_spot_and_raster(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "CMYK.tiff"
            Image.new("CMYK", (120, 180), (0, 255, 0, 0)).save(src, dpi=(72, 72))
            original, = inspect(src)
            settings = Settings(reverse=True, white_spot="Spot white", marks="Fotoba + CutContour")
            pdf = root / "with_spot.pdf"
            export(pdf, impose([original], settings), settings)
            with Pdf.open(pdf) as doc:
                page = doc.pages[0]
                self.assertEqual(page.Rotate, 180)
                self.assertEqual(page.Resources.ColorSpace.CutContour[0], "/Separation")
                self.assertEqual(page.Resources.ColorSpace.SpotWhite[1], "/Spot white")
                self.assertEqual(page.Resources.XObject.Im0.ColorSpace, "/DeviceCMYK")
            target = root / "vector.pdf"
            export(target, impose(inspect(pdf), Settings(width=1200)), Settings(width=1200))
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
            s = Settings(width=200)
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
                         label_outside=True, index_band=True)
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

    def test_tiff_dpi(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "sample.png"
            Image.new("RGB", (72, 72), "orange").save(src, dpi=(72, 72))
            settings = Settings(width=100, minimum_height=100, dpi=72)
            out = root / "montage.tiff"
            export(out, impose(inspect(src), settings), settings)
            with Image.open(out) as image:
                self.assertEqual(image.info["dpi"], (72, 72))
                self.assertLessEqual(abs(image.width - 283), 1)
