from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

from Crypto.Cipher import Blowfish

from cutmanager.licensing import LicenseError, LicenseProvider, MissingKeyCbx, TransportUnavailable, decode_envelope, validate


PASSWORD = b"fixture-secret-only"
SERIAL = "TEST-0123-4567-89AB"
MACHINE = "{bd3bf991-b2e1-432e-9fd8-737fd58c3f49}"
USB_ID = "789ABC"


def envelope(document):
    raw = json.dumps(document).encode()
    encrypted = Blowfish.new(PASSWORD, Blowfish.MODE_ECB).encrypt(raw + b"\x00" * (-len(raw) % 8))
    return json.dumps({"pagina": "keycbx.php", "chiave": "keycbx1", "cifrato": "blowfish-ecb-esa",
                       "byte": len(raw), "crc32": f"{zlib.crc32(raw):08X}", "dati": encrypted.hex()}).encode()


class LicensingTests(unittest.TestCase):
    def setUp(self):
        data = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("cutmanager.licensing.QSettings")).return_value.value.return_value = ""
        self.provider = LicenseProvider()
        self.provider.images = [Path(data)]
        self.provider.refusal_dir = Path(data) / "refused"
        self.provider.registration_file = Path(data) / "internet-license.json"
        self.provider.usb_registration_file = Path(data) / "usb-license.json"
        self.enterContext(patch.object(self.provider, "ready_engine"))
        self.enterContext(patch.object(self.provider, "secret", return_value=PASSWORD))

    def set_license(self, hardware=False, denied=False):
        self.provider.kind = "hardware" if hardware else "internet"
        self.provider.internet = "" if hardware else SERIAL
        self.provider.selected_usb = USB_ID if hardware else ""
        machine = USB_ID if hardware else MACHINE
        document = {"ok": True, "codice_seriale": SERIAL, "codice_univoco_dichiarato": machine,
                    "codice_attuale": machine, "coincidono": True, "tipo_chiave": self.provider.kind,
                    "tipo": "Full", "scadenza_di": "supporto", "scadenza": "2030-01-01",
                    "immagine": {"moduli": {"stringa": "0"*14 + "1" + "0"*49, "elenco": ["15 - Descrizione di prova"]}}}
        wrapper = {"schema": "PrintStudio.fci/1", "id": machine, "serial": SERIAL, "hardware": hardware,
                   "document": document, "denied": denied}
        name = SERIAL[:4] if hardware else SERIAL
        (self.provider.images[0] / (name + ".fci")).write_bytes(envelope(wrapper))
        return document

    def test_bad_envelope_crc_is_detected(self):
        invalid = json.loads(envelope({"ok": True}))
        invalid["crc32"] = "00000000"
        with self.assertRaisesRegex(LicenseError, "Controllo KeyCBX"):
            decode_envelope(json.dumps(invalid), PASSWORD)

    def test_internet_license_and_offline_binding(self):
        document = self.set_license()
        with patch.object(self.provider, "engine", return_value={"machineId": MACHINE}):
            with patch.object(self.provider, "online", return_value=document):
                active = self.provider.verify()
                self.assertEqual(active.serial, SERIAL)
                self.assertFalse(active.offline)
                self.assertEqual(active.deadline, datetime(2030, 1, 1))
            with patch.object(self.provider, "online", side_effect=TransportUnavailable):
                self.assertTrue(self.provider.verify().offline)
        with patch.object(self.provider, "engine", return_value={"machineId": "{3ac0f54d-2619-4ad9-a10d-323615e56e06}"}):
            with patch.object(self.provider, "online", return_value=document):
                with self.assertRaisesRegex(LicenseError, "altro computer"):
                    self.provider.verify()

    def test_usb_license_needs_the_registered_dongle_and_two_server_checks(self):
        document = self.set_license(hardware=True)
        with patch.object(self.provider, "engine", return_value={"keys": [{"keyId": USB_ID}]}):
            with patch.object(self.provider, "online", return_value=document) as online:
                self.assertTrue(self.provider.verify().hardware)
                self.assertEqual([call.kwargs.get("lookup", False) for call in online.call_args_list], [True, False])
        with patch.object(self.provider, "engine", return_value={"keys": [{"keyId": "FFEE"}]}):
            with self.assertRaisesRegex(LicenseError, "Inserisci la chiave USB"):
                self.provider.verify()

    def test_decoded_denial_prevents_fallback_until_server_allows(self):
        document = self.set_license()
        with patch.object(self.provider, "engine", return_value={"machineId": MACHINE}):
            with patch.object(self.provider, "online", return_value={"ok": False}):
                with self.assertRaises(LicenseError):
                    self.provider.verify()
            with patch.object(self.provider, "online", side_effect=TransportUnavailable):
                with self.assertRaisesRegex(LicenseError, "serve una nuova verifica"):
                    self.provider.verify()
            with patch.object(self.provider, "online", return_value=document):
                self.assertFalse(self.provider.verify().offline)
            with patch.object(self.provider, "online", side_effect=TransportUnavailable):
                self.assertTrue(self.provider.verify().offline)

    def test_registration_saves_encrypted_json_and_reuses_it(self):
        document = self.set_license()
        self.provider.internet = ""
        with patch.object(self.provider, "engine", return_value={"machineId": MACHINE}):
            with patch.object(self.provider, "online", return_value=document) as online:
                url = self.provider.registration_url(SERIAL, "it")
                self.assertIn("reg=y", url)
                self.assertIn("qrcode=y", url)
                self.assertEqual(self.provider.register_internet(envelope(document), SERIAL).serial, SERIAL)
                on_disk = self.provider.registration_file.read_bytes()
                self.assertNotIn(SERIAL.encode(), on_disk)
                self.assertEqual(decode_envelope(on_disk, PASSWORD)["document"], document)
                self.assertEqual(self.provider.verify().serial, SERIAL)
                online.assert_called_once()
                rejected = {**document, "coincidono": False}
                with self.assertRaises(LicenseError):
                    self.provider.register_internet(envelope(rejected), SERIAL)
                self.assertEqual(self.provider.registration_file.read_bytes(), on_disk)


    def test_fresh_internet_install_can_verify_online_without_private_key(self):
        document = self.set_license()
        (self.provider.images[0] / (SERIAL + ".fci")).unlink()
        self.provider.internet = ""
        with patch.object(self.provider, "secret", side_effect=MissingKeyCbx), \
                patch.object(self.provider, "engine", return_value={"machineId": MACHINE}):
            self.assertIn("reg=y", self.provider.registration_url(SERIAL, "it"))
            with patch.object(self.provider, "online", return_value=document) as online:
                self.assertEqual(self.provider.verify(hardware_mode=False, serial=SERIAL).serial, SERIAL)
                online.assert_called_once_with(MACHINE, False, SERIAL, "it", None)
                document["immagine"]["moduli"]["stringa"] = "0" * 64
                with self.assertRaisesRegex(LicenseError, "modulo 15"):
                    self.provider.verify(hardware_mode=False, serial=SERIAL)
            with patch.object(self.provider, "online", side_effect=TransportUnavailable):
                with self.assertRaises(TransportUnavailable):
                    self.provider.verify(hardware_mode=False, serial=SERIAL)
        self.assertFalse(self.provider.registration_file.exists())

    def test_module_requires_number_and_one_based_bit_without_driver_policy(self):
        document = self.set_license()
        with patch.object(self.provider, "engine", return_value={"machineId": MACHINE}):
            with patch.object(self.provider, "online", return_value=document):
                self.assertEqual(self.provider.verify().serial, SERIAL)
                modules = document["immagine"]["moduli"]
                modules["stringa"] = "0"*15 + "1" + "0"*48
                with self.assertRaisesRegex(LicenseError, "modulo 15"):
                    self.provider.verify()
                modules["stringa"] = "0"*14 + "1" + "0"*49
                modules["elenco"] = ["150 - Driver TextJet", "16 - Driver TextJet"]
                with self.assertRaisesRegex(LicenseError, "modulo 15"):
                    self.provider.verify()


    def test_deadline_uses_release_date_for_full_and_current_time_for_term(self):
        document = self.set_license()
        document.update(scadenza="2026-12-03")
        self.assertTrue(validate(document, MACHINE, False, now=datetime(2028, 1, 1)).full)
        document.update(scadenza="2026-12-02")
        with self.assertRaisesRegex(LicenseError, "Supporto scaduto"):
            validate(document, MACHINE, False, now=datetime(2026, 12, 1))
        document.update(tipo="a tempo", scadenza_di="termine", scadenza="2026-12-05")
        self.assertFalse(validate(document, MACHINE, False, now=datetime(2026, 12, 5, 23, 59)).full)
        with self.assertRaisesRegex(LicenseError, "scaduta"):
            validate(document, MACHINE, False, now=datetime(2026, 12, 6))
