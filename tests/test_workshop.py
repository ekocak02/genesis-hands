from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from genesis_hands.workshop import Catalog, Tool, WorkshopError, build_workflow, discover_entry_points
from genesis_hands.workshop import test_candidate as run_candidate


class Copy:
    name = "copy-example"
    version = "1"

    def render(self, inputs, params):
        if set(inputs) != {"source"} or params:
            raise ValueError("Invalid copy input")
        return {"output": inputs["source"]}

    def verify(self, inputs, params, outputs):
        if outputs != self.render(inputs, params):
            raise ValueError("Content differs")
        return {"ok": True}


ARTIFACT = b"synthetic copy provider"
TOOL = Tool(capability="file.copy", provider=Copy.name, version=Copy.version,
            artifact_sha256=sha256(ARTIFACT).hexdigest(), state="reviewed",
            targets=(".txt",), effects=("create",), recovery="reversible")


def copied(catalog):
    return catalog.activate(TOOL.key, Copy(), artifact=ARTIFACT, grants={TOOL.pin})


class WorkshopTests(unittest.TestCase):
    def test_entry_point_discovery_does_not_load_declared_module(self):
        with TemporaryDirectory() as root:
            root = Path(root).resolve()
            package = root / "candidate_fixture-1.dist-info"
            package.mkdir()
            (package / "METADATA").write_text("Name: candidate-fixture\nVersion: 1\n")
            (package / "entry_points.txt").write_text("[genesis_hands.providers]\ncopy = never_import:Provider\n")
            (root / "never_import.py").write_text("raise RuntimeError('Discovered provider was imported')\n")
            rows = discover_entry_points([root])
            self.assertEqual([(row["target"], row["state"]) for row in rows], [("never_import:Provider", "draft")])
            self.assertNotIn("never_import", sys.modules)

    def test_metadata_candidates_do_not_become_active_or_choose_provider(self):
        catalog = Catalog([TOOL])
        self.assertEqual(catalog.discover("file.copy")["status"], "candidate")
        with self.assertRaises(WorkshopError):
            catalog.select("file.copy")
        with self.assertRaises(WorkshopError):
            catalog.activate(TOOL.key, Copy(), artifact=ARTIFACT, grants=set())
        with self.assertRaises(WorkshopError):
            catalog.activate(TOOL.key, Copy(), artifact=b"changed", grants={TOOL.pin})
        bound = copied(catalog)
        self.assertIs(catalog.select("file.copy"), bound)
        self.assertEqual(bound.name, Copy.name)
        self.assertNotEqual(bound.version, Copy.version)
        self.assertEqual(catalog.discover("file.unknown")["status"], "unavailable")

    def test_provider_version_or_artifact_change_changes_engine_identity(self):
        first = copied(Catalog([TOOL]))
        changed = replace(TOOL, artifact_sha256=sha256(b"new copy").hexdigest())
        second = Catalog([changed]).activate(changed.key, Copy(), artifact=b"new copy", grants={changed.pin})
        self.assertNotEqual(first.version, second.version)

    def test_untrusted_manifest_never_has_active_state(self):
        with self.assertRaises(WorkshopError):
            Catalog([replace(TOOL, state="active")])

    def test_workflow_runs_two_pinned_steps_and_rejects_altered_outputs(self):
        catalog = Catalog([TOOL])
        copied(catalog)
        definition = {
            "name": "two-copies", "inputs": ["original"],
            "steps": [
                {"id": "first", "capability": "file.copy", "provider": Copy.name,
                 "inputs": {"source": "input/original"}, "params": {}},
                {"id": "second", "capability": "file.copy", "provider": Copy.name,
                 "inputs": {"source": "first/output"}, "params": {}},
            ],
            "outputs": {"copy.txt": "second/output"},
        }
        workflow = build_workflow(definition, catalog)
        raw = {"original": b"safe"}
        self.assertEqual(workflow.render(raw, {}), {"copy.txt": b"safe"})
        self.assertEqual(workflow.verify(raw, {}, {"copy.txt": b"safe"})["verified_steps"], 2)
        with self.assertRaises(ValueError):
            workflow.verify(raw, {}, {"copy.txt": b"tampered"})
        definition["steps"][0]["inputs"]["source"] = "second/output"
        with self.assertRaises(WorkshopError):
            build_workflow(definition, catalog)

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bwrap"), "Bubblewrap is optional")
    def test_candidate_code_is_only_started_in_networkless_synthetic_worker(self):
        with TemporaryDirectory() as root:
            candidate = Path(root) / "candidate.py"
            host_network = str(Path("/proc/self/ns/net").readlink())
            candidate.write_text(
                "from pathlib import Path\n"
                "assert not Path('/home').exists()\n"
                f"assert str(Path('/proc/self/ns/net').readlink()) != {host_network!r}\n"
                "name, version = 'candidate-copy', '1'\n"
                "def render(inputs, params): return {'out': inputs['in']}\n"
                "def verify(inputs, params, outputs):\n"
                "    if outputs != render(inputs, params): raise ValueError('wrong')\n"
                "    return {'verified': True}\n",
                encoding="utf-8")
            fixtures = [{"inputs": {"in": b"sample"}, "params": {}, "expected": {"out": b"sample"}}]
            report = run_candidate(candidate, fixtures, allow=True)
            self.assertEqual((report["status"], report["cases"]), ("tested", 1))
            self.assertEqual(report["artifact_sha256"], sha256(candidate.read_bytes()).hexdigest())
            self.assertNotIn("sample", json.dumps(report))
            with self.assertRaises(WorkshopError):
                run_candidate(candidate, fixtures, allow=False)
            with self.assertRaises(WorkshopError):
                run_candidate(candidate, [{"inputs": {"in": b"sample"}, "params": {},
                                           "expected": {"out": b"mismatch"}}], allow=True)

    def test_cli_never_accepts_request_approval_fields(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "genesis_hands", "catalog"],
            input='{"confirm":"pretend"}', text=True, capture_output=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        response = json.loads(result.stdout)
        self.assertEqual(response["error"]["code"], "invalid_request")
        self.assertNotIn("pretend", result.stdout)

    def test_cli_original_write_requires_host_confirmation_even_with_a_valid_plan(self):
        with TemporaryDirectory() as root:
            root = Path(root).resolve()
            original, policy = root / "price.txt", root / "host.json"
            original.write_text("24")
            policy.write_text(json.dumps({"root": str(root), "allow_originals": True}))

            def invoke(command, request, *flags):
                run = subprocess.run(
                    [sys.executable, "-B", "-m", "genesis_hands", command, "--host-config", str(policy), *flags],
                    input=json.dumps(request), text=True, capture_output=True, check=False, timeout=10)
                return run.returncode, json.loads(run.stdout)

            code, plan = invoke("preview", {"key": "change", "operations": [
                {"op": "write", "path": "price.txt", "text": "21"}]})
            self.assertEqual(code, 0, plan)
            self.assertEqual(original.read_text(), "24")
            self.assertTrue(plan["requires_approval"])
            for attempt in (plan, plan | {"confirm": plan["approval"]}):
                code, result = invoke("apply", attempt)
                self.assertNotEqual(code, 0, result)
                self.assertEqual(original.read_text(), "24")
            code, result = invoke("apply", plan, "--confirm", plan["approval"])
            self.assertEqual((code, result.get("status")), (0, "completed"), result)
            self.assertEqual(original.read_text(), "21")

    def test_engine_rechecks_workflow_revision_on_second_use(self):
        from genesis_hands import Engine, HandsError

        with TemporaryDirectory() as root:
            root = Path(root).resolve()
            (root / "source.txt").write_bytes(b"synthetic")
            catalog = Catalog([TOOL])
            copied(catalog)
            definition = {"name": "copy-steps", "inputs": ["original"], "steps": [
                {"id": "one", "provider": Copy.name, "capability": TOOL.capability,
                 "inputs": {"source": "input/original"}, "params": {}},
            ], "outputs": {"copy.txt": "one/output"}}
            workflow = build_workflow(definition, catalog)
            engine = Engine(root, providers=[workflow], allow_new=True)
            request = {"key": "first", "provider": workflow.name, "inputs": {"original": "source.txt"},
                       "params": {}, "target": "first-bundle"}
            self.assertEqual(engine.apply(engine.preview(request))["status"], "completed")
            self.assertEqual((root / "first-bundle/copy.txt").read_bytes(), b"synthetic")
            request |= {"key": "second", "target": "second-bundle"}
            plan = engine.preview(request)
            revised = build_workflow(definition | {"outputs": {"another.txt": "one/output"}}, catalog)
            new_engine = Engine(root, providers=[revised], allow_new=True)
            with self.assertRaises(HandsError):
                new_engine.apply(plan)
            self.assertFalse((root / "second-bundle").exists())


if __name__ == "__main__":
    unittest.main()
