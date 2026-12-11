"""Build the CutManager web setup and its immutable ZIP packages."""

import argparse
from datetime import date
import json
import os
from shutil import copy2
from hashlib import file_digest
from pathlib import Path
import re
from runpy import run_path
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
    if head in (("_internal", "cutmanager"), ("_internal", "paneltools")) or relative.name == "CutManager.exe":
        return "app"
    return "runtime"


def archive_info(path):
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    with ZipFile(path) as archive:
        raw = sum(item.file_size for item in archive.infolist())
    if not path.stem.endswith(digest[:16]):
        raise ValueError(f"Hash del pacchetto precedente non valido: {path.name}")
    return path.name, digest, raw


def read_previous(folder):
    releases = {}
    if folder:
        pattern = re.compile(r"cutmanager-(\d+\.\d+\.\d+)-win-x64-(app|qt|runtime|license)-[0-9a-f]{16}\.zip")
        for path in folder.glob("*.zip"):
            match = pattern.fullmatch(path.name)
            if match:
                release, key = match.groups()
                parts = releases.setdefault(release, {})
                if key in parts:
                    raise ValueError(f"Più pacchetti {key} per la versione {release}")
                parts[key] = (path, archive_info(path))
        inherited = {}
        for version in sorted(releases, key=lambda version: tuple(map(int, version.split(".")))):
            inherited = {**inherited, **releases[version]}
            if len(inherited) != 4:
                raise ValueError("Occorrono quattro componenti per la prima versione precedente.")
            releases[version] = inherited
        if not releases:
            raise ValueError("Nessuna versione precedente trovata.")
    return releases


def same_files(previous, app_dir, relatives):
    with ZipFile(previous) as archive:
        if set(archive.namelist()) != {file.as_posix() for file in relatives}:
            return False
        for file in relatives:
            with archive.open(file.as_posix()) as old, (app_dir / file).open("rb") as current:
                if file_digest(old, "sha256").digest() != file_digest(current, "sha256").digest():
                    return False
        return True


def package_files(app_dir, package_dir, version, previous):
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
            if previous and same_files(previous[key][0], app_dir, relatives):
                old, info = previous[key]
                target = package_dir / old.name
                if old.resolve() != target.resolve():
                    copy2(old, target)
                yield info
                continue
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


def download_entries(releases, base_url):
    for version, packages in releases.items():
        yield f"if SelectedVersion = '{version}' then begin"
        for name, digest, _ in packages:
            yield f"  PreparePackage('{base_url}/{name}', '{name}', '{digest}');"
        yield "end;"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iscc", type=Path, required=True)
    parser.add_argument("--app-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/setup")
    parser.add_argument("--version", default=run_path(str(ROOT / "src/cutmanager/version.py"))["VERSION"])
    parser.add_argument("--previous-packages", type=Path)
    parser.add_argument("--base-url", default=DEVSUPPORT,
                        help="Override with a loopback URL to test HTTP downloads")
    parser.add_argument("--chinese-messages", type=Path)
    parser.add_argument("--sign", action="store_true", help="Require a verified Authenticode signature on the setup")
    parser.add_argument("--signing-config", type=Path, help="Reuse a PrintStudio Windows signing configuration")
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
    signer = None
    if args.sign or args.signing_config:
        system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        powershell = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
        signer = [str(powershell), "-NoProfile", "-NonInteractive", "-File",
                  str(ROOT / "tools/Sign-CutManagerSetup.ps1")]
        # Windows PowerShell must load its own Security module when the build
        # was started from PowerShell 7.
        signing_env = {key: value for key, value in os.environ.items() if key.lower() != "psmodulepath"}
        if args.signing_config:
            signer.extend(["-ConfigPath", str(args.signing_config.resolve())])
        subprocess.run([*signer, "-Check"], check=True, env=signing_env)
    output = args.output.resolve()
    previous = read_previous(args.previous_packages)
    version_key = lambda value: tuple(map(int, value.split(".")))
    if any(version_key(old) >= version_key(version) for old in previous):
        parser.error("Le versioni precedenti devono avere un numero inferiore alla build attuale.")
    recent = max(previous, key=version_key, default=None)
    packages = list(package_files(args.app_dir.resolve(), output / "packages", version, previous.get(recent)))
    releases = {version: packages}
    for release in sorted(previous, key=version_key, reverse=True):
        parts = previous[release]
        releases[release] = [info for _, info in parts.values()]
        for path, _ in parts.values():
            target = output / "packages" / path.name
            if target.resolve() != path.resolve():
                copy2(path, target)
    package_url = f"{base}/packages"
    with TemporaryDirectory() as work_dir:
        files = Path(work_dir) / "packages.iss"
        largest = max(releases.values(), key=lambda items: sum(item[2] for item in items))
        files.write_text("\n".join(installer_entries(largest)) + "\n", encoding="utf-8")
        download = Path(work_dir) / "download.iss"
        download.write_text("\n".join(download_entries(releases, package_url)) + "\n", encoding="utf-8")
        catalog = Path(work_dir) / "CutManagerCatalog.json"
        catalog.write_text(json.dumps({
            "version": version,
            "packageUrl": package_url,
            "releases": [
                {"version": release, "date": date.today().isoformat() if release == version else
                 {"0.1.0": "2026-12-06", "0.1.1": "2026-12-07"}.get(release, ""),
                 "packages": [name for name, _, _ in items]}
                for release, items in releases.items()
            ],
        }, indent=2), encoding="utf-8")
        options = [f"/DCmChineseMessages={args.chinese_messages.resolve()}"] if args.chinese_messages else []
        build_output = Path(work_dir) if signer else output
        subprocess.run(
            [str(args.iscc.resolve()), f"/O{build_output}", f"/DCmVersion={version}",
             f"/DCmIcon={ROOT / 'src/cutmanager/assets/CutManager.ico'}", f"/DCmFiles={files}", f"/DCmDownload={download}", f"/DCmCatalog={catalog}",
             *options, str(ROOT / "tools/CutManagerSetup.iss")],
            check=True,
        )
        if signer:
            setup = build_output / "CutManagerSetup.exe"
            subprocess.run([*signer, "-SetupPath", str(setup)], check=True, env=signing_env)
            receipt = build_output / "windows-signing.json"
            if not receipt.is_file():
                raise RuntimeError("Ricevuta di firma assente.")
            # Keep the existing output in place if compilation or signing fails.
            with TemporaryDirectory(dir=output) as staging:
                stage = Path(staging)
                for file in (setup, receipt):
                    copy2(file, stage / file.name)
                versioned = f"CutManagerSetup-{version}.exe"
                copy2(setup, stage / versioned)
                with setup.open("rb") as stream:
                    digest = file_digest(stream, "sha256").hexdigest()
                manifest = stage / "update.json"
                manifest.write_text(json.dumps({"schema": 1, "version": version, "sha256": digest}) + "\n",
                                    encoding="utf-8")
                for name in (setup.name, receipt.name, versioned, manifest.name):
                    (stage / name).replace(output / name)
        else:
            (output / "windows-signing.json").unlink(missing_ok=True)
            (output / "update.json").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
