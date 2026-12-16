"""Records can advertise capabilities. Only the trusted host can activate them."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from importlib.metadata import distributions
import json
from pathlib import Path
import re


NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,159}")
HEX = re.compile(r"[0-9a-f]{64}")
STATES = {"draft", "experimental", "tested", "reviewed", "approved", "deprecated", "retired"}
EFFECTS = {"read", "create", "modify", "external"}
RECOVERY = {"reversible", "compensatable", "irreversible", "unknown"}


class WorkshopError(ValueError):
    """An actionable Workshop failure with a stable public code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def require(condition, code, message):
    if not condition:
        raise WorkshopError(code, message)


def json_bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(",", ":")).encode()


def digest(value):
    return sha256(json_bytes(value)).hexdigest()


def parse_json(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "invalid_request", "Duplicate JSON field.")
        return result

    def bad_number(_):
        raise WorkshopError("invalid_request", "JSON numbers must be finite.")

    value = json.loads(raw, object_pairs_hook=unique, parse_constant=bad_number)
    # JSON literals such as 1e400 can still overflow the standard decoder.
    json_bytes(value)
    return value


@dataclass(frozen=True)
class Tool:
    capability: str
    provider: str
    version: str
    artifact_sha256: str
    state: str = "draft"
    targets: tuple[str, ...] = ()
    effects: tuple[str, ...] = ()
    recovery: str = "unknown"
    loss: str = "unknown"

    @property
    def key(self):
        return (self.capability, self.provider, self.version)

    @property
    def pin(self):
        """The host grant binds every reviewed target, effect and recovery field."""
        return digest(asdict(self))


@dataclass(frozen=True)
class _BoundProvider:
    name: str
    version: str
    implementation: object
    effects: tuple[str, ...]

    def preflight(self, inputs, params):
        check = getattr(self.implementation, "preflight", None)
        if check is not None:
            check(inputs, params)

    def render(self, inputs, params):
        return self.implementation.render(inputs, params)

    def verify(self, inputs, params, outputs):
        return self.implementation.verify(inputs, params, outputs)


class Catalog:
    def __init__(self, records=()):
        self._tools = {}
        self._active = {}
        for row in records:
            self.add(row)

    def add(self, row):
        require(type(row) is Tool and all(type(part) is str and NAME.fullmatch(part) for part in row.key[:2])
                and type(row.version) is str and VERSION.fullmatch(row.version)
                and type(row.artifact_sha256) is str and HEX.fullmatch(row.artifact_sha256)
                and row.state in STATES and row.recovery in RECOVERY
                and type(row.loss) is str and bool(row.loss) and len(row.loss) <= 200
                and type(row.targets) is tuple and all(type(item) is str and 0 < len(item) <= 80 for item in row.targets)
                and type(row.effects) is tuple and all(effect in EFFECTS for effect in row.effects),
                "invalid_tool", "Invalid provider metadata.")
        require(row.key not in self._tools, "duplicate_tool", "Duplicate provider record.")
        self._tools[row.key] = row

    def activate(self, key, provider, *, artifact, grants):
        """Trusted host API. The artifact bytes must come from the reviewed loader."""
        row = self._tools.get(key)
        require(row is not None and row.state in {"reviewed", "approved"} and row.pin in grants,
                "provider_denied", "The host has not approved this tool record.")
        require(type(artifact) is bytes and sha256(artifact).hexdigest() == row.artifact_sha256
                and getattr(provider, "name", None) == row.provider and getattr(provider, "version", None) == row.version
                and callable(getattr(provider, "render", None)) and callable(getattr(provider, "verify", None)),
                "provider_changed", "The provider differs from the approved record.")
        require(not any(active.name == row.provider for active in self._active.values()), "duplicate_tool",
                "A version of this provider is already active.")
        bound = _BoundProvider(row.provider, f"{row.version}+{row.pin}", provider, row.effects)
        self._active[key] = bound
        return bound

    def select(self, capability, provider=None):
        matches = [active for key, active in self._active.items()
                   if key[0] == capability and (provider is None or key[1] == provider)]
        require(bool(matches), "provider_unavailable", "No authorized provider serves that capability.")
        require(len(matches) == 1, "ambiguous_provider", "Choose an authorized provider for this capability.")
        return matches[0]

    def discover(self, capability=None):
        require(capability is None or (type(capability) is str and NAME.fullmatch(capability)), "invalid_request",
                "Invalid capability name.")
        rows = []
        for key, value in sorted(self._tools.items()):
            if capability is None or key[0] == capability:
                row = asdict(value)
                if key in self._active:
                    row |= {"state": "active", "effective_version": self._active[key].version}
                rows.append(row)
        status = "active" if any(row["state"] == "active" for row in rows) else "candidate" if rows else "unavailable"
        return {"status": status, "tools": rows}

    def providers(self):
        return tuple(self._active.values())


def discover_entry_points(paths, *, group="genesis_hands.providers"):
    """Enumerate metadata from explicit roots without loading entry points."""
    roots = tuple(Path(path) for path in paths)
    require(all(path.is_absolute() and path.is_dir() for path in roots), "invalid_request",
            "Discovery requires explicit absolute directories.")
    rows = [
        {"distribution": distribution.metadata["Name"], "version": distribution.version,
         "group": entry.group, "name": entry.name, "target": entry.value, "state": "draft"}
        for distribution in distributions(path=[str(path) for path in roots])
        for entry in distribution.entry_points if entry.group == group
    ]
    return sorted(rows, key=lambda row: (row["name"], row["distribution"] or "", row["version"] or "", row["target"]))
