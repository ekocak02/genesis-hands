# Web price drafts

The web providers read a fixed synthetic price fixture at an explicit `http://127.0.0.1:PORT` origin chosen by the trusted caller. They produce a local artifact called `draft`. The artifact records the instance and target revision, the observed and proposed prices, and both source evidence revisions. They support whole USD amounts.

| Provider | Target observation | Runtime |
|---|---|---|
| `web-api-draft` 1.0.0 | Read the fixture JSON state and require its ETag to match the state revision. | Python standard library |
| `web-playwright-draft` 1.0.0 | Read the fixture form and fill its numeric control in a fresh Chromium context. | Playwright 1.48+ and an explicitly selected local Chromium |

Both providers implement `render(inputs, params) -> dict[str, bytes]` and `verify(inputs, params, outputs) -> dict`. Verification re-reads the fixture and compares the canonical draft bytes. A different target revision or an invalid artifact raises `ValueError`. The Playwright provider loads only the fixture document through a bounded HTTP read. The context blocks subresources, form submission, socket connections and other requests. A site script that attempts to autosave during input receives no write access. Run the browser under host-enforced file and network isolation when enforcing those boundaries.

## Use with Senses 22D

Pass HTML bytes as the logical `page` input and UTF-8 JSON from `genesis_senses.web.compare_page` as the logical `evidence` input. A trusted caller obtains the current page and uses its Senses result. HANDS checks the page hash, both located observations of `id="price"` and agreement on the amount and unit. A newer page, absent view, changed price or malformed observation stops the draft. The observed price is evidence for review. The separately supplied `price` is the proposed business choice.

```python
import json
from genesis_hands.web import ApiDraftProvider, PlaywrightDraftProvider
from genesis_senses.web import compare_page

evidence = compare_page(
    current_html,
    selectors={"price": {"id": "price"}},
    browser=True,
    settings={"chromium": chromium},
)
inputs = {"page": current_html, "evidence": json.dumps(evidence).encode("utf-8")}
params = {"expected_revision": "r0", "price": 21}

api = ApiDraftProvider(fixture_origin)
browser = PlaywrightDraftProvider(fixture_origin, chromium=chromium)
api_draft = api.render(inputs, params)
assert api.verify(inputs, params, api_draft)["status"] == "verified"
browser_draft = browser.render(inputs, params)
```

`fixture_origin` and `chromium` are trusted configuration. The read batch can be repeated with the same HTML, evidence, parameters and unchanged fixture to produce the same bytes. The provider checks that the evidence agrees with the supplied source hash and observation shape. The caller is responsible for the freshness and provenance of the source evidence. Senses is optional for the HANDS provider at runtime. The example uses it to produce these inputs.

## Recover a simulated lost response

The optional fixture method `apply_fixture` requires a trusted `allow_fixture_write=True` constructor selection, a caller-supplied operation ID and a separate approval digest exactly matching the draft bytes. The method family accepts this demo fixture's endpoints. It sends an `If-Match` and stable idempotency key with one POST and confirms only from an independent operation receipt and current target read. A changed fixture or revision stops that operation. An already equal price sends no POST.

`recover_fixture(draft_bytes, operation_id=...)` performs only reads. When the fixture cannot supply matching evidence, it returns `{"status":"uncertain"}`. The same provider instance tracks which operation IDs it has attempted and rechecks their receipts on a repeated call. The fixture also remembers operation keys while it is running. Both use in-memory state. Restart and external service handling require the caller's durable journal.

Run the [loopback example](../examples/web_drafts.py) with a local Chromium already available.

```sh
python -B -m examples.web_drafts --chromium "$CHROMIUM"
python -B -m examples.web_drafts --chromium "$CHROMIUM" --demonstrate-recovery
```
