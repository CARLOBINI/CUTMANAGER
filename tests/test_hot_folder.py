from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from cutmanager.hot_folder import HotInbox, fingerprint


class HotInboxTests(unittest.TestCase):
    def test_waits_for_stable_input_and_skips_nested_output(self):
        with TemporaryDirectory() as work:
            source = Path(work).resolve()
            output = source / "out"
            jobs = source / "jobs"
            output.mkdir()
            jobs.mkdir()
            original = jobs / "input.png"
            for path in (original, output / "previous.png"):
                Image.new("RGB", (40, 30)).save(path)
            inbox = HotInbox(source, output, subfolders=True)

            inbox.seen, inbox.read, ready, errors = inbox.scan(set())
            self.assertEqual(ready, [])
            self.assertEqual(errors, [])
            self.assertEqual(set(inbox.seen), {original})

            inbox.seen, inbox.read, ready, errors = inbox.scan(set())
            self.assertEqual(errors, [])
            self.assertEqual([path for path, _, _ in ready], [original])
            self.assertEqual(inbox.scan(set())[2], [])

    def test_archive_preserves_relative_path_and_leaves_changed_input(self):
        with TemporaryDirectory() as work:
            base = Path(work).resolve()
            source = base / "in"
            jobs = source / "jobs"
            jobs.mkdir(parents=True)
            sent, changed = jobs / "sent.png", jobs / "changed.png"
            sent.write_bytes(b"sent")
            changed.write_bytes(b"before")
            members = {path: fingerprint(path) for path in (sent, changed)}
            changed.write_bytes(b"new")
            inbox = HotInbox(source, base, subfolders=True)

            errors = inbox.archive(members)

            self.assertEqual(len(errors), 1)
            self.assertIn(changed.name, errors[0])
            self.assertEqual(changed.read_bytes(), b"new")
            self.assertFalse(sent.exists())
            archived, = (base / ".cutmanager-processed").glob("*/jobs/sent.png")
            self.assertEqual(archived.read_bytes(), b"sent")


if __name__ == "__main__":
    unittest.main()
