# Glassbox to WORKBENCH

The example reads the synthetic Glassbox workbook, PDF offer and earlier/current web snapshots. Use the `sources/` directory emitted by the genuine Glassbox example. The before comparison is workbook **24 USD**, PDF **22 USD** and web **20 USD**. Updating the local working copy to the archived **18 USD** web revision makes the original HANDS plan stale. A fresh comparison still shows a price conflict. The example supplies **21 USD** as the trusted synthetic business decision.

The observed Glassbox workbook has a formula at `Sales!E42`. HANDS rejects both a direct formula edit and a base-price write to the unreviewed original workbook. The reviewed editable template is separate from Glassbox and declares `Sales!C42` as the editable base. The Office provider changes that base from 20 to 17 while preserving the `C42+4` formula and its dependent values. Quantity stays at 100. The approved unit price of 21 USD produces a 2,100 USD quote.

The new output directory must be absent. It receives:

- `workbench/sales.xlsx`, the verified editable copy with updated formula values and chart cache.
- `workbench/offer-revised.pdf` and `workbench/offer-revised.docx`, both containing the revised quotation.
- `workbench/price-comparison.xlsx` and `workbench/change-report.md`. The report distinguishes original Glassbox input hashes from the reviewed template projection.
- `receipt.json` beside `workbench/`. It is published through a separate HANDS file operation and contains hashes, verification results and counts. The output directory also keeps the synthetic input snapshots and HANDS journal for inspection.

The original archive remains read-only. The only changed input copy is the simulated update from the earlier to the current web snapshot. HANDS pins the actual Glassbox source bytes in its plan before deriving the separate template. The renderer supports the fixed synthetic source structure.

## Independent checks

The example has a standalone mode. The Office provider uses trusted local Poppler for its text and rendered PDF checks. Enable the Senses bridge for an additional read of the updated web comparison, five workbook cells and the PDF price, quantity and total at page and box locations. The receipt's PDF visibility comes from Poppler rendering. Senses independently verifies the cell values and located PDF text.

The optional Cortex bridge uses an explicitly selected Cortex 0.2.0 or 0.3.0 executable and synthetic in-memory Markdown. The bridge checks the exact supported CLI version and reports the actual version in its result. The historical pilot remains intact. The changed price raises `revisit:price-current`. Routing the verified quote produces a new hypothesis draft and leaves it unsaved. The HANDS receipt carries no authority to confirm that hypothesis.

Run the [example](../examples/glassbox_workbench.py) from the HANDS project root with HANDS importable. The standalone command accepts the same source directory and omits the two optional bridge flags.

```sh
python -B -m examples.glassbox_workbench \
  --fixtures "$GLASSBOX_REPORT/sources" --output ./new-workbench-delivery \
  --with-senses --cortex "$VERIFIED_CORTEX_EXECUTABLE"
```

## Required integration check

Set `HANDS_GLASSBOX_FIXTURES` to the archived synthetic sources directory and
`HANDS_GLASSBOX_CORTEX` to the verified Cortex 0.2.0 or 0.3.0 executable. Use a Python
environment with Senses and the Office prerequisites available. Run from the checkout.

```sh
HANDS_REQUIRE_GLASSBOX=1 python3 -B -m unittest discover -s tests -p test_bridge_glassbox.py -v
```

Missing settings fail this check. Normal discovery keeps the bridge optional.
Require the three integration cases and the version validation case to pass without skips and record the fixture digest and
component revisions alongside the log. This checks local synthetic output only.
Customer delivery requires a separate host receipt.
