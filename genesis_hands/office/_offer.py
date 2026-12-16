"""Reusable Turkish quotation provider with a separately selected host price policy."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Context, Decimal, localcontext
from hashlib import sha256
from html import escape
from io import BytesIO
import json
from pathlib import Path
import re

from ._documents import pdf_pixels, pdf_text, text_ink
from ._package import MAX_DOCUMENT, pack, parse, require, unpack


DATA_NAME = "quote-data.json"
PDF_NAME = "teklif.pdf"
WORD_NAME = "teklif.docx"
DOCUMENT_FIELDS = frozenset({"quote_number", "issued_on", "issuer", "recipient", "currency", "items"})
ITEM_FIELDS = frozenset({"id", "name", "quantity", "unit_price"})
FONT_ROOT = Path("/usr/share/fonts/truetype/dejavu")
IDENTIFIER = re.compile(r"[a-z][a-z0-9-]{0,39}\Z")
QUOTE_NUMBER = re.compile(r"[A-Z0-9][A-Z0-9/-]{0,31}\Z")
AMOUNT = re.compile(r"(?:0|[1-9][0-9]{0,7})\.[0-9]{2}\Z")
DISPLAY = re.compile(r"[A-Za-z0-9ÇĞİÖŞÜçğıöşüâîûÂÎÛ .,&'()/-]+\Z")
CURRENCIES = frozenset({"TRY", "USD", "EUR"})
# Eight rows, ten unit-price digits including cents, and quantities up to 10,000.
_TOTAL_CONTEXT = Context(prec=16)
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _unique(rows):
    values = {}
    for key, value in rows:
        require(key not in values, "Duplicate key in quotation data")
        values[key] = value
    return values


def _decode(body):
    require(type(body) is bytes and 0 < len(body) <= 32 * 1024, "Invalid quotation input size")
    try:
        return json.loads(body.decode("utf-8"), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Invalid quotation input JSON") from None


def _amount(value):
    require(type(value) is str and AMOUNT.fullmatch(value), "Expected a canonical decimal unit price")
    return Decimal(value)


def _label(value):
    require(type(value) is str and 1 <= len(value) <= 64 and value == " ".join(value.split())
            and DISPLAY.fullmatch(value), "Invalid quotation label")
    return value


def _date(value):
    require(type(value) is str, "Invalid quotation date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError("Invalid quotation date") from None
    require(parsed.isoformat() == value, "Invalid quotation date")
    return parsed


def _money(amount):
    return f"{amount:,.2f}".translate(str.maketrans({",": ".", ".": ","}))


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    quantity: int
    unit: Decimal

    @property
    def total(self):
        with localcontext(_TOTAL_CONTEXT):
            return self.unit * self.quantity


@dataclass(frozen=True)
class Quote:
    number: str
    day: date
    issuer: str
    recipient: str
    currency: str
    items: tuple[Item, ...]

    @property
    def total(self):
        with localcontext(_TOTAL_CONTEXT):
            return sum((item.total for item in self.items), Decimal("0.00"))

    @property
    def total_label(self):
        return f"{_money(self.total)} {self.currency}"

    def table(self):
        return tuple((item.name, str(item.quantity), _money(item.unit), _money(item.total)) for item in self.items)


def _quote(data):
    require(type(data) is dict and set(data) == DOCUMENT_FIELDS, "Unexpected quotation fields")
    number, currency, entries = data["quote_number"], data["currency"], data["items"]
    require(type(number) is str and QUOTE_NUMBER.fullmatch(number), "Invalid quotation number")
    require(type(currency) is str and currency in CURRENCIES, "Unsupported quotation currency")
    require(type(entries) is list and 1 <= len(entries) <= 8, "Quotation requires one to eight line items")
    items = []
    for row in entries:
        require(type(row) is dict and set(row) == ITEM_FIELDS, "Unexpected quotation line fields")
        key, quantity = row["id"], row["quantity"]
        require(type(key) is str and IDENTIFIER.fullmatch(key), "Invalid quotation line identifier")
        require(type(quantity) is int and 1 <= quantity <= 10_000, "Invalid quotation line quantity")
        items.append(Item(key, _label(row["name"]), quantity, _amount(row["unit_price"])))
    require(len({item.id for item in items}) == len(items), "Duplicate quotation line identifier")
    return Quote(number, _date(data["issued_on"]), _label(data["issuer"]), _label(data["recipient"]), currency, tuple(items))


def offer_fixture():
    """Return a reusable Turkish sample with two products and decimal prices."""
    body = json.dumps({"quote_number": "TK-2026-02", "issued_on": "2026-12-15", "issuer": "Örnek Ölçüm Atölyesi",
                       "recipient": "Gölbaşı Araştırma Merkezi", "currency": "TRY",
                       "items": [{"id": "probe", "name": "Ölçüm probu", "quantity": 3, "unit_price": "21.75"},
                                 {"id": "setup", "name": "Kurulum ve eğitim", "quantity": 2, "unit_price": "102.50"}]},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {DATA_NAME: body}, {"source_revisions": {DATA_NAME: sha256(body).hexdigest()}}


def _reportlab():
    try:
        from reportlab.lib.colors import HexColor
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.platypus import Paragraph
    except ImportError:
        raise ValueError("ReportLab is required for Turkish quotation PDF generation") from None
    try:
        pdfmetrics.registerFont(TTFont("HandsDejaVu", str(FONT_ROOT / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("HandsDejaVuBold", str(FONT_ROOT / "DejaVuSans-Bold.ttf")))
    except Exception:
        raise ValueError("Local DejaVu Sans fonts are required for Turkish quotation PDF generation") from None
    return HexColor, A4, ParagraphStyle, Canvas, Paragraph


def _offer_pdf(quote):
    Hex, page, ParagraphStyle, Canvas, Paragraph = _reportlab()
    output = BytesIO()
    canvas = Canvas(output, pagesize=page, invariant=1, pageCompression=0)
    canvas.setTitle(f"Fiyat Teklifi {quote.number}")
    canvas.setAuthor(quote.issuer)
    navy, teal, pale, text, subtle = map(Hex, ("#142537", "#14665D", "#EEF5F6", "#19344B", "#4C6173"))
    canvas.setFillColor(navy)
    canvas.rect(0, 756, page[0], page[1] - 756, fill=1, stroke=0)
    canvas.setFillColor(Hex("#FFFFFF"))
    canvas.setFont("HandsDejaVuBold", 25)
    canvas.drawString(44, 799, "Fiyat Teklifi")
    canvas.setFont("HandsDejaVu", 11)
    canvas.drawString(45, 779, f"{quote.number}  /  {quote.day.isoformat()}")
    canvas.setFont("HandsDejaVu", 11)
    canvas.setFillColor(subtle)
    canvas.drawString(45, 720, "Düzenleyen")
    canvas.drawString(45, 676, "Alıcı")
    canvas.setFillColor(text)
    for label, y in ((quote.issuer, 702), (quote.recipient, 658)):
        size = min(13, 505 / canvas.stringWidth(label, "HandsDejaVuBold", 1))
        canvas.setFont("HandsDejaVuBold", size)
        canvas.drawString(45, y, label)
    canvas.setFillColor(teal)
    canvas.roundRect(44, 610, 507, 29, 4, fill=1, stroke=0)
    canvas.setFillColor(Hex("#FFFFFF"))
    canvas.setFont("HandsDejaVuBold", 10)
    for label, x in (("Kalem", 54), ("Adet", 315), ("Birim fiyat", 423), ("Tutar", 538)):
        (canvas.drawString if x == 54 else canvas.drawRightString)(x, 620, label)
    name_style = ParagraphStyle("Quote item", fontName="HandsDejaVu", fontSize=10, leading=13, textColor=text)
    bottom = 610
    for index, (name, quantity, unit, total) in enumerate(quote.table()):
        paragraph = Paragraph(escape(name), name_style)
        _, height = paragraph.wrap(223, 60)
        row_height = max(36, int(height) + 18)
        bottom -= row_height
        if index % 2 == 0:
            canvas.setFillColor(pale)
            canvas.rect(44, bottom, 507, row_height, fill=1, stroke=0)
        paragraph.drawOn(canvas, 54, bottom + row_height - height - 9)
        canvas.setFillColor(text)
        canvas.setFont("HandsDejaVu", 10)
        for value, x in ((quantity, 315), (unit, 423), (total, 538)):
            canvas.drawRightString(x, bottom + row_height - 18, value)
    total_y = bottom - 41
    canvas.setFillColor(pale)
    canvas.roundRect(303, total_y - 12, 248, 36, 5, fill=1, stroke=0)
    canvas.setFillColor(navy)
    canvas.setFont("HandsDejaVuBold", 11)
    canvas.drawString(315, total_y + 3, "Genel toplam")
    size = min(15, 133 / canvas.stringWidth(quote.total_label, "HandsDejaVuBold", 1))
    canvas.setFont("HandsDejaVuBold", size)
    canvas.drawRightString(538, total_y, quote.total_label)
    canvas.setFont("HandsDejaVu", 9)
    canvas.setFillColor(subtle)
    canvas.drawString(44, 50, "Fiyatlar belirtilen para birimindedir.")
    canvas.showPage()
    canvas.save()
    return output.getvalue(), total_y


def _document_factory():
    try:
        from docx import Document
    except ImportError:
        raise ValueError("python-docx is required for Turkish quotation Word generation") from None
    return Document


def _offer_word(quote):
    Document = _document_factory()
    document = Document()
    properties = document.core_properties
    properties.title = f"Fiyat Teklifi {quote.number}"
    properties.author = quote.issuer
    properties.created = properties.modified = datetime.combine(quote.day, datetime.min.time(), timezone.utc)
    document.add_heading("Fiyat Teklifi", level=0)
    for line in (f"{quote.number} / {quote.day.isoformat()}", f"Düzenleyen: {quote.issuer}", f"Alıcı: {quote.recipient}"):
        document.add_paragraph(line)
    table = document.add_table(rows=0, cols=4)
    table.style = "Light Shading Accent 1"
    for values in (("Kalem", "Adet", f"Birim fiyat ({quote.currency})", f"Tutar ({quote.currency})"), *quote.table()):
        for cell, value in zip(table.add_row().cells, values, strict=True):
            cell.text = value
    document.add_heading(f"Genel toplam: {quote.total_label}", level=2)
    output = BytesIO()
    document.save(output)
    return pack(unpack(output.getvalue()))


def _verify_offer_word(quote, body):
    parts = unpack(body)
    require(parts == unpack(_offer_word(quote)), "Unexpected quotation Word package")
    root = parse(parts["word/document.xml"])
    prefix = f"{{{WORD_NS}}}"
    table = root.find(f".//{prefix}tbl")
    values = [tuple(child.text for child in row.iter(f"{prefix}t")) for row in table.findall(f"{prefix}tr")]
    require(values[1:] == list(quote.table()) and f"Genel toplam: {quote.total_label}" in
            {node.text for node in root.iter(f"{prefix}t")}, "Quotation Word prices differ")


def _verify_offer_pdf(quote, body):
    expected, position = _offer_pdf(quote)
    require(body == expected, "Unexpected Turkish quotation PDF objects")
    actual = " ".join(pdf_text(body).split())
    require(all(fragment in actual for fragment in ("Fiyat Teklifi", quote.number, quote.issuer, quote.recipient,
                                                    quote.total_label)),
            "Turkish quotation PDF text differs")
    # Names end at 54 + 223 pt. Even "10000" starts at 283 pt, so crop in the gap at 280.
    names = "".join(pdf_text(body, columns=(48, 232)).split())
    require(all("".join(item.name.split()) in names for item in quote.items), "Turkish quotation PDF line text differs")
    raster = pdf_pixels(body)
    require(text_ink(raster, position, left=406, right=543) >= 32, "Turkish quotation PDF total visibility differs")
    return {"text": True, "visible": True, "renderer": "Poppler", "width": raster[0], "height": raster[1]}


class OfferProvider:
    """Render a one-page Turkish offer from explicit decimal prices and quantities."""

    name = "office.offer"
    version = "1"

    def __init__(self, *, approved_unit_prices=None, approved_currency=None):
        require(type(approved_unit_prices) is dict and bool(approved_unit_prices)
                and all(type(key) is str and IDENTIFIER.fullmatch(key) for key in approved_unit_prices),
                "A valid host-approved quotation price map is required")
        require(type(approved_currency) is str and approved_currency in CURRENCIES,
                "A valid host-approved quotation currency is required")
        self._currency = approved_currency
        self._prices = {key: _amount(value) for key, value in approved_unit_prices.items()}

    def _values(self, inputs, params):
        require(type(inputs) is dict and set(inputs) == {DATA_NAME}, "Unexpected quotation input documents")
        body = inputs[DATA_NAME]
        require(type(body) is bytes and 0 < len(body) <= 32 * 1024, "Invalid quotation input size")
        require(type(params) is dict and set(params) == {"source_revisions"}, "Unexpected quotation parameters")
        revision = sha256(body).hexdigest()
        require(type(params["source_revisions"]) is dict and params["source_revisions"] == {DATA_NAME: revision},
                "Quotation source revision mismatch")
        quotation = _quote(_decode(body))
        require(quotation.currency == self._currency, "Quotation currency differs from the host-approved currency")
        require({item.id: item.unit for item in quotation.items} == self._prices,
                "Quotation prices differ from the host-approved amounts")
        return quotation, revision

    @staticmethod
    def check_runtime():
        _reportlab()
        _document_factory()

    def preflight(self, inputs, params):
        self._values(inputs, params)
        self.check_runtime()

    def render(self, inputs: dict[str, bytes], params: dict) -> dict[str, bytes]:
        quote, _ = self._values(inputs, params)
        return {PDF_NAME: _offer_pdf(quote)[0], WORD_NAME: _offer_word(quote)}

    def verify(self, inputs: dict[str, bytes], params: dict, outputs: dict[str, bytes]) -> dict:
        quote, revision = self._values(inputs, params)
        require(type(outputs) is dict and set(outputs) == {PDF_NAME, WORD_NAME}
                and all(type(value) is bytes and 0 < len(value) <= MAX_DOCUMENT for value in outputs.values()),
                "Unexpected quotation output files")
        _verify_offer_word(quote, outputs[WORD_NAME])
        evidence = _verify_offer_pdf(quote, outputs[PDF_NAME])
        return {"ok": True, "pdf": evidence, "word_text": True, "currency": quote.currency, "total": f"{quote.total:.2f}",
                "line_count": len(quote.items), "source_revisions": {DATA_NAME: revision}}
