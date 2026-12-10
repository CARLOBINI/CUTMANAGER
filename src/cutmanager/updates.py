from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import mkdtemp
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .version import VERSION


BASE_URL = "https://devsupport.it/CutManager"
VERSION_PATTERN = r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}"
MAX_SETUP = 32 * 1024 * 1024
VERIFY_SIGNATURE = """
$ErrorActionPreference = 'Stop'
$signature = Get-AuthenticodeSignature -LiteralPath $env:CUTMANAGER_SETUP_TO_VERIFY
if ($signature.Status -ne 'Valid' -or -not $signature.TimeStamperCertificate) { exit 1 }
if ($signature.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'DEVSTUDIO SRL') { exit 1 }
"""


@dataclass(frozen=True)
class Update:
    version: str
    digest: str

    @property
    def filename(self):
        return f"CutManagerSetup-{self.version}.exe"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(filename):
    req = Request(f"{BASE_URL}/{filename}", headers={
        "User-Agent": f"CutManager/{VERSION}", "Cache-Control": "no-cache",
    })
    return build_opener(NoRedirect()).open(req, timeout=15)


def check_update():
    with request("update.json") as response:
        payload = response.read(4097)
    if len(payload) > 4096:
        raise ValueError("Invalid update manifest.")
    data = json.loads(payload)
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("Invalid update manifest.")
    version = data.get("version")
    checksum = data.get("sha256")
    if (not isinstance(version, str) or not re.fullmatch(VERSION_PATTERN, version)
            or not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum)):
        raise ValueError("Invalid update manifest.")
    if tuple(map(int, version.split("."))) > tuple(map(int, VERSION.split("."))):
        return Update(version, checksum)
    return None


def verify_setup(path):
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = {key: value for key, value in os.environ.items() if key.lower() != "psmodulepath"}
    env["CUTMANAGER_SETUP_TO_VERIFY"] = str(path)
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", VERIFY_SIGNATURE],
                            env=env, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError("Invalid Authenticode signature.")


def download_update(update):
    directory = Path(mkdtemp(prefix="CutManager-update-"))
    path = directory / update.filename
    try:
        digest = sha256()
        size = 0
        with request(update.filename) as response, path.open("xb") as target:
            for chunk in iter(lambda: response.read(128 * 1024), b""):
                size += len(chunk)
                if size > MAX_SETUP:
                    raise ValueError("Installer too large.")
                digest.update(chunk)
                target.write(chunk)
        if digest.hexdigest() != update.digest:
            raise ValueError("Installer SHA-256 mismatch.")
        verify_setup(path)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return path
