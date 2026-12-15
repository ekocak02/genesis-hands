"""Local WORKBENCH document provider for the reviewed synthetic template."""

from hashlib import sha256

from ._documents import (make_pdf, markdown_body, offer_lines, read_reference_pdf, read_web_document, reference_pdf,
                         verify_pdf, verify_word, web_document, word_body)
from ._offer import OfferProvider, offer_fixture
from ._package import MAX_DOCUMENT, pack, require
from ._workbooks import (SURCHARGE, Price, comparison_body, revise_sales, sales_parts, validate_sales, verify_comparison,
                         verify_sales)


__all__ = ['OfferProvider', 'WorkbenchProvider', 'fixture', 'offer_fixture', 'template_inputs']
INPUT_NAMES = frozenset({'sales.xlsx', 'current-offer.pdf', 'web-before.html', 'web-current.html'})
OUTPUT_NAMES = frozenset({'sales.xlsx', 'offer-revised.pdf', 'price-comparison.xlsx', 'change-report.md', 'offer-revised.docx'})
PARAM_NAMES = frozenset({'target', 'approved_unit_price_usd', 'source_revisions'})


def _revisions(inputs):
    return {name: sha256(body).hexdigest() for name, body in inputs.items()}


def template_inputs(*, base: int, quantity: int, reference: int, earlier_web: int, current_web: int,
                    editable: bool = True) -> dict[str, bytes]:
    """Create the reviewed projection template from caller-authorized, whole-dollar observations."""
    require(all(type(value) is int and 0 <= value <= 1_000_000 for value in (base, reference, earlier_web, current_web))
            and type(quantity) is int and 1 <= quantity <= 1_000_000 and type(editable) is bool,
            "Invalid reviewed template inputs")
    return {'sales.xlsx': pack(sales_parts(base, quantity, editable=editable)),
            'current-offer.pdf': reference_pdf(reference), 'web-before.html': web_document(earlier_web),
            'web-current.html': web_document(current_web)}


def fixture(*, editable=True):
    """Return deterministic synthetic inputs and a separately chosen 21 USD proposal."""
    inputs = template_inputs(base=20, quantity=100, reference=22, earlier_web=20, current_web=18, editable=editable)
    return inputs, {'target': 'Sales!C42', 'approved_unit_price_usd': 21, 'source_revisions': _revisions(inputs)}


def _input_values(inputs, params):
    require(type(inputs) is dict and set(inputs) == INPUT_NAMES and all(
        type(body) is bytes and 0 < len(body) <= MAX_DOCUMENT for body in inputs.values()), "Unexpected WORKBENCH input files")
    require(type(params) is dict and set(params) == PARAM_NAMES, "Unexpected WORKBENCH parameters")
    require(params['target'] == 'Sales!C42', "Only the declared editable input Sales!C42 can be changed")
    price = params['approved_unit_price_usd']
    require(type(price) is int and SURCHARGE <= price <= 1_000_000 + SURCHARGE, "Invalid approved unit price")
    revisions = _revisions(inputs)
    require(type(params['source_revisions']) is dict and params['source_revisions'] == revisions,
            "WORKBENCH source revision mismatch")
    original, old = validate_sales(inputs['sales.xlsx'])
    new = Price(price - SURCHARGE, old.quantity)
    # The calculation comes from the approved price and physical quantity. Source observations remain evidence.
    prices = (('Sales workbook (original)', old.unit), ('Reference PDF', read_reference_pdf(inputs['current-offer.pdf'])),
              ('Web (earlier)', read_web_document(inputs['web-before.html'])),
              ('Web (current)', read_web_document(inputs['web-current.html'])), ('Approved unit price', price))
    return original, old, new, prices, revisions


class WorkbenchProvider:
    """Produce document bytes locally, then verify them against the pinned sources and parameters."""

    name = 'workbench.office'
    version = '1'

    def __init__(self, *, approved_unit_price_usd: int | None = None):
        if approved_unit_price_usd is not None:
            require(type(approved_unit_price_usd) is int and SURCHARGE <= approved_unit_price_usd <= 1_000_000 + SURCHARGE,
                    "Invalid host-approved unit price")
        self._approved_price = approved_unit_price_usd

    def _values(self, inputs, params):
        original, old, new, prices, revisions = _input_values(inputs, params)
        require(self._approved_price is None or new.unit == self._approved_price, "Unit price differs from the host-approved amount")
        return original, old, new, prices, revisions

    def render(self, inputs: dict[str, bytes], params: dict) -> dict[str, bytes]:
        original, old, new, prices, revisions = self._values(inputs, params)
        lines = offer_lines(new)
        return {'sales.xlsx': revise_sales(original, old, new), 'offer-revised.pdf': make_pdf(lines),
                'price-comparison.xlsx': comparison_body(prices), 'change-report.md': markdown_body(old, new, prices, revisions),
                'offer-revised.docx': word_body(lines)}

    def verify(self, inputs: dict[str, bytes], params: dict, outputs: dict[str, bytes]) -> dict:
        original, old, new, prices, revisions = self._values(inputs, params)
        require(type(outputs) is dict and set(outputs) == OUTPUT_NAMES and all(
            type(body) is bytes and 0 < len(body) <= MAX_DOCUMENT for body in outputs.values()), "Unexpected WORKBENCH output files")
        changed = verify_sales(original, outputs['sales.xlsx'], new)
        verify_comparison(outputs['price-comparison.xlsx'], prices)
        require(outputs['change-report.md'] == markdown_body(old, new, prices, revisions), "Change report differs")
        lines = offer_lines(new)
        verify_word(outputs['offer-revised.docx'], lines)
        pdf = verify_pdf(outputs['offer-revised.pdf'], lines)
        return {'ok': True, 'quantity': new.quantity, 'unit_price_usd': new.unit, 'total_usd': new.total,
                'workbook_changed_parts': changed, 'pdf': pdf, 'word_text': True, 'source_revisions': revisions}
