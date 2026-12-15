"""Evaluate explicitly selected candidate code in a restricted Linux process."""

import base64
from hashlib import sha256
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from .catalog import HEX, NAME, VERSION, WorkshopError, json_bytes, parse_json, require


_SOURCE_LIMIT = 256 * 1024
_CASE_LIMIT = 64 * 1024
_WIRE_LIMIT = 2 * 1024 * 1024


def _encode_files(value):
    require(type(value) is dict and 1 <= len(value) <= 32 and all(
        type(key) is str and NAME.fullmatch(key) and type(body) is bytes for key, body in value.items()
    ) and sum(map(len, value.values())) <= _CASE_LIMIT, "invalid_request", "Invalid synthetic file fixture.")
    return {key: base64.b64encode(body).decode("ascii") for key, body in value.items()}


def _fixtures(fixtures):
    require(type(fixtures) is list and 1 <= len(fixtures) <= 8, "invalid_request",
            "Provide between one and eight synthetic cases.")
    requests, expected = [], []
    for case in fixtures:
        require(type(case) is dict and case.keys() == {"inputs", "params", "expected"}
                and type(case["params"]) is dict and len(json_bytes(case["params"])) <= 4096,
                "invalid_request", "Invalid synthetic candidate case.")
        requests.append({"inputs": _encode_files(case["inputs"]), "params": case["params"]})
        expected.append(_encode_files(case["expected"]))
    return json_bytes(requests), expected


def _source(path):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "invalid_candidate",
                    "A candidate must be a regular Python source file.")
            raw = stream.read(_SOURCE_LIMIT + 1)
    except OSError:
        raise WorkshopError("invalid_candidate", "The local candidate source could not be opened.") from None
    require(0 < len(raw) <= _SOURCE_LIMIT, "invalid_candidate", "Candidate source exceeds the accepted size.")
    return raw


def _command(binary, candidate):
    python = Path(sys.executable).resolve()
    if not python.is_relative_to("/usr"):
        python = Path("/usr/bin/python3").resolve()
    require(python.is_relative_to("/usr") and python.is_file(), "sandbox_unavailable",
            "Candidate testing requires a Linux system Python.")
    probe = Path(__file__).with_name("_probe.py")
    return [
        binary, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--ro-bind", str(probe), "/probe.py", "--ro-bind", str(candidate), "/candidate.py",
        "--setenv", "HOME", "/tmp", "--setenv", "TMPDIR", "/tmp", "--chdir", "/tmp", "--remount-ro", "/",
        "--", str(python), "-ISB", "/probe.py",
    ]


def _sandbox(raw, request):
    binary = shutil.which("bwrap", path="/usr/bin:/bin") if sys.platform.startswith("linux") else None
    require(binary is not None, "sandbox_unavailable", "Candidate testing requires Linux Bubblewrap.")
    with TemporaryDirectory(prefix="hands-candidate-") as temporary:
        workspace = Path(temporary)
        candidate = workspace / "candidate.py"
        candidate.write_bytes(raw)
        try:
            with (workspace / "reply.json").open("w+b") as stdout:
                completed = subprocess.run(_command(binary, candidate), input=request, stdout=stdout,
                                           stderr=subprocess.DEVNULL, check=False, timeout=8,
                                           env={"PATH": "/usr/bin:/bin"})
                require(completed.returncode == 0, "candidate_failed", "The sandboxed candidate test failed.")
                stdout.seek(0)
                response = stdout.read(_WIRE_LIMIT + 1)
                require(len(response) <= _WIRE_LIMIT, "candidate_failed", "Candidate response exceeded its budget.")
                result = parse_json(response)
        except (OSError, subprocess.TimeoutExpired, ValueError) as error:
            if isinstance(error, WorkshopError):
                raise
            raise WorkshopError("candidate_failed", "The sandboxed candidate produced no valid result.") from None
    require(type(result) is dict and result.keys() == {"name", "version", "outputs"}
            and type(result["name"]) is str and NAME.fullmatch(result["name"])
            and type(result["version"]) is str and VERSION.fullmatch(result["version"])
            and type(result["outputs"]) is list, "candidate_failed", "Candidate reply did not match the protocol.")
    return result


def test_candidate(path, fixtures, *, allow=False):
    """Return a test receipt. Discovery, testing and activation have independent controls."""
    require(allow is True, "candidate_denied", "The host must authorize sandboxed candidate testing.")
    request, expected = _fixtures(fixtures)
    raw = _source(path)
    result = _sandbox(raw, request)
    require(result["outputs"] == expected, "candidate_failed", "Candidate outputs did not match the sealed fixtures.")
    return {"status": "tested", "provider": result["name"], "version": result["version"],
            "artifact_sha256": sha256(raw).hexdigest(), "cases": len(expected)}


class CandidateProvider:
    """An explicitly approved candidate that still runs only inside the sandbox."""

    def __init__(self, path, evidence, *, allow=False):
        require(allow is True and type(evidence) is dict and evidence.get("status") == "tested",
                "candidate_denied", "The trusted host must approve a tested candidate.")
        name, version = evidence.get("provider"), evidence.get("version")
        pin = evidence.get("artifact_sha256")
        require(type(name) is str and NAME.fullmatch(name) and type(version) is str and VERSION.fullmatch(version)
                and type(pin) is str and HEX.fullmatch(pin), "invalid_candidate", "Invalid candidate test receipt.")
        self.name, self.version = name, version
        self._path, self._pin = Path(path), pin

    def render(self, inputs, params):
        raw = _source(self._path)
        require(sha256(raw).hexdigest() == self._pin, "provider_changed", "The candidate has changed since approval.")
        require(type(params) is dict and len(json_bytes(params)) <= 4096, "invalid_request",
                "Candidate parameters exceed their budget.")
        result = _sandbox(raw, json_bytes([{"inputs": _encode_files(inputs), "params": params}]))
        require((result["name"], result["version"]) == (self.name, self.version)
                and len(result["outputs"]) == 1 and type(result["outputs"][0]) is dict, "provider_changed",
                "Candidate identity or output differs from the approved interface.")
        try:
            outputs = {key: base64.b64decode(value, validate=True) for key, value in result["outputs"][0].items()}
        except (ValueError, TypeError):
            raise WorkshopError("candidate_failed", "Invalid candidate output encoding.") from None
        _encode_files(outputs)
        return outputs

    def verify(self, inputs, params, outputs):
        require(outputs == self.render(inputs, params), "candidate_failed", "Saved candidate outputs differ.")
        return {"ok": True, "outputs": len(outputs)}
