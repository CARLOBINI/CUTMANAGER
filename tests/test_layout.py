from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image
from pikepdf import Pdf

from cutmanager.layout import Asset, Settings, impose, marks_for
from cutmanager.output import export, inspect, thumbnail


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
