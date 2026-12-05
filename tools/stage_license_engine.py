"""Stage the pinned public PrintStudio license engine for a CutManager build."""

import argparse
import gzip
import hashlib
from io import BytesIO
import json
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from zipfile import ZipFile

RELEASE = "https://github.com/CARLOBINI/PrintStudioBinaries/releases/download/v0.3.25"
INDEX_SHA = "8b33c62249bc3dc7e4c44b27eec5b19dd97ca55ba7d4d9b74990635e0e942673"
FILES = ("LicenseEngine.exe", "Qt6Core.dll", "Qt6Network.dll")


def download(url, expected, limit):
    with urlopen(url, timeout=30) as reply:
        data = reply.read(limit + 1)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch: {url}")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    target = parser.parse_args().destination
    index = json.loads(gzip.decompress(download(RELEASE + "/files-0.3.25.json.gz", INDEX_SHA, 600_000)))
    entries = {item["path"]: item for item in index["files"]}
    for name in FILES:
        item = entries["app/" + name]
        target.mkdir(parents=True, exist_ok=True)
        path = target / name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]:
            continue
        bundle = item["object"]
        data = None
        for url in [*bundle.get("mirrors", []), bundle["url"]]:
            try:
                data = download(url, bundle["sha256"], bundle["bytes"])
                break
            except (OSError, URLError, ValueError):
                continue
        if data is None:
            raise OSError(f"Impossibile scaricare il componente verificato {name}")
        with ZipFile(BytesIO(data)) as archive:
            members = [entry for entry in archive.infolist()
                       if entry.filename.rsplit("/", 1)[-1] == item["payload"] and entry.file_size == item["bytes"]]
            if len(members) != 1:
                raise ValueError(f"Componente assente dall’archivio: {name}")
            content = archive.read(members[0])
        if hashlib.sha256(content).hexdigest() != item["sha256"]:
            raise ValueError(f"File non valido: {name}")
        staged = path.with_suffix(path.suffix + ".tmp")
        staged.write_bytes(content)
        staged.replace(path)


if __name__ == "__main__":
    main()
