"""Drafts for the fixed, synthetic HANDS loopback fixture."""

from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from threading import Lock
import json
import re

_PREFIX = "/genesis-hands-fixture/v1"
_FIXTURE = "hands-price-v1"
_SCHEMA = "genesis-hands.web-draft.v1"
_ORIGIN = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})")
_REVISION = re.compile(r"r(?:0|[1-9][0-9]{0,17})")
_INSTANCE = re.compile(r"[0-9a-f]{32}")
_SHA = re.compile(r"[0-9a-f]{64}")
_OPERATION = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_PRICE = re.compile(r"([1-9][0-9]{0,5}) USD")
_LIMIT = 32768
_DRAFT_FIELDS = {"schema", "provider", "version", "origin", "instance", "target_revision",
                 "source_revision", "browser_revision", "evidence_price", "before", "after", "unit"}
_STATE_FIELDS = {"fixture", "instance", "revision", "price", "unit"}
_RECEIPT_FIELDS = {"operation_id", "draft_sha256", "instance", "revision", "price", "unit"}


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _price(value):
    return type(value) is int and 1 <= value <= 999999


def _unique(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError("Duplicate JSON field")
        fields[key] = value
    return fields


def _invalid_number(value):
    raise ValueError("Invalid JSON number")


def _object(raw):
    if type(raw) is not bytes or not raw or len(raw) > _LIMIT:
        raise ValueError("Expected bounded JSON bytes")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_number)
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError("Invalid JSON object") from None
    if type(value) is not dict:
        raise ValueError("Expected a JSON object")
    return value


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _selection(side, view):
    if side["status"] != "located":
        raise ValueError("Price location is unavailable")
    observation, = side["observations"]
    location = observation["location"]
    value = observation["value"]
    if (observation["kind"] != "extraction" or location["id"] != "price" or location["view"] != view
            or "url" in location or type(location["line"]) is not int or location["line"] < 1
            or type(location["column"]) is not int or location["column"] < 0 or not _matches(_PRICE, value)):
        raise ValueError("Unexpected price evidence")
    return int(_PRICE.fullmatch(value)[1])


def _evidence(inputs):
    if type(inputs) is not dict or inputs.keys() != {"page", "evidence"}:
        raise ValueError("Expected page and evidence inputs")
    page = inputs["page"]
    if type(page) is not bytes or not 0 < len(page) <= _LIMIT:
        raise ValueError("Expected bounded HTML source bytes")
    revision = sha256(page).hexdigest()
    result = _object(inputs["evidence"])
    try:
        field = result["fields"]["price"]
        initial, rendered = field["static"], field["browser"]
        if (result["status"] != "complete" or field["status"] != "same"
                or result["source_revision"] != revision or field["source_revision"] != revision
                or initial["revision"] != revision or not _matches(_SHA, rendered["revision"])):
            raise ValueError("Source comparison is incomplete or changed")
        price = _selection(initial, "static")
        if price != _selection(rendered, "browser"):
            raise ValueError("Price observations disagree")
    except (TypeError, ValueError, KeyError):
        raise ValueError("Current, matching price evidence is required") from None
    return revision, rendered["revision"], price


def _state(value):
    if (type(value) is not dict or value.keys() != _STATE_FIELDS or value["fixture"] != _FIXTURE
            or not _matches(_INSTANCE, value["instance"]) or not _matches(_REVISION, value["revision"])
            or not _price(value["price"]) or value["unit"] != "USD"):
        raise ValueError("Unexpected fixture state")
    return value


class _DraftProvider:
    version = "1.0.0"

    def __init__(self, origin):
        port = _ORIGIN.fullmatch(origin) if type(origin) is str else None
        if port is None or int(port[1]) > 65535:
            raise ValueError("Select an explicit IPv4 loopback fixture origin")
        self._origin = origin
        self._port = int(port[1])

    def _request(self, method, path, *, body=None, headers=None):
        client = HTTPConnection("127.0.0.1", self._port, timeout=3)
        try:
            client.request(method, _PREFIX + path, body=body, headers=headers or {})
            response = client.getresponse()
            data = response.read(_LIMIT + 1)
            if len(data) > _LIMIT:
                raise ValueError("Fixture response exceeds its limit")
            return response.status, response.headers, data
        except (OSError, HTTPException):
            raise ValueError("Fixture response unavailable") from None
        finally:
            client.close()

    def render(self, inputs, params):
        source, browser, price = _evidence(inputs)
        if (type(params) is not dict or params.keys() != {"expected_revision", "price"}
                or not _matches(_REVISION, params["expected_revision"]) or not _price(params["price"])):
            raise ValueError("Expected revision and a whole USD amount")
        state = self._observe(params["expected_revision"], params["price"])
        return {"draft": _encoded({"schema": _SCHEMA, "provider": self.name, "version": self.version,
                                    "origin": self._origin, "instance": state["instance"],
                                    "target_revision": state["revision"], "source_revision": source,
                                    "browser_revision": browser, "evidence_price": price,
                                    "before": state["price"], "after": params["price"], "unit": "USD"})}

    def verify(self, inputs, params, outputs):
        if (type(outputs) is not dict or outputs.keys() != {"draft"} or type(outputs["draft"]) is not bytes
                or self.render(inputs, params) != outputs):
            raise ValueError("Draft did not match current inputs")
        return {"status": "verified", "side_effects": 0}

    @staticmethod
    def _require_revision(state, revision):
        if state["revision"] != revision:
            raise ValueError("Target revision changed")


