"""Private subprocess protocol for a synthetic Workshop candidate test."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import resource
import runpy
import sys


def main():
    if sys.version_info < (3, 11):
        raise RuntimeError("Candidate tests require Python 3.11 or newer.")
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
    resource.setrlimit(resource.RLIMIT_FSIZE, (2 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_NPROC, (16, 16))
    cases = json.load(sys.stdin)
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        module = runpy.run_path("/candidate.py")
        provider = module.get("provider")
        names = ("name", "version", "render", "verify")
        name, version, render, verify = (
            (getattr(provider, key) if provider is not None else module[key]) for key in names
        )
        outputs = []
        for case in cases:
            inputs = {key: base64.b64decode(value, validate=True) for key, value in case["inputs"].items()}
            params = case["params"]
            produced = render(dict(inputs), json.loads(json.dumps(params)))
            if type(produced) is not dict or not produced or not all(
                type(key) is str and type(value) is bytes for key, value in produced.items()
            ):
                raise ValueError("Invalid provider outputs")
            verified = verify(dict(inputs), json.loads(json.dumps(params)), dict(produced))
            if not (type(verified) is dict and verified.get("ok", True) is True
                    and verified.get("verified", True) is True
                    and verified.get("status", "verified") in ("verified", "passed", "completed", "ok")
                    and (verified.get("ok") is True or verified.get("verified") is True or verified.get("status") == "verified")):
                raise ValueError("Invalid provider verification")
            if sum(map(len, produced.values())) > 64 * 1024:
                raise ValueError("Candidate response exceeds the case budget")
            outputs.append({key: base64.b64encode(value).decode("ascii") for key, value in produced.items()})
    print(json.dumps({"name": name, "version": version, "outputs": outputs}, allow_nan=False))


if __name__ == "__main__":
    main()
