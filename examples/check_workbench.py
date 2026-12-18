"""Run from the checkout with python3 -B -m examples.check_workbench."""
from pathlib import Path
import sys
import unittest


class Evidence(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append(test.id())


def main():
    if sys.platform != "linux":
        raise SystemExit("The local WORKBENCH profile requires Linux.")
    tests = Path(__file__).resolve().parents[1] / "tests"
    required = (tests / "workbench_required.txt").read_text(encoding="ascii").splitlines()
    if len(set(required)) < 16 or len(set(required)) != len(required):
        raise SystemExit("Incomplete or duplicate WORKBENCH case list.")
    suite = unittest.defaultTestLoader.discover(str(tests), pattern="test_office_workbench.py")
    count = suite.countTestCases()
    result = unittest.TextTestRunner(verbosity=2, resultclass=Evidence).run(suite)
    missing = sorted(set(required) - set(result.passed))
    if (missing or not result.wasSuccessful() or result.skipped or result.expectedFailures
            or count != result.testsRun or len(set(result.passed)) != count):
        raise SystemExit(f"WORKBENCH blocked. Required cases without success: {missing}")
    print(f"Linux WORKBENCH ready ({count} passed, zero skips).")


if __name__ == "__main__":
    main()
