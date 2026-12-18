"""Acceptance checks for the released WORKBENCH document provider."""

from copy import copy
from decimal import Decimal, localcontext
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from genesis_hands.office import WorkbenchProvider, fixture, template_inputs


NS = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
      'c': 'http://schemas.openxmlformats.org/drawingml/2006/chart'}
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

    @unittest.skipUnless(HAS_POPPLER, 'Poppler is required for receipt evidence')
    def test_cents_artifacts_and_receipt_types(self):
        for unit, base, total in [('25.71', '21.71', '2571.00'), ('25.72', '21.72', '2572.00'),
                                  ('21.00', '17.00', '2100.00'), (21, '17', 2100)]:
            with self.subTest(unit=unit), localcontext() as context:
                context.prec = 2
                provider = WorkbenchProvider(approved_unit_price_usd=unit)
                params = self.params | {'approved_unit_price_usd': unit}
                outputs = provider.render(self.inputs, params)
                book = zip_parts(outputs['sales.xlsx'])
                rule = ET.fromstring(book[SALES]).find('.//x:dataValidation[@sqref="C42"]', NS)
                self.assertIsNotNone(rule)
                self.assertEqual(rule.get('type'), 'whole')
                self.assertEqual(value(book, SALES, 'C42'), (None, base))
                self.assertEqual(value(book, SALES, 'E42'), ('C42+4', str(unit)))
                self.assertEqual(value(book, SALES, 'F42'), ('D42*E42', str(total)))
                self.assertEqual(value(book, AUDIT, 'B2'), ('Sales!F42', str(total)))
                self.assertIn(f'<c:v>{unit}</c:v>'.encode(), book[CHART])
                self.assertEqual(value(zip_parts(outputs['price-comparison.xlsx']), SALES, 'B6'), (None, str(unit)))
                for body in (outputs['offer-revised.pdf'], outputs['change-report.md'],
                             zip_parts(outputs['offer-revised.docx'])['word/document.xml']):
                    for amount in (unit, total):
                        self.assertIn(f'{Decimal(amount):.2f} USD'.encode(), body)
                receipt = provider.verify(self.inputs, params, outputs)
                for key, expected in [('unit_price_usd', unit), ('total_usd', total)]:
                    self.assertEqual(receipt[key], expected)
                    self.assertIs(type(receipt[key]), type(expected))

    @unittest.skipUnless(HAS_POPPLER, 'Poppler is required for receipt evidence')
    def test_cents_engine_round_trip(self):
        from genesis_hands.core import Engine

        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            for name, body in self.inputs.items():
                (root / name).write_bytes(body)
            provider = WorkbenchProvider(approved_unit_price_usd='25.72')
            engine = Engine(root, providers=[provider], allow_new=True)
            plan = engine.preview({'key': 'cents', 'provider': provider.name, 'target': 'draft',
                                   'inputs': {name: name for name in self.inputs},
                                   'params': self.params | {'approved_unit_price_usd': '25.72'}})
            receipt = engine.apply(json.loads(json.dumps(plan)))
            evidence = json.loads(json.dumps(receipt))['verification']
            self.assertEqual(evidence['unit_price_usd'], '25.72')
            self.assertEqual(evidence['total_usd'], '2572.00')
            self.assertEqual(evidence['source_revisions'], self.params['source_revisions'])

    def test_cents_output_is_reusable_only_after_repinning(self):
        provider = WorkbenchProvider(approved_unit_price_usd='25.72')
        outputs = provider.render(self.inputs, self.params | {'approved_unit_price_usd': '25.72'})
        inputs = self.inputs | {'sales.xlsx': outputs['sales.xlsx']}
        with self.assertRaisesRegex(ValueError, 'revision'):
            self.provider.render(inputs, self.params)
        params = self.params | {'source_revisions': {k: sha256(v).hexdigest() for k, v in inputs.items()}}
        updated = self.provider.render(inputs, params)
        self.assertEqual(value(zip_parts(updated['price-comparison.xlsx']), SALES, 'B2'), (None, '25.72'))
        self.assertEqual(value(zip_parts(updated['sales.xlsx']), SALES, 'C42'), (None, '17'))
        if HAS_POPPLER:
            self.assertEqual(self.provider.verify(inputs, params, updated)['total_usd'], 2100)

    def test_cents_reject_modified_output_even_as_repinned_source(self):
        from genesis_hands.office._package import pack

        provider = WorkbenchProvider(approved_unit_price_usd='25.72')
        params = self.params | {'approved_unit_price_usd': '25.72'}
        outputs = provider.render(self.inputs, params)
        parts = zip_parts(outputs['sales.xlsx'])
        for member, old, new in [(SALES, b'21.72', b'21.720'), (SALES, b'21.72', b'1000000.01'),
                                 (SALES, b'<v>100</v>', b'<v>100.00</v>'), (SALES, b'C42+4', b'C42+5'),
                                 (SALES, b'25.72', b'25.71'), (AUDIT, b'2572.00', b'2571.00'),
                                 (CHART, b'25.72', b'25.71')]:
            with self.subTest(member=member, new=new):
                self.assertEqual(parts[member].count(old), 1)
                changed = pack(parts | {member: parts[member].replace(old, new)})
                with self.assertRaises(ValueError):
                    provider.verify(self.inputs, params, outputs | {'sales.xlsx': changed})
                inputs = self.inputs | {'sales.xlsx': changed}
                revisions = {k: sha256(v).hexdigest() for k, v in inputs.items()}
                with self.assertRaises(ValueError):
                    provider.render(inputs, params | {'source_revisions': revisions})

    def test_cents_bounds_and_fractional_totals(self):
        for price, quantity, expected in [('4.00', 1, '4.00'), ('4.01', 3, '12.03'),
                                          ('1000003.99', 999999, '1000002989996.01'),
                                          ('1000004.00', 1000000, '1000004000000.00')]:
            with self.subTest(price=price), localcontext() as context:
                context.prec = 2
                inputs = template_inputs(base=20, quantity=quantity, reference=22, earlier_web=20, current_web=18)
                params = self.params | {'approved_unit_price_usd': price,
                                        'source_revisions': {k: sha256(v).hexdigest() for k, v in inputs.items()}}
                provider = WorkbenchProvider(approved_unit_price_usd=price)
                outputs = provider.render(inputs, params)
                self.assertEqual(value(zip_parts(outputs['sales.xlsx']), SALES, 'F42'), ('D42*E42', expected))
                if HAS_POPPLER:
                    self.assertEqual(provider.verify(inputs, params, outputs)['total_usd'], expected)

    def test_cents_require_canonical_amount_and_matching_authority(self):
        for price in [True, None, 25.72, 21.0, Decimal('21.00'), '3.99', '1000004.01', '21', '21.0',
                      '021.00', '21,00', '+21.00', '21.000', '21.00\n', ' 21.00', '２１.00', '2.1e1', 'NaN']:
            with self.subTest(price=price), self.assertRaises(ValueError):
                WorkbenchProvider(approved_unit_price_usd=price)
            with self.subTest(request=price), self.assertRaises(ValueError):
                self.provider.render(self.inputs, self.params | {'approved_unit_price_usd': price})
        with self.assertRaises(ValueError):
            self.provider.render(self.inputs, self.params | {'approved_unit_price_usd': '21.00'})

    def test_cents_reject_stale_sources_approvals_and_each_old_output(self):
        params = self.params | {'approved_unit_price_usd': '25.72'}
        provider = WorkbenchProvider(approved_unit_price_usd='25.72')
        outputs = provider.render(self.inputs, params)
        stale = self.inputs | {'web-current.html': self.inputs['web-before.html']}
        old = params | {'approved_unit_price_usd': '25.71'}
        for inputs, request in [(stale, params), (self.inputs, old)]:
            with self.assertRaises(ValueError):
                provider.render(inputs, request)
            with self.assertRaises(ValueError):
                provider.verify(inputs, request, outputs)
        previous = WorkbenchProvider(approved_unit_price_usd='25.71').render(self.inputs, old)
        for name in OUTPUTS:
            with self.subTest(name=name), self.assertRaises(ValueError):
                provider.verify(self.inputs, params, outputs | {name: previous[name]})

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

    def _change_workbook_fragment(self, output, member, old_fragment, new_fragment):
        original = output['sales.xlsx']
        before = zip_parts(original)
        self.assertEqual(before[member].count(old_fragment), 1)
        self.assertNotEqual(old_fragment, new_fragment)
        prefix, _, suffix = before[member].partition(old_fragment)
        with ZipFile(BytesIO(original)) as archive, BytesIO() as buffer:
            with ZipFile(buffer, 'w') as revised:
                revised.comment = archive.comment
                for entry in archive.infolist():
                    part = prefix + new_fragment + suffix if entry.filename == member else archive.read(entry)
                    revised.writestr(copy(entry), part)
            changed = buffer.getvalue()
        after = zip_parts(changed)
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual({name for name in before if before[name] != after[name]}, {member})
        self.assertEqual(after[member][:len(prefix)], prefix)
        self.assertEqual(after[member][len(prefix) + len(new_fragment):], suffix)
        self.assertEqual(value(after, SALES, 'C42'), (None, '17'))
        return after, output | {'sales.xlsx': changed}

    def test_formula_mutations_with_correct_cached_values_are_rejected(self):
        output = self.provider.render(self.inputs, self.params)
        cases = (
            (SALES, 'E42', b'<f>C42+4</f><v>21</v>', b'<f>C42+5</f><v>21</v>', ('C42+5', '21')),
            (SALES, 'F42', b'<f>D42*E42</f><v>2100</v>', b'<f>D42+E42</f><v>2100</v>', ('D42+E42', '2100')),
            (AUDIT, 'B2', b'<f>Sales!F42</f><v>2100</v>', b'<f>Sales!F43</f><v>2100</v>', ('Sales!F43', '2100')),
            (SALES, 'E42', b'<f>C42+4</f><v>21</v>', b'<v>21</v>', (None, '21')),
        )
        for member, cell, old, new, expected in cases:
            with self.subTest(member=member, cell=cell, result=expected):
                parts, changed = self._change_workbook_fragment(output, member, old, new)
                self.assertEqual(value(parts, member, cell), expected)
                with self.assertRaisesRegex(ValueError, 'Sales workbook values or structure'):
                    self.provider.verify(self.inputs, self.params, changed)

    def test_stale_cell_caches_with_correct_formulas_are_rejected(self):
        output = self.provider.render(self.inputs, self.params)
        original_parts = zip_parts(self.inputs['sales.xlsx'])
        cases = (
            (SALES, 'E42', 'C42+4', '21', '24'),
            (SALES, 'F42', 'D42*E42', '2100', '2400'),
            (AUDIT, 'B2', 'Sales!F42', '2100', '2400'),
        )
        for member, cell, formula, correct, stale in cases:
            with self.subTest(member=member, cell=cell):
                self.assertEqual(value(original_parts, member, cell), (formula, stale))
                old = f'<f>{formula}</f><v>{correct}</v>'.encode()
                new = f'<f>{formula}</f><v>{stale}</v>'.encode()
                parts, changed = self._change_workbook_fragment(output, member, old, new)
                self.assertEqual(value(parts, member, cell), (formula, stale))
                with self.assertRaisesRegex(ValueError, 'Sales workbook values or structure'):
                    self.provider.verify(self.inputs, self.params, changed)

    def test_stale_chart_cache_with_correct_source_reference_is_rejected(self):
        output = self.provider.render(self.inputs, self.params)
        old = b'<c:pt idx="0"><c:v>21</c:v></c:pt>'
        stale = b'<c:pt idx="0"><c:v>24</c:v></c:pt>'
        self.assertIn(stale, zip_parts(self.inputs['sales.xlsx'])[CHART])
        parts, changed = self._change_workbook_fragment(output, CHART, old, stale)
        chart = ET.fromstring(parts[CHART])
        self.assertEqual(chart.findtext('.//c:val/c:numRef/c:f', namespaces=NS), 'Sales!$E$42:$E$43')
        self.assertEqual(chart.findtext('.//c:numCache/c:pt[@idx="0"]/c:v', namespaces=NS), '24')
        self.assertEqual(chart.findtext('.//c:numCache/c:pt[@idx="1"]/c:v', namespaces=NS), '7')
        with self.assertRaisesRegex(ValueError, 'Sales workbook values or structure'):
            self.provider.verify(self.inputs, self.params, changed)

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
