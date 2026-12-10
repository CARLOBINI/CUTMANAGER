from __future__ import annotations

from array import array
from contextlib import ExitStack, closing
from dataclasses import replace
from io import BytesIO
import os
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from urllib.parse import urlsplit, urlunsplit
from urllib.request import urlopen
import sys
import zlib

from PIL import Image, ImageColor, ImageOps
from pikepdf import Array, Dictionary, Matrix, Name, Pdf
import pypdfium2 as pdfium

from .formats import is_vector, vector_source, raster_source
from .layout import (
    Asset, XLA_BARCODE_HEIGHT, XLA_BARCODE_WIDTH, image_tiles, index_for, impose,
    marks_for, notes_for, xla_enabled, xla_placement_fits,
)


PT = 72 / 25.4
PDFIUM_LOCK = RLock()


def inspect(path):
    path = Path(path).resolve()
    if is_vector(path):
        with Pdf.open(vector_source(path)) as pdf:
            result = []
            for index, page in enumerate(pdf.pages):
                _, _, w, h = form_bounds(page.as_form_xobject())
                result.append(Asset(str(path), index, w / PT, h / PT))
            return result
    result = []
    with raster_source(path) as image:
        for i in range(getattr(image, "n_frames", 1)):
            image.seek(i)
            w, h = image.size
            orientation = image.getexif().get(274)
            dpi = image.info.get("dpi")
            if image.format == "TIFF":
                tags = image.tag_v2
                if tags.get(296, 2) == 1 or 282 not in tags or 283 not in tags:
                    dpi = None
            dx, dy = dpi_pair(dpi)
            if orientation in (5, 6, 7, 8):
                w, h, dx, dy = h, w, dy, dx
            result.append(Asset(str(path), i, w * 25.4 / dx, h * 25.4 / dy))
    return result


def dpi_pair(value):
    try:
        dx, dy = map(float, value)
    except (TypeError, ValueError, ZeroDivisionError):
        return 300, 300
    return tuple(dpi if isfinite(dpi) and dpi > 0 else 300 for dpi in (dx, dy))


def thumbnail(path, index, max_pixels=420, normalize_pdf=False):
    if is_vector(path):
        with PDFIUM_LOCK, pdfium.PdfDocument(vector_source(path, normalize_pdf)) as pdf:
            with closing(pdf[index]) as page:
                with closing(page.render(scale=max_pixels / max(page.get_size()))) as bitmap:
                    return bitmap.to_pil().convert("RGBA")
    with raster_source(path) as image:
        image.seek(index)
        image.thumbnail((max_pixels, max_pixels), Image.Resampling.LANCZOS)
        return ImageOps.exif_transpose(image).convert("RGBA")


def form_bounds(form):
    x1, y1, x2, y2 = (float(n) for n in form.BBox)
    matrix = Matrix(*form.get("/Matrix", [1, 0, 0, 1, 0, 0]))
    points = [matrix.transform((x, y)) for x in (x1, x2) for y in (y1, y2)]
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def num(value):
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def operator(values, name):
    return " ".join(num(value) for value in values) + " " + name


