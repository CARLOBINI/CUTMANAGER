from __future__ import annotations

from dataclasses import dataclass, field, replace
from itertools import groupby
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
    rotation_locked: bool = False
    manual_width: float = 0
    manual_height: float = 0
    manual_row_start: bool = False
    panel_ready: bool = False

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
    barcode: bool = True
    legacy_barcode: bool = False
    barcode_cache: str = ""
    barcode_url: str = ""
    order_id: int = 0
    dpi: int = 200
    white_spot: str = ""
    normalize_pdf: bool = False
    duplex: bool = False
    auto_tolerance: bool = False
    column_first: bool = False
    bleed_fit: str = "Mirror"
    mark_size: float = 5
    mark_to_image: bool = False
    mark_margin: bool = False
    gera_size: float = 300
    print_positions: bool = False
    label_height: float = 5
    label_outside: bool = False
    index_band: bool = False
    index_side: bool = False
    index_width: float = 190
    order_in_name: bool = False
    filename_suffix: str = ""
    multiple: bool = False
    run_copies: int = 100
    close_order: bool = False
    continuous_xla: bool = False

    def __post_init__(self):
        if self.marks == "Fotoba + CutContour":
            object.__setattr__(self, "marks", "Fotoba")


@dataclass(frozen=True)
class Frame:
    asset: Asset
    x: float
    y: float
    w: float
    h: float
    rotation: int
    outside: bool = False
    source_index: int = -1
    copy_index: int = 0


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


XLA_BARCODE_WIDTH = 121
XLA_BARCODE_HEIGHT = 12
XLA_GAP = 4
XLA_MAX_COLUMNS = 5
XLA_NOTCH_WIDTH = 2
XLA_NOTCH_HEIGHT = 3
XLA_CONTROL_OFFSET = 183
XLA_KEEP_OFFSET = 198


def xla_enabled(settings):
    return settings.marks == "Fotoba" and (settings.barcode or settings.legacy_barcode)


def xla_cut_positions(row):
    cuts = [30]
    for frame in row:
        cuts.append(cuts[-1] + int(frame.w * 10 + .5) + 40)
    return tuple(cuts)


def xla_placement_fits(sheet, barcode):
    return (barcode.x >= 0 and barcode.y >= 0 and barcode.x + XLA_BARCODE_WIDTH <= sheet.width + .001
            and barcode.y + XLA_BARCODE_HEIGHT <= sheet.height + .001)


@dataclass(frozen=True)
class Barcode:
    x: float
    y: float
    cuts: tuple[int, ...]
    rotation: int = 0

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
    if asset.panel_ready:
        w, h = (asset.height, asset.width) if asset.rotation % 180 else (asset.width, asset.height)
        yield asset.rotation, asset.manual_width or w, asset.manual_height or h
        return
    if asset.manual_width and asset.manual_height:
        yield (asset.rotation, asset.manual_width + settings.bleed * 2,
               asset.manual_height + settings.bleed * 2)
        return
    rotations = [asset.rotation % 360]
    if not settings.keep_orientation and not asset.rotation_locked:
        rotations.append((asset.rotation + 90) % 360)
    for rotation in rotations:
        w, h = (asset.height, asset.width) if rotation % 180 else (asset.width, asset.height)
        if settings.marks == "Gera":
            if settings.allow_overflow or max(w, h) <= settings.gera_size:
                w = h = settings.gera_size
        elif settings.mode == "Formato fisso":
            w, h = settings.format_width, settings.format_height
        elif settings.mode == "Lista formati":
            formats = [f if (f[0] > f[1]) == (w > h) else f[::-1] for f in settings.formats]
            fitting = [f for f in formats if settings.allow_overflow or (f[0] >= w and f[1] >= h)]
            if fitting:
                w, h = min(fitting, key=lambda f: abs(f[0] - w) + abs(f[1] - h))
        yield rotation, w + settings.bleed * 2, h + settings.bleed * 2


def label_space(s):
    return s.label_height if s.label and s.label_outside else 0


def impose(assets, s):
    if (s.mode != "Tolleranza" or not s.auto_tolerance or not assets
            or all(a.manual_width and a.manual_height for a in assets)):
        return _impose(assets, s)
    dims = sorted({round(v) for asset in assets for v in (asset.width, asset.height)})
    delta = [b - a for a, b in zip(dims, dims[1:]) if b - a > 1]
    trials = {0, s.tolerance}
    if delta:
        trials.update((min(delta), max(delta), (min(delta) + max(delta)) / 2))
    options = []
    for trial in sorted(trials):
        options.append(_impose(assets, replace(s, tolerance=trial)))
    return min(options, key=lambda pages: (len(pages), sum(p.height for p in pages),
                                          sum(len(p.rows) for p in pages)))


