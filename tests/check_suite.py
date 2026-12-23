"""Run every discovered HANDS test and require every pinned test ID to pass."""

from collections import Counter
from pathlib import Path
import sys
import unittest


TESTS = Path(__file__).resolve().parent
MINIMUM_REQUIRED = 113


def test_ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_ids(test)
        else:
            yield test.id()


class RequiredResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = Counter()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed[test.id()] += 1


def run_required(suite, required, *, stream=None):
    discovered = Counter(test_ids(suite))
    missing = set(required) - discovered.keys()
    duplicates = {name for name, count in discovered.items() if count != 1}
    if missing or duplicates:
        raise ValueError(f"Missing required tests: {sorted(missing)}; duplicate tests: {sorted(duplicates)}")

    result = unittest.TextTestRunner(verbosity=2, resultclass=RequiredResult, stream=stream).run(suite)
    if (not result.wasSuccessful() or result.skipped or result.expectedFailures
            or result.testsRun != len(discovered) or result.passed != discovered):
        missing_passes = sorted(discovered.keys() - result.passed.keys())
        raise ValueError(f"All discovered tests must pass without skips; missing passes: {missing_passes}")
    return result


def read_required(path):
    required = path.read_text(encoding="utf-8").splitlines()
    if (len(required) < MINIMUM_REQUIRED or len(set(required)) != len(required)
            or any(not name or name != name.strip() for name in required)):
        raise ValueError(f"Required test list must contain at least {MINIMUM_REQUIRED} unique IDs")
    return required


def main():
    root = TESTS.parent
    sys.path.insert(0, str(root))
    import genesis_hands

    module = Path(genesis_hands.__file__).resolve()
    if not module.is_relative_to(root / "genesis_hands"):
        raise SystemExit(f"Incorrect HANDS package origin: {module}")
    print(f"Package origin: {module}", flush=True)

    try:
        required = read_required(TESTS / "suite_required.txt")
        loader = unittest.TestLoader()
        suite = loader.discover(str(TESTS))
        if loader.errors:
            raise ValueError("Test discovery failed:\n" + "\n".join(loader.errors))
        result = run_required(suite, required)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print(f"HANDS suite passed: {len(required)} mandatory IDs, {result.testsRun} total, zero skips")


if __name__ == "__main__":
    main()
