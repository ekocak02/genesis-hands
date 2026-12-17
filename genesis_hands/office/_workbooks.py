"""The narrowly supported WORKBENCH spreadsheet template and its approved changes."""

from dataclasses import dataclass
from decimal import Context, Decimal, localcontext
from html import escape
import re

from ._package import pack, parse, replace_once, require, unpack


S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
XM = "http://schemas.microsoft.com/office/excel/2006/main"
BAR_ID = "{DB62EA7E-07D4-4510-8BC8-52E123222DD3}"
SALES = "xl/worksheets/sheet1.xml"
AUDIT = "xl/worksheets/sheet2.xml"
ARCHIVE = "xl/worksheets/sheet3.xml"
CHART = "xl/charts/chart1.xml"
STYLE = "xl/styles.xml"
BASE_LABEL = "Editable base price (USD)"
CHANGED_PARTS = frozenset({SALES, AUDIT, CHART})
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
SURCHARGE = 4
# Up to 13 whole digits and 2 cents digits, independent of the caller's decimal settings.
_USD_CONTEXT = Context(prec=15)
_FIXED_USD = re.compile(r"(?:0|[1-9][0-9]{0,12})[.][0-9]{2}")


def approved_base(value: int | str) -> int | Decimal:
    message = "A valid host-approved unit price is required"
    if type(value) is str and _FIXED_USD.fullmatch(value):
        value = Decimal(value)
    else:
        require(type(value) is int, message)
    require(SURCHARGE <= value <= 1_000_000 + SURCHARGE, message)
    with localcontext(_USD_CONTEXT):
        return value - SURCHARGE


def xml(body):
    return (XML + body).encode("utf-8")


def relationships(*rows):
    inner = "".join(f'<Relationship Id="rId{i}" Type="{R}/{kind}" Target="{target}"/>'
                    for i, (kind, target) in enumerate(rows, 1))
    return xml(f'<Relationships xmlns="{P}">{inner}</Relationships>')


def number(cell, value, formula=None, style=0):
    f = f"<f>{escape(formula)}</f>" if formula is not None else ""
    attr = f' s="{style}"' if style else ""
    return f'<c r="{cell}"{attr}>{f}<v>{value}</v></c>'


def text(cell, content, style=0):
    attr = f' s="{style}"' if style else ""
    return f'<c r="{cell}"{attr} t="inlineStr"><is><t>{escape(content)}</t></is></c>'


def row(index, *cells):
    return f'<row r="{index}">{"".join(cells)}</row>'


def sheet(rows, tail=""):
    return xml(f'<worksheet xmlns="{S}" xmlns:r="{R}"><sheetData>{"".join(rows)}</sheetData>{tail}</worksheet>')