def row_constraints(s):
    fotoba = s.marks == "Fotoba"
    pad = s.mark_size if s.marks == "Crocini" and s.mark_margin else 0
    left = max(s.left, 5 + s.white_gap) if fotoba else s.left + pad
    right = max(s.right, s.left + 5 if s.duplex else 5) if fotoba else s.right + pad
    gap = XLA_GAP if xla_enabled(s) else max(4, s.gap_x) if fotoba else s.gap_x
    columns = min(s.max_columns, XLA_MAX_COLUMNS) if xla_enabled(s) else s.max_columns
    return left, right, gap, columns


def _impose(assets, s):
    if s.marks != "Gera" and s.mode == "Lista formati" and not s.formats:
        raise ValueError("Aggiungi almeno un formato alla lista.")
    for asset in assets:
        if not (0 < asset.width <= 10000 and 0 < asset.height <= 10000
                and 1 <= asset.copies <= 1000 and asset.rotation in (0, 90, 180, 270)):
            raise ValueError(f"Dimensioni, copie o rotazione non valide: {asset.title}.")
        if (bool(asset.manual_width) != bool(asset.manual_height)
                or not (0 <= asset.manual_width <= 10000 and 0 <= asset.manual_height <= 10000)):
            raise ValueError(f"Dimensioni del posizionamento manuale non valide: {asset.title}.")
    if sum(asset.copies for asset in assets) > 5000:
        raise ValueError("Sono consentite al massimo 5.000 copie per montaggio.")
    if not assets:
        return []
    fotoba = s.marks == "Fotoba"
    pad = s.mark_size if s.marks == "Crocini" and s.mark_margin else 0
    extra = label_space(s)
    left, right, gap_x, max_columns = row_constraints(s)
    top = max(s.top, 14) if fotoba else s.top + pad
    gap_y = max(14, s.gap_y) if fotoba else s.gap_y
    gap_y += extra
    footer = (0 if not fotoba or s.omit_last else 14) + extra + pad
    width = s.width - left - right
    height = float("inf") if s.automatic_height else s.height
    if width <= 0 or height <= top + s.bottom + footer or s.width > 10000:
        raise ValueError("L'area di lavoro è insufficiente dopo margini e marche.")
    variants = []
    for source_index, asset in enumerate(assets):
        choices = tuple(candidates(asset, s))
        sizes = tuple(size for size in choices
                      if size[1] <= width + 1e-6 and size[2] <= height - top - s.bottom - footer + 1e-6)
        outside = not sizes
        if outside:
            if not s.automatic_height:
                raise ValueError(f"{asset.title} supera l’area disponibile. Controlla formato, margini e rotazione.")
            sizes = choices[:1]
        variants.extend((asset, sizes, outside, source_index, copy_index) for copy_index in range(asset.copies))
    if not s.insertion_order:
        variants = [item for ready, block in groupby(variants, key=lambda a: a[0].panel_ready)
                    for item in (block if ready else sorted(block, key=lambda a: a[1][0][2], reverse=True))]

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
        sheet.height = max(s.minimum_height, end) if s.automatic_height else height
        if s.column_first:
            transpose_subjects(sheet)
        sheets.append(sheet)

    for asset, sizes, outside, source_index, copy_index in variants:
        if row and (outside or (asset.manual_row_start and copy_index == 0)):
            close_row()
        if not row:
            plan = sizes[0]
        else:
            tolerance = s.tolerance if s.mode == "Tolleranza" else 1.0
            manual_row = bool(asset.manual_width and row[0].asset.manual_width)
            matches = [size for size in sizes if x + size[1] <= s.width - right + 1e-6
                       and (manual_row or not fotoba or abs(size[2] - row_h) <= tolerance)
                       and y + max(size[2], row_h) + s.bottom + footer <= height + 1e-6]
            if len(row) >= max_columns or not matches:
                close_row()
                plan = sizes[0]
            else:
                plan = min(matches, key=lambda size: abs(size[2] - row_h))
                if fotoba and s.mode == "Tolleranza" and not manual_row and not asset.manual_height:
                    plan = (plan[0], plan[1], row_h)
        rotation, w, h = plan
        if y + max(row_h, h) + s.bottom + footer > height + 1e-6:
            finish()
            sheet, y = Sheet(s.width), top
        row.append(Frame(asset, x, y, w, h, rotation, outside, source_index, copy_index))
        x += w + gap_x
        row_h = max(row_h, h)
        if outside:
            close_row()
    if row:
        close_row()
    finish()
    return sheets


