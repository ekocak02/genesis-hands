"""Two reusable synthetic Workshop examples with no package installation."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from genesis_hands import Engine, HandsError
from genesis_hands.workshop import CandidateProvider, Catalog, Tool, test_candidate
from genesis_hands.workshop.host import activate, read_policy


def workflow(root):
    source = root / "orders.csv"
    source.write_text(
        "sku;şehir;fiyat;adet;durum;not\n001;Ankara;21,00;3;onaylı;demo\n002;İzmir;15,50;2;taslak;demo\n",
        encoding="utf-8")
    definition = {
        "name": "verified-orders", "inputs": ["source"],
        "steps": [
            {"id": "orders", "capability": "data.orders", "provider": "csv-orders",
             "inputs": {"orders": "input/source"}, "params": {}},
            {"id": "checksum", "capability": "file.sha256", "provider": "workshop-sha256",
             "inputs": {"source": "orders/table.csv"}, "params": {}},
        ],
        "outputs": {"orders.csv": "orders/table.csv", "orders.sha256.txt": "checksum/sha256.txt"},
    }
    policy = read_policy({"root": str(root), "allow_new": True, "providers": ["csv-orders", "workshop-sha256"],
                          "workflows": [definition]})
    engine = Engine(root, providers=activate(policy), allow_new=True)
    receipts = []
    for index in (1, 2):
        request = {"key": f"orders-{index}", "provider": definition["name"], "inputs": {"source": source.name},
                   "params": {}, "target": f"bundle-{index}"}
        plan = engine.preview(request)
        target = root / request["target"]
        if target.exists():
            raise RuntimeError("Preview changed the target.")
        receipt = engine.apply(plan)
        table = (target / "orders.csv").read_bytes()
        checksum = (target / "orders.sha256.txt").read_text(encoding="ascii").strip()
        if sha256(table).hexdigest() != checksum or receipt["status"] != "completed":
            raise RuntimeError("The checked data bundle differs.")
        receipts.append({"status": receipt["status"], "checked_outputs": 2})
    return {"workflow": definition["name"], "capabilities": ["data.orders", "file.sha256"], "runs": receipts}


def candidate_source(version, method):
    return (
        f"name, version = 'synthetic-text', {version!r}\n"
        f"def render(inputs, params): return {{'result.txt': inputs['source'].{method}()}}\n"
        "def verify(inputs, params, outputs):\n"
        "    if outputs != render(inputs, params): raise ValueError('content differs')\n"
        "    return {'ok': True}\n"
    )


def reviewed_candidate(path, expected):
    case = {"inputs": {"source": b"Abc"}, "params": {}, "expected": {"result.txt": expected}}
    receipt = test_candidate(path, [case], allow=True)
    record = Tool("text.case", receipt["provider"], receipt["version"], receipt["artifact_sha256"],
                  state="reviewed", targets=(".txt",), effects=("read", "create"), recovery="reversible")
    catalog = Catalog([record])
    # In this synthetic workflow the trusted program acts as reviewer.
    # The candidate and the operation request cannot supply either grant.
    provider = CandidateProvider(path, receipt, allow=True)
    return catalog.activate(record.key, provider, artifact=path.read_bytes(), grants={record.pin}), receipt


def candidate(root):
    source = root / "candidate.py"
    source.write_text(candidate_source("1", "upper"), encoding="utf-8")
    (root / "sample.txt").write_bytes(b"Abc")
    first, first_test = reviewed_candidate(source, b"ABC")
    engine = Engine(root, providers=[first], allow_new=True)
    request = {"key": "first", "provider": first.name, "inputs": {"source": "sample.txt"}, "params": {}, "target": "v1"}
    first_receipt = engine.apply(engine.preview(request))
    pending = engine.preview(request | {"key": "next", "target": "next"})
    source.write_text(candidate_source("2", "lower"), encoding="utf-8")
    second, second_test = reviewed_candidate(source, b"abc")
    fresh = Engine(root, providers=[second], allow_new=True)
    try:
        fresh.apply(pending)
    except HandsError as error:
        stale = error.code
    else:
        raise RuntimeError("A plan for the previous candidate version was accepted.")
    second_receipt = fresh.apply(fresh.preview(request | {"key": "next", "target": "next"}))
    if (root / "v1/result.txt").read_bytes() != b"ABC" or (root / "next/result.txt").read_bytes() != b"abc":
        raise RuntimeError("Candidate outputs differ.")
    return {"tests": [first_test, second_test], "calls": [first_receipt["status"], second_receipt["status"]],
            "old_plan_error": stale, "identity_changed": first.version != second.version}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("demo", choices=("workflow", "candidate", "both"), default="both", nargs="?")
    args = parser.parse_args()
    selected = (workflow, candidate) if args.demo == "both" else (workflow,) if args.demo == "workflow" else (candidate,)
    result = {}
    for run in selected:
        with TemporaryDirectory(prefix="hands-example-") as directory:
            result[run.__name__] = run(Path(directory).resolve())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
