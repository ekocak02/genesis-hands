import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from genesis_hands.core import Engine, HandsError
from genesis_hands.organize import Organizer


class Organization(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "incoming"
        self.folder.mkdir()
        self.host = Engine(self.root, allow_originals=True)
        self.organizer = Organizer(self.host)

    def test_collision_and_duplicates(self):
        for name in ("Meeting.txt", "Other file.txt", "A B.PNG", "A_B.png", ".hidden"):
            (self.folder / name).write_bytes(b"unchanged")
        (self.folder / "link").symlink_to("Meeting.txt")
        p = self.organizer.preview("incoming", key="sort")
        self.assertEqual(p["discovered"], 4)
        self.assertEqual(len(p["duplicates"]), 1)
        self.assertEqual(len(p["duplicates"][0]["paths"]), 4)
        self.assertEqual(len(p["moves"]), 2)
        self.assertEqual(sum(r["reason"] == "collision" for r in p["skipped"]), 2)
        self.assertFalse((self.root / ".hands").exists())
        with self.assertRaises(HandsError):
            self.organizer.apply(p)
        r = self.organizer.apply(p, confirm=p["approval"])
        self.assertEqual(r["changes"]["applied"], 2)
        self.assertTrue((self.folder / "documents--meeting.txt").exists())
        self.assertTrue((self.folder / "documents--other-file.txt").exists())
        self.assertTrue((self.folder / "A B.PNG").exists())
        self.assertEqual(self.organizer.apply(p, confirm=p["approval"]), r)
        self.assertFalse(self.organizer.preview("incoming", key="again")["moves"])

    def test_existing_and_late_collision(self):
        (self.folder / "A.txt").write_text("1")
        (self.folder / "documents--a.txt").write_text("keep")
        source = self.folder / "Budget.xlsx"
        source.write_bytes(b"fixture")
        p = self.organizer.preview("incoming", key="late")
        self.assertEqual(len(p["moves"]), 1)
        target = self.root / p["moves"][0]["to"]
        target.write_text("do not replace")
        with self.assertRaises(HandsError):
            self.organizer.apply(p, confirm=p["approval"])
        self.assertEqual(target.read_text(), "do not replace")
        self.assertEqual(source.read_bytes(), b"fixture")
        self.assertEqual((self.folder / "documents--a.txt").read_text(), "keep")

    def test_categorize_existing_directories_and_undo(self):
        (self.folder / "images").mkdir()
        (self.folder / "Summer 2026.JPG").write_bytes(b"summer")
        (self.folder / "Document.docx").write_bytes(b"doc")
        p = self.organizer.preview("incoming", by_type=True, key="type")
        self.assertEqual(len(p["moves"]), 1)
        self.organizer.apply(p, confirm=p["approval"])
        self.assertEqual((self.folder/"images/summer-2026.jpg").read_bytes(), b"summer")
        self.assertTrue((self.folder/"Document.docx").exists())
        u = self.host.preview_undo("type")
        self.host.apply(u, confirm=u["approval"])
        self.assertTrue((self.folder / "Summer 2026.JPG").exists())

    def test_changed_and_unlisted_files(self):
        src = self.folder / "Notes.txt"
        src.write_text("note")
        for i in range(2):
            p = self.organizer.preview("incoming", key=f"list-{i}")
            if i:
                (self.folder/"new.txt").write_text("new")
            else:
                src.write_text("user edit")
            with self.assertRaises(HandsError):
                self.organizer.apply(p, confirm=p["approval"])
            self.assertEqual(src.read_text(), "user edit")

    def test_cli(self):
        (self.folder / "File.txt").write_text("data")
        cmd = [sys.executable, "-B", "-m", "genesis_hands.organize"]
        def call(*args, data=""):
            return subprocess.run(cmd + list(args) + ["--root", str(self.root)],
                                  input=data, capture_output=True, text=True)
        preview = call("preview", "--folder", "incoming", "--key", "cli")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        p = json.loads(preview.stdout)
        self.assertNotEqual(call("apply", data=preview.stdout).returncode, 0)
        result = call("apply", "--confirm", p["approval"], data=preview.stdout)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "completed")
        self.assertEqual((self.folder / "documents--file.txt").read_text(), "data")
