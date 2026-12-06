from dataclasses import replace


class SheetDrag:
    """Hold stable drop targets while a tentative layout moves on screen."""

    def __init__(self, sheet, source):
        self.source = source
        self.original = sheet.frames.index(source)
        self.rows = [tuple(frame for frame in row if frame is not source) for row in sheet.rows]
        self.rows = [row for row in self.rows if row]
        self.frames = [frame for row in self.rows for frame in row]
        self.rotation = source.rotation
        self.rotated = False

    def turn(self):
        self.rotation = (self.rotation + 90) % 360
        self.rotated = True

    def slot(self, x, y):
        index = 0
        for row in self.rows:
            if y < row[0].y:
                return index
            if y <= max(frame.y + frame.h for frame in row):
                return index + sum(x >= frame.x + frame.w / 2 for frame in row)
            index += len(row)
        return index

    def assets_for(self, slot):
        order = self.frames[:slot] + [self.source] + self.frames[slot:]
        assets = []
        last_source = None
        for frame in order:
            asset = replace(frame.asset, copies=1)
            if frame is self.source and self.rotated:
                asset = replace(asset, rotation=self.rotation, rotation_locked=True)
            if last_source == frame.source_index and replace(assets[-1], copies=1) == asset:
                copies = assets[-1].copies + 1
                assets[-1] = replace(assets[-1], copies=copies)
                position = (len(assets) - 1, copies - 1)
            else:
                assets.append(asset)
                position = (len(assets) - 1, 0)
            last_source = frame.source_index
            if frame is self.source:
                selected = position
        return assets, selected
