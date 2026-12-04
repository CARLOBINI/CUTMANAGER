from __future__ import annotations

from functools import lru_cache
import gzip
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from PIL import Image
from pillow_heif import register_heif_opener
import pillow_jxl  # Registers JPEG XL with Pillow.
from PySide6.QtCore import QMarginsF, QRectF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter
from PySide6.QtSvg import QSvgRenderer


register_heif_opener()
POSTSCRIPT = {".eps", ".epsf", ".epsi", ".ps"}
SVG = {".svg", ".svgz"}
DRAWINGS = {".cdr", ".dxf", ".emf", ".wmf"}
VECTOR = {".pdf", ".ai"} | POSTSCRIPT | SVG | DRAWINGS
RASTER = {
    ".avif", ".apng", ".bmp", ".dib", ".dds", ".gif", ".heic", ".heif", ".hif",
    ".ico", ".icns", ".jpeg", ".jpe", ".jfif", ".jpg",
    ".jp2", ".j2k", ".jpc", ".jpf", ".jpx", ".j2c", ".jxl", ".mpo",
    ".pbm", ".pgm", ".ppm", ".pnm", ".pcx", ".dcx", ".png", ".psd",
    ".qoi", ".sgi", ".tga", ".tif", ".tiff", ".webp", ".xbm", ".xpm",
}
SUPPORTED = VECTOR | RASTER
SOURCE_FILTERS = ";;".join(
    [f"Vettoriali e immagini ({' '.join('*' + s for s in sorted(SUPPORTED))})",
     f"Vettoriali ({' '.join('*' + s for s in sorted(VECTOR))})",
     f"Immagini raster ({' '.join('*' + s for s in sorted(RASTER))})", "Tutti i file (*)"]
)
LEGACY_TOOLS = Path("E:/Lavoro/PhotoAPP")


def is_vector(path):
    return Path(path).suffix.lower() in VECTOR


def tool(name, names, locations):
    override = os.environ.get("CUTMANAGER_" + name)
    if override:
        resolved = shutil.which(override)
        if resolved:
            return resolved
        raise ValueError(f"{name}: eseguibile configurato non trovato.")
    for candidate in names:
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    for candidate in locations:
        if candidate.is_file():
            return str(candidate)
    return None


def inkscape():
    root = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    return tool("INKSCAPE", ("inkscape.com", "inkscape"),
                [root / "Inkscape/bin/inkscape.com", root / "Inkscape/bin/inkscape.exe",
                 LEGACY_TOOLS / "cut_utility/sep_bin/inkscape.com"])


def ghostscript():
    root = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "gs"
    installations = sorted(root.glob("gs*/bin/gswin64c.exe"), reverse=True)
    return tool("GHOSTSCRIPT", ("gswin64c", "gs"), installations)


def convert(command, destination, input_name):
    try:
        process = subprocess.run(command, capture_output=True, timeout=90, check=False,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Conversione vettoriale troppo lunga: {input_name}.") from exc
    if process.returncode or not destination.is_file() or destination.stat().st_size == 0:
        messages = (process.stderr or process.stdout).decode("utf-8", "replace").strip()
        raise ValueError(f"Conversione vettoriale fallita: {input_name}. {messages[-500:]}")


def svg_size_mm(root, renderer):
    scale = {"": 25.4 / 96, "px": 25.4 / 96, "mm": 1, "cm": 10, "in": 25.4,
             "pt": 25.4 / 72, "pc": 25.4 / 6, "q": .25}

    def dimension(name, fallback):
        value = root.get(name, "").strip().lower()
        match = re.fullmatch(r"([0-9]+(?:\.[0-9]*)?|\.[0-9]+)([a-z]*)", value)
        if match and match[2] in scale:
            return float(match[1]) * scale[match[2]]
        return fallback * scale["px"]

    size = renderer.defaultSize()
    return QSizeF(dimension("width", size.width()), dimension("height", size.height()))


def render_svg(path, destination):
    opener = gzip.open if path.suffix.lower() == ".svgz" else open
    with opener(path, "rb") as file:
        data = file.read(32_000_001)
    if len(data) > 32_000_000:
        raise ValueError("SVG troppo grande per il lettore integrato.")
    root = ElementTree.fromstring(data)
    renderer = QSvgRenderer()
    if not renderer.load(str(path)):
        raise ValueError("SVG danneggiato o incompatibile con il lettore integrato.")
    renderer.setAnimationEnabled(False)
    size = svg_size_mm(root, renderer)
    if not size.isValid() or size.isEmpty():
        raise ValueError("Dimensione della tavola SVG non valida.")
    writer = QPdfWriter(str(destination))
    writer.setResolution(96)
    page_size = QPageSize(size, QPageSize.Unit.Millimeter, "SVG", QPageSize.SizeMatchPolicy.ExactMatch)
    writer.setPageLayout(QPageLayout(page_size, QPageLayout.Orientation.Portrait, QMarginsF()))
    painter = QPainter(writer)
    if not painter.isActive():
        raise ValueError("Impossibile creare il PDF intermedio per SVG.")
    try:
        renderer.render(painter, QRectF(0, 0, writer.width(), writer.height()))
    finally:
        painter.end()


@lru_cache(maxsize=6)
def normalized_vector(path, size, modified, changed):
    path = Path(path)
    suffix = path.suffix.lower()
    with TemporaryDirectory(prefix="cutmanager-vector-") as directory:
        dest = Path(directory) / "drawing.pdf"
        if suffix in POSTSCRIPT or suffix in (".ai", ".pdf"):
            binary = ghostscript()
            if not binary:
                raise ValueError("Per questo file serve Ghostscript. Avvialo dal PATH o imposta CUTMANAGER_GHOSTSCRIPT.")
            options = ["-dEPSCrop"] if suffix in (POSTSCRIPT - {".ps"}) | {".ai"} else []
            convert([binary, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite",
                     "-dCompatibilityLevel=1.7", "-dAutoRotatePages=/None", *options,
                     f"-sOutputFile={dest}", "-f", str(path)], dest, path.name)
        else:
            binary = inkscape()
            if binary:
                convert([binary, str(path), "--export-type=pdf", f"--export-filename={dest}"],
                        dest, path.name)
            elif suffix in SVG:
                render_svg(path, dest)
            else:
                raise ValueError("Per questo formato serve Inkscape con il relativo importatore.")
        return dest.read_bytes()


def vector_source(path, normalize_pdf=False):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".pdf" and not normalize_pdf:
        return str(path)
    if suffix == ".ai":
        with path.open("rb") as file:
            if b"%PDF-" in file.read(1024):
                return str(path)
    stat = path.stat()
    return BytesIO(normalized_vector(str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))


def raster_source(path):
    return Image.open(path)
