from dataclasses import replace
from hashlib import sha256
import json
from importlib.util import find_spec
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from genesis_hands.workshop import Catalog, Tool, WorkshopError, build_workflow, discover_entry_points
from genesis_hands.workshop import test_candidate as run_candidate
from genesis_hands.__main__ import _run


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
    def test_missing_document_extra_is_reported_before_office_intent(self):
        from genesis_hands.office import offer_fixture

        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            inputs, params = offer_fixture()
            for name, body in inputs.items():
                (root / name).write_bytes(body)
            request = {"key": "quote", "provider": "office.offer", "target": "offer",
                       "inputs": {name: name for name in inputs}, "params": params}
            options = {"approved_unit_prices": {"probe": "21.75", "setup": "102.50"}, "approved_currency": "TRY"}
            config = root / "host.json"
            workflow = {"name": "quote-flow", "inputs": ["quote-data.json"], "steps": [
                {"id": "create", "capability": "document.offer", "provider": "office.offer",
                 "inputs": {"quote-data.json": "input/quote-data.json"}, "params": params}],
                "outputs": {"copy.pdf": "create/teklif.pdf"}}
            config.write_text(json.dumps({"root": str(root), "allow_new": True, "providers": ["office.offer"],
                                          "provider_options": {"office.offer": options}, "workflows": [workflow]}))
            for provider in ("office.offer", "quote-flow"):
                with self.subTest(provider=provider):
                    payload = request if provider == "office.offer" else request | {"provider": provider, "params": {}}
                    result = subprocess.run(
                        [sys.executable, "-BS", "-m", "genesis_hands", "preview", "--host-config", str(config)],
                        input=json.dumps(payload), text=True, capture_output=True, check=False, timeout=10,
                        cwd=Path(__file__).resolve().parents[1], env={"PYTHONPATH": ""})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(json.loads(result.stdout)["error"]["code"], "provider_unavailable")
                    self.assertFalse((root / ".hands").exists())
                    self.assertFalse((root / "offer").exists())

    def test_cli_requires_host_price_authority_for_both_office_providers(self):
        from genesis_hands.office import fixture, offer_fixture

        with TemporaryDirectory() as root:
            root = Path(root).resolve()
            workspace = root / "workspace"
            workspace.mkdir()
            policy = root / "host.json"
            cases = (
                ("workbench.office", fixture, {"approved_unit_price_usd": 21}),
                ("workbench.office", fixture, {"approved_unit_price_usd": "25.72"}),
                ("office.offer", offer_fixture, {"approved_currency": "TRY", "approved_unit_prices": {"probe": "21.75", "setup": "102.50"}}),
            )
            for provider, make_fixture, approval in cases:
                with self.subTest(provider=provider):
                    inputs, params = make_fixture()
                    if provider == "workbench.office":
                        params.update(approval)
                    for name, body in inputs.items():
                        (workspace / name).write_bytes(body)
                    request = {"key": "price", "provider": provider, "target": "offer",
                               "inputs": {name: name for name in inputs}, "params": params}
                    host = {"root": str(workspace), "providers": [provider], "allow_new": True}

                    def call(command, payload):
                        result = subprocess.run(
                            [sys.executable, "-B", "-m", "genesis_hands", command, "--host-config", str(policy)],
                            input=json.dumps(payload), text=True, capture_output=True, check=False, timeout=10)
                        return result.returncode, json.loads(result.stdout)

                    policy.write_text(json.dumps(host))
                    status, denied = call("preview", request)
                    self.assertNotEqual(status, 0, denied)
                    self.assertEqual(denied["error"]["code"], "price_approval_required")
                    policy.write_text(json.dumps(host | {"provider_options": {provider: approval}}))
                    status, preview = call("preview", request)
                    if provider == "office.offer" and not all(find_spec(name) for name in ("docx", "reportlab")):
                        self.assertEqual(preview["error"]["code"], "provider_unavailable")
                        continue
                    self.assertEqual(status, 0, preview)
                    if provider == "office.offer":
                        offline = subprocess.run(
                            [sys.executable, "-BS", "-m", "genesis_hands", "apply", "--host-config", str(policy)],
                            input=json.dumps(preview), text=True, capture_output=True, check=False, timeout=10,
                            cwd=Path(__file__).resolve().parents[1], env={"PYTHONPATH": ""})
                        self.assertEqual(json.loads(offline.stdout)["error"]["code"], "provider_unavailable")
                        self.assertFalse((workspace / ".hands").exists())
                        missing = {"approved_unit_prices": approval["approved_unit_prices"]}
                        policy.write_text(json.dumps(host | {"provider_options": {provider: missing}}))
                        self.assertEqual(call("preview", request)[1]["error"]["code"], "price_approval_required")
                        changed = approval | {"approved_currency": "USD"}
                        policy.write_text(json.dumps(host | {"provider_options": {provider: changed}}))
                        self.assertNotEqual(call("preview", request)[0], 0)
                        self.assertNotEqual(call("apply", preview)[0], 0)
                        self.assertFalse((workspace / ".hands").exists())
                    policy.write_text(json.dumps(host))
                    status, denied = call("apply", preview)
                    self.assertNotEqual(status, 0, denied)
                    self.assertEqual(denied["error"]["code"], "price_approval_required")
                    self.assertFalse((workspace / "offer").exists())

    def test_cli_loads_only_the_requested_provider_or_all_steps_of_the_requested_workflow(self):
        from importlib import import_module

        with TemporaryDirectory() as root:
            root = Path(root).resolve()
            (root / "clip.wav").write_bytes(b"synthetic")
            policy = {"root": str(root), "allow_new": True, "providers": ["workshop-copy", "pyav-wav-16k"],
                      "workflows": [
                          {"name": "audio-bundle", "inputs": ["source"], "steps": [
                              {"id": "copy", "provider": "workshop-copy", "capability": "file.copy",
                               "inputs": {"source": "input/source"}, "params": {}},
                              {"id": "convert", "provider": "pyav-wav-16k", "capability": "media.wav",
                               "inputs": {"audio": "copy/output"}, "params": {}},
                          ], "outputs": {"clip.wav": "convert/audio.wav"}},
                      ]}
            args = Namespace(command="preview", confirm=None)
            request = {"key": "bundle", "target": "new", "inputs": {"source": "clip.wav"}, "params": {}}

            def imports(name):
                if name == "genesis_hands.media":
                    raise ImportError("PyAV is absent")
                return import_module(name)

            with patch("genesis_hands.workshop.host.import_module", side_effect=imports) as load:
                edit = {"key": "new", "operations": [{"op": "write", "path": "file.txt", "text": "sample"}]}
                self.assertEqual(_run(args, edit, policy)["key"], "new")
                load.assert_not_called()
                plan = _run(args, request | {"provider": "workshop-copy"}, policy)
                self.assertEqual(plan["provider"], "workshop-copy")
                self.assertEqual(_run(Namespace(command="apply", confirm=None), plan, policy)["status"], "completed")
                self.assertNotIn("genesis_hands.media", [call.args[0] for call in load.call_args_list])
                for provider in ("pyav-wav-16k", "audio-bundle"):
                    with self.subTest(provider=provider), self.assertRaises(WorkshopError) as error:
                        _run(args, request | {"provider": provider, "target": "media"}, policy)
                    self.assertEqual(error.exception.code, "provider_unavailable")
                    self.assertFalse((root / "media").exists())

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
from argparse import Namespace
