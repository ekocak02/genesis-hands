# Office providers

The office module returns document bytes to the caller. The action engine owns source and destination paths, trusted authorization, revision checks, writes, receipts, and recovery. These providers can also be called directly with synthetic data.

## Reviewed WORKBENCH workbook

```python
from genesis_hands.office import WorkbenchProvider, fixture

inputs, params = fixture()
provider = WorkbenchProvider(approved_unit_price_usd=21)
outputs = provider.render(inputs, params)
verification = provider.verify(inputs, params, outputs)
```

`workbench.office` version `2` consumes `sales.xlsx`, `current-offer.pdf`, `web-before.html`, and `web-current.html`. Parameters are `target`, `approved_unit_price_usd`, and `source_revisions`. The target is `Sales!C42`. The amount is in USD. `source_revisions` maps every input name to its SHA-256 hex digest. The trusted application must supply the constructor price from its approval policy. The provider requires the requested amount to match that independently approved price during both rendering and verification.

Pass an integer for whole dollars or an ASCII string with exactly two fractional digits, such as `"25.72"`. Both forms accept prices from 4.00 through 1000004.00 inclusive. Floats, signs, whitespace, leading zeros, exponents and rounding are unsupported. Use the same representation in the host policy and the request. For example, `21` and `"21.00"` are distinct approvals. Integer requests retain integer receipt fields. String requests produce fixed-point strings for both amounts. Quantity remains an integer from 1 through 1000000. The largest supported total is 1000004000000.00 USD.

```python
provider = WorkbenchProvider(approved_unit_price_usd="25.72")
params = params | {"approved_unit_price_usd": "25.72"}
outputs = provider.render(inputs, params)
verification = provider.verify(inputs, params, outputs)
assert verification["unit_price_usd"] == "25.72"
assert verification["total_usd"] == "2572.00"
```

For arithmetic, first check the original approval against the receipt, including
its JSON type. Both `unit_price_usd` and `total_usd` use the approval's type.
Convert verified amounts once at the consumer boundary. For integer dollars
multiply by 100. For canonical strings remove the decimal point and parse the
digits as an integer. For example, `"25.72"` and `"2572.00"` yield 2572 and
257200 cents. Reject mixed types and floats. Keep the original typed values
for authorization and audit. This contract applies only to WORKBENCH v2.

The reviewed spreadsheet stores numeric values and keeps the original validation rule for manual whole-dollar entry in C42. For example, approving `"25.72"` through the provider writes 21.72 into C42 and leaves E42 at `C42+4`. Excel manual entry in C42 still accepts only whole dollars. A generated sales workbook can be used as the next input after pinning its new revision. A spreadsheet editor may rewrite the package outside the supported template. Refresh reviewed provider pins and generate a new preview after upgrading.

The fixture distinguishes the original workbook price, existing offer, two web observations, and the separately approved amount. The fixed surcharge is 4 USD. For an approved unit price of 21 USD, it changes C42 from 20 to 17, preserves `Sales!E42 = C42+4`, and updates the formula caches for E42, F42 and Audit!B2. It refreshes the affected point in the price chart. The calculation and audit expect 100 units and 2,100 USD for the example. Unaffected ZIP members retain equal uncompressed bytes. Unsupported or unmarked templates and requests to replace the E42 formula stop with `ValueError`.

The five outputs are `sales.xlsx`, `offer-revised.pdf`, `offer-revised.docx`, `price-comparison.xlsx`, and `change-report.md`. Output names are relative logical keys in the target bundle. `sales.xlsx` can therefore be both an input name and a new file in a distinct output bundle. Verification reads formula text, cached values, chart points, unrelated sheet and package members, comparison observations, Word text, and PDF content. The strict templates are designed for this workflow. Other workbooks, arbitrary formulas, external links, macro-enabled packages, and foreign PDF or HTML layouts are outside this provider's supported input formats.

`template_inputs(base=..., quantity=..., reference=..., earlier_web=..., current_web=...)` can create a new reviewed projection from authorized observations. Input values are validated integers. Hosts retain and pin the original source revisions separately when they derive these observations from other files. The projection does not add editing permission to an original workbook.

## Reusable Turkish quotation

```python
from genesis_hands.office import OfferProvider, offer_fixture

inputs, params = offer_fixture()
provider = OfferProvider(approved_currency="TRY", approved_unit_prices={"probe": "21.75", "setup": "102.50"})
outputs = provider.render(inputs, params)
verification = provider.verify(inputs, params, outputs)
```

`office.offer` version `1` accepts one `quote-data.json` source with fields `quote_number`, `issued_on`, `issuer`, `recipient`, `currency`, and `items`. Dates use ISO `YYYY-MM-DD`. Currency is `TRY`, `USD`, or `EUR`. Each of one to eight items includes a unique lowercase `id`, a Turkish or Latin `name`, a positive integer `quantity`, and a nonnegative two-place decimal string as `unit_price`. The verification sum uses exact decimal multiplication. The prices in the sample yield 270.25 TRY.

The parameter object contains `source_revisions`, with the exact SHA-256 of `quote-data.json`. The trusted constructor requires an explicit `approved_currency` and a nonempty `approved_unit_prices` mapping for the whole set of item IDs and prices. Preview, rendering and verification require both the currency and prices to match. Existing hosts must add the currency to their approval policy. A document edit needs a new digest and the corresponding authorization.

The outputs are `teklif.pdf` and `teklif.docx`. The PDF uses ReportLab, Turkish Unicode glyphs and a one-page item table. Word uses python-docx and an editable table. `pip install 'genesis-hands[documents]'` enables the optional Python libraries in an approved environment. The PDF generator expects local DejaVu Sans regular and bold fonts under `/usr/share/fonts/truetype/dejavu`. The provider returns a fixed-format bundle suitable for review and storage.

## Free-form documents

The [genesis-belge skill](../genesis_hands/skill_documents/SKILL.md) tells an agent how to write other Word, PDF and Excel files directly with python-docx, ReportLab and openpyxl. It is not a provider: there is no approval, price lock or receipt. Copy the file to `genesis-belge/SKILL.md` in your assistant's skill directory.

```sh
pip install '.[documents]' /path/to/genesis-senses
python -m examples.documents teklif-synthetic
```

The defaults are DejaVu Sans from `/usr/share/fonts/truetype/dejavu` and the current directory. Use `--font` for another TrueType font. Checks need Poppler. Reading a value back needs Genesis Senses. Workbooks written by openpyxl hold formulas without results until a spreadsheet application calculates them.

## PDF checks and synthetic examples

Both providers verify PDF text and independently inspect a Poppler page raster. WORKBENCH additionally compares the actual raster against the expected quotation and checks for visible ink on each required row. The tests include hidden white and clipped totals whose text still extracts. The reusable provider verifies the exact generated PDF objects and checks the amount region in the raster. Verification needs `/usr/bin/pdftotext` and `/usr/bin/pdftoppm`. The commands use stdin/stdout, a minimal environment and a bounded timeout. Missing tools or mismatched evidence raise `ValueError`.

Run these commands from a source checkout. Each example creates a fresh directory after verification.

```sh
python -m examples.office_workbench workbench-synthetic
python -m examples.office_workbench offer-synthetic --offer
python -m unittest discover -s tests -p 'test_office*.py' -v
```
