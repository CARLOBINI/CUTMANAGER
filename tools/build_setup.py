"""Build the CutManager web setup and its immutable ZIP packages."""

import argparse
from hashlib import file_digest
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
DEVSUPPORT = "https://devsupport.it/CutManager"
REQUIRED = (
    "CutManager.exe",
    "_internal/python311.dll",
    "_internal/PySide6/plugins/platforms/qwindows.dll",
    "_internal/pypdfium2_raw/pdfium.dll",
    "_internal/license-engine-0.3.25/LicenseEngine.exe",
)


def component(relative):
    head = relative.parts[:2]
    if head == ("_internal", "license-engine-0.3.25"):
        return "license"
    if head in (("_internal", "PySide6"), ("_internal", "shiboken6"), ("_internal", "Qt6Core.dll")):
        return "qt"
    if head == ("_internal", "cutmanager") or relative.name == "CutManager.exe":
        return "app"
    return "runtime"


def package_files(app_dir, package_dir, version):
    for path in REQUIRED:
        if not (app_dir / path).is_file():
            raise FileNotFoundError(f"Componente mancante: {path}")
    buckets = {key: [] for key in ("app", "qt", "runtime", "license")}
    for path in sorted(app_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(app_dir)
        if relative.parts[0] != "_internal" and relative.as_posix() != "CutManager.exe":
            raise ValueError(f"File estraneo alla build: {relative}")
        if (path.is_symlink() or path.suffix.casefold() in {".fci", ".key", ".pfx", ".p12", ".pem"}
                or re.search(r"keycbx|private|(?:internet|usb)-license\.json", path.name, re.I)):
            raise ValueError(f"File non distribuibile: {relative}")
        buckets[component(relative)].append(relative)
    package_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=package_dir) as work_dir:
        for key, relatives in buckets.items():
            raw_size = sum((app_dir / file).stat().st_size for file in relatives)
            temporary = Path(work_dir) / f"{key}.zip"
            with ZipFile(temporary, "w", ZIP_DEFLATED, compresslevel=6) as archive:
                for file in relatives:
                    archive.write(app_dir / file, file.as_posix())
            with temporary.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            name = f"cutmanager-{version}-win-x64-{key}-{digest[:16]}.zip"
            temporary.replace(package_dir / name)
            yield name, digest, raw_size


def installer_entries(packages):
    raw_size = sum(size for _, _, size in packages)
    yield (f'Source: "{{tmp}}\\stage\\*"; DestDir: "{{app}}"; ExternalSize: {raw_size}; '
           'Flags: external ignoreversion recursesubdirs createallsubdirs')


def download_entries(packages, base_url):
    for name, digest, _ in packages:
        yield f"PreparePackage('{base_url}/{name}', '{name}', '{digest}');"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iscc", type=Path, required=True)
    parser.add_argument("--app-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/setup")
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--base-url", default=DEVSUPPORT,
                        help="Override with a loopback URL to test HTTP downloads")
    parser.add_argument("--chinese-messages", type=Path)
    args = parser.parse_args()
    version = args.version
    if not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", version):
        parser.error("--version must be in major.minor.patch format")
    base = args.base_url.rstrip("/")
    address = urlsplit(base)
    if base != DEVSUPPORT and not (
        address.scheme == "http" and address.hostname == "127.0.0.1"
        and re.fullmatch(r"http://127\.0\.0\.1:\d+(?:/[\w./-]+)?", base)
    ):
        parser.error("--base-url must be DevSupport or a local test endpoint")
    output = args.output.resolve()
    packages = list(package_files(args.app_dir.resolve(), output / "packages", version))
    with TemporaryDirectory() as work_dir:
        files = Path(work_dir) / "packages.iss"
        files.write_text("\n".join(installer_entries(packages)) + "\n", encoding="utf-8")
        download = Path(work_dir) / "download.iss"
        download.write_text("\n".join(download_entries(packages, f"{base}/packages")) + "\n", encoding="utf-8")
        options = [f"/DCmChineseMessages={args.chinese_messages.resolve()}"] if args.chinese_messages else []
        subprocess.run(
            [str(args.iscc.resolve()), f"/O{output}", f"/DCmVersion={version}",
             f"/DCmIcon={ROOT / 'src/cutmanager/assets/CutManager.ico'}", f"/DCmFiles={files}", f"/DCmDownload={download}",
             *options, str(ROOT / "tools/CutManagerSetup.iss")],
            check=True,
        )


if __name__ == "__main__":
    main()
