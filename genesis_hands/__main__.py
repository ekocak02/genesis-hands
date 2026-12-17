"""JSON request interface. Workspace authority is supplied by the trusted caller."""

import argparse
import base64
import binascii
import json
from pathlib import Path
import sys

from .core import Engine, HandsError
from .workshop import WorkshopError, test_candidate
from .workshop.catalog import HEX, parse_json, require
from .workshop.host import activate, list_tools, read_policy


_LIMIT = 2 * 1024 * 1024
# ASCII escapes can triple UTF-8 size. Leave additional space for the diff and policy.
_PLAN_LIMIT = 4 * _LIMIT
_COMMANDS = ("catalog", "preview", "apply", "status", "preview-undo", "candidate-test")


class _Parser(argparse.ArgumentParser):
    def error(self, _):
        raise WorkshopError("invalid_request", "Invalid command or option.")


def _read(stream, *, default=None, limit=_LIMIT):
    raw = stream.read(limit + 1)
    require(len(raw) <= limit, "invalid_request", "JSON exceeds the input budget.")
    value = default if not raw.strip() else parse_json(raw)
    require(type(value) is dict, "invalid_request", "Expected a JSON object.")
    return value


def _policy(filename):
    if filename is None:
        return None
    require(filename.is_absolute() and filename.is_file(), "invalid_request",
            "A host policy must be an explicit absolute file.")
    with filename.open("rb") as stream:
        return read_policy(_read(stream))


def _decode_files(values):
    require(type(values) is dict and all(type(name) is str and type(body) is str for name, body in values.items()),
            "invalid_request", "Expected a synthetic base64 file map.")
    try:
        return {name: base64.b64decode(content, validate=True) for name, content in values.items()}
    except (ValueError, binascii.Error):
        raise WorkshopError("invalid_request", "Invalid synthetic base64 file.") from None


def _candidate(request, policy, path):
    require(policy.get("allow_candidate_tests", False), "candidate_denied",
            "The host has not authorized candidate code testing.")
    require(path is not None and path.is_absolute() and path.resolve() == path
            and path.is_relative_to(policy["root"]), "candidate_denied", "Candidate must be in the authorized workspace.")
    require(request.keys() == {"fixtures"} and type(request["fixtures"]) is list and 1 <= len(request["fixtures"]) <= 8,
            "invalid_request", "Expected synthetic candidate fixtures.")
    rows = []
    for case in request["fixtures"]:
        require(type(case) is dict and case.keys() == {"inputs", "params", "expected"}, "invalid_request",
                "Invalid synthetic candidate fixture.")
        rows.append({key: _decode_files(value) if key != "params" else value for key, value in case.items()})
    return test_candidate(path, rows, allow=True)


def _operation_request(command, payload):
    if command == "preview":
        return payload
    if command == "apply" and payload.get("action") == "apply":
        request = payload.get("request")
        if type(request) is dict:
            return request
    return {}


def _run(args, request, policy):
    if args.command == "catalog":
        require(request.keys() <= {"capability"}, "invalid_request", "Invalid catalog query.")
        return list_tools(policy or {}, request.get("capability"))
    require(policy is not None, "host_policy_required", "This command requires a trusted host policy.")
    if args.command == "candidate-test":
        return _candidate(request, policy, args.candidate)
    settings = {key: policy[key] for key in ("allow_new", "allow_originals", "permission_version", "quota_bytes")
                if key in policy}
    operation = _operation_request(args.command, request)
    providers = ()
    if "operations" not in operation and "provider" in operation:
        require(type(operation["provider"]) is str, "invalid_request", "A provider name must be a string.")
        providers = activate(policy, requested=operation["provider"])
    engine = Engine(policy["root"], providers=providers, **settings)
    if args.command == "preview":
        return engine.preview(request)
    if args.command == "apply":
        return engine.apply(request, confirm=args.confirm)
    require(request.keys() == {"key"}, "invalid_request", "Specify precisely one operation key.")
    return engine.status(request["key"]) if args.command == "status" else engine.preview_undo(request["key"])


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=_COMMANDS)
    parser.add_argument("--host-config", type=Path, help="Absolute policy file supplied by the trusted caller")
    parser.add_argument("--confirm", help="Plan approval digest supplied by the trusted caller")
    parser.add_argument("--candidate", type=Path, help="Absolute authorized synthetic candidate source")
    try:
        args = parser.parse_args(argv)
        require(args.confirm is None or (args.command == "apply" and HEX.fullmatch(args.confirm)), "invalid_request",
                "An approval digest applies only to the apply command.")
        require(args.candidate is None or args.command == "candidate-test", "invalid_request",
                "A candidate path applies only to candidate-test.")
        policy = _policy(args.host_config)
        limit = _PLAN_LIMIT if args.command == "apply" else _LIMIT
        request = _read(sys.stdin.buffer, limit=limit, default={} if args.command == "catalog" else None)
        result = _run(args, request, policy)
        output = (json.dumps(result, ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")
        if args.command in ("preview", "preview-undo"):
            require(len(output) <= _PLAN_LIMIT, "plan_too_large", "Plan exceeds the apply input budget.")
        sys.stdout.buffer.write(output)
        return 0
    except (HandsError, WorkshopError) as error:
        print(json.dumps({"ok": False, "error": {"code": error.code, "message": str(error)}}))
        return 1
    except OSError:
        print(json.dumps({"ok": False, "error": {"code": "io_error", "message": "Local I/O failed."}}))
        return 1
    except (ValueError, TypeError, RecursionError):
        print(json.dumps({"ok": False, "error": {"code": "invalid_request", "message": "Invalid JSON or provider data."}}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