def image_object(pdf, image):
    if image.mode in ("1", "RGB", "CMYK", "L") and "transparency" not in image.info:
        base = image
        alpha = None
    elif image.mode in ("P", "PA", "LA", "RGBA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        alpha = rgba.getchannel("A")
        base = rgba.convert("L" if image.mode in ("1", "L", "LA") else "RGB")
    elif image.mode in ("I;16", "I;16L", "I;16B", "I;16N"):
        base = image.convert("I;16")
        alpha = None
    elif image.mode in ("RGBX", "YCbCr", "RGBa"):
        converted = image.convert("RGBA" if image.mode == "RGBa" else "RGB")
        return image_object(pdf, converted)
    else:
        raise ValueError(f"Il formato raster {image.mode} non è disponibile per l’esportazione PDF.")
    color_space, components = {
        "1": (Name.DeviceGray, 1), "L": (Name.DeviceGray, 1),
        "RGB": (Name.DeviceRGB, 3), "CMYK": (Name.DeviceCMYK, 4), "I;16": (Name.DeviceGray, 1)
    }[base.mode]
    profile = image.info.get("icc_profile")
    if profile:
        icc = pdf.make_stream(profile, N=components, Alternate=color_space)
        color_space = Array([Name.ICCBased, icc])
    bits = 1 if base.mode == "1" else 8
    raw = base.tobytes()
    if base.mode == "I;16":
        bits = 16
        words = array("H")
        words.frombytes(raw)
        if sys.byteorder == "little":
            words.byteswap()
        raw = words.tobytes()
    result = pdf.make_stream(zlib.compress(raw), Type=Name.XObject,
                             Subtype=Name.Image, Width=base.width, Height=base.height,
                             ColorSpace=color_space, BitsPerComponent=bits,
                             Filter=Name.FlateDecode)
    if alpha:
        result.SMask = pdf.make_stream(zlib.compress(alpha.tobytes()), Type=Name.XObject,
                                       Subtype=Name.Image, Width=alpha.width, Height=alpha.height,
                                       ColorSpace=Name.DeviceGray, BitsPerComponent=8, Filter=Name.FlateDecode)
    return result


XLA_SERVICE = "http://barcode4.miprocs.com/api/img"


def barcode_key(barcode, settings):
    return settings.barcode_url or XLA_SERVICE, settings.barcode_cache, barcode.query(settings.order_id)


def checked_barcode(file):
    with Image.open(file) as image:
        if image.format != "PNG" or not 1 <= image.height <= 4000 or not 4 * image.height <= image.width <= 10000:
            raise ValueError("Il servizio XLA deve restituire un barcode PNG orizzontale.")
        rgb = image.convert("RGB")
        low, high = rgb.convert("L").getextrema()
        if low >= 64 or high <= 192:
            raise ValueError("Il barcode XLA restituito non contiene barre leggibili.")
        return rgb


def barcode_image(barcode, settings):
    url, selected_cache, query = barcode_key(barcode, settings)
    filename = query.replace("&", "_") + ".png"
    default_cache = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "DevStudio" / "CutManager" / "barcodefotoba"
    cache = (Path(selected_cache) if selected_cache else default_cache) / filename
    candidates = [cache]
    if url == XLA_SERVICE and not selected_cache:
        candidates.append(Path("C:/cut-manager/main_inf/barcodefotoba") / filename)
    for candidate in candidates:
        if candidate.is_file():
            try:
                return checked_barcode(candidate)
            except (OSError, ValueError):
                continue
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.netloc:
        raise ValueError("Indirizzo del servizio barcode XLA non valido.")
    target = urlunsplit(parts._replace(query="&".join(filter(None, (parts.query, query))), fragment=""))
    try:
        with urlopen(target, timeout=6) as response:
            encoded = response.read(2_000_001)
        if len(encoded) > 2_000_000:
            raise ValueError("Risposta barcode XLA troppo grande.")
        normalized = checked_barcode(BytesIO(encoded))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Barcode Fotoba XLA non disponibile ({query}): {exc}") from exc
    temp = None
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        temp = temporary_next_to(cache)
        temp.write_bytes(encoded)
        temp.replace(cache)
    except OSError:
        pass
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return normalized


class Sources:
    def __init__(self, output, stack, normalize_pdf=False):
        self.output = output
        self.stack = stack
        self.normalize_pdf = normalize_pdf
        self.documents = {}
        self.objects = {}
        self.intents = {}

    def get(self, asset):
        key = (asset.path, asset.page)
        if key in self.objects:
            return self.objects[key]
        if is_vector(asset.path):
            if asset.path not in self.documents:
                doc = self.stack.enter_context(Pdf.open(vector_source(asset.path, self.normalize_pdf)))
                self.documents[asset.path] = doc
                for intent in doc.Root.get("/OutputIntents", []):
                    profile = intent.get("/DestOutputProfile")
                    if profile is not None:
                        self.intents.setdefault(profile.read_bytes(), doc.make_indirect(intent) if not intent.is_indirect else intent)
            form = self.documents[asset.path].pages[asset.page].as_form_xobject()
            x, y, w, h = form_bounds(form)
            if w <= 0 or h <= 0:
                raise ValueError(f"Riquadro PDF non valido: {asset.title}")
            result = (self.output.copy_foreign(form), x, y, w, h)
        else:
            with raster_source(asset.path) as source:
                source.seek(asset.page)
                result = (image_object(self.output, ImageOps.exif_transpose(source)), 0, 0, 1, 1)
        self.objects[key] = result
        return result

    def apply_output_intent(self):
        if len(self.intents) == 1:
            intent = next(iter(self.intents.values()))
            self.output.Root.OutputIntents = Array([self.output.copy_foreign(intent)])
        elif len(self.intents) > 1:
            raise ValueError("I PDF di origine hanno output intent diversi. Esportali in lavori separati.")


def page_stream(pdf, sheet, s, sources, barcodes_cache, frame_finished=None):
    unit = max(1., sheet.width * PT / 14400, sheet.height * PT / 14400)
    factor = PT / unit
    W, H = sheet.width * factor, sheet.height * factor
    page = pdf.add_blank_page(page_size=(W, H))
    if unit > 1:
        page.obj.UserUnit = unit
    if s.reverse:
        page.obj.Rotate = 180
    resources = Dictionary(XObject=Dictionary())
    page.obj.Resources = resources
    ops = []

    def box(x, y, w, h):
        return operator((x * factor, H - (y + h) * factor, w * factor, h * factor), "re")

    def color(value):
        if s.cmyk_marks and value in ("black", "white"):
            return "0.498 0 0 1 k" if value == "black" else "0 0 0 0 k"
        return operator([c / 255 for c in ImageColor.getrgb(value)], "rg")

    def register(obj):
        name = f"/Im{len(resources.XObject)}"
        resources.XObject[name] = obj
        return name

    names = {}
    for frame in sheet.frames:
        obj, ox, oy, ow, oh = sources.get(frame.asset)
        key = (frame.asset.path, frame.asset.page)
        if key not in names:
            names[key] = register(obj)
        for rect, clip, flip_x, flip_y in image_tiles(frame, s):
            x, y, w, h = rect
            w, h = w * factor, h * factor
            tx, ty = x * factor, H - y * factor - h
            placement = {
                0: (w / ow, 0, 0, h / oh, tx, ty),
                90: (0, -h / ow, w / oh, 0, tx, ty + h),
                180: (-w / ow, 0, 0, -h / oh, tx + w, ty + h),
                270: (0, h / ow, -w / oh, 0, tx + w, ty)
            }[frame.rotation]
            a, b, c, d, e, f = placement
            if flip_x:
                a, c, e = -a, -c, 2 * tx + w - e
            if flip_y:
                b, d, f = -b, -d, 2 * ty + h - f
            ops.extend(("q", box(*clip) + " W n",
                        operator((a, b, c, d, e - a * ox - c * oy, f - b * ox - d * oy), "cm"),
                        names[key] + " Do", "Q"))
        if s.border:
            ops.append(color(s.border_color))
            b = min(s.border, frame.w / 2, frame.h / 2)
            for coords in ((frame.x, frame.y, frame.w, b),
                           (frame.x, frame.y + frame.h - b, frame.w, b),
                           (frame.x, frame.y + b, b, frame.h - 2 * b),
                           (frame.x + frame.w - b, frame.y + b, b, frame.h - 2 * b)):
                ops.append(box(*coords) + " f")
        if frame_finished:
            frame_finished()
    marks, barcodes = marks_for(sheet, s)
    for mark in marks:
        ops.extend((color(mark.color), box(mark.x, mark.y, mark.w, mark.h) + " f"))
    if s.white_spot:
        resources.ColorSpace = Dictionary()
        resources.ExtGState = Dictionary(Overprint=Dictionary(Type=Name.ExtGState, OP=True, op=True, OPM=1))

        def separation(label):
            tint = Dictionary(FunctionType=2, Domain=Array([0, 1]), C0=Array([0, 0, 0, 0]),
                              C1=Array([0, 1, 0, 0]), N=1)
            return Array([Name.Separation, Name("/" + label), Name.DeviceCMYK, tint])

        if s.white_spot:
            resources.ColorSpace.SpotWhite = separation(s.white_spot)
            ops.append("q /Overprint gs /SpotWhite cs 1 scn")
            ops.extend(box(m.x, m.y, m.w, m.h) + " f" for m in marks if m.color == "white")
            ops.append("Q")
    for text, x, y, w, h in notes_for(sheet, s, barcodes):
        if w <= 0 or h <= 0:
            continue
        resources.Font = Dictionary(F1=Dictionary(Type=Name.Font, Subtype=Name.Type1,
                                                 BaseFont=Name.Helvetica, Encoding=Name.WinAnsiEncoding))
        label = text.encode("cp1252", "replace").hex()
        ops.extend(("q", box(x, y, w, h) + " W n", color("white"), box(x, y, w, h) + " f",
                    color("black"), "BT /F1 " + num(h * factor * .72) + " Tf",
                    operator(((x + .4) * factor, H - (y + .78 * h) * factor), "Td"),
                    f"<{label}> Tj ET", "Q"))
    for asset, x, y, size in index_for(sheet, s):
        key = ("index", asset.path, asset.page)
        if key not in barcodes_cache:
            barcodes_cache[key] = image_object(pdf, thumbnail(asset.path, asset.page, 190, s.normalize_pdf))
        obj = barcodes_cache[key]
        side = max(obj.Width, obj.Height)
        w, h = size * obj.Width / side, size * obj.Height / side
        name = register(obj)
        ops.extend(("q", operator((w * factor, 0, 0, h * factor,
                                   (x + (size-w)/2) * factor, H - (y + (size+h)/2) * factor), "cm"),
                    name + " Do", "Q"))
    if xla_enabled(s):
        for code in barcodes:
            if not xla_placement_fits(sheet, code):
                raise ValueError("Lo spazio disponibile non basta per il barcode Fotoba XLA da 121 × 12 mm.")
            if code.cuts not in barcodes_cache:
                obj = image_object(pdf, barcode_image(code, s))
                obj.Interpolate = False
                barcodes_cache[code.cuts] = obj
            name = register(barcodes_cache[code.cuts])
            w, h = XLA_BARCODE_WIDTH, XLA_BARCODE_HEIGHT
            values = (w * factor, 0, 0, h * factor, code.x * factor, H - (code.y + h) * factor)
            if code.rotation:
                values = (-w * factor, 0, 0, -h * factor, (code.x + w) * factor, H - code.y * factor)
            ops.extend(("q", operator(values, "cm"), name + " Do", "Q"))
    page.obj.Contents = pdf.make_stream(("\n".join(ops) + "\n").encode("ascii"))


def temporary_next_to(path):
    with NamedTemporaryFile(prefix=".cutmanager-", suffix=path.suffix, dir=path.parent, delete=False) as temp:
        return Path(temp.name)


def write_pdf(path, sheets, s, progress=None, limit=95):
    if not sheets:
        raise ValueError("Il montaggio è vuoto.")
    outside = list(dict.fromkeys(frame.asset.title for sheet in sheets for frame in sheet.frames if frame.outside))
    if outside:
        names = ", ".join(outside[:4])
        if len(outside) > 4:
            names += f" e altri {len(outside) - 4}"
        raise ValueError(f"Correggi i soggetti fuori larghezza prima di esportare: {names}.")
    total = sum(len(sheet.frames) for sheet in sheets)
    done = last = 0

    def frame_finished():
        nonlocal done, last
        done += 1
        value = limit * done // total
        if value > last:
            progress(value)
            last = value

    if progress:
        progress(0)
    with ExitStack() as stack:
        pdf = stack.enter_context(Pdf.new())
        pdf.docinfo["/Creator"] = "CutManager"
        sources = Sources(pdf, stack, s.normalize_pdf)
        barcodes = {}
        for sheet in sheets:
            page_stream(pdf, sheet, s, sources, barcodes, frame_finished if progress else None)
        sources.apply_output_intent()
        pdf.save(path, min_version="1.7")


def write_tiff(path, pdf_path, sheets, s, progress=None):
    frames = []
    pixels = 0
    with PDFIUM_LOCK, pdfium.PdfDocument(pdf_path) as document:
        for index, sheet in enumerate(sheets):
            expected = (round(sheet.width / 25.4 * s.dpi), round(sheet.height / 25.4 * s.dpi))
            pixels += expected[0] * expected[1]
            if pixels > 100_000_000:
                raise ValueError("TIFF troppo grande a questa risoluzione. Riduci i DPI o dividi il lavoro.")
            with closing(document[index]) as page:
                with closing(page.render(scale=expected[0] / page.get_width())) as bitmap:
                    frames.append(bitmap.to_pil().convert("RGB"))
            if progress:
                progress(80 + 15 * (index + 1) // len(sheets))
    frames[0].save(path, format="TIFF", compression="tiff_lzw", dpi=(s.dpi, s.dpi),
                   save_all=True, append_images=frames[1:])


def export(path, sheets, settings, progress=None):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".pdf", ".tif", ".tiff"):
        raise ValueError("Scegli una destinazione PDF o TIFF.")
    if suffix != ".pdf" and settings.white_spot:
        raise ValueError("Usa PDF per conservare le tinte piatte.")
    pdf_path = temporary_next_to(path.with_suffix(".pdf"))
    output = pdf_path
    try:
        write_pdf(pdf_path, sheets, settings, progress, limit=95 if suffix == ".pdf" else 79)
        if suffix != ".pdf":
            output = temporary_next_to(path)
            write_tiff(output, pdf_path, sheets, settings, progress)
        output.replace(path)
    finally:
        pdf_path.unlink(missing_ok=True)
        output.unlink(missing_ok=True)


def job_outputs(path, settings):
    path = Path(path)
    prefix = f"{settings.order_id}_" if settings.order_in_name and settings.order_id else ""
    suffix = settings.filename_suffix
    if any(ch in suffix for ch in '<>:"/\\|?*') or any(ord(ch) < 32 for ch in suffix):
        raise ValueError("Il suffisso contiene caratteri non validi per un nome file.")
    effective = path.with_name(prefix + path.stem + suffix + path.suffix)
    if not settings.multiple:
        return [(effective, settings)]
    if path.suffix.lower() != ".pdf":
        raise ValueError("Le copie speciali Fotoba richiedono l’uscita PDF.")
    if not 1 <= settings.run_copies <= 100000:
        raise ValueError("Numero copie speciali non valido.")
    variants = [(f"_cpy{settings.run_copies}", True), ("_End_of_Order", not settings.close_order)]
    return [(effective.with_name(effective.stem + ending + effective.suffix), replace(settings, omit_last=omit, continuous_xla=ending.startswith("_cpy")))
            for ending, omit in variants]


def export_job(path, assets, settings, progress=None):
    outputs = job_outputs(path, settings)
    if not settings.multiple:
        effective, active = outputs[0]
        if effective != Path(path) and effective.exists():
            raise FileExistsError(f"Esiste già {effective.name}.")
        notify = (lambda value: progress(effective, value)) if progress else None
        export(effective, impose(assets, active), active, notify)
        return [effective]

    files = [dest for dest, _ in outputs]
    if any(p.exists() for p in files):
        raise FileExistsError("Un file della coppia Fotoba esiste già. Scegli un altro nome.")
    temporary, published = [], []
    try:
        for dest, variant in outputs:
            work = temporary_next_to(dest)
            temporary.append(work)
            notify = (lambda value: progress(dest, value)) if progress else None
            write_pdf(work, impose(assets, variant), variant, notify)
        for work, dest in zip(temporary, files):
            work.rename(dest)
            published.append(dest)
    except OSError:
        for dest in published:
            dest.unlink(missing_ok=True)
        raise
    finally:
        for work in temporary:
            work.unlink(missing_ok=True)
    return files
