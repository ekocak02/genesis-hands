"""Contract of the journal-free local file API."""
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from genesis_hands import HandsError, files


class Files(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.target = self.root / "target.txt"
        self.target.write_bytes(b"old")
        self.target.chmod(0o640)
        self.staged = self.root / "staged.txt"
        self.staged.write_bytes(b"new")
        self.staged.chmod(0o600)

    def test_read_identity_and_path_refusals(self):
        info = self.target.stat()
        identity = [info.st_dev, info.st_ino, 3, info.st_mtime_ns, info.st_ctime_ns, 0o640]
        digest = hashlib.sha256(b"old").hexdigest()
        self.assertEqual(files.identity(info), identity)
        self.assertEqual(files.read(self.target), (b"old", identity + [digest]))
        self.assertEqual(files.digest(b"old"), digest)
        self.assertEqual(files.relative("target.txt"), "target.txt")
        self.assertEqual(files.parent_id(self.root, "target.txt"),
                         [self.root.stat().st_dev, self.root.stat().st_ino])
        self.assertTrue(files.exists(self.target))
        self.assertFalse(files.exists(self.root / "missing"))
        with self.assertRaisesRegex(HandsError, "^unsafe_path$"):
            files.relative("../target.txt")
        link = self.root / "link"
        link.symlink_to(self.target)
        with self.assertRaisesRegex(HandsError, "^unsafe_path$"):
            files.read(link)
        link.unlink()
        os.link(self.target, link)
        with self.assertRaisesRegex(HandsError, "^unsafe_path$"):
            files.read(self.target)

    def test_guarded_exchange_and_reverse_keep_original_inodes(self):
        old = files.read(self.target)[1]
        new = files.read(self.staged)[1]
        parent = files.parent_id(self.root, "target.txt")
        files.move(self.staged, self.target, swap=True, left_parent=parent,
                   right_parent=parent, before=new, replacing=old)
        data, current = files.read(self.target)
        prior_data, displaced = files.read(self.staged)
        self.assertEqual((data, prior_data), (b"new", b"old"))
        self.assertTrue(files.same_move(new, current))
        self.assertTrue(files.same_move(old, displaced))
        files.move(self.staged, self.target, swap=True, left_parent=parent,
                   right_parent=parent, before=displaced, replacing=current)
        self.assertEqual(files.read(self.target)[0], b"old")
        self.assertTrue(files.same_move(old, files.read(self.target)[1]))
        self.assertTrue(files.same_move(new, files.read(self.staged)[1]))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["staged.txt", "target.txt"])

    def test_move_refuses_stale_identity_and_occupied_destination(self):
        old = files.read(self.target)[1]
        new = files.read(self.staged)[1]
        with self.assertRaisesRegex(HandsError, "^occupied$"):
            files.move(self.staged, self.target, before=new)
        self.target.write_bytes(b"later")
        with self.assertRaisesRegex(HandsError, "^stale$"):
            files.move(self.staged, self.target, swap=True, before=new, replacing=old)
        self.assertEqual(files.read(self.target)[0], b"later")
        self.assertEqual(files.read(self.staged)[1], new)
        missing = self.root / "missing"
        files.move(self.staged, missing, before=new)
        self.assertFalse(files.exists(self.staged))
        self.assertTrue(files.same_move(new, files.read(missing)[1]))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["missing", "target.txt"])
