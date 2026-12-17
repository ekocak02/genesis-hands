"""Plans emitted by the CLI must fit its apply input, including the final newline."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class PlanLimits(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "work"
        self.root.mkdir()
        self.policy = self.root.parent / "host.json"
        self.policy.write_text(json.dumps({"root": str(self.root), "providers": [], "allow_new": True,
                                           "allow_originals": True}))

    def call(self, command, data, *args, limit=None, error=None):
        invocation = ["-m", "genesis_hands"]
        if limit is not None:
            invocation = ["-c", f"import genesis_hands.__main__ as cli; cli._PLAN_LIMIT={limit}; raise SystemExit(cli.main())"]
        result = subprocess.run(
            [sys.executable, "-B", *invocation, command, "--host-config", str(self.policy), *args],
            input=data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode(),
            capture_output=True, timeout=15)
        self.assertEqual(result.returncode, int(error is not None), result.stdout[:180] + result.stderr[:180])
        if error:
            self.assertEqual(json.loads(result.stdout)["error"]["code"], error)
        return result.stdout

    def test_unicode_batch_round_trip(self):
        text = "ş" * 360_000
        request = {"key": "sample", "operations": [{"op": "write", "path": "a", "text": text},
                                                   {"op": "write", "path": "b", "text": "🪐"}]}
        plan = self.call("preview", request)
        self.assertEqual(json.loads(self.call("apply", plan))["status"], "completed")
        self.assertEqual((self.root / "a").read_text(encoding="utf-8"), text)
        self.assertEqual((self.root / "b").read_text(encoding="utf-8"), "🪐")

    def test_plan_limits_include_final_newline_in_both_directions(self):
        request = {"key": "sample", "operations": [{"op": "write", "path": "a", "text": "ü"}]}
        for command, body in (("preview", request), ("preview-undo", {"key": "sample"})):
            with self.subTest(command=command):
                plan = self.call(command, body)
                self.call(command, body, limit=len(plan) - 1, error="plan_too_large")
                self.assertEqual(self.call(command, body, limit=len(plan)), plan)
                args = ["--confirm", json.loads(plan)["approval"]] if command == "preview-undo" else []
                self.call("apply", plan, *args, limit=len(plan) - 1, error="invalid_request")
                self.call("apply", plan, *args, limit=len(plan))
        self.assertFalse((self.root / "a").exists())

    def test_normal_request_limit_remains_two_mib(self):
        request = {"key": "sample", "operations": [{"op": "write", "path": "a", "text": "a"}]}
        data = json.dumps(request).encode().ljust(2 * 1024 * 1024)
        self.call("preview", data)
        self.call("preview", data + b" ", error="invalid_request")

    def test_policy_io_failure_is_distinct_and_redacted(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from genesis_hands import __main__ as cli

        output = StringIO()
        with patch.object(Path, "open", side_effect=PermissionError("private-path")), redirect_stdout(output):
            self.assertEqual(cli.main(["catalog", "--host-config", str(self.policy)]), 1)
        self.assertEqual(json.loads(output.getvalue())["error"]["code"], "io_error")
        self.assertNotIn("private-path", output.getvalue())
