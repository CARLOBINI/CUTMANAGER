from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, build_opener
from uuid import UUID
import zlib

from Crypto.Cipher import Blowfish
from PySide6.QtCore import QIODevice, QSaveFile, QSettings

RELEASE_DATE = date(2026, 12, 3)  # DevStudio 8i 0.3.25, the imported protection baseline.
KEY_SERVICE = "https://www.devstudio.it/keycbx.php"
MAX_SIZE = 4 * 1024 * 1024
DEV_CHECKOUT = Path("E:/Git ai/carlo_sviluppo")
OLD_PORTABLE = Path("E:/PrintStudio-Portable/PrintStudio")
PRIVATE_KEY = Path("userdata/license-protocol/keycbx1.key")


class LicenseError(ValueError):
    pass


class MissingKeyCbx(LicenseError):
    pass


class TransportUnavailable(LicenseError):
    pass


def require(condition, message):
    if not condition:
        raise LicenseError(message)


def serial_number(value):
    serial = str(value).strip().upper().replace("-", "")
    require(re.fullmatch(r"[A-Z0-9]{16}", serial), "Seriale della licenza DevStudio non valido.")
    return "-".join(serial[i:i+4] for i in range(0, 16, 4))


def identity(value, hardware):
    text = str(value).strip()
    if hardware:
        require(re.fullmatch(r"[a-fA-F0-9]{1,8}", text), "Identificativo della chiave USB non valido.")
        return format(int(text, 16), "X")
    try:
        machine = UUID(text)
        if machine.int:
            return "{" + str(machine) + "}"
    except ValueError:
        pass
    raise LicenseError("Identità hardware del computer non disponibile.")


def object_from(data):
    require(len(data) <= MAX_SIZE, "Risposta KeyCBX troppo grande.")
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeError) as exc:
        raise LicenseError("Risposta KeyCBX non valida.") from exc
    require(isinstance(obj, dict), "Risposta KeyCBX non valida.")
    return obj


def decode_envelope(data, password):
    envelope = object_from(data)
    require((envelope.get("pagina"), envelope.get("cifrato"), envelope.get("chiave")) ==
            ("keycbx.php", "blowfish-ecb-esa", "keycbx1"), "Busta cifrata KeyCBX non valida.")
    encoded = envelope.get("dati")
    length = envelope.get("byte")
    require(isinstance(encoded, str) and type(length) is int and 0 < length <= MAX_SIZE,
            "Dati cifrati KeyCBX incompleti.")
    try:
        cipher = bytes.fromhex(encoded)
        clear = Blowfish.new(password, Blowfish.MODE_ECB).decrypt(cipher)
    except ValueError as exc:
        raise LicenseError("Busta KeyCBX illeggibile.") from exc
    require(0 <= len(clear) - length < 8 and not any(clear[length:]), "Lunghezza KeyCBX non valida.")
    decoded = clear[:length]
    require(str(envelope.get("crc32", "")).upper() == f"{zlib.crc32(decoded):08X}", "Controllo KeyCBX fallito.")
    return object_from(decoded)


@dataclass(frozen=True)
class License:
    serial: str
    hardware: bool
    offline: bool
    deadline: datetime
    full: bool


def verify_binding(document, machine, hardware, expected):
    require(document.get("ok") is True, "Licenza rifiutata da DevStudio.")
    code = serial_number(document.get("codice_seriale", ""))
    require(not expected or code == expected, "La risposta riguarda un’altra licenza.")
    require(str(document.get("tipo_chiave", "")).strip().lower() == ("hardware" if hardware else "internet"),
            "Tipo di protezione non corrispondente.")
    fields = ("codice_univoco_dichiarato", "codice_attuale")
    if hardware:
        for field in fields:
            value = str(document.get(field, "")).strip()
            if re.fullmatch(r"[a-fA-F0-9]{1,8}", value):
                require(identity(value, True) == machine, "Licenza associata a un’altra chiave USB.")
    else:
        require(document.get("coincidono") is True, "Licenza associata a un altro computer.")
        for field in fields:
            if field == fields[0] and document.get("senza_controllo_postazione") is True:
                continue
            require(identity(document.get(field, ""), False) == machine, "Licenza associata a un altro computer.")
    return code