class ApiDraftProvider(_DraftProvider):
    """Render through the fixture API. Synthetic mutation requires separate authority."""

    name = "web-api-draft"

    def __init__(self, origin, *, allow_fixture_write=False):
        super().__init__(origin)
        if type(allow_fixture_write) is not bool:
            raise ValueError("Fixture write permission must be explicit")
        self._allow_fixture_write = allow_fixture_write
        self._attempts = {}
        self._lock = Lock()

    def _observe(self, expected, proposed):
        state = self._current()
        self._require_revision(state, expected)
        return state

    def _current(self):
        status, headers, raw = self._request("GET", "/state")
        if status != 200:
            raise ValueError("Target state unavailable")
        state = _state(_object(raw))
        if headers.get_all("ETag") != [f'"{state["revision"]}"']:
            raise ValueError("Fixture ETag disagrees with its revision")
        return state

    def _draft(self, raw, operation_id):
        draft = _object(raw)
        if (draft.keys() != _DRAFT_FIELDS or draft["schema"] != _SCHEMA or draft["provider"] != self.name
                or draft["version"] != self.version or draft["origin"] != self._origin or draft["unit"] != "USD"
                or not _matches(_INSTANCE, draft["instance"]) or not _matches(_REVISION, draft["target_revision"])
                or not _matches(_SHA, draft["source_revision"]) or not _matches(_SHA, draft["browser_revision"])
                or not all(_price(draft[key]) for key in ("before", "after", "evidence_price"))
                or not _matches(_OPERATION, operation_id) or _encoded(draft) != raw):
            raise ValueError("Invalid fixture draft or operation ID")
        return draft, sha256(raw).hexdigest()

    def _receipt(self, operation_id):
        status, _, body = self._request("GET", "/receipts/" + operation_id)
        if status in (404, 501):
            return None
        if status != 200:
            raise ValueError("Fixture receipt unavailable")
        record = _object(body)
        if (record.keys() != _RECEIPT_FIELDS or record["operation_id"] != operation_id
                or not _matches(_SHA, record["draft_sha256"]) or not _matches(_INSTANCE, record["instance"])
                or not _matches(_REVISION, record["revision"]) or not _price(record["price"]) or record["unit"] != "USD"):
            raise ValueError("Invalid fixture receipt")
        return record

    def _confirmed(self, receipt, draft, digest):
        try:
            current = self._current()
        except ValueError:
            return {"status": "uncertain"}
        expected = draft["instance"], draft["after"], draft["unit"]
        if (receipt["draft_sha256"] != digest
                or (receipt["instance"], receipt["price"], receipt["unit"]) != expected
                or (current["instance"], current["price"], current["unit"]) != expected
                or current["revision"] != receipt["revision"]
                or int(receipt["revision"][1:]) != int(draft["target_revision"][1:]) + 1):
            return {"status": "uncertain"}
        return {"status": "verified", "receipt": receipt}

    def recover_fixture(self, raw, *, operation_id):
        """Resolve an attempted synthetic action by reading only."""
        draft, digest = self._draft(raw, operation_id)
        try:
            receipt = self._receipt(operation_id)
        except ValueError:
            return {"status": "uncertain"}
        if receipt is None:
            return {"status": "uncertain"}
        return self._confirmed(receipt, draft, digest)

    def apply_fixture(self, raw, *, operation_id, approval_digest):
        """Send a single explicitly authorized synthetic POST and reconcile by reading."""
        draft, digest = self._draft(raw, operation_id)
        if not self._allow_fixture_write or approval_digest != digest:
            raise ValueError("Fixture write requires trusted exact-draft approval")
        if draft["before"] == draft["after"]:
            raise ValueError("Fixture price already matches the draft")
        with self._lock:
            return self._apply_once(raw, draft, digest, operation_id)

    def _apply_once(self, raw, draft, digest, operation_id):
        attempted = self._attempts.get(operation_id)
        if attempted is not None:
            if attempted != digest:
                raise ValueError("Operation ID already belongs to a different draft")
            return self.recover_fixture(raw, operation_id=operation_id)
        receipt = self._receipt(operation_id)
        if receipt is not None:
            if receipt["draft_sha256"] != digest:
                raise ValueError("Operation ID already belongs to a different draft")
            return self._confirmed(receipt, draft, digest)
        state = self._current()
        self._require_revision(state, draft["target_revision"])
        if state["instance"] != draft["instance"] or state["price"] != draft["before"]:
            raise ValueError("Fixture instance or price changed")
        self._attempts[operation_id] = digest
        headers = {"Idempotency-Key": operation_id, "If-Match": f'"{draft["target_revision"]}"',
                   "Content-Type": "application/json", "X-Draft-SHA256": digest}
        try:
            status, _, _ = self._request("POST", "/change", body=raw, headers=headers)
        except ValueError:
            status = None
        if status is not None and 300 <= status < 500:
            raise ValueError("Fixture refused the approved draft")
        return self.recover_fixture(raw, operation_id=operation_id)


from .browser import PlaywrightDraftProvider

__all__ = ["ApiDraftProvider", "PlaywrightDraftProvider"]
