from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path


@dataclass(frozen=True)
class Asset:
    path: str
    page: int
    width: float
    height: float
    copies: int = 1
    rotation: int = 0

    @property
    def title(self):
        suffix = f" · p. {self.page + 1}" if self.page else ""
        return Path(self.path).name + suffix


@dataclass(frozen=True)
class Settings:
    width: float = 1000
    height: float = 1000
    automatic_height: bool = True
    minimum_height: float = 210
    top: float = 15
    bottom: float = 15
    left: float = 15
    right: float = 15
    gap_x: float = 4
    gap_y: float = 14
    marks: str = "Fotoba"
    white_gap: float = 4
    omit_last: bool = False
    reverse: bool = False
    insertion_order: bool = True
    keep_orientation: bool = False
    allow_overflow: bool = False
    max_columns: int = 5
    mode: str = "Originale"
    format_width: float = 100
    format_height: float = 100
    formats: tuple = ()
    tolerance: float = 10
    fit: str = "Adatta"
    bleed: float = 0
    border: float = 0
    border_color: str = "#ffffff"
    cmyk_marks: bool = True
    label: bool = False
    barcode: bool = False
    barcode_cache: str = ""
    barcode_url: str = ""
    order_id: int = 0
    dpi: int = 200
    white_spot: str = ""


@dataclass(frozen=True)
class Frame:
    asset: Asset
    x: float
    y: float
    w: float
    h: float
    rotation: int


@dataclass
class Sheet:
    width: float
    height: float = 0
    rows: list[list[Frame]] = field(default_factory=list)

    @property
    def frames(self):
        return [frame for row in self.rows for frame in row]


@dataclass(frozen=True)
class Mark:
    x: float
    y: float
    w: float
    h: float
    color: str


@dataclass(frozen=True)
class Barcode:
    x: float
    y: float
    cuts: tuple[int, ...]

    def query(self, order_id):
        params = [f"Cut{i}={cut}" for i, cut in enumerate(self.cuts, 1)]
        if order_id:
            params.append(f"Jobcode={order_id}")
        return "&".join(params)


def formats_from_text(text):
    result = []
    for line in text.splitlines():
        if line.strip():
            parts = line.lower().replace("×", "x").replace(",", ".").split("x")
            if len(parts) != 2:
                raise ValueError(f"Formato non valido: {line}. Usa larghezza × altezza in mm.")
            size = tuple(float(part.strip()) for part in parts)
            if not all(isfinite(x) and 0 < x <= 10000 for x in size):
                raise ValueError(f"Formato fuori intervallo: {line}.")
            result.append(size)
    return tuple(result)


def candidates(asset, settings):
    rotations = [asset.rotation % 360]
    if not settings.keep_orientation:
        rotations.append((asset.rotation + 90) % 360)
    for rotation in rotations:
        w, h = (asset.height, asset.width) if rotation % 180 else (asset.width, asset.height)
        if settings.mode == "Formato fisso":
            w, h = settings.format_width, settings.format_height
        elif settings.mode == "Lista formati":
            size = min(settings.formats, key=lambda f: abs(f[0] - w) + abs(f[1] - h))
            if not settings.allow_overflow:
                fitting = [f for f in settings.formats if f[0] >= w and f[1] >= h]
                if not fitting:
                    continue
                size = min(fitting, key=lambda f: abs(f[0] - w) + abs(f[1] - h))
            w, h = size
        yield rotation, w + settings.bleed * 2, h + settings.bleed * 2