def validate(document, machine, hardware, expected="", offline=False, now=None):
    now = now or datetime.now()
    code = verify_binding(document, machine, hardware, expected)
    image = document.get("immagine")
    modules = image.get("moduli") if isinstance(image, dict) else None
    bits = modules.get("stringa") if isinstance(modules, dict) else None
    names = modules.get("elenco") if isinstance(modules, dict) else None
    require(isinstance(bits, str) and re.fullmatch(r"[01]{64}", bits)
            and bits[14] == "1"
            and isinstance(names, list)
            and any(isinstance(name, str) and re.match(r"^\s*15\s*-", name) for name in names),
            "La licenza non abilita CutManager (modulo 15).")
    license_type = str(document.get("tipo", "")).strip().casefold()
    expiry_type = str(document.get("scadenza_di", "")).strip().casefold()
    expiry = str(document.get("scadenza", "")).strip()
    full = license_type == "full"
    try:
        if len(expiry) == 10:
            due = datetime.combine(date.fromisoformat(expiry), datetime.min.time() if full else datetime.max.time())
        else:
            due = datetime.strptime(expiry, "%Y-%m-%d %H:%M:%S")
    except ValueError as exc:
        raise LicenseError("Scadenza KeyCBX non valida.") from exc
    if full:
        require(expiry_type == "supporto" and RELEASE_DATE <= due.date(), "Supporto scaduto per questa versione.")
    else:
        require(license_type == "a tempo" and expiry_type == "termine" and now <= due,
                "Licenza DevStudio scaduta o non autorizzata.")
    return License(code, hardware, offline, due, full)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LicenseProvider:
    def __init__(self):
        shared = QSettings("DevStudioLab", "PrintStudio")
        self.kind = shared.value("licensing/kind", "")
        local = QSettings("DevStudio", "CutManager")
        self.selected_usb = local.value("licensing/activeUsbId", "") or shared.value("licensing/keyId", "")
        self.internet = local.value("licensing/internetSerial", "") or shared.value("licensing/serial", "")
        override = os.getenv("DEVSTUDIO8I_APP_DIR")
        app = Path(sys.executable).parent
        bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2] / "build")) / "license-engine-0.3.25"
        local_appdata = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        cache = local_appdata / "DevStudio" / "CutManager"
        self.refusal_dir = cache / "licensing"
        self.registration_file = self.refusal_dir / "internet-license.json"
        self.usb_registration_file = self.refusal_dir / "usb-license.json"
        self.apps = ([Path(override)] if override else []) + [
            DEV_CHECKOUT / "app", Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "DevStudio/PrintStudio/app",
            OLD_PORTABLE / "app", bundled, app,
        ]
        self.images = [p.parent / "userdata/licensing/key-images" for p in self.apps]
        cache_override = os.getenv("DEVSTUDIO8I_LICENSE_IMAGES")
        if cache_override:
            self.images.insert(0, Path(cache_override))
        for root in (DEV_CHECKOUT, OLD_PORTABLE):
            self.images.append(root / "userdata/licensing/key-images")

    def ready_engine(self):
        for folder in self.apps:
            path = folder / "LicenseEngine.exe"
            if path.is_file():
                return path
        raise LicenseError("Manca LicenseEngine.exe di DevStudio 8i. Indica la cartella app dell’installazione aggiornata.")

    def secret(self):
        configured = os.getenv("DEVSTUDIO8I_KEYCBX_FILE")
        provisioned = ([Path(configured)] if configured else []) + [
            DEV_CHECKOUT / PRIVATE_KEY, OLD_PORTABLE / PRIVATE_KEY,
            *(app.parent / PRIVATE_KEY for app in self.apps),
        ]
        for path in provisioned:
            if path.is_file():
                try:
                    with path.open("rb") as stream:
                        key = stream.read(57)
                except OSError as exc:
                    raise LicenseError("File privato KeyCBX non leggibile.") from exc
                require(4 <= len(key) <= 56, "File privato KeyCBX non valido.")
                return key
        raise MissingKeyCbx("Manca il file privato KeyCBX di DevStudio 8i.")

    def engine(self, command):
        path = self.ready_engine()
        try:
            result = subprocess.run([str(path), command], cwd=path.parent, capture_output=True,
                                    timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            value = object_from(result.stdout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise LicenseError("Il motore di licenza DevStudio non risponde.") from exc
        require(result.returncode == 0 and value.get("ok") is True
                and value.get("protocol") == 1, "Motore di licenza DevStudio non compatibile.")
        if command == "hardware-ids":
            require(value.get("memoryRead") is False, "Risposta USB DevStudio non compatibile.")
        return value

    def read_image(self, machine, hardware, wanted, password):
        for folder in dict.fromkeys(self.images):
            if not folder.is_dir():
                continue
            candidates = folder.glob("*.fci") if hardware else [
                folder / (wanted + ".fci"), folder / (wanted.replace("-", "") + ".fci")]
            for path in candidates:
                try:
                    if not path.is_file() or path.stat().st_size > MAX_SIZE:
                        continue
                    wrapped = decode_envelope(path.read_bytes(), password)
                except (OSError, LicenseError):
                    continue
                if (wrapped.get("schema") != "PrintStudio.fci/1" or wrapped.get("id") != machine
                        or wrapped.get("hardware") is not hardware or (wanted and wrapped.get("serial") != wanted)):
                    continue
                code = serial_number(wrapped.get("serial", ""))
                return code, wrapped
        raise LicenseError("Immagine della licenza assente. Completa la registrazione in DevStudio 8i.")

    def machine_id(self):
        return identity(self.engine("identity").get("machineId", ""), False)

    def usb_ids(self):
        keys = self.engine("hardware-ids").get("keys", [])
        return sorted({identity(key["keyId"], True) for key in keys
                       if isinstance(key, dict) and "keyId" in key})

    def preferred_hardware(self):
        selection = QSettings("DevStudio", "CutManager").value("licensing/activeKind", "")
        if selection in ("hardware", "internet"):
            return selection == "hardware"
        return not self.registration_file.exists() and self.kind == "hardware"

    def remembered_internet_serial(self):
        if self.registration_file.is_file():
            try:
                return serial_number(self.load_registration(self.registration_file, self.secret()).get("serial", ""))
            except (OSError, LicenseError):
                pass
        return self.internet

    def load_registration(self, path, password):
        with path.open("rb") as stream:
            return decode_envelope(stream.read(MAX_SIZE + 1), password)

    def connected_usb(self, usb_id=""):
        available = self.usb_ids()
        if usb_id:
            machine = identity(usb_id, True)
            require(machine in available, "Inserisci la chiave USB della licenza attiva di DevStudio.")
            return machine
        require(len(available) == 1, "Nessuna chiave USB univoca. Seleziona la chiave da verificare.")
        return available[0]

    def registration_url(self, serial, language, *, usb_id=""):
        if usb_id:
            machine = self.connected_usb(usb_id)
            response = self.online(machine, True, "", language, None, lookup=True)
            code = verify_binding(response, machine, True, "")
        else:
            code = serial_number(serial)
            machine = self.machine_id()
        return KEY_SERVICE + "?" + urlencode({"serial": code, "id": machine,
            "lang": re.split("[_-]", language, 1)[0].lower(), "reg": "y", "crp": "y", "qrcode": "y"})

    def register_internet(self, data, serial):
        return self.register(data, serial)

    def register(self, data, serial, *, usb_id=""):
        try:
            password = self.secret()
        except MissingKeyCbx as exc:
            if usb_id:
                raise
            raise LicenseError("Dopo la registrazione nel browser, torna qui e premi Verifica con il codice Internet.") from exc
        hardware = bool(usb_id)
        machine = self.connected_usb(usb_id) if hardware else self.machine_id()
        wanted = "" if hardware else serial_number(serial)
        path = self.usb_registration_file if hardware else self.registration_file
        decoded = decode_envelope(data, password)
        if decoded.get("schema") == "PrintStudio.fci/1":
            require(decoded.get("id") == machine and (not wanted or decoded.get("serial") == wanted)
                    and decoded.get("hardware") is hardware and not decoded.get("denied"),
                    "Il file non appartiene alla licenza selezionata su questo computer.")
            decoded = decoded.get("document")
        require(isinstance(decoded, dict), "Documento di licenza non valido.")
        active = validate(decoded, machine, hardware, wanted)
        wanted = active.serial
        wrapped = {"schema": "PrintStudio.fci/1", "id": machine, "serial": wanted,
                   "hardware": hardware, "document": decoded}
        clear = json.dumps(wrapped, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        cipher = Blowfish.new(password, Blowfish.MODE_ECB).encrypt(clear + bytes(-len(clear) % 8))
        encrypted = json.dumps({"pagina": "keycbx.php", "chiave": "keycbx1", "cifrato": "blowfish-ecb-esa",
                                "byte": len(clear), "crc32": f"{zlib.crc32(clear):08X}", "dati": cipher.hex()}).encode()
        require(len(encrypted) <= MAX_SIZE, "Immagine della licenza troppo grande.")
        path.parent.mkdir(parents=True, exist_ok=True)
        output = QSaveFile(str(path))
        require(output.open(QIODevice.OpenModeFlag.WriteOnly), "Impossibile salvare la licenza Internet.")
        if output.write(encrypted) != len(encrypted):
            output.cancelWriting()
            raise LicenseError("Salvataggio della licenza Internet incompleto.")
        require(output.commit(), "Impossibile salvare la licenza Internet.")
        (self.refusal_dir / (hashlib.sha256(f"{machine}:{wanted}".encode("ascii")).hexdigest() + ".denied")).unlink(missing_ok=True)
        return active

    def online(self, machine, hardware, wanted, language, password, lookup=False):
        query = {"id": machine, "lang": re.split("[_-]", language, 1)[0].lower(),
                 "reg": "n", "crp": "n" if lookup or password is None else "y", "qrcode": "n"}
        if not hardware:
            query["serial"] = wanted
        try:
            with build_opener(NoRedirect()).open(KEY_SERVICE + "?" + urlencode(query), timeout=12) as result:
                data = result.read(MAX_SIZE + 1)
        except HTTPError as exc:
            with exc:
                data = exc.read(MAX_SIZE + 1)
        except (TimeoutError, ConnectionError) as exc:
            raise TransportUnavailable("Connessione KeyCBX non disponibile.") from exc
        except URLError as exc:
            if isinstance(exc.reason, (socket.gaierror, TimeoutError, ConnectionError)):
                raise TransportUnavailable("Connessione KeyCBX non disponibile.") from exc
            raise LicenseError("Servizio KeyCBX non disponibile o connessione non verificata.") from exc
        if lookup or password is None:
            discovery = object_from(data)
            if not {"dati", "cifrato", "chiave"}.intersection(discovery):
                return discovery
            require(password is not None, "Il servizio ha restituito una licenza cifrata. Completa la registrazione e riprova.")
        return decode_envelope(data, password)

    def verify(self, language="it", *, hardware_mode=None, usb_id="", serial=""):
        if hardware_mode is None:
            selection = QSettings("DevStudio", "CutManager").value("licensing/activeKind", "")
            hardware_mode = self.preferred_hardware() or (
                not selection and not self.registration_file.exists() and not self.internet)
        hardware = hardware_mode
        try:
            password = self.secret()
        except MissingKeyCbx:
            if hardware:
                raise
            # Verify only a fresh response from the authenticated HTTPS service.
            wanted = serial_number(serial or self.internet)
            machine = self.machine_id()
            document = self.online(machine, False, wanted, language, None)
            return validate(document, machine, False, wanted)
        path = self.usb_registration_file if hardware else self.registration_file
        path_exists = path.is_file()
        if hardware:
            machine = self.connected_usb(usb_id or self.selected_usb)
            wanted = ""
        else:
            machine = self.machine_id()
            wanted = serial_number(serial or self.internet) if serial or (not path_exists and self.internet) else ""
        wrapper = self.load_registration(path, password) if path_exists else None
        if (wrapper is not None and wrapper.get("schema") == "PrintStudio.fci/1"
                and wrapper.get("id") == machine and wrapper.get("hardware") is hardware
                and (not wanted or wrapper.get("serial") == wanted)):
            code = serial_number(wrapper.get("serial", ""))
            if not hardware:
                wanted = code
        else:
            if not hardware:
                require(wanted, "Registra una licenza Internet per continuare.")
            try:
                code, wrapper = self.read_image(machine, hardware, wanted, password)
            except LicenseError:
                if hardware:
                    raise
                document = self.online(machine, False, wanted, language, password)
                return validate(document, machine, False, wanted)
        token = hashlib.sha256(f"{machine}:{code}".encode("ascii")).hexdigest()
        denied = self.refusal_dir / (token + ".denied")
        try:
            if hardware:
                lookup = self.online(machine, hardware, wanted, language, password, lookup=True)
                try:
                    verify_binding(lookup, machine, hardware, code)
                except LicenseError:
                    self.refusal_dir.mkdir(parents=True, exist_ok=True)
                    denied.touch()
                    raise
            document = self.online(machine, hardware, wanted, language, password)
        except TransportUnavailable:
            require(not wrapper.get("denied") and not denied.exists(), "Licenza rifiutata: serve una nuova verifica online.")
            return validate(wrapper.get("document") or {}, machine, hardware, code, offline=True)
        try:
            result = validate(document, machine, hardware, code)
        except LicenseError:
            self.refusal_dir.mkdir(parents=True, exist_ok=True)
            denied.touch()
            raise
        denied.unlink(missing_ok=True)
        return result
