from dataclasses import replace
from math import hypot

from .layout import row_constraints


class SheetDrag:
    """Find stable snap targets and preserve the geometry of every visible frame."""

    def __init__(self, sheet, source, settings, x, y):
        self.source = source
        self.settings = settings
        self.offset = ((x - source.x) / source.w, (y - source.y) / source.h)
        self.rotation, self.width, self.height = source.rotation, source.w, source.h
        self.origin_row = next(i for i, row in enumerate(sheet.rows) if source in row)
        self.origin_column = sheet.rows[self.origin_row].index(source)
        self.rows = [[frame for frame in row if frame is not source] for row in sheet.rows]
        self.left, margin, self.gap, self.columns = row_constraints(settings)
        self.right = sheet.width - margin
        self.row_tops = [row[0].y for row in sheet.rows]

    def turn(self):
        self.rotation = (self.rotation + 90) % 360
        self.width, self.height = self.height, self.width
        x, y = self.offset
        self.offset = 1 - y, x

    def position(self, x, y):
        return x - self.offset[0] * self.width, y - self.offset[1] * self.height

    def snap(self, x, y, radius):
        left, top = self.position(x, y)
        if left < self.left - radius or left > self.right + radius:
            return None
        options = []
        fits = self.width <= self.right - self.left + 1e-6
        if not fits:
            return None
        for index, row in enumerate(self.rows):
            row_top = self.row_tops[index]
            used = sum(frame.w for frame in row) + len(row) * self.gap
            if (not row or not row[0].outside) and len(row) < self.columns and used + self.width <= self.right - self.left + 1e-6:
                anchor = self.left
                for column in range(len(row) + 1):
                    distance = hypot(left - anchor, top - row_top)
                    if distance <= radius:
                        options.append((distance, (index, column, False)))
                    if column < len(row):
                        anchor += row[column].w + self.gap
            if row:
                # The space immediately above a row also accepts a new row.
                distance = abs(top - (row_top - min(radius * .7, self.height * .25)))
                if distance <= radius * .55 and abs(left - self.left) <= radius:
                    options.append((hypot(distance, left - self.left) + radius * .25, (index, 0, True)))
        last_bottom = max((frame.y + frame.h for row in self.rows for frame in row),
                          default=self.row_tops[0])
        if abs(left - self.left) <= radius and last_bottom <= top <= last_bottom + radius * 2:
            options.append((abs(left - self.left), (len(self.rows), 0, True)))
        return min(options)[1] if options else None

    def assets_for(self, target):
        row_index, column, new_row = target
        rows = [list(row) for row in self.rows]
        if new_row:
            rows.insert(row_index, [self.source])
        else:
            rows[row_index].insert(column, self.source)
        assets = []
        last_source = None
        for row in (row for row in rows if row):
            for column, frame in enumerate(row):
                moved = frame is self.source
                w, h = (self.width, self.height) if moved else (frame.w, frame.h)
                padding = 0 if frame.asset.panel_ready else self.settings.bleed * 2
                asset = replace(frame.asset, copies=1, rotation=self.rotation if moved else frame.rotation,
                                rotation_locked=frame.asset.rotation_locked or (moved and self.rotation != frame.rotation),
                                manual_width=w - padding,
                                manual_height=h - padding,
                                manual_row_start=bool(assets and column == 0))
                prior = assets[-1] if assets else None
                if column and last_source == frame.source_index and replace(prior, copies=1, manual_row_start=False) == asset:
                    assets[-1] = replace(prior, copies=prior.copies + 1)
                    position = (len(assets) - 1, prior.copies)
                else:
                    assets.append(asset)
                    position = (len(assets) - 1, 0)
                last_source = frame.source_index
                if moved:
                    selected = position
        return assets, selected
