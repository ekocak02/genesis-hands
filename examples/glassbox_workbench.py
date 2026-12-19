"""Create a reviewed local WORKBENCH copy from archived synthetic Glassbox inputs."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from genesis_hands.core import Engine, HandsError
from genesis_hands.office import WorkbenchProvider, template_inputs

_FILES = {"glassbox-sales.xlsx": "before/sales.xlsx", "glassbox-offer.pdf": "before/offer.pdf",
          "web-earlier.html": "before/prices.html", "web-current.html": "after/prices.html"}
_XML = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_BASIS = "reviewed-workbench-template"
_OLD_DAY, _DAY = "2026-12-14", "2026-12-15"
_WEB = {"source": {"id": "glassbox-price-web", "path": "web-current.html"},
        "selector": {"id": "web-price"}, "options": {"render": "static"}}


def _expect(condition, message):
    if not condition:
        raise ValueError(message)


def _digest(body):
    return sha256(body).hexdigest()


def _revisions(inputs):
    return {name: _digest(data) for name, data in inputs.items()}


def _sole_price(pattern, body):
    values = re.findall(pattern, body)
    _expect(len(values) == 1, "Expected one labeled synthetic price")
    return int(values[0])


def _values(inputs):
    _expect(inputs.keys() == _FILES.keys(), "Expected the four Glassbox source snapshots")
    with ZipFile(BytesIO(inputs["glassbox-sales.xlsx"])) as package:
        book = ET.fromstring(package.read("xl/workbook.xml"))
        _expect([item.attrib.get("name") for item in book.findall("s:sheets/s:sheet", _XML)] == ["Sales"],
                "Expected the original Glassbox Sales sheet")
        sheet = ET.fromstring(package.read("xl/worksheets/sales.xml"))
    cells = {cell.attrib.get("r"): cell for cell in sheet.findall(".//s:c", _XML)}
    _expect(cells["D41"].findtext("s:is/s:t", namespaces=_XML) == "Quantity (units)"
            and cells["E41"].findtext("s:is/s:t", namespaces=_XML) == "Price (USD)"
            and cells["C42"].find("s:f", _XML) is None and cells["D42"].find("s:f", _XML) is None
            and cells["E42"].findtext("s:f", namespaces=_XML) == "C42+4", "Unexpected Glassbox workbook labels or formula")
    base, quantity, unit = (int(cells[cell].findtext("s:v", namespaces=_XML)) for cell in ("C42", "D42", "E42"))
    _expect(base >= 0 and quantity > 0 and unit == base + 4, "Glassbox workbook value does not match its formula")
    pdf = _sole_price(rb"\(Offer price: USD ([0-9]{1,7})\)\s*Tj", inputs["glassbox-offer.pdf"])
    web = rb'<p id="web-price">Price: \$([0-9]{1,7})</p>'
    earlier = _sole_price(web, inputs["web-earlier.html"])
    current = _sole_price(web, inputs["web-current.html"])
    return {"base": base, "quantity": quantity, "workbook": unit, "pdf": pdf,
            "earlier": earlier, "web": current}


class GlassboxWorkbench:
    """Bind original Glassbox bytes while adapting observations to the reviewed Office template."""

    name = "glassbox-workbench"

    def __init__(self, approved_price):
        self.office = WorkbenchProvider(approved_unit_price_usd=approved_price)
        self.version = "1+" + self.office.version
        self.approved_price = approved_price

    def _project(self, inputs, params):
        _expect(params["target"] == "Sales!C42", "Direct formula edits are forbidden")
        _expect(params["template"] == _BASIS, "The editable base requires the separately reviewed template")
        _expect(params["approved_unit_price_usd"] == self.approved_price, "Trusted price approval differs")
        revisions = _revisions(inputs)
        _expect(params["source_revisions"] == revisions, "Original Glassbox source revision changed")
        values = _values(inputs)
        office = template_inputs(base=values["base"], quantity=values["quantity"], reference=values["pdf"],
                                 earlier_web=values["earlier"], current_web=values["web"])
        plan = {"target": "Sales!C42", "approved_unit_price_usd": self.approved_price,
                "source_revisions": _revisions(office)}
        lines = ["", "## Glassbox source revisions", "",
                 "The editable WORKBENCH template is a separate copy derived from these observations.", "",
                 *(f"- `{name}` · SHA-256 `{value}`" for name, value in sorted(revisions.items())), ""]
        return office, plan, "\n".join(lines).encode()

    def render(self, inputs, params):
        office, plan, sources = self._project(inputs, params)
        output = self.office.render(office, plan)
        output["change-report.md"] += sources
        return output

    def verify(self, inputs, params, outputs):
        office, plan, sources = self._project(inputs, params)
        report = outputs["change-report.md"]
        _expect(report.endswith(sources), "Missing or changed Glassbox source revisions")
        base_output = outputs | {"change-report.md": report[:-len(sources)]}
        return self.office.verify(office, plan, base_output) | {"glassbox_revisions": _revisions(inputs)}


def _source_files(root):
    sources = {}
    for name, local in _FILES.items():
        path = root / local
        _expect(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 65536,
                "Expected a bounded archived Glassbox source file")
        sources[name] = path.read_bytes()
    return sources


def _require_failure(call, expected):
    try:
        call()
    except ValueError as error:
        actual = error.code if isinstance(error, HandsError) else str(error)
        if actual == expected:
            return
        raise
    raise ValueError("Expected the operation to be rejected")


def _compare(values):
    return {key: values[key] for key in ("workbook", "pdf", "web", "quantity")}


def _senses_read(senses, root, name, selector, options=None):
    request = {"source": {"id": name, "path": name}, "selector": selector, "options": options or {}}
    result = senses("extract", request, root=root)
    _expect(result.get("ok") is True and result["source"]["revision"] == _digest((root / name).read_bytes()),
            "Senses did not acquire the current source bytes")
    return result


def _cells(senses, root, name, cells):
    found = {}
    for sheet, cell in cells:
        result = _senses_read(senses, root, name, {"sheet": sheet, "cell": cell})
        row, = result["observations"]
        _expect(row["location"] == {"sheet": sheet, "cell": cell} and type(row["value"]) is int,
                "Senses cell value or location changed")
        found[cell] = row["value"]
    return found


def _pdf_values(senses, root, name, labels):
    rows = _senses_read(senses, root, name, {"page": 1}, {"ocr": "auto"})["observations"]
    found = {}
    for label in labels:
        item, = [row for row in rows if row["kind"] == "extraction" and str(row["value"]).startswith(label)]
        location = item["location"]
        _expect(location["page"] == 1 and len(location["bbox"]) == 4
                and location["bbox"][0] < location["bbox"][2] and location["bbox"][1] < location["bbox"][3],
                "Unlocated PDF evidence")
        found[label] = item["value"]
    return found


def _senses_sources(senses, root, before, current):
    book = _cells(senses, root, "glassbox-sales.xlsx", [("Sales", "E42"), ("Sales", "D42")])
    pdf = _pdf_values(senses, root, "glassbox-offer.pdf", ["Offer price:"])
    after = senses("extract", _WEB, root=root)
    changes = senses("compare", _WEB | {"previous": before}, root=root)
    _expect(after.get("ok") is True and changes.get("ok") is True
            and after["source"]["revision"] == _digest((root / "web-current.html").read_bytes()),
            "Senses did not reacquire changed web bytes")
    web, = after["observations"]
    change, = changes["observations"]
    _expect(web["location"]["id"] == "web-price" and web["value"] == f'Price: ${current["web"]}'
            and change["value"]["status"] == "modified" and book == {"E42": current["workbook"], "D42": current["quantity"]}
            and pdf["Offer price:"] == f'Offer price: USD {current["pdf"]}', "Senses did not corroborate the source comparison")
    return change["value"]["status"]


def _senses_output(senses, target, verification):
    cells = _cells(senses, target, "sales.xlsx", [("Sales", name) for name in ("C42", "D42", "E42", "F42")]
                   + [("Audit", "B2")])
    price, quantity, total = (verification[key] for key in ("unit_price_usd", "quantity", "total_usd"))
    _expect(cells == {"C42": price - 4, "D42": quantity, "E42": price, "F42": total, "B2": total},
            "Senses did not verify the WORKBENCH cached values")
    pdf = _pdf_values(senses, target, "offer-revised.pdf", ["Unit price:", "Quantity:", "Total:"])
    _expect(list(pdf.values()) == [f"Unit price: {price}.00 USD", f"Quantity: {quantity}", f"Total: {total}.00 USD"]
            and verification["pdf"]["visible"] is True, "Senses PDF text or separate Poppler visibility differs")
    return cells | {"pdf_visible": True}


class CortexCli:
    def __init__(self, executable):
        self.executable = Path(executable).resolve(strict=True)
        version = self._call("--version").strip()
        _expect(version in ("genesis-cortex 0.2.0", "genesis-cortex 0.3.0"),
                "Expected Cortex 0.2.0 or 0.3.0")
        self.version = version.removeprefix("genesis-cortex ")

    def _call(self, *args, data=None):
        proc = subprocess.run([str(self.executable), *args], input=None if data is None else json.dumps(data),
                              text=True, encoding="utf-8", capture_output=True, timeout=10,
                              env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
        _expect(proc.returncode == 0, "Cortex did not accept the synthetic request")
        return proc.stdout

    def __call__(self, command, data, *, confirm=None):
        args = (command,) if confirm is None else (command, "--confirm", confirm)
        return json.loads(self._call(*args, data=data))


def _memory(cortex, original_price, current_price, verification):
    rows = [
        {"id": "price-earlier", "kind": "fact", "scope": "shared", "date": _OLD_DAY,
         "text": f"Glassbox web price was {original_price} USD."},
        {"id": "pilot", "kind": "decision", "scope": "shared", "date": _OLD_DAY,
         "text": "Glassbox pilot only.", "reason": "The earlier web price justified a pilot.",
         "revisit": ["price-earlier"]},
    ]
    initial = "```cortex\n" + "".join(json.dumps(row) + "\n" for row in rows) + "```\n"
    request = {"markdown": initial, "scope": "shared", "date": _DAY, "origin": "user",
               "proposal": {"id": "price-current", "kind": "fact", "text": f"Glassbox web price now {current_price} USD.",
                            "supersedes": "price-earlier"}}
    observation = cortex("add", request)
    revised = cortex("add", request, confirm=observation["approval"])["markdown"]
    context = {"documents": {"memory": revised}, "query": "Glassbox", "today": _DAY, "audience": "shared"}
    history = {row["id"]: row for row in cortex("context", context | {"as_of": _OLD_DAY})["cards"]}
    current = {row["id"]: row for row in cortex("context", context)["cards"]}
    alert = "revisit:price-current"
    _expect(set(history) == {"price-earlier", "pilot"} and set(current) == {"price-current", "pilot"}
            and alert in current["pilot"]["alerts"]
            and all(history["pilot"][key] == current["pilot"][key] for key in ("text", "reason", "date")),
            "The old Glassbox decision must be preserved and flagged")
    unit, total = verification["unit_price_usd"], verification["total_usd"]
    candidate = cortex("route", {"markdown": revised, "scope": "shared", "date": _DAY, "event": "measurement",
                                 "candidate": {"id": "workbench-candidate", "links": ["pilot"],
                                               "text": f"Glassbox WORKBENCH quote: {unit} USD each, {total} USD total."}})
    kind = candidate["draft"]["record"]["kind"]
    _expect(kind == "hypothesis" and "workbench-candidate" not in revised, "Candidate must remain a draft")
    return {"version": cortex.version, "decision_preserved": True, "alert": alert, "candidate_kind": kind,
            "candidate_saved": False}


def run_bridge(fixtures, destination, *, senses=None, cortex=None):
    destination = Path(destination)
    destination.mkdir(mode=0o700)
    originals = _source_files(Path(fixtures))
    pending = originals | {"web-current.html": originals["web-earlier.html"]}
    inputs = destination / "inputs"
    inputs.mkdir(mode=0o700)
    for name, raw in pending.items():
        (inputs / name).write_bytes(raw)
    before = _values(pending)
    before_senses = senses("extract", _WEB, root=inputs) if senses is not None else None
    if before_senses is not None:
        _expect(before_senses.get("ok") is True and before_senses["source"]["revision"] == _digest(pending["web-current.html"]),
                "Senses did not acquire the original web revision")

    price = 21  # Standalone synthetic business approval, supplied by this trusted example.
    provider = GlassboxWorkbench(price)
    engine = Engine(destination, providers=[provider], allow_new=True)
    params = {"target": "Sales!C42", "template": _BASIS, "approved_unit_price_usd": price,
              "source_revisions": _revisions(pending)}
    request = {"key": "workbench", "target": "workbench", "provider": provider.name, "params": params,
               "inputs": {name: "inputs/" + name for name in pending}}
    plan = engine.preview(request)
    _expect(not (destination / "workbench").exists(), "Preview changed the destination")
    (inputs / "web-current.html").write_bytes(originals["web-current.html"])
    _require_failure(lambda: engine.apply(plan), "stale")

    current = _values(originals)
    _expect(current["web"] != before["web"], "Expected a changed Glassbox web price")
    change = _senses_sources(senses, inputs, before_senses, current) if senses is not None else None
    params = params | {"source_revisions": _revisions(originals)}
    for key, changed, message in (
        ("direct-formula", {"target": "Sales!E42"}, "Direct formula edits are forbidden"),
        ("unreviewed-base", {"template": "original"}, "The editable base requires the separately reviewed template"),
    ):
        invalid = request | {"key": key, "target": key, "params": params | changed}
        _require_failure(lambda: engine.apply(engine.preview(invalid)), message)
        _expect(not (destination / key).exists(), "A denied action published output")

    finalized = engine.preview(request | {"key": "workbench-reviewed", "params": params})
    receipt = engine.apply(finalized)
    _expect(receipt["status"] == "completed", "WORKBENCH delivery did not complete")
    verification = receipt["verification"]
    out = destination / "workbench"
    product = _senses_output(senses, out, verification) if senses is not None else None
    memory = _memory(cortex, before["web"], current["web"], verification) if cortex is not None else None
    _expect(_source_files(Path(fixtures)) == originals and
            all((inputs / name).read_bytes() == raw for name, raw in originals.items()),
            "A source snapshot was changed outside the simulated revision")
    receipt_job = {"key": "workbench-receipt", "operations": [
        {"op": "write", "path": "receipt.json", "text": json.dumps(receipt, indent=2, sort_keys=True) + "\n"},
    ]}
    engine.apply(engine.preview(receipt_job))
    return {"comparison_before": _compare(before), "comparison_current": _compare(current), "business_choice": price,
            "old_plan_rejected": True, "direct_formula_rejected": True, "unreviewed_base_rejected": True,
            "receipt": receipt, "senses": {"source_change": change, "output": product} if senses else None, "cortex": memory}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, required=True, help="Glassbox sources directory")
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    parser.add_argument("--with-senses", action="store_true")
    parser.add_argument("--cortex", type=Path, help="Verified local Cortex 0.2.0 or 0.3.0 executable")
    args = parser.parse_args()
    senses = None
    if args.with_senses:
        from genesis_senses import run as senses
    result = run_bridge(args.fixtures, args.output, senses=senses, cortex=CortexCli(args.cortex) if args.cortex else None)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