def impose(assets, s):
    if s.mode == "Lista formati" and not s.formats:
        raise ValueError("Aggiungi almeno un formato alla lista.")
    for asset in assets:
        if not (0 < asset.width <= 10000 and 0 < asset.height <= 10000
                and 1 <= asset.copies <= 1000 and asset.rotation in (0, 90, 180, 270)):
            raise ValueError(f"Dimensioni, copie o rotazione non valide: {asset.title}.")
    if sum(asset.copies for asset in assets) > 5000:
        raise ValueError("Sono consentite al massimo 5.000 copie per montaggio.")
    if not assets:
        return []
    fotoba = s.marks in ("Fotoba", "Fotoba + CutContour")
    left = max(s.left, 5 + s.white_gap) if fotoba else s.left
    right = max(s.right, 5) if fotoba else s.right
    top = max(s.top, 14) if fotoba else s.top
    gap_x, gap_y = (max(4, s.gap_x), max(14, s.gap_y)) if fotoba else (s.gap_x, s.gap_y)
    footer = 0 if not fotoba or s.omit_last else 14
    width = s.width - left - right
    height = 10000 if s.automatic_height else s.height
    if width <= 0 or height <= top + s.bottom + footer or s.width > 10000:
        raise ValueError("L'area di lavoro è insufficiente dopo margini e marche.")
    variants = []
    for asset in assets:
        sizes = tuple(size for size in candidates(asset, s)
                      if size[1] <= width + 1e-6 and size[2] <= height - top - s.bottom - footer + 1e-6)
        if not sizes:
            raise ValueError(f"{asset.title} supera l’area disponibile. Controlla formato, margini e rotazione.")
        variants.extend((asset, sizes) for _ in range(asset.copies))
    if not s.insertion_order:
        variants.sort(key=lambda a: a[1][0][2], reverse=True)

    sheets = []
    sheet = Sheet(s.width)
    row = []
    x, y = left, top
    row_h = 0

    def close_row():
        nonlocal row, row_h, x, y
        sheet.rows.append(row)
        y += row_h + gap_y
        x, row, row_h = left, [], 0

    def finish():
        end = max(f.y + f.h for f in sheet.frames) + footer + s.bottom
        sheet.height = min(height, max(s.minimum_height, end)) if s.automatic_height else height
        sheets.append(sheet)

    for asset, sizes in variants:
        if not row:
            plan = sizes[0]
        else:
            tolerance = s.tolerance if s.mode == "Tolleranza" else 1.0
            matches = [size for size in sizes if x + size[1] <= s.width - right + 1e-6
                       and (not fotoba or abs(size[2] - row_h) <= tolerance)
                       and y + max(size[2], row_h) + s.bottom + footer <= height + 1e-6]
            if len(row) >= s.max_columns or not matches:
                close_row()
                plan = sizes[0]
            else:
                plan = min(matches, key=lambda size: abs(size[2] - row_h))
                if fotoba and s.mode == "Tolleranza":
                    plan = (plan[0], plan[1], row_h)
        rotation, w, h = plan
        if y + max(row_h, h) + s.bottom + footer > height + 1e-6:
            finish()
            sheet, y = Sheet(s.width), top
        row.append(Frame(asset, x, y, w, h, rotation))
        x += w + gap_x
        row_h = max(row_h, h)
    if row:
        close_row()
    finish()
    return sheets


def marks_for(sheet, s):
    if s.marks == "Nessuna":
        return [], []
    left, right = s.left, sheet.width
    contour = s.marks == "Fotoba + CutContour"
    result, barcodes = [], []

    def add(x, y, w, h, color="black"):
        x2, y2 = min(x + w, sheet.width), min(y + h, sheet.height)
        x, y = max(x, 0), max(y, 0)
        if x2 > x and y2 > y:
            result.append(Mark(x, y, x2 - x, y2 - y, color))

    if s.marks == "Crocini":
        for f in sheet.frames:
            for x, dx in ((f.x, -1), (f.x + f.w, 1)):
                for y, dy in ((f.y, -1), (f.y + f.h, 1)):
                    add(x - 6 if dx < 0 else x + 1, y - .1, 5, .2)
                    add(x - .1, y - 6 if dy < 0 else y + 1, .2, 5)
        return result, barcodes

    def band(y):
        add(left, y, right - left, 14, "white")
        add(left, y + 4, right - left, 2)
        add(left, y + 8, right - left, 2)

    previous = None
    for row in sheet.rows:
        y = row[0].y
        if not contour:
            band(y - 14)
    if not s.omit_last:
        band(max(f.y + f.h for f in sheet.frames))
    for i, row in enumerate(sheet.rows):
        first, last = row[0], row[-1]
        rail = first.x - 5
        if i == 0:
            add(rail - s.white_gap, 0, 4 + s.white_gap, sheet.height, "white")
            add(rail, 0, 4, sheet.height)
        if contour:
            add(rail - .7, first.y, 5.4, first.h, "contour")
            if i == len(sheet.rows) - 1 and not s.omit_last:
                for frame in row:
                    add(frame.x, frame.y + frame.h, frame.w, 14, "contour")
            continue
        for f in row[1:]:
            add(f.x - 3, f.y, 2, f.h)
        add(last.x + last.w + 1, last.y, 4, last.h)
        cuts = [30]
        for f in row:
            cuts.append(cuts[-1] + int(f.w * 10 + .5) + 40)
        signature = tuple(cuts)
        next_widths = [f.w for f in sheet.rows[i + 1]] if i + 1 < len(sheet.rows) else []
        same_next = len(row) == len(next_widths) and all(abs(f.w - w) < .05 for f, w in zip(row, next_widths))
        if first.h >= 183:
            add(rail + 2, first.y + first.h - 183, 2, 3, "white")
        if same_next and first.h >= 198:
            add(rail + 2, first.y + first.h - 198, 2, 3, "white")
        if signature != previous:
            barcodes.append(Barcode(first.x + 31, first.y - 13, signature))
        previous = signature
    return result, barcodes


def content_rect(frame, s):
    a = frame.asset
    w, h = (a.height, a.width) if frame.rotation % 180 else (a.width, a.height)
    tw, th = frame.w - 2 * s.bleed, frame.h - 2 * s.bleed
    if abs(w - tw) < .001 and abs(h - th) < .001:
        return frame.x, frame.y, frame.w, frame.h
    scale = 1
    if s.fit == "Riempi":
        scale = max(tw / w, th / h)
    elif s.fit == "Adatta":
        scale = min(tw / w, th / h)
    w, h = w * scale + 2 * s.bleed, h * scale + 2 * s.bleed
    return frame.x + (frame.w - w) / 2, frame.y + (frame.h - h) / 2, w, h
