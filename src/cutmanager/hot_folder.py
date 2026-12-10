from collections import deque
from os import walk
from pathlib import Path
import shutil
from tempfile import mkdtemp
from time import sleep

from .formats import SUPPORTED
from .output import inspect


def fingerprint(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


class HotInbox:
    def __init__(self, source, destination, subfolders):
        self.source = source
        self.destination = destination
        self.subfolders = subfolders
        self.excluded_output = destination if destination.is_relative_to(source) else None
        self.seen = {}
        self.read = {}
        self.ready = deque()
        self.busy = False

    def candidates(self):
        if not self.subfolders:
            yield from sorted(self.source.iterdir())
            return
        for root, dirs, names in walk(self.source):
            folder = Path(root)
            directories = [(name, (folder / name).resolve()) for name in sorted(dirs)]
            dirs[:] = [name for name, path in directories
                       if path != self.excluded_output and path.is_relative_to(self.source)]
            yield from (folder / name for name in sorted(names))

    def scan(self, on_table):
        if not self.source.is_dir():
            raise FileNotFoundError(self.source)
        seen, ready, errors = {}, [], []
        read = self.read.copy()
        for path in self.candidates():
            if path.suffix.lower() not in SUPPORTED or not path.is_file():
                continue
            path = path.resolve()
            if not path.is_relative_to(self.source) or (
                self.excluded_output is not None and path.is_relative_to(self.excluded_output)
            ):
                continue
            try:
                token = fingerprint(path)
            except FileNotFoundError:
                continue
            seen[path] = token
            if token != self.seen.get(path) or token == read.get(path) or path in on_table:
                continue
            try:
                assets = inspect(path)
                if fingerprint(path) != token:
                    continue
                if not assets:
                    raise ValueError("Il file non contiene immagini.")
                ready.append((path, token, assets))
            except FileNotFoundError:
                continue
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
            read[path] = token
        return seen, {path: token for path, token in read.items() if path in seen}, ready, errors

    def archive(self, members):
        errors = []
        folder = None
        for path, token in members.items():
            try:
                if folder is None:
                    root = self.destination / ".cutmanager-processed"
                    root.mkdir(exist_ok=True)
                    folder = Path(mkdtemp(prefix="lotto-", dir=root))
                target = folder / path.relative_to(self.source)
                target.parent.mkdir(parents=True, exist_ok=True)
                for attempt in range(3):
                    try:
                        if fingerprint(path) != token:
                            raise ValueError("Il file è cambiato durante l’elaborazione.")
                        shutil.move(path, target)
                        break
                    except PermissionError:
                        if attempt == 2 or target.exists():
                            raise
                        sleep(.15)
            except (OSError, ValueError) as exc:
                errors.append(f"{path.name}: {exc}")
        return errors
