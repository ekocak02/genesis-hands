from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from genesis_hands.core import Engine, HandsError


class Render:
    name = "test"
    version = "1"

    def render(self, inputs, params):
        return {"result.txt": inputs["a"].upper()}

    def verify(self, inputs, params, outputs):
        if outputs != {"result.txt": inputs["a"].upper()}:
            raise ValueError("bad result")
        return {"ok": True, "letters": True}


class Core(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "input"
        self.source.write_bytes(b"secret-data")
        self.provider = Render()
        self.request = dict(key="demo", provider="test", target="new", inputs={"a": "input"}, params={})
        self.engine = self.host()

    def host(self, **extra):
        kwargs = dict(providers=[self.provider], allow_new=True, allow_originals=True)
        return Engine(self.root, **(kwargs | extra))

    def test_preview_and_repeat(self):
        p = self.engine.preview(self.request)
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertFalse(p["requires_approval"])
        r = self.engine.apply(json.loads(json.dumps(p)))
        self.assertEqual(r["status"], "completed")
        self.assertTrue(r["verification"]["letters"])
        self.assertEqual((self.root / "new/result.txt").read_bytes(), b"SECRET-DATA")
        self.assertEqual(self.host().apply(p), r)
        self.assertEqual(self.host().status("demo")["status"], "completed")
        with self.assertRaises(HandsError):
            self.engine.apply(self.engine.preview(dict(self.request, target="two")))
        undo = self.engine.preview_undo("demo")
        self.engine.apply(undo, confirm=undo["approval"])
        self.assertFalse((self.root / "new").exists())
        self.assertEqual(self.engine.status("demo")["status"], "undone")
        with self.assertRaises(HandsError):
            self.engine.apply(p)

    def test_preview_checks_provider_inputs_before_recording_intent(self):
        calls = []

        def preflight(inputs, params):
            calls.append((dict(inputs), dict(params)))
            inputs.clear()
            params.clear()
            if len(calls) > 1:
                raise HandsError("policy_changed")

        self.provider.preflight = preflight
        self.provider.render = lambda *_: self.fail("unexpected render")
        plan = self.engine.preview(dict(self.request, params={"option": 1}))
        self.assertEqual(calls, [({"a": b"secret-data"}, {"option": 1})])
        self.assertEqual(plan["request"]["params"], {"option": 1})
        with self.assertRaisesRegex(HandsError, "policy_changed"):
            self.engine.apply(plan)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_authority(self):
        for extra in ({"allow_new": True}, {"confirm": "ok"}):
            with self.assertRaises(ValueError):
                self.engine.preview(self.request | extra)
        plan = self.engine.preview(self.request)
        for host in (Engine(self.root), self.host(permission_version="2")):
            with self.assertRaises(HandsError):
                host.apply(plan)
        self.provider.version = "2"
        with self.assertRaises(HandsError):
            self.engine.apply(plan)
        self.assertFalse((self.root / "new").exists())

    def test_aba_and_copy(self):
        for new_file in (False, True):
            plan = self.engine.preview(self.request)
            if new_file:
                self.source.rename(self.root / "old")
            else:
                self.source.write_bytes(b"changed")
            self.source.write_bytes(b"secret-data")
            with self.assertRaises(HandsError):
                self.engine.apply(plan)

    def test_hostile_paths(self):
        (self.root / "alias").symlink_to(self.root)
        for path in ("../no", "/no", "x/../no", ".hands/a", "alias/no", "a\\b", "", "input"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.engine.preview(dict(self.request, target=path))
        self.provider.render = lambda *_: {"../bad": b"bad"}
        with self.assertRaises(ValueError):
            self.engine.apply(self.engine.preview(self.request))
        self.assertFalse((self.root / "bad").exists())

    def test_verify_and_collision(self):
        p = self.engine.preview(self.request)
        (self.root / "new").mkdir()
        with self.assertRaises(HandsError):
            self.engine.apply(p)
        self.provider.verify = lambda *_: (_ for _ in ()).throw(ValueError("invalid"))
        with self.assertRaises(ValueError):
            self.engine.apply(self.engine.preview(dict(self.request, target="out", key="other")))
        self.assertFalse((self.root / "out").exists())

    def test_file_operations(self):
        req = {"key": "create", "operations": [
            {"op": "write", "path": "a", "text": "first"},
            {"op": "copy", "path": "input", "to": "b"}]}
        self.engine.apply(self.engine.preview(req))
        req = {"key": "move", "operations": [
            {"op": "rename", "path": "a", "to": "renamed"},
            {"op": "archive", "path": "b", "to": "stored"}]}
        p = self.engine.preview(req)
        self.assertTrue(p["requires_approval"])
        for bad in (None, "incorrect"):
            with self.assertRaises(HandsError):
                self.engine.apply(p, confirm=bad)
        self.engine.apply(p, confirm=p["approval"])
        self.assertEqual((self.root / "renamed").read_text(), "first")
        self.assertFalse((self.root / "b").exists())
        u = self.engine.preview_undo("move")
        self.engine.apply(u, confirm=u["approval"])
        self.assertTrue((self.root / "b").exists())
        self.assertEqual((self.root / "a").read_text(), "first")

    def test_quota_and_partial_undo(self):
        (self.root / "other").write_text("second")
        req = {"key": "write", "operations": [
            {"op": "write", "path": name, "text": "changed"} for name in ("input", "other")]}
        small = self.host(quota_bytes=2)
        with self.assertRaisesRegex(HandsError, "archive"):
            p = small.preview(req)
            small.apply(p, confirm=p["approval"])
        self.assertEqual(self.source.read_text(), "secret-data")
        p = self.engine.preview(req)
        self.engine.apply(p, confirm=p["approval"])
        self.source.write_text("user")
        u = self.engine.preview_undo("write")
        r = self.engine.apply(u, confirm=u["approval"])
        self.assertEqual(r["changes"], dict(requested=2, applied=1, unchanged=0, failed=1))
        self.assertEqual(r["status"], "partial")
        replay = self.host().apply(u, confirm=u["approval"])
        self.assertEqual(replay["status"], "partial")
        self.assertEqual(replay["verification"], {"historical": True, "read_after_write": False})
        self.assertEqual(self.source.read_text(), "user")
        self.assertEqual((self.root / "other").read_text(), "second")
        for db in (self.root / ".hands").glob("*.db*"):
            self.assertNotIn(b"secret-data", db.read_bytes())

    def test_replayed_undo_reports_history_and_preserves_recreated_path(self):
        for request in (self.request, {"key": "plain", "operations": [
                {"op": "write", "path": "plain.txt", "text": "original"}]}):
            with self.subTest(key=request["key"]):
                self.engine.apply(self.engine.preview(request))
                undo = self.engine.preview_undo(request["key"])
                first = self.engine.apply(undo, confirm=undo["approval"])
                self.assertEqual(first["verification"], {"read_after_write": True})
                path = self.root / request.get("target", "plain.txt")
                self.assertFalse(path.exists())
                path.write_text("new user data")
                replay = self.host().apply(undo, confirm=undo["approval"])
                self.assertEqual(path.read_text(), "new user data")
                self.assertEqual(replay["status"], "undone")
                self.assertEqual(replay["verification"], {"historical": True, "read_after_write": False})

    def test_edited_after_undo_plan(self):
        self.engine.apply(self.engine.preview(self.request))
        u = self.engine.preview_undo("demo")
        target = self.root / "new/result.txt"
        target.write_text("user")
        with self.assertRaises(HandsError):
            self.engine.apply(u, confirm=u["approval"])
        self.assertEqual(target.read_text(), "user")

    def test_move_or_substitute_after_crash(self):
        for copy in (True, False):
            key = "c" + str(copy)
            p = self.engine.preview(dict(self.request, target=key, key=key))
            pid = os.fork()
            if not pid:
                with patch("genesis_hands.core._engine._point", lambda tag: os._exit(73) if tag == "published" else None):
                    self.engine.apply(p)
                os._exit(1)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 73)
            dest = self.root / key
            moved = self.root / ("m" + key)
            dest.rename(moved)
            if copy:
                shutil.copytree(moved, dest)
            with self.assertRaises(HandsError):
                self.host().apply(p)
            self.assertEqual(dest.exists(), copy)

    def test_inconclusive_verdicts_are_not_success(self):
        for i, value in enumerate(({}, {"status": "unknown"}, {"status": "partial"},
                                   {"status": "uncertain"}, {"ok": False}, {"verified": False},
                                   {"ok": True, "status": "partial"}, {"ok": 1}, {"error": "oops"})):
            self.provider.verify = lambda *args: value
            name = f"bad-{i}"
            plan = self.engine.preview(dict(self.request, target=name, key=name))
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.engine.apply(plan)
                self.assertFalse((self.root / name).exists())

    def test_recover_stages_and_no_resend(self):
        for tag in ("intent", "ready", "renamed", "published", "completed"):
            p = self.engine.preview(dict(self.request, target=tag, key=tag))
            self.crash(tag, p)
            if tag == "renamed":
                self.assertEqual(self.host().status(tag)["status"], "review")
            self.provider.render = lambda *_: self.fail("second render")
            if tag == "intent":
                with self.assertRaises(HandsError):
                    self.host().apply(p)
                self.assertFalse((self.root / tag).exists())
            else:
                r = self.host().apply(p)
                self.assertEqual(r["status"], "completed")
                self.assertEqual((self.root / tag / "result.txt").read_bytes(), b"SECRET-DATA")
            del self.provider.render

    def crash(self, tag, plan):
        pid = os.fork()
        if not pid:
            try:
                with patch("genesis_hands.core._engine._point",
                           lambda point: os._exit(73) if point == tag else None):
                    self.engine.apply(plan, confirm=plan["approval"])
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 73)

    def test_partial_write_and_undo_crash(self):
        files = [self.root / f"file-{i}" for i in range(3)]
        for f in files:
            f.write_text("previous")
        p = self.engine.preview({"key": "w", "operations": [
            {"op": "write", "path": f.name, "text": "next"} for f in files]})
        self.crash("file_published", p)
        self.assertEqual([f.read_text() for f in files], ["next", "previous", "previous"])
        r = self.host().apply(p, confirm=p["approval"])
        self.assertEqual(r["changes"]["applied"], 3)
        undo = self.host().preview_undo("w")
        self.crash("file_restored", undo)
        self.assertEqual([f.read_text() for f in files], ["previous", "next", "next"])
        self.host().apply(undo, confirm=undo["approval"])
        self.assertTrue(all(f.read_text() == "previous" for f in files))

    def test_racing_writers_one_render(self):
        log = self.root / "effects"
        def effect(inputs, params):
            with log.open("ab") as f:
                f.write(b"+")
            return Render().render(inputs, params)
        self.provider.render = effect
        p = self.engine.preview(self.request)
        children = []
        r, w = os.pipe()
        for _ in range(4):
            pid = os.fork()
            if not pid:
                try:
                    os.read(r, 1)
                    result = self.engine.apply(p)
                    os._exit(0 if result["status"] == "completed" else 2)
                finally:
                    os._exit(1)
            children.append(pid)
        os.write(w, b"++++")
        os.close(r)
        os.close(w)
        self.assertEqual([os.waitpid(pid, 0)[1] for pid in children], [0]*4)
        self.assertEqual(log.read_bytes(), b"+")

    def test_space_error_while_staging(self):
        import errno
        p = self.engine.preview({"key": "w", "operations": [
            {"op": "write", "path": "input", "text": "new"}]})
        with patch("genesis_hands.core._files.save", side_effect=OSError(errno.ENOSPC, "no space")):
            with self.assertRaises(HandsError) as error:
                self.engine.apply(p, confirm=p["approval"])
        self.assertEqual(error.exception.code, "storage_full")
        self.assertEqual(self.source.read_bytes(), b"secret-data")

    def test_measurements_without_positive_verdict_are_rejected(self):
        for i, answer in enumerate(({"count": 0}, {"wrong": True}, {"passed": True},
                                    {"verified": True, "ok": False}, {"status": "completed"})):
            self.provider.verify = lambda *_: answer
            key = f"metric-{i}"
            plan = self.engine.preview(dict(self.request, key=key, target=key))
            with self.subTest(answer=answer), self.assertRaises(HandsError):
                self.engine.apply(plan)

    def test_contradictory_verdicts_block_direct_and_workflow_delivery(self):
        from genesis_hands.workshop import Catalog, Tool, WorkshopError, build_workflow

        artifact = b"synthetic provider"
        tool = Tool(capability="render", provider="test", version="1",
                    artifact_sha256=sha256(artifact).hexdigest(), state="reviewed",
                    targets=(".txt",), effects=("create",), recovery="reversible")
        catalog = Catalog([tool])
        direct = catalog.activate(tool.key, self.provider, artifact=artifact, grants={tool.pin})
        workflow = build_workflow({
            "name": "composed", "inputs": ["a"],
            "steps": [{"id": "first", "provider": "test", "capability": "render",
                       "inputs": {"a": "input/a"}, "params": {}}],
            "outputs": {"result.txt": "first/result.txt"},
        }, catalog)
        engine = self.host(providers=[direct, workflow])
        for i, conflict in enumerate(({"failed": 1, "partial": True}, {"partial": True}, {"unknown": 1},
                                      {"errors": ["failed"]}, {"success": False}, {"status": "completed"})):
            self.provider.verify = lambda *_: {"ok": True, **conflict}
            for provider, error, code in ((direct, HandsError, "verify_failed"),
                                          (workflow, WorkshopError, "workflow_verification")):
                with self.subTest(provider=provider.name, conflict=conflict):
                    key = f"{provider.name}-{i}"
                    plan = engine.preview(dict(self.request, key=key, target=key, provider=provider.name))
                    with self.assertRaises(error) as refused:
                        engine.apply(plan)
                    self.assertEqual(refused.exception.code, code)
                    self.assertFalse((self.root / key).exists())

    def test_unchanged_key_with_changed_input_does_not_publish(self):
        plan = self.engine.preview(self.request)
        def render(inputs, params):
            self.source.write_text("drift")
            return Render().render(inputs, params)
        self.provider.render = render
        with self.assertRaises(HandsError):
            self.engine.apply(plan)
        self.assertFalse((self.root / "new").exists())

    def test_no_second_copy_after_failed_bundle_verification(self):
        def verify(inputs, params, outputs):
            return {"ok": not (self.root / "new").exists()}
        self.provider.verify = verify
        plan = self.engine.preview(self.request)
        with self.assertRaises(HandsError):
            self.engine.apply(plan)
        identity = (self.root / "new").stat().st_ino
        self.assertNotEqual(self.engine.status("demo")["status"], "completed")
        self.provider.render = lambda *_: self.fail("unexpected resend")
        del self.provider.verify
        self.engine.apply(plan)
        self.assertEqual(identity, (self.root / "new").stat().st_ino)

    def test_replaced_parent_cannot_redirect_publish(self):
        from genesis_hands.core import _engine
        folder = self.root / "out"
        folder.mkdir()
        plan = self.engine.preview(dict(self.request, target="out/x"))
        publish = _engine.move
        def raced(source, dest, **kwargs):
            folder.rename(self.root / "previous")
            folder.mkdir()
            return publish(source, dest, **kwargs)
        with patch.object(_engine, "move", raced):
            with self.assertRaises(HandsError):
                self.engine.apply(plan)
        self.assertFalse((folder / "x").exists())

    def test_preserve_edit_at_exchange_boundary(self):
        from genesis_hands.core import _files
        p = self.engine.preview({"key": "write", "operations": [
            {"op": "write", "path": "input", "text": "requested"}]})
        move = _files.move
        def raced(source, dest, **kwargs):
            self.source.write_text("last-second")
            return move(source, dest, **kwargs)
        with patch.object(_files, "move", raced):
            with self.assertRaises(HandsError):
                self.engine.apply(p, confirm=p["approval"])
        self.assertEqual(self.source.read_text(), "last-second")

    def test_new_files_and_authority_do_not_interchange(self):
        e = Engine(self.root, providers=[self.provider], allow_new=True)
        with self.assertRaises(HandsError):
            e.preview({"key": "write", "operations": [
                {"op": "write", "path": "input", "text": "replacement"}]})
        p = e.preview(self.request)
        self.assertEqual(e.apply(p)["status"], "completed")
        with self.assertRaises(HandsError):
            e.preview_undo("demo")
        self.assertEqual(self.source.read_bytes(), b"secret-data")

    def test_failed_delivery_is_visible_but_not_accepted(self):
        attempts = []
        def verify(*args):
            attempts.append("verify")
            if len(attempts) == 3:
                raise ValueError("do not log this content")
            return {"ok": len(attempts) != 2}
        self.provider.verify = verify
        plan = self.engine.preview(self.request)
        target = self.root / "new"
        with self.assertRaises(HandsError) as error:
            self.engine.apply(plan)
        self.assertEqual(error.exception.code, "verify_failed")
        first = target.stat().st_ino
        self.provider.render = lambda *_: self.fail("second render")
        for i in range(2):
            if i:
                with self.assertRaisesRegex(HandsError, "verify_failed"):
                    self.host().apply(plan)
            status = self.host().status("demo")
            self.assertEqual(status["status"], "verification_failed")
            self.assertFalse(status["delivery_allowed"])
            self.assertNotIn("do not log", json.dumps(status))
            self.assertTrue((target / "result.txt").is_file())
            with self.assertRaises(HandsError):
                self.host().preview_undo("demo")
        self.assertEqual(self.host().apply(plan)["status"], "completed")
        self.assertEqual(self.host().status("demo")["status"], "completed")
        self.assertEqual(len(attempts), 4)
        self.assertEqual(first, target.stat().st_ino)

    def test_failed_verification_keeps_later_edits_and_missing_packages(self):
        for missing in (False, True):
            name = "bundle" + str(missing)
            target = self.root / name
            self.provider.verify = lambda *_: {"ok": not target.exists()}
            p = self.engine.preview(dict(self.request, key=name, target=name))
            with self.assertRaises(HandsError):
                self.engine.apply(p)
            self.assertEqual(self.engine.status(name)["status"], "verification_failed")
            (target / "result.txt").write_text("later")
            preserved = target
            if missing:
                preserved = self.root / "moved"
                target.rename(preserved)
            with patch.object(self.provider, "render", side_effect=AssertionError("second render")):
                with self.assertRaises(HandsError):
                    self.host().apply(p)
            self.assertEqual(target.exists(), not missing)
            self.assertEqual((preserved / "result.txt").read_text(), "later")
            self.assertFalse(self.host().status(name)["delivery_allowed"])

    def test_interrupted_verification_requires_review(self):
        p = self.engine.preview(self.request)
        self.crash("published", p)
        self.assertEqual(self.host().status("demo")["status"], "review")
        self.assertFalse(self.host().status("demo")["delivery_allowed"])
        self.provider.render = lambda *_: self.fail("no second effect")
        self.assertEqual(self.host().apply(p)["status"], "completed")
