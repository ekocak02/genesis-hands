"""Test reusable Turkish offer creation, numeric fidelity and host authorization."""

from decimal import Decimal, localcontext
from hashlib import sha256
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import unittest
from zipfile import ZipFile

from genesis_hands.office import OfferProvider, WorkbenchProvider, fixture, offer_fixture


HAS_OFFICE = all(find_spec(name) for name in ('reportlab', 'docx'))
HAS_POPPLER = all(Path(f'/usr/bin/{name}').is_file() for name in ('pdftotext', 'pdftoppm'))
APPROVED_PRICES = {'probe': '21.75', 'setup': '102.50'}


def revised(inputs, *, quantity=5, price='22.10'):
    data = json.loads(inputs['quote-data.json'])
    data['items'][0]['quantity'] = quantity
    data['items'][0]['unit_price'] = price
    content = json.dumps(data, ensure_ascii=False).encode()
    return {'quote-data.json': content}, {'source_revisions': {'quote-data.json': sha256(content).hexdigest()}}


class OfficeAuthorizationTest(unittest.TestCase):
    def test_offer_totals_are_exact_even_with_low_caller_precision(self):
        from genesis_hands.office._offer import _quote

        inputs, _ = revised(offer_fixture()[0], quantity=99, price='12345.67')
        with localcontext() as ctx:
            ctx.prec = 6
            quote = _quote(json.loads(inputs['quote-data.json']))
            self.assertEqual(quote.items[0].total, Decimal('1222221.33'))
            self.assertEqual(quote.total, Decimal('1222426.33'))
            self.assertEqual(quote.total_label, '1.222.426,33 TRY')
            self.assertEqual(ctx.prec, 6)

    def test_offer_requires_explicit_currency_approval_and_checks_it_before_render_and_verify(self):
        with self.assertRaisesRegex(ValueError, 'host-approved'):
            OfferProvider(approved_unit_prices=APPROVED_PRICES)
        provider = OfferProvider(approved_unit_prices=APPROVED_PRICES, approved_currency='TRY')
        inputs, _ = offer_fixture()
        data = json.loads(inputs['quote-data.json'])
        data['currency'] = 'USD'
        body = json.dumps(data).encode()
        params = {'source_revisions': {'quote-data.json': sha256(body).hexdigest()}}
        with self.assertRaisesRegex(ValueError, 'currency'):
            provider.render({'quote-data.json': body}, params)
        with self.assertRaisesRegex(ValueError, 'currency'):
            provider.verify({'quote-data.json': body}, params, {})

    def test_both_providers_require_a_separate_host_price_at_construction(self):
        for provider in (WorkbenchProvider, OfferProvider):
            with self.subTest(provider=provider.name), self.assertRaisesRegex(ValueError, 'host-approved'):
                provider()

    def test_empty_offer_lock_grants_no_authority(self):
        with self.assertRaisesRegex(ValueError, 'host-approved'):
            OfferProvider(approved_unit_prices={})

    def test_workbench_host_can_lock_the_price(self):
        inputs, params = fixture()
        provider = WorkbenchProvider(approved_unit_price_usd=21)
        with self.assertRaisesRegex(ValueError, 'host-approved'):
            provider.render(inputs, params | {'approved_unit_price_usd': 22})
        self.assertIn('offer-revised.docx', provider.render(inputs, params))

    def test_offer_approval_is_bound_to_revision_and_item_prices(self):
        inputs, params = offer_fixture()
        changed, new_params = revised(inputs)
        provider = OfferProvider(approved_currency='TRY', approved_unit_prices=APPROVED_PRICES)
        with self.assertRaisesRegex(ValueError, 'revision'):
            provider.render(changed, params)
        with self.assertRaisesRegex(ValueError, 'host-approved'):
            provider.render(changed, new_params)

    def test_invalid_decimal_and_unknown_params_fail_before_document_code(self):
        inputs, params = offer_fixture()
        changed, new_params = revised(inputs, price='21.777')
        provider = OfferProvider(approved_currency='TRY', approved_unit_prices=APPROVED_PRICES)
        with self.assertRaisesRegex(ValueError, 'canonical decimal'):
            provider.render(changed, new_params)
        with self.assertRaisesRegex(ValueError, 'Unexpected quotation parameters'):
            provider.render(inputs, params | {'approved_unit_prices': {'probe': '1.00'}})


