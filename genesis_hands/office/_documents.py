"""Deterministic quotation documents and independent Poppler evidence."""

from html import escape
import re
import subprocess

from ._package import MAX_DOCUMENT, pack, parse, require, unpack


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WIDTH, HEIGHT = 612, 792
BASELINES = (721, 670, 635, 600)
TEXT_TOOL = "/usr/bin/pdftotext"
RASTER_TOOL = "/usr/bin/pdftoppm"


def pdf_bytes(stream):
    """Wrap an ASCII content stream in a valid one-page PDF."""
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] /Resources "
        "<< /Font << /F1 4 0 R >> >> /Contents 5 0 R >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    )
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for position in offsets:
        output.extend(f"{position:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(output)


def make_pdf(lines):
    stream = []
    for index, (line, y) in enumerate(zip(lines, BASELINES)):
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        font_size = 22 if index == 0 else 14
        stream.append(f"BT /F1 {font_size} Tf 0 g 1 0 0 1 72 {y} Tm ({safe}) Tj ET")
    return pdf_bytes("\n".join(stream).encode("ascii"))


def _usd(amount):
    return f"{amount}.00" if type(amount) is int else str(amount)


def offer_lines(price):
    return ("Revised Offer", f"Unit price: {_usd(price.unit)} USD", f"Quantity: {price.quantity}",
            f"Total: {_usd(price.total)} USD")


def reference_pdf(price):
    return make_pdf(("Reference Offer", f"Reference unit price: {price}.00 USD"))


def read_reference_pdf(body):
    matches = re.findall(rb"\(Reference unit price: ([0-9]{1,7})\.00 USD\)", body)
    require(len(matches) == 1, "Reference PDF is outside the supported template")
    value = int(matches[0])
    require(body == reference_pdf(value), "Reference PDF is outside the supported template")
    return value


def web_document(price):
    return (f'<!doctype html>\n<html lang="en"><title>Reference price</title>'
            f'<body><output id="unit-price" data-currency="USD">{price}.00</output></body></html>\n').encode()


def read_web_document(body):
    matches = re.findall(rb'<output id="unit-price" data-currency="USD">([0-9]{1,7})\.00</output>', body)
    require(len(matches) == 1, "HTML price is outside the supported template")
    price = int(matches[0])
    require(body == web_document(price), "HTML price is outside the supported template")
    return price


def _poppler(command, body):
    require(type(body) is bytes and 0 < len(body) <= MAX_DOCUMENT, "Invalid quotation PDF size")
    try:
        result = subprocess.run(command, input=body, capture_output=True, timeout=10, check=False,
                                env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/nonexistent",
                                     "XDG_CACHE_HOME": "/nonexistent", "XDG_CONFIG_HOME": "/nonexistent"})
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Local Poppler evidence is unavailable") from None
    require(result.returncode == 0, "Poppler could not inspect the quotation PDF")
    return result.stdout


def pdf_text(body, *, columns=None):
    crop = [] if columns is None else ['-r', '72', '-x', str(columns[0]), '-W', str(columns[1]), '-H', '1200']
    try:
        return _poppler([TEXT_TOOL, "-layout", "-enc", "UTF-8", *crop, "-", "-"], body).decode("utf-8")
    except UnicodeError:
        raise ValueError("Invalid quotation PDF text") from None


def pdf_pixels(body):
    image = _poppler([RASTER_TOOL, "-f", "1", "-l", "1", "-singlefile", "-r", "72", "-"], body)
    match = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\n", image)
    require(match, "Unexpected quotation PDF raster")
    width, height = int(match[1]), int(match[2])
    require(0 < width <= 1200 and 0 < height <= 1200 and len(image) - match.end() == 3 * width * height,
            "Unexpected quotation PDF raster")
    return width, height, memoryview(image)[match.end():]


def text_ink(raster, y, *, left=68, right=470, above=22):
    width, height, rgb = raster
    baseline = height - int(y)
    coverage = 0
    for line in range(max(0, baseline - above), min(height, baseline + 5)):
        start = 3 * (line * width + left)
        stop = 3 * (line * width + min(right, width))
        coverage += sum(1 for column in range(start, stop, 3)
                        if max(rgb[column:column + 3]) < 180)
    return coverage


def verify_pdf(body, lines):
    # Permit the synthetic white and clipped cases to reach Poppler while excluding extra PDF objects.
    stream = re.search(rb"\nstream\n(.{1,4096}?)\nendstream\n", body, re.S)
    require(stream and body == pdf_bytes(stream[1]), "Unsupported quotation PDF objects")
    text = pdf_text(body)
    seen = tuple(line.strip() for line in text.splitlines() if line.strip())
    require(seen == lines, "Quotation PDF text differs")
    pixels = pdf_pixels(body)
    require(pixels[:2] == (WIDTH, HEIGHT) and all(text_ink(pixels, y) >= 32 for y in BASELINES)
            and pixels == pdf_pixels(make_pdf(lines)), "Quotation PDF visibility differs")
    require(body == make_pdf(lines), "Unexpected quotation PDF objects")
    return {"text": True, "visible": True, "renderer": "Poppler", "width": WIDTH, "height": HEIGHT}


def word_body(lines):
    title_style = '<w:pPr><w:pStyle w:val="Title"/></w:pPr>'
    paragraphs = "".join(f'<w:p>{title_style if i == 0 else ""}<w:r><w:t>{escape(line)}</w:t></w:r></w:p>'
                         for i, line in enumerate(lines))
    document = (f'<w:document xmlns:w="{W}"><w:body>{paragraphs}<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
                '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
                '</w:sectPr></w:body></w:document>').encode()
    return pack({
        "[Content_Types].xml": b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                             b'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                             b'<Override PartName="/word/document.xml" '
                             b'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "_rels/.rels": (f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         f'<Relationship Id="rId1" Type="{R}/officeDocument" Target="word/document.xml"/>'
                         '</Relationships>').encode(),
        "word/document.xml": document,
    })


def verify_word(body, lines):
    parts = unpack(body)
    require(parts == unpack(word_body(lines)), "Unexpected Word document parts")
    root = parse(parts["word/document.xml"])
    actual = tuple(node.text for node in root.findall(f".//{{{W}}}t"))
    require(actual == lines, "Quotation Word text differs")


def markdown_body(before, after, comparisons, revisions):
    header = ("# WORKBENCH change report\n\n"
              f"Sales!C42 (editable base): {_usd(before.base)} → {_usd(after.base)} USD\n\n"
              "Sales!E42 formula retained: `=C42+4`.\n\n"
              f"Approved unit price: {_usd(after.unit)} USD. Quantity: {after.quantity}. Total: {_usd(after.total)} USD.\n\n"
              "| Observation | Unit price (USD) |\n| --- | ---: |\n")
    rows = "".join(f"| {name} | {_usd(value)} |\n" for name, value in comparisons)
    pins = "\n## Input revisions\n\n" + "".join(f"- `{name}` `{digest}`\n" for name, digest in sorted(revisions.items()))
    return (header + rows + pins).encode("utf-8")
