from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cutmanager import updates


class UpdateTests(unittest.TestCase):
    def manifest(self, version):
        return BytesIO(json.dumps({"schema": 1, "version": version, "sha256": "a" * 64}).encode())

    def test_only_a_strictly_newer_version_is_offered(self):
        for offered, expected in (("0.1.7", None), ("0.1.6", None), ("0.1.10", "0.1.10")):
            with patch.object(updates, "VERSION", "0.1.7"), patch.object(updates, "request", return_value=self.manifest(offered)):
                result = updates.check_update()
                self.assertEqual(result.version if result else None, expected)
        with patch.object(updates, "request", return_value=self.manifest("../other")):
            with self.assertRaises(ValueError):
                updates.check_update()

    def test_download_checks_digest_before_signature_and_removes_invalid_file(self):
        payload = b"setup contents"
        with TemporaryDirectory() as work:
            folder = Path(work) / "download"
            folder.mkdir()
            with (patch.object(updates, "mkdtemp", return_value=folder),
                  patch.object(updates, "request", return_value=BytesIO(payload)),
                  patch.object(updates, "verify_setup") as verify):
                with self.assertRaises(ValueError):
                    updates.download_update(updates.Update("0.1.8", "a" * 64))
                verify.assert_not_called()
                self.assertFalse(folder.exists())

            folder.mkdir()
            with (patch.object(updates, "mkdtemp", return_value=folder),
                  patch.object(updates, "request", return_value=BytesIO(payload)),
                  patch.object(updates, "verify_setup") as verify):
                path = updates.download_update(updates.Update("0.1.8", sha256(payload).hexdigest()))
                verify.assert_called_once_with(path)
                self.assertEqual(path.read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