@unittest.skipUnless(HAS_OFFICE and HAS_POPPLER, 'Office offer extra and Poppler are required')
class ReusableOfferTest(unittest.TestCase):
    def test_multi_item_turkish_decimal_offer_in_pdf_and_word(self):
        from genesis_hands.office._documents import pdf_text

        inputs, params = offer_fixture()
        self.assertEqual((inputs, params), offer_fixture())
        provider = OfferProvider(approved_currency='TRY', approved_unit_prices=APPROVED_PRICES)
        a = provider.render(inputs, params)
        self.assertEqual(a, provider.render(inputs, params))
        self.assertEqual(set(a), {'teklif.pdf', 'teklif.docx'})
        report = provider.verify(inputs, params, a)
        self.assertTrue(report['pdf']['visible'])
        self.assertTrue(report['word_text'])
        self.assertEqual(report['total'], '270.25')
        self.assertIn('Ölçüm probu', pdf_text(a['teklif.pdf']))
        self.assertIn('270,25 TRY', pdf_text(a['teklif.pdf']))
        with ZipFile(BytesIO(a['teklif.docx'])) as office:
            document = office.read('word/document.xml').decode()
            self.assertIn('Kurulum ve eğitim', document)
            self.assertIn('270,25 TRY', document)

    def test_word_package_must_match_rendered_bytes_even_with_identical_members(self):
        inputs, params = offer_fixture()
        provider = OfferProvider(approved_currency='TRY', approved_unit_prices=APPROVED_PRICES)
        outputs = provider.render(inputs, params)
        word = outputs['teklif.docx']
        commented = BytesIO(word)
        with ZipFile(commented, 'a') as archive:
            archive.comment = b'comment'
        repacked = BytesIO()
        with ZipFile(BytesIO(word)) as source, ZipFile(repacked, 'w') as target:
            for name in source.namelist():
                target.writestr(name, source.read(name))
        for change, body in (('suffix', word + b'bad'), ('prefix', b'bad' + word),
                             ('comment', commented.getvalue()), ('repacked', repacked.getvalue())):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'quotation Word package'):
                provider.verify(inputs, params, outputs | {'teklif.docx': body})

    def test_different_quantity_and_decimal_price_change_both_formats(self):
        inputs, params = revised(offer_fixture()[0])
        provider = OfferProvider(approved_currency='TRY', approved_unit_prices=APPROVED_PRICES | {'probe': '22.10'})
        outputs = provider.render(inputs, params)
        self.assertEqual(provider.verify(inputs, params, outputs)['total'], '315.50')
        with self.assertRaises(ValueError):
            provider.verify(inputs, params, outputs | {'teklif.docx': b'corrupt document'})

    def test_wrapped_names_stay_separate_from_quantity_column(self):
        data = json.loads(offer_fixture()[0]['quote-data.json'])
        data['items'][0]['name'] = 'Paslanmaz çelik gövdeli çift kanatlı sürgülü kapı aksesuar seti'
        # A wide unbroken label puts the end of the first line near the column edge.
        data['items'][1]['name'] = 'W' * 22 + 't' + '1' * 41
        provider = OfferProvider(approved_currency='TRY', approved_unit_prices=APPROVED_PRICES)
        for quantity in (999, 1000, 9999, 10000):
            with self.subTest(quantity=quantity):
                for item in data['items']:
                    item['quantity'] = quantity
                body = json.dumps(data, ensure_ascii=False).encode()
                inputs = {'quote-data.json': body}
                params = {'source_revisions': {'quote-data.json': sha256(body).hexdigest()}}
                outputs = provider.render(inputs, params)
                self.assertTrue(provider.verify(inputs, params, outputs)['pdf']['visible'])

    def test_wrapped_turkish_label_remains_verifiable(self):
        original, _ = offer_fixture()
        data = json.loads(original['quote-data.json'])
        data['items'][0]['name'] = 'Yüksek duyarlıklı endüstriyel ölçüm probu ve taşıma kılıfı'
        body = json.dumps(data, ensure_ascii=False).encode()
        params = {'source_revisions': {'quote-data.json': sha256(body).hexdigest()}}
        provider = OfferProvider(approved_currency='TRY', approved_unit_prices=APPROVED_PRICES)
        inputs = {'quote-data.json': body}
        self.assertTrue(provider.verify(inputs, params, provider.render(inputs, params))['pdf']['visible'])


if __name__ == '__main__':
    unittest.main()
