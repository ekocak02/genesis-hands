from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / "examples" / "glassbox_workbench.py"
spec = spec_from_file_location("glassbox_workbench_example", path)
example = module_from_spec(spec)
spec.loader.exec_module(example)

FIXTURES = os.environ.get("HANDS_GLASSBOX_FIXTURES")
CORTEX = os.environ.get("HANDS_GLASSBOX_CORTEX")


def setUpModule():
    if os.environ.get("HANDS_REQUIRE_GLASSBOX") == "1" and not (FIXTURES and CORTEX):
        raise RuntimeError("Required bridge needs HANDS_GLASSBOX_FIXTURES and HANDS_GLASSBOX_CORTEX")


class CortexVersionTests(unittest.TestCase):
    def test_cortex_cli_requires_exact_supported_version_and_reports_it(self):
        for version in ("0.2.0", "0.3.0", "0.3.1", "0.3.0rc1", "0.3.0 extra"):
            with self.subTest(version=version), patch.object(
                example.CortexCli, "_call", return_value=f"genesis-cortex {version}\n"
            ):
                if version in ("0.2.0", "0.3.0"):
                    self.assertEqual(example.CortexCli(path).version, version)
                else:
                    with self.assertRaises(ValueError):
                        example.CortexCli(path)


@unittest.skipUnless(FIXTURES, "requires the archived synthetic Glassbox fixtures")
class WorkbenchTests(unittest.TestCase):
    def snapshot(self):
        return {str(p): sha256(p.read_bytes()).hexdigest() for p in Path(FIXTURES).rglob("*") if p.is_file()}

    def test_standalone_keeps_sources_and_publishes_separate_receipt(self):
        original = self.snapshot()
        with TemporaryDirectory() as scratch:
            delivery = Path(scratch) / "new"
            result = example.run_bridge(Path(FIXTURES), delivery)
            self.assertEqual(result["comparison_before"]["web"], 20)
            self.assertEqual(result["comparison_current"], {"workbook": 24, "pdf": 22, "web": 18, "quantity": 100})
            self.assertEqual(result["business_choice"], 21)
            self.assertTrue(result["old_plan_rejected"])
            self.assertTrue(result["direct_formula_rejected"])
            self.assertTrue(result["unreviewed_base_rejected"])
            self.assertIsNone(result["senses"])
            self.assertIsNone(result["cortex"])
            self.assertEqual(result["receipt"], json.loads((delivery / "receipt.json").read_text()))
            self.assertEqual(result["receipt"]["status"], "completed")
            self.assertEqual(result["receipt"]["verification"]["unit_price_usd"], 21)
            self.assertEqual(result["receipt"]["verification"]["total_usd"], 2100)
            self.assertEqual(set(p.name for p in (delivery / "workbench").iterdir()), {
                "sales.xlsx", "offer-revised.pdf", "offer-revised.docx", "price-comparison.xlsx", "change-report.md",
            })
            self.assertTrue((delivery / "workbench" / "change-report.md").read_text().find("Glassbox source revisions") >= 0)
            self.assertEqual(self.snapshot(), original)

    def test_existing_destination_is_untouched(self):
        with TemporaryDirectory() as scratch:
            target = Path(scratch)
            receipt = target / "receipt.json"
            receipt.write_bytes(b"existing")
            with self.assertRaises((FileExistsError, ValueError)):
                example.run_bridge(Path(FIXTURES), target)
            self.assertEqual(receipt.read_bytes(), b"existing")
            self.assertFalse((target / "workbench").is_dir())

    @unittest.skipUnless(CORTEX, "requires a verified Cortex 0.2.0 or 0.3.0 executable")
    def test_real_senses_and_cortex_verify_and_keep_historical_decision(self):
        from genesis_senses import run as senses

        with TemporaryDirectory() as scratch:
            result = example.run_bridge(Path(FIXTURES), Path(scratch) / "new",
                                        senses=senses, cortex=example.CortexCli(CORTEX))
            self.assertEqual(result["senses"]["source_change"], "modified")
            self.assertEqual(result["senses"]["output"], {"C42": 17, "D42": 100, "E42": 21, "F42": 2100, "B2": 2100,
                                                         "pdf_visible": True})
            version = subprocess.check_output(
                [CORTEX, "--version"], text=True, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, timeout=10
            ).strip()
            self.assertIn(version, ("genesis-cortex 0.2.0", "genesis-cortex 0.3.0"))
            self.assertEqual("genesis-cortex " + result["cortex"]["version"], version)
            self.assertTrue(result["cortex"]["decision_preserved"])
            self.assertEqual(result["cortex"]["alert"], "revisit:price-current")
            self.assertEqual(result["cortex"]["candidate_kind"], "hypothesis")
            self.assertFalse(result["cortex"]["candidate_saved"])


if __name__ == "__main__":
    unittest.main()
