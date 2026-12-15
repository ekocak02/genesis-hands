"""Compare direct execution and HANDS with identical synthetic deliverables and checks."""

import argparse
from functools import partial
from hashlib import sha256
from inspect import getsource
import json
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from genesis_hands.core import Engine, HandsError
from genesis_hands.office import WorkbenchProvider, _input_values, fixture
from genesis_hands.office._documents import markdown_body


FIRST = "Sürüm 1\nFiyat incelemesi açık.\n"
EDITED = "Sürüm 2\nFiyat incelemesi tamamlandı.\n"
APPROVED_PRICE = 21
PRICE_PROVIDER = partial(WorkbenchProvider, approved_unit_price_usd=APPROVED_PRICE)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(value):
    return sha256(value).hexdigest()


def durable(path, body):
    with path.open("xb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())


def flush(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def snapshot(path):
    def identity():
        stat = path.stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
    first = identity()
    raw = path.read_bytes()
    require(first == identity(), "Source changed during read")
    return (*first, digest(raw)), raw


def inventory(folder):
    return {str(path.relative_to(folder)): digest(path.read_bytes())
            for path in sorted(folder.rglob("*"))
            if path.is_file() and path.relative_to(folder).parts[0] not in (".hands", ".direct")}


def direct_edit(root, source, key):
    before, original = snapshot(source)
    require(original == FIRST.encode(), "Unexpected original text")
    recovery = root / ".direct" / key
    recovery.mkdir(parents=True)
    backup = recovery / "backup"
    durable(backup, original)
    candidate = recovery / "candidate"
    durable(candidate, EDITED.encode())
    require(backup.read_bytes() == original and snapshot(source)[0] == before, "Edit verification failed")
    os.replace(candidate, source)
    flush(source.parent)
    require(source.read_bytes() == EDITED.encode(), "Published edit differs")


def hands_edit(engine, source, key):
    request = {"key": key, "operations": [{"op": "write", "path": source.name, "text": EDITED}]}
    plan = engine.preview(request)
    receipt = engine.apply(plan, confirm=plan["approval"])
    require(receipt["status"] == "completed" and receipt["changes"]["applied"] == 1, "Edit receipt differs")
    return plan


class ReportProvider:
    name = "benchmark.workbench-report"
    version = "1"

    def render(self, inputs, params):
        _, old, new, prices, revisions = _input_values(inputs, params)
        require(new.unit == APPROVED_PRICE, "Report price differs from the trusted synthetic approval")
        return {"change-report.md": markdown_body(old, new, prices, revisions)}

    def verify(self, inputs, params, outputs):
        require(outputs == self.render(inputs, params), "Markdown report differs")
        return {"ok": True, "reports": 1}


class CountedProvider:
    def __init__(self, provider):
        self.provider = provider
        self.name, self.version = provider.name, provider.version
        self.renders = self.verifications = 0

    def render(self, inputs, params):
        self.renders += 1
        return self.provider.render(inputs, params)

    def verify(self, inputs, params, outputs):
        self.verifications += 1
        return self.provider.verify(inputs, params, outputs)


def checked_package(path, provider, source_paths, snapshots, params, expected):
    actual = {name: (path / name).read_bytes() for name in expected}
    require(actual == expected and all(snapshot(src)[0] == stamp for src, stamp in snapshots.items()),
            "Staged package or source changed")
    fresh = {label: snapshot(source)[1] for label, source in source_paths.items()}
    verdict = provider.verify(fresh, params, actual)
    require(verdict.get("ok") is True, "Provider verification failed")
    return verdict


def direct_package(root, sources, target, provider, params):
    snapshots = {source: snapshot(source)[0] for source in sources.values()}
    bodies = {role: snapshot(path)[1] for role, path in sources.items()}
    expected = provider.render(bodies, params)
    require(not target.exists(), "Target already exists")
    with TemporaryDirectory(prefix=".direct-", dir=root) as directory:
        stage = Path(directory)
        for name, data in expected.items():
            durable(stage / name, data)
        flush(stage)
        checked_package(stage, provider, sources, snapshots, params, expected)
        require(not target.exists(), "Target filled after initial check")
        stage.rename(target)
        flush(root)
        return checked_package(target, provider, sources, snapshots, params, expected)


def hands_package(engine, sources, target, provider, key, params):
    request = {"key": key, "provider": provider.name, "target": target.name, "params": params,
               "inputs": {role: str(path.relative_to(engine.root)) for role, path in sources.items()}}
    plan = engine.preview(request)
    receipt = engine.apply(plan)
    require(receipt["status"] == "completed" and receipt["verification"]["ok"] is True, "Package receipt differs")
    return receipt["verification"]


def setup(root, number, provider, bodies):
    if provider is None:
        source = root / f"edit-{number}.txt"
        source.write_text(FIRST, encoding="utf-8")
        return source
    source = root / f"sources-{number}"
    source.mkdir()
    for role, value in bodies.items():
        (source / role).write_bytes(value)
    return {role: source / role for role in bodies}


def one_run(root, host, provider, number, case, method, bodies, params, expected):
    sources = setup(root, number, provider, bodies)
    key = f"{case}-{number}"
    target = root / key
    before = inventory(root)
    counts = (provider.renders, provider.verifications) if provider else (0, 0)
    start = perf_counter_ns()
    if provider:
        check = (direct_package(root, sources, target, provider, params) if method == "direct"
                 else hands_package(host, sources, target, provider, key, params))
    else:
        check = {}
        if method == "direct":
            direct_edit(root, sources, key)
        else:
            hands_edit(host, sources, key)
    elapsed = (perf_counter_ns() - start) / 1e6
    actual = inventory(root)
    changed = {name for name in before.keys() | actual.keys() if before.get(name) != actual.get(name)}
    if provider:
        accepted = {f"{target.name}/{name}": digest(body) for name, body in expected.items()}
        require({child.name for child in target.iterdir()} == expected.keys(), "Extra or missing package children")
        require((provider.renders - counts[0], provider.verifications - counts[1]) == (1, 2),
                "Different amount of verification work")
        if case == "price":
            require((check["unit_price_usd"], check["quantity"], check["total_usd"]) == (21, 100, 2100), "Price arithmetic differs")
    else:
        accepted = {sources.name: digest(EDITED.encode())}
    unexpected = changed - accepted.keys()
    require(not unexpected and changed == accepted.keys() and all(actual[name] == value for name, value in accepted.items()),
            "Frozen output or workspace changes differ")
    if not provider:
        stored = ((root / ".direct" / key / "backup").read_bytes() if method == "direct"
                  else next((root / ".hands").glob(f"work-*/save-0"), None))
        if method == "hands":
            require(stored is not None and stored.read_bytes() == FIRST.encode(), "Backup missing")
        else:
            require(stored == FIRST.encode(), "Backup differs")
    return {"ms": round(elapsed, 3), "expected_files": len(accepted), "unexpected_changes": len(unexpected),
            "render_calls": 1 if provider else 0, "verification_calls": 2 if provider else 0,
            "first_attempt_correct": True}


def replicated_case(base, case, factory, count):
    bodies, params = fixture() if factory else ({}, {})
    expected = factory().render(bodies, params) if factory else {}
    paths = {method: base / f"{case}-{method}" for method in ("direct", "hands")}
    for path in paths.values():
        path.mkdir()
    providers = {method: CountedProvider(factory()) if factory else None for method in paths}
    host = Engine(paths["hands"], providers=[providers["hands"]] if factory else [],
                  allow_new=True, allow_originals=True)
    runs = {method: [] for method in paths}
    for number in range(count):
        methods = tuple(paths) if number % 2 == 0 else tuple(reversed(paths))
        for method in methods:
            runs[method].append(one_run(paths[method], host, providers[method], number, case, method, bodies, params, expected))
    return {method: {"first_ms": rows[0]["ms"], "repeat_median_ms": median(r["ms"] for r in rows[1:]),
                     "runs": rows} for method, rows in runs.items()} | {
                         "input_sha256": {key: digest(raw) for key, raw in bodies.items()} if factory else {"edit.txt": digest(FIRST.encode())},
                         "output_sha256": {key: digest(raw) for key, raw in expected.items()} if factory else {"edit.txt": digest(EDITED.encode())}}


def failed_package_probe(base):
    bodies, params = fixture()
    results = {}
    for method in ("direct", "hands"):
        root = base / ("recovery-" + method)
        root.mkdir()
        provider = PRICE_PROVIDER()
        source = setup(root, 0, provider, bodies)

        def invalid(inputs, config, outputs):
            return provider.verify(inputs, config, outputs | {"offer-revised.pdf": b"corrupt synthetic PDF"})

        class Broken(WorkbenchProvider):
            def verify(self, inputs, config, outputs):
                return invalid(inputs, config, outputs)

        failed_target = root / "failed"
        try:
            if method == "direct":
                direct_package(root, source, failed_target, Broken(approved_unit_price_usd=APPROVED_PRICE), params)
            else:
                failing = Engine(root, providers=[Broken(approved_unit_price_usd=APPROVED_PRICE)], allow_new=True)
                hands_package(failing, source, failed_target, provider, "first", params)
        except (ValueError, HandsError):
            require(not failed_target.exists(), "Invalid package was published")
        else:
            raise ValueError("Fault injection did not fail")
        retry = root / "recovered"
        if method == "direct":
            direct_package(root, source, retry, provider, params)
        else:
            repaired = Engine(root, providers=[provider], allow_new=True)
            hands_package(repaired, source, retry, provider, "approved-retry", params)
        require(retry.is_dir() and all(path.read_bytes() == bodies[role] for role, path in source.items()),
                "Retry overwrote source data")
        results[method] = {"injected_failures": 1, "failed_publications": 0, "explicit_fresh_retries_recovered": 1}
    return results


def source_lines(*functions):
    return sum(bool(line.strip()) for function in functions for line in getsource(function).splitlines())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=6)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(2 <= args.runs <= 15, "Choose between 2 and 15 runs")
    with TemporaryDirectory(prefix="hands-compare-") as temporary:
        base = Path(temporary)
        cases = {"file_edit": None, "price": PRICE_PROVIDER, "report": ReportProvider}
        report = {"runs_per_condition": args.runs,
                  "cases": {name: replicated_case(base, name, provider, args.runs) for name, provider in cases.items()},
                  "synthetic_recovery_probe": failed_package_probe(base),
                  "comparison_glue_nonblank_lines": {
                      "direct_edit": source_lines(direct_edit, snapshot, durable, flush),
                      "hands_edit": source_lines(hands_edit),
                      "direct_package": source_lines(direct_package, checked_package, snapshot, durable, flush),
                      "hands_package": source_lines(hands_package),
                  },
                  "human_minutes": None, "human_interventions": None, "model_calls": 0,
                  "model_tokens_consumed": 0, "interactive_workflow_tokens": None}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