def transpose_subjects(sheet):
    # Column order can only swap placements with identical geometry.
    slots = sorted(((r, c) for r, row in enumerate(sheet.rows) for c in range(len(row))),
                   key=lambda pos: (pos[1], pos[0]))
    sources = {}
    for f in sheet.frames:
        key = (round(f.w, 3), round(f.h, 3), f.outside)
        sources.setdefault(key, []).append(f)
    for entries in sources.values():
        entries.reverse()
    for r, c in slots:
        f = sheet.rows[r][c]
        key = (round(f.w, 3), round(f.h, 3), f.outside)
        subject = sources[key].pop()
        sheet.rows[r][c] = replace(f, asset=subject.asset, rotation=subject.rotation,
                                     source_index=subject.source_index, copy_index=subject.copy_index)


def marks_for(sheet, s):
    if s.marks == "Nessuna":
        return [], []
    rows = [row for row in sheet.rows if not row[0].outside]
    if not rows:
        return [], []
    frames = [frame for row in rows for frame in row]
    left, right = s.left, sheet.width
    if s.duplex:
        right = sheet.width - s.left - 4
    result, barcodes = [], []

    def add(x, y, w, h, color="black"):
        x2, y2 = min(x + w, sheet.width), min(y + h, sheet.height)
        x, y = max(x, 0), max(y, 0)
        if x2 > x and y2 > y:
            result.append(Mark(x, y, x2 - x, y2 - y, color))

    if s.marks == "Crocini":
        length = s.mark_size
        for f in frames:
            x, y, w, h = content_rect(f, s) if s.mark_to_image and s.fit == "Adatta" else (f.x, f.y, f.w, f.h)
            for xx, dx in ((x, -1), (x + w, 1)):
                for yy, dy in ((y, -1), (y + h, 1)):
                    add(xx - length if dx < 0 else xx, yy, length, .2)
                    add(xx, yy - length if dy < 0 else yy, .2, length)
        return result, barcodes

    if s.marks == "Gera":
        for f in frames:
            x, y, w, h = f.x, f.y, f.w, f.h
            length = min(s.mark_size, s.gap_y)
            add(x - length, y - s.gap_y, length, s.gap_y)
            add(x + w, y - s.gap_y, length, s.gap_y)
            add(x + w, y - length, s.gap_x, length)
            add(x - s.gap_x, y - length, s.gap_x, length)
            add(x + w, y + h, length, s.gap_y)
        return result, barcodes

    def band(y):
        add(left, y, right - left, 14, "white")
        add(left, y + 4, right - left, 2)
        add(left, y + 8, right - left, 2)

    signatures = [xla_cut_positions(row) for row in rows]
    y_front = [row[0].y - 13 for row in rows]
    previous = None
    changed_in_run = False
    for row in rows:
        band(row[0].y - 14)
    end = max(f.y + f.h for f in frames) + label_space(s)
    if not s.omit_last:
        band(end)
    for i, row in enumerate(rows):
        first, last = row[0], row[-1]
        row_height = max(f.h for f in row)
        rail = first.x - 5
        if i == 0:
            add(rail - s.white_gap, 0, 4 + s.white_gap, sheet.height, "white")
            add(rail, 0, 4, sheet.height)
        for f in row[1:]:
            add(f.x - 3, f.y, 2, row_height)
        add(last.x + last.w + 1, last.y, 4, row_height)
        signature = signatures[i]
        following = signatures[i + 1] if i + 1 < len(signatures) else None
        if following is not None and following != signature:
            changed_in_run = True
        hold = following == signature or (following is None and s.continuous_xla and not changed_in_run)
        for offset in ((XLA_CONTROL_OFFSET, XLA_KEEP_OFFSET) if hold else (XLA_CONTROL_OFFSET,)):
            if row_height >= offset:
                add(rail + 2, first.y + row_height - offset, XLA_NOTCH_WIDTH, XLA_NOTCH_HEIGHT, "white")
        if signature != previous:
            barcodes.append(Barcode(first.x + 31, y_front[i], signature))
        previous = signature
    if s.duplex:
        rail2 = sheet.width - s.left - 4
        add(rail2, 0, 4, sheet.height)
        first_rail = rows[0][0].x - 5
        far_edge = max(f.x + f.w for f in frames) + 5
        extent = round((far_edge - first_rail) * 10)
        back_signatures = []
        for signature in signatures:
            cuts = tuple(extent - value for value in reversed(signature))
            if len(cuts) < 6 and cuts[0] > 1000:
                cuts = (300, *cuts)
            back_signatures.append(cuts)
        previous_back = None
        for i in range(len(rows) - 1, -1, -1):
            row = rows[i]
            next_band = y_front[i + 1] if i + 1 < len(rows) else end
            cuts = back_signatures[i]
            if cuts != previous_back and (i + 1 < len(rows) or not s.omit_last):
                index = far_edge - 36 - XLA_BARCODE_WIDTH
                barcodes.append(Barcode(index, next_band, cuts, 180))
            hold = i > 0 and back_signatures[i - 1] == cuts
            for offset in ((XLA_CONTROL_OFFSET, XLA_KEEP_OFFSET) if hold else (XLA_CONTROL_OFFSET,)):
                if y_front[i] + offset + XLA_NOTCH_HEIGHT <= row[0].y + max(f.h for f in row):
                    add(rail2, y_front[i] + offset, XLA_NOTCH_WIDTH, XLA_NOTCH_HEIGHT, "white")
            previous_back = cuts
    return result, barcodes