def _base(names):
    rows = "".join(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>' for i, name in enumerate(names, 1))
    return {
        "_rels/.rels": relationships(("officeDocument", "xl/workbook.xml")),
        "xl/_rels/workbook.xml.rels": relationships(*[("worksheet", f"worksheets/sheet{i}.xml")
                                                      for i in range(1, len(names) + 1)], ("styles", "styles.xml")),
        "xl/workbook.xml": xml(f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets>{rows}</sheets>'
                               '<calcPr calcId="124519" fullCalcOnLoad="1"/></workbook>'),
        STYLE: xml(f'<styleSheet xmlns="{S}"><numFmts count="1"><numFmt numFmtId="164" formatCode="&quot;USD&quot; #,##0.00"/>'
                   '</numFmts><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/>'
                   '<name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill>'
                   '<fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/>'
                   '<top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" '
                   'fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" '
                   'borderId="0" xfId="0"/><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
                   '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
                   '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                   '<dxfs count="1"><dxf><font><color rgb="FF006C4E"/></font></dxf></dxfs></styleSheet>'),
    }


def _types(member_types):
    types = "".join(f'<Override PartName="/{name}" ContentType="{kind}"/>' for name, kind in member_types.items())
    return xml('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
               f'<Default Extension="xml" ContentType="application/xml"/>{types}</Types>')


def _workbook_types(sheets, **extras):
    prefix = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    return _types({"xl/workbook.xml": prefix + "sheet.main+xml", STYLE: prefix + "styles+xml",
                   **{f"xl/worksheets/sheet{i}.xml": prefix + "worksheet+xml" for i in range(1, sheets + 1)}, **extras})


def _point(index, value):
    return f'<c:pt idx="{index}"><c:v>{value}</c:v></c:pt>'


def _chart(price):
    return xml(f'<c:chartSpace xmlns:c="{C}" xmlns:a="{A}"><c:chart><c:plotArea><c:layout/>'
               '<c:lineChart><c:grouping val="standard"/><c:ser><c:idx val="0"/><c:order val="0"/>'
               '<c:tx><c:v>Unit price</c:v></c:tx><c:val><c:numRef><c:f>Sales!$E$42:$E$43</c:f>'
               '<c:numCache><c:formatCode>General</c:formatCode><c:ptCount val="2"/>'
               f'{_point(0, price)}{_point(1, 7)}</c:numCache></c:numRef></c:val></c:ser><c:axId val="1"/>'
               '<c:axId val="2"/></c:lineChart><c:catAx><c:axId val="1"/><c:scaling><c:orientation val="minMax"/>'
               '</c:scaling><c:axPos val="b"/><c:crossAx val="2"/></c:catAx><c:valAx><c:axId val="2"/>'
               '<c:scaling><c:orientation val="minMax"/></c:scaling><c:axPos val="l"/><c:crossAx val="1"/>'
               '</c:valAx></c:plotArea></c:chart></c:chartSpace>')


def _anchor(col, row_num):
    return (f'<xdr:col>{col}</xdr:col><xdr:colOff>0</xdr:colOff>'
            f'<xdr:row>{row_num}</xdr:row><xdr:rowOff>0</xdr:rowOff>')


def _drawing():
    drawing = f'<xdr:wsDr xmlns:xdr="{XDR}" xmlns:a="{A}" xmlns:r="{R}">'
    chart = (f'<xdr:twoCellAnchor><xdr:from>{_anchor(7, 35)}</xdr:from><xdr:to>{_anchor(14, 50)}</xdr:to>'
             '<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="1" name="Price chart"/>'
             '<xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
             f'</xdr:xfrm><a:graphic><a:graphicData uri="{C}"><c:chart xmlns:c="{C}" r:id="rId1"/>'
             '</a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>')
    shape = (f'<xdr:twoCellAnchor><xdr:from>{_anchor(7, 52)}</xdr:from><xdr:to>{_anchor(14, 54)}</xdr:to>'
             '<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="2" name="Keep this note"/><xdr:cNvSpPr txBox="1"/>'
             '</xdr:nvSpPr><xdr:spPr/><xdr:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>Fixture drawing note</a:t>'
             '</a:r></a:p></xdr:txBody></xdr:sp><xdr:clientData/></xdr:twoCellAnchor>')
    return xml(drawing + chart + shape + '</xdr:wsDr>')


def sales_parts(base, quantity, *, editable=True):
    with localcontext(_USD_CONTEXT):
        price = base + SURCHARGE
        total = price * quantity
    parts = _base(("Sales", "Audit", "Archive"))
    table = '<tableParts count="1"><tablePart r:id="rId1"/></tableParts>'
    data_bar = ('<conditionalFormatting sqref="F42"><cfRule type="dataBar" priority="2"><dataBar>'
                '<cfvo type="min"/><cfvo type="max"/><color rgb="FF2A8DAA"/></dataBar><extLst>'
                f'<ext xmlns:x14="{X14}" uri="{{B025F937-C7B1-47D3-B67F-A62EFF666E3E}}"><x14:id>{BAR_ID}</x14:id>'
                '</ext></extLst></cfRule></conditionalFormatting>')
    data_bar_extension = (f'<extLst><ext xmlns:x14="{X14}" uri="{{78C0D931-6437-407d-A8EE-F0AAD7539E65}}">'
                          f'<x14:conditionalFormattings><x14:conditionalFormatting xmlns:xm="{XM}">'
                          f'<x14:cfRule type="dataBar" id="{BAR_ID}"><x14:dataBar minLength="0" maxLength="100" border="1">'
                          '<x14:cfvo type="autoMin"/><x14:cfvo type="autoMax"/><x14:borderColor rgb="FF2A8DAA"/>'
                          '</x14:dataBar></x14:cfRule><xm:sqref>F42</xm:sqref></x14:conditionalFormatting>'
                          '</x14:conditionalFormattings></ext></extLst>')
    features = ('<conditionalFormatting sqref="E42:E43"><cfRule type="cellIs" dxfId="0" priority="1" '
                'operator="greaterThanOrEqual"><formula>20</formula></cfRule></conditionalFormatting>'
                + data_bar + '<dataValidations count="1"><dataValidation type="whole" operator="between" sqref="C42">'
                '<formula1>0</formula1><formula2>1000000</formula2></dataValidation></dataValidations>'
                '<drawing r:id="rId2"/>' + table + data_bar_extension)
    sales_rows = [row(37, text("A37", "Item"), text("B37", "Group")),
                  row(38, text("A38", "A"), text("B38", "East")), row(39, text("A39", "B"), text("B39", "West")),
                  row(41, text("C41", BASE_LABEL if editable else "Base price (USD)", 2), text("D41", "Quantity", 2),
                      text("E41", "Unit price", 2), text("F41", "Line total", 2)),
                  row(42, number("C42", base, style=1), number("D42", quantity), number("E42", price, "C42+4", 1),
                      number("F42", total, "D42*E42", 1)), row(43, number("E43", 7, "2+5", 1))]
    parts.update({
        SALES: sheet(sales_rows, features),
        AUDIT: sheet([row(1, text("A1", "Audit")), row(2, number("B2", total, "Sales!F42", 1)), row(3, number("B3", 6, "3*2"))]),
        ARCHIVE: sheet([row(1, text("A1", "Unrelated archive")), row(2, number("B2", 314))]),
        "xl/worksheets/_rels/sheet1.xml.rels": relationships(("table", "../tables/table1.xml"), ("drawing", "../drawings/drawing1.xml")),
        "xl/tables/table1.xml": xml(f'<table xmlns="{S}" id="1" name="Catalog" displayName="Catalog" ref="A37:B39" '
                                    'totalsRowShown="0"><autoFilter ref="A37:B39"/><tableColumns count="2">'
                                    '<tableColumn id="1" name="Item"/><tableColumn id="2" name="Group"/>'
                                    '</tableColumns><tableStyleInfo name="TableStyleMedium2" showRowStripes="1"/></table>'),
        "xl/drawings/drawing1.xml": _drawing(),
        "xl/drawings/_rels/drawing1.xml.rels": relationships(("chart", "../charts/chart1.xml")),
        CHART: _chart(price),
        "[Content_Types].xml": _workbook_types(3, **{
            "xl/tables/table1.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml",
            "xl/drawings/drawing1.xml": "application/vnd.openxmlformats-officedocument.drawing+xml",
            CHART: "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
        }),
    })
    return parts


def _read_number(parts, member, address, formula, *, money=False):
    root = parse(parts[member])
    cell = root.find(f'.//{{{S}}}c[@r="{address}"]')
    require(cell is not None and cell.findtext(f"{{{S}}}f") == formula, "Unexpected workbook formula or cell")
    value = cell.findtext(f"{{{S}}}v") or ""
    if money and _FIXED_USD.fullmatch(value):
        return Decimal(value)
    require(value.isascii() and value.isdigit() and len(value) <= 13, "Unexpected workbook numeric value")
    return int(value)


@dataclass(frozen=True)
class Price:
    base: int | Decimal
    quantity: int

    @property
    def unit(self):
        with localcontext(_USD_CONTEXT):
            return self.base + SURCHARGE

    @property
    def total(self):
        with localcontext(_USD_CONTEXT):
            return self.quantity * self.unit


def validate_sales(body):
    parts = unpack(body)
    require(SALES in parts, "Sales worksheet is missing")
    base = _read_number(parts, SALES, "C42", None, money=True)
    quantity = _read_number(parts, SALES, "D42", None)
    require(base <= 1_000_000 and 1 <= quantity <= 1_000_000, "Workbook input exceeds approved numeric range")
    require(parts == sales_parts(base, quantity), "Workbook is outside the reviewed editable template")
    return parts, Price(base, quantity)


def revise_sales(parts, before, after):
    sales = parts[SALES]
    for address, old, new, formula in (("C42", before.base, after.base, None), ("E42", before.unit, after.unit, "C42+4"),
                                        ("F42", before.total, after.total, "D42*E42")):
        sales = replace_once(sales, number(address, old, formula, 1).encode(), number(address, new, formula, 1).encode())
    audit = replace_once(parts[AUDIT], number("B2", before.total, "Sales!F42", 1).encode(),
                         number("B2", after.total, "Sales!F42", 1).encode())
    chart = replace_once(parts[CHART], _point(0, before.unit).encode(), _point(0, after.unit).encode())
    return pack(parts | {SALES: sales, AUDIT: audit, CHART: chart})


def verify_sales(original, body, expected):
    actual = unpack(body)
    require(set(original) == set(actual), "Sales workbook member set changed")
    changed = sorted(name for name in actual if actual[name] != original[name])
    require(set(changed) <= CHANGED_PARTS, "Unapproved changes to Sales workbook parts")
    require(actual == sales_parts(expected.base, expected.quantity), "Sales workbook values or structure differ")
    require(_read_number(actual, SALES, "E42", "C42+4", money=True) == expected.unit
            and _read_number(actual, SALES, "F42", "D42*E42", money=True) == expected.total
            and _read_number(actual, AUDIT, "B2", "Sales!F42", money=True) == expected.total,
            "Stored formula values failed independent calculation")
    return changed


def comparison_body(prices):
    parts = _base(("Comparison",))
    rows = [row(1, text("A1", "Source", 2), text("B1", "Unit price (USD)", 2))]
    for i, (name, amount) in enumerate(prices, 2):
        rows.append(row(i, text(f"A{i}", name), number(f"B{i}", amount, style=1)))
    parts[SALES] = sheet(rows)
    parts["[Content_Types].xml"] = _workbook_types(1)
    return pack(parts)


def verify_comparison(body, prices):
    parts = unpack(body)
    require(parts == unpack(comparison_body(prices)), "Unexpected comparison workbook")
    root = parse(parts[SALES])
    for i, (label, value) in enumerate(prices, 2):
        text_node = root.find(f'.//{{{S}}}c[@r="A{i}"]/{{{S}}}is/{{{S}}}t')
        require(text_node is not None and text_node.text == label and _read_number(parts, SALES, f"B{i}", None, money=True) == value,
                "Comparison evidence differs")
