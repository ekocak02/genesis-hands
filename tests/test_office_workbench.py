"""Acceptance checks for the released WORKBENCH document provider."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from genesis_hands.office import WorkbenchProvider, fixture


NS = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
SALES = 'xl/worksheets/sheet1.xml'
AUDIT = 'xl/worksheets/sheet2.xml'
CHART = 'xl/charts/chart1.xml'
OUTPUTS = {'sales.xlsx', 'offer-revised.pdf', 'price-comparison.xlsx', 'change-report.md', 'offer-revised.docx'}
HAS_POPPLER = all(Path(f'/usr/bin/{name}').is_file() for name in ('pdftotext', 'pdftoppm'))


def zip_parts(body):
    with ZipFile(BytesIO(body)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def value(parts, member, address):
    cell = ET.fromstring(parts[member]).find(f'.//x:c[@r="{address}"]', NS)
    return cell.findtext('x:f', namespaces=NS), cell.findtext('x:v', namespaces=NS)


class WorkbenchFilesTest(unittest.TestCase):
    def setUp(self):
        self.inputs, self.params = fixture()
        self.provider = WorkbenchProvider(approved_unit_price_usd=21)

    def test_frozen_fixture_is_deterministic_and_publishable(self):
        self.assertEqual(fixture(), (self.inputs, self.params))
        self.assertEqual(self.params['source_revisions'], {name: sha256(body).hexdigest() for name, body in self.inputs.items()})
        self.assertEqual(value(zip_parts(self.inputs['sales.xlsx']), SALES, 'E42'), ('C42+4', '24'))
        self.assertIsInstance(self.provider.name, str)
        self.assertIsInstance(self.provider.version, str)

    def test_stop_branch_rejects_formulas_unapproved_inputs_and_stale_revision(self):
        for bad in ({**self.params, 'target': 'Sales!E42'}, {**self.params, 'approved_unit_price_usd': True},
                    {**self.params, 'approved_unit_price_usd': 3}, {**self.params, 'authority': 'owner'}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.provider.render(self.inputs, bad)
        stale = self.inputs | {'web-current.html': self.inputs['web-current.html'] + b'<!-- new revision -->'}
        with self.assertRaises(ValueError):
            self.provider.render(stale, self.params)
        unmarked_inputs, unmarked_params = fixture(editable=False)
        with self.assertRaises(ValueError):
            self.provider.render(unmarked_inputs, unmarked_params)

    def test_release_edits_only_allowed_workbook_parts_and_preserves_features(self):
        inputs_before = dict(self.inputs)
        output = self.provider.render(self.inputs, self.params)
        self.assertEqual(set(output), OUTPUTS)
        self.assertEqual(self.inputs, inputs_before)
        before, after = zip_parts(self.inputs['sales.xlsx']), zip_parts(output['sales.xlsx'])
        self.assertEqual(set(before), set(after))
        self.assertEqual({name for name in before if before[name] != after[name]}, {SALES, AUDIT, CHART})
        self.assertEqual(value(after, SALES, 'C42'), (None, '17'))
        self.assertEqual(value(after, SALES, 'E42'), ('C42+4', '21'))
        self.assertEqual(value(after, SALES, 'F42'), ('D42*E42', '2100'))
        self.assertEqual(value(after, AUDIT, 'B2'), ('Sales!F42', '2100'))
        self.assertEqual(value(after, SALES, 'E43'), ('2+5', '7'))
        self.assertEqual(before['xl/worksheets/sheet3.xml'], after['xl/worksheets/sheet3.xml'])
        self.assertEqual(before['xl/drawings/drawing1.xml'], after['xl/drawings/drawing1.xml'])
        self.assertIn(b'<x14:conditionalFormattings>', after[SALES])
        self.assertIn(b'>21</', after[CHART])
        self.assertIn('2100.00 USD', output['change-report.md'].decode())
        self.assertIn(b'2100.00 USD', zip_parts(output['offer-revised.docx'])['word/document.xml'])

    @unittest.skipUnless(HAS_POPPLER, 'Poppler text and raster tools are required for this proof')
    def test_clean_package_verifies_with_separate_pdf_text_and_raster_checks(self):
        output = self.provider.render(self.inputs, self.params)
        receipt = self.provider.verify(self.inputs, self.params, output)
        self.assertTrue(receipt['ok'])
        self.assertTrue(receipt['pdf']['text'])
        self.assertTrue(receipt['pdf']['visible'])
        self.assertEqual(receipt['unit_price_usd'], 21)
        self.assertEqual(receipt['total_usd'], 2100)

    def test_invalid_output_bundle_or_stale_cache_fails_verification(self):
        output = self.provider.render(self.inputs, self.params)
        with self.assertRaises(ValueError):
            self.provider.verify(self.inputs, self.params, output | {'surprise.docx': b'bad'})
        with self.assertRaises(ValueError):
            self.provider.verify(self.inputs, self.params, output | {'sales.xlsx': self.inputs['sales.xlsx']})
        with self.assertRaises(ValueError):
            self.provider.verify(self.inputs, self.params, output | {'change-report.md': b'fake'})

    @unittest.skipUnless(HAS_POPPLER, 'Poppler text and raster tools are required for this proof')
    def test_white_or_clipped_total_is_rejected_even_when_text_extracts(self):
        from genesis_hands.office._documents import pdf_bytes, pdf_text

        output = self.provider.render(self.inputs, self.params)
        stream = re.search(rb'\nstream\n(.*?)\nendstream\n', output['offer-revised.pdf'], re.S)[1]
        line, = [line for line in stream.splitlines() if b'Total: 2100.00 USD' in line]
        for replacement in (line.replace(b'0 g', b'1 g'), b'q 0 0 0 0 re W n ' + line + b' Q'):
            self.assertNotEqual(line, replacement)
            bad_pdf = pdf_bytes(stream.replace(line, replacement))
            self.assertIn('Total: 2100.00 USD', pdf_text(bad_pdf))
            with self.assertRaisesRegex(ValueError, 'visibility'):
                self.provider.verify(self.inputs, self.params, output | {'offer-revised.pdf': bad_pdf})


if __name__ == '__main__':
    unittest.main()
