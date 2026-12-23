"""Run the code that the document skill shows to an agent, with synthetic data."""

from decimal import Decimal
from importlib.util import find_spec
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SOURCE = Path(__file__).resolve().parents[1]
READY = (all(find_spec(name) for name in ("docx", "openpyxl", "reportlab", "genesis_senses"))
         and shutil.which("pdftotext"))
if READY:
    from docx import Document
    from genesis_senses import run
    from openpyxl import load_workbook
    sys.path.insert(0, str(SOURCE / "examples"))
    import documents

SKILL = SOURCE / "genesis_hands/skill_documents/SKILL.md"


def pdf_pages(path):
    text = subprocess.run(["pdftotext", "-layout", path, "-"], check=True, capture_output=True, text=True).stdout
    return text.removesuffix("\f").split("\f")


def inspect(root, name, cell):
    answer = run("inspect", {"source": {"id": "offer", "path": name},
                             "selector": {"sheet": "Teklif", "cell": cell}}, root=str(root))
    return answer["observations"][0]["value"]


class SkillTextTests(unittest.TestCase):
    def test_skill_is_short_and_host_neutral(self):
        text = SKILL.read_text(encoding="utf-8")
        header, body = text.removeprefix("---\n").split("\n---\n", 1)
        self.assertIn("name: genesis-belge\n", header + "\n")
        self.assertLessEqual(len(header.encode()), 250)
        self.assertLessEqual(len(body.encode()), 3072)
        self.assertNotRegex(text, r"/tools|/home|FreeHand|\bfh\b")


@unittest.skipUnless(READY, "requires the documents extra, Senses and Poppler")
class DocumentSkillTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_every_code_block_runs_in_order(self):
        blocks = re.findall(r"```python\n(.*?)```", SKILL.read_text(encoding="utf-8"), re.S)
        self.assertEqual(len(blocks), 4)
        script = "\n".join(blocks) + "\nassert answer['ok'], answer\n"
        environment = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, sys.path))}
        subprocess.run([sys.executable, "-B", "-c", script], cwd=self.root, env=environment, check=True)
        self.assertEqual(inspect(self.root, "teklif.xlsx", "D3")["formula"], "=SUM(D2:D2)")
        self.assertEqual(Document(self.root / "teklif.docx").tables[0].cell(0, 0).text, "Ürün")
        page, = pdf_pages(self.root / "teklif.pdf")
        self.assertIn("Çalışma ışığı", page)

    def test_example_keeps_turkish_text_and_totals_in_three_files(self):
        source = documents.SOURCE + "ğüşıöç İĞÜŞIÖÇ <b> & Co,1,1.00\n"
        paths, total = documents.build(self.root, source)
        self.assertEqual(total, Decimal("989.30"))
        self.assertEqual(inspect(self.root, "teklif.xlsx", "D6")["formula"], "=SUM(D2:D5)")
        self.assertEqual(inspect(self.root, "teklif.xlsx", "D2")["formula_check"]["computed"], "299.8")
        word = Document(paths["docx"])
        self.assertEqual(word.tables[0].cell(4, 0).text, "ğüşıöç İĞÜŞIÖÇ <b> & Co")
        self.assertEqual(word.paragraphs[-1].text, "Toplam: 989,30 TL")
        pages = pdf_pages(paths["pdf"])
        self.assertTrue(all(page.strip() for page in pages))
        self.assertIn("ğüşıöç İĞÜŞIÖÇ", "".join(pages))
        self.assertIn("Toplam: 989,30 TL", "".join(pages))

    def test_source_text_never_becomes_a_formula(self):
        paths, _ = documents.build(self.root, documents.SOURCE + '"=1+1",1,1.00\n')
        cell = load_workbook(paths["xlsx"])["Teklif"]["A5"]
        self.assertEqual((cell.value, cell.data_type), ("=1+1", "s"))


if __name__ == "__main__":
    unittest.main()
