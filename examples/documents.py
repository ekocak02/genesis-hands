"""Build one synthetic Turkish offer as Word, PDF and Excel, then read the files back.

Run with the documents extra installed: python -m examples.documents OUTPUT_DIRECTORY
"""

import argparse
import csv
from decimal import Decimal
import io
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from openpyxl import Workbook, load_workbook
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

SOURCE = """Ürün,Adet,Birim fiyat
Çalışma ışığı,2,149.90
Şarj ünitesi,3,89.50
İğne oyalı örtü,1,420.00
"""
HEADINGS = ("Ürün", "Adet", "Birim fiyat (TL)", "Tutar (TL)")
DEFAULT_FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")


def read_rows(text):
    return [(row["Ürün"], int(row["Adet"]), Decimal(row["Birim fiyat"])) for row in csv.DictReader(io.StringIO(text))]


def turkish(amount):
    return f"{amount:,.2f}".translate(str.maketrans(",.", ".,"))


def cells(rows):
    return [(name, str(count), turkish(price), turkish(count * price)) for name, count, price in rows]


def write_workbook(path, rows):
    book = Workbook()
    sheet = book.active
    sheet.title = "Teklif"
    sheet.append(HEADINGS)
    for index, (name, count, price) in enumerate(rows, 2):
        sheet.append([name, count, price, f"=B{index}*C{index}"])
        sheet.cell(index, 1).data_type = "s"
    last = len(rows) + 1
    sheet.append(["Toplam", None, None, f"=SUM(D2:D{last})"])
    for row in sheet.iter_rows(min_row=2, min_col=3, max_col=4):
        for cell in row:
            cell.number_format = "#,##0.00"
    sheet.column_dimensions["A"].width = 28
    book.save(path)


def write_word(path, rows, total):
    document = Document()
    document.add_heading("Teklif", 0)
    table = document.add_table(rows=0, cols=len(HEADINGS), style="Table Grid")
    for values in (HEADINGS, *cells(rows)):
        for cell, value in zip(table.add_row().cells, values, strict=True):
            cell.text = value
    document.add_paragraph(f"Toplam: {turkish(total)} TL")
    document.save(path)


def write_pdf(path, rows, total, font):
    pdfmetrics.registerFont(TTFont("Belge", str(font)))
    text = ParagraphStyle("text", fontName="Belge", fontSize=10, leading=14)
    title = ParagraphStyle("title", parent=text, fontSize=18, leading=24)
    body = [[Paragraph(escape(value), text) for value in values] for values in (HEADINGS, *cells(rows))]
    table = Table(body, repeatRows=1, style=[("GRID", (0, 0), (-1, -1), 0.5, "#888888")])
    SimpleDocTemplate(str(path), title="Teklif").build(
        [Paragraph("Teklif", title), Spacer(1, 12), table, Spacer(1, 12), Paragraph(f"Toplam: {turkish(total)} TL", text)])


def build(directory, source=SOURCE, font=DEFAULT_FONT):
    directory = Path(directory)
    rows = read_rows(source)
    total = sum(count * price for _, count, price in rows)
    paths = {kind: directory / f"teklif.{kind}" for kind in ("xlsx", "docx", "pdf")}
    write_workbook(paths["xlsx"], rows)
    write_word(paths["docx"], rows, total)
    write_pdf(paths["pdf"], rows, total, font)

    sheet = load_workbook(paths["xlsx"])["Teklif"]
    if [sheet.cell(row, 1).value for row in range(2, len(rows) + 2)] != [name for name, _, _ in rows]:
        raise ValueError("The workbook does not match the source")
    table = Document(paths["docx"]).tables[0]
    if [tuple(cell.text for cell in row.cells) for row in table.rows[1:]] != cells(rows):
        raise ValueError("The Word table does not match the source")
    return paths, total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--font", type=Path, default=DEFAULT_FONT, help="TrueType font with Turkish letters")
    options = parser.parse_args()
    options.directory.mkdir(parents=True, exist_ok=True)
    created, amount = build(options.directory, font=options.font)
    print("\n".join(str(path) for path in created.values()))
    print(f"Toplam: {turkish(amount)} TL")