def notes_for(sheet, s, barcodes):
    if s.label:
        for f in sheet.frames:
            if f.outside:
                continue
            y = f.y + f.h if s.label_outside else max(f.y, f.y + f.h - s.label_height)
            yield (f.asset.title, f.x + 1, y, max(0, f.w - 2), s.label_height)
    if s.print_positions:
        for code in barcodes:
            x = code.x - s.index_width if code.rotation else code.x + XLA_BARCODE_WIDTH
            w = min(s.index_width, sheet.width - x)
            if x >= 0 and w > 0:
                yield (code.query(s.order_id), x, code.y, w, min(s.label_height, XLA_BARCODE_HEIGHT))


def index_for(sheet, s):
    if not (s.index_band or s.index_side):
        return
    for row in sheet.rows:
        if row[0].outside:
            continue
        items = list(dict.fromkeys(frame.asset for frame in row))
        first, last = row[0], row[-1]
        if s.index_band and s.marks == "Fotoba":
            size = min(12, s.index_width / len(items), (sheet.width - first.x) / len(items))
            for n, asset in enumerate(items):
                yield asset, sheet.width - size * (len(items) - n), first.y - 14, size
        if s.index_side:
            x = last.x + last.w + 10
            size = min(20, sheet.width - x, last.h / len(items))
            if size > 1:
                for n, asset in enumerate(items):
                    yield asset, x, last.y + n * size, size


def content_rect(frame, s):
    a = frame.asset
    w, h = (a.height, a.width) if frame.rotation % 180 else (a.width, a.height)
    tw, th = frame.w - 2 * s.bleed, frame.h - 2 * s.bleed
    scale = 1
    if s.fit == "Riempi":
        scale = max(tw / w, th / h)
    elif s.fit == "Adatta":
        scale = min(tw / w, th / h)
    w, h = w * scale, h * scale
    stretch = s.bleed and s.bleed_fit in ("Fit", "Adatta", "Riempi", "Originale")
    if stretch:
        w, h = w + 2 * s.bleed, h + 2 * s.bleed
    y = frame.y if stretch else frame.y + s.bleed
    return frame.x + (frame.w - w) / 2, y, w, h


def bleed_axis(start, length, inner_start, inner_length, bleed, pixel):
    inner_end = inner_start + inner_length
    end = start + length
    eps = .001
    center_start = inner_start - bleed if start < inner_start - eps else inner_start
    center_end = inner_end + bleed if end > inner_end + eps else inner_end
    yield start, length, False, center_start, center_end - center_start
    extension = length if not pixel else length * bleed / min(.1, length)
    if abs(start - inner_start) < eps:
        yield inner_start-extension, extension, True, inner_start-bleed, bleed
    if abs(end - inner_end) < eps:
        yield inner_end, extension, True, inner_end, bleed


def image_tiles(frame, s):
    if frame.asset.panel_ready:
        full = frame.x, frame.y, frame.w, frame.h
        yield full, full, False, False
        return
    x, y, w, h = content_rect(frame, s)
    if not s.bleed or s.bleed_fit not in ("Mirror", "Pixel"):
        yield (x, y, w, h), (frame.x, frame.y, frame.w, frame.h), False, False
        return
    b, pixel = s.bleed, s.bleed_fit == "Pixel"
    columns = tuple(bleed_axis(x, w, frame.x+b, frame.w-2*b, b, pixel))
    rows = tuple(bleed_axis(y, h, frame.y+b, frame.h-2*b, b, pixel))
    for px, pw, flip_x, cx, cw in columns:
        for py, ph, flip_y, cy, ch in rows:
            yield (px, py, pw, ph), (cx, cy, cw, ch), flip_x, flip_y
