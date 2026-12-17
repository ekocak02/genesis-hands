"""Built-in provider choices for a caller-owned CLI policy file."""

from dataclasses import dataclass, replace
from hashlib import file_digest, sha256
from importlib import import_module
from os import X_OK, access
from pathlib import Path

from .catalog import HEX, Catalog, Tool, WorkshopError, json_bytes, require
from .workflow import build_workflow


_PACKAGE = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class _Builtin:
    capability: str
    name: str
    module: str
    factory: str
    targets: tuple[str, ...]
    options: tuple[str, ...] = ()
    effects: tuple[str, ...] = ("read", "create")
    version: str = "1"


_BUILTINS = {
    item.name: item for item in (
        _Builtin("file.copy", "workshop-copy", "workshop.builtin", "Copy", ("bytes",)),
        _Builtin("file.sha256", "workshop-sha256", "workshop.builtin", "Checksum", ("bytes", ".txt")),
        _Builtin("document.workbench", "workbench.office", "office", "WorkbenchProvider",
                 (".xlsx", ".pdf", ".docx", ".md"), ("approved_unit_price_usd",), version="2"),
        _Builtin("document.offer", "office.offer", "office", "OfferProvider", (".xlsx", ".pdf", ".docx", ".md"),
                 ("approved_unit_prices", "approved_currency")),
        _Builtin("data.orders", "csv-orders", "media", "CsvOrders", (".csv",)),
        _Builtin("data.orders", "sqlite-orders", "media", "SqliteOrders", (".sqlite", ".csv")),
        _Builtin("media.subtitles", "srt-webvtt", "media", "SrtToWebVtt", (".srt", ".vtt")),
        _Builtin("media.resize", "pillow-png-resize", "media", "PngResize", (".png",)),
        _Builtin("media.wav", "pyav-wav-16k", "media", "PyAvWav", (".wav",)),
        _Builtin("media.wav", "gstreamer-wav-16k", "media", "GStreamerWav", (".wav",), ("executable", "plugin_dir")),
        _Builtin("media.frame", "pyav-video-frame", "media", "VideoFrame", (".png",)),
        _Builtin("web.draft", "web-api-draft", "web", "ApiDraftProvider", ("fixture.draft",),
                 ("origin", "allow_fixture_write"), ("read", "create", "external"), "1.0.0"),
        _Builtin("web.draft", "web-playwright-draft", "web", "PlaywrightDraftProvider", ("fixture.draft",),
                 ("origin", "chromium"), ("read", "create", "external"), "1.0.0"),
    )
}
_POLICY_FIELDS = {"root", "providers", "provider_options", "provider_pins", "workflows", "allow_new",
                  "allow_originals", "permission_version", "quota_bytes", "allow_candidate_tests"}
_PRICE_OPTIONS = {"workbench.office": ("approved_unit_price_usd",), "office.offer": ("approved_unit_prices", "approved_currency")}


def _artifacts(spec, options):
    if spec.module == "workshop.builtin":
        files = (_PACKAGE / "workshop/builtin.py",)
    else:
        files = tuple(sorted((_PACKAGE / spec.module).glob("*.py")))
    require(bool(files) and all(path.is_file() and not path.is_symlink() for path in files), "provider_unavailable",
            "The built-in provider files are unavailable.")
    contents = []
    for path in files:
        with path.open("rb") as stream:
            contents.append((str(path.relative_to(_PACKAGE)), file_digest(stream, "sha256").hexdigest()))
    runtime = []
    paths = [options[key] for key in ("chromium", "executable") if key in options]
    if spec.module == "office":
        paths.extend(("/usr/bin/pdftotext", "/usr/bin/pdftoppm"))
    for name in paths:
        path = Path(name)
        require(path.is_absolute(), "invalid_request", "Provider executables must use explicit absolute paths.")
        try:
            with path.open("rb") as stream:
                runtime.append(file_digest(stream, "sha256").hexdigest())
        except OSError:
            runtime.append(None)  # A missing optional runtime is still discoverable.
    return json_bytes({"sources": contents, "runtime": runtime, "options": options})


def read_policy(value):
    require(type(value) is dict and value.keys() <= _POLICY_FIELDS and type(value.get("root")) is str,
            "invalid_request", "Invalid trusted host policy.")
    root = Path(value["root"])
    require(root.is_absolute() and root.is_dir() and root.resolve() == root, "invalid_request",
            "The host policy must name an existing canonical workspace root.")
    providers = value.get("providers", [])
    require(type(providers) is list and all(type(name) is str and name in _BUILTINS for name in providers)
            and len(providers) == len(set(providers)), "invalid_request", "Invalid host provider choice.")
    options, pins = value.get("provider_options", {}), value.get("provider_pins", {})
    require(type(options) is dict and options.keys() <= set(providers) and all(
        type(row) is dict and row.keys() <= set(_BUILTINS[name].options) for name, row in options.items()
    ) and type(pins) is dict and pins.keys() <= set(providers) and all(
        type(pin) is str and HEX.fullmatch(pin) for pin in pins.values()
    ),
            "invalid_request", "Invalid trusted provider options.")
    option_types = {"allow_fixture_write": (bool,), "approved_unit_price_usd": (int, str), "approved_unit_prices": (dict,)}
    for options_row in options.values():
        require(all(type(v) in option_types.get(key, (str,)) for key, v in options_row.items()),
                "invalid_request", "Invalid trusted provider option type.")
    flags = ("allow_new", "allow_originals", "allow_candidate_tests")
    require(all(type(value.get(key, False)) is bool for key in flags)
            and type(value.get("permission_version", "1")) is str and bool(value.get("permission_version", "1"))
            and type(value.get("quota_bytes", 1073741824)) is int and value.get("quota_bytes", 1073741824) >= 0
            and type(value.get("workflows", [])) is list and len(value.get("workflows", [])) <= 32,
            "invalid_request", "Invalid host permissions.")
    return value


def _descriptor(spec, options):
    artifact = _artifacts(spec, options)
    row = Tool(spec.capability, spec.name, spec.version, sha256(artifact).hexdigest(), state="reviewed",
               targets=spec.targets, effects=spec.effects,
               recovery="unknown" if "external" in spec.effects else "reversible")
    return row, artifact


def list_tools(policy, capability):
    """Metadata and policy declarations only. Listing does not import providers."""
    options = policy.get("provider_options", {})
    rows = (_descriptor(spec, options.get(spec.name, {}))[0] for spec in _BUILTINS.values())
    report = Catalog(rows).discover(capability)
    granted = set(policy.get("providers", ()))
    for row in report["tools"]:
        row["host_selected"] = row["provider"] in granted
        row["runtime_verified"] = False
    return report


def _selection(policy, requested):
    configured = policy.get("providers", ())
    workflows = policy.get("workflows", ())
    if requested is not None:
        require(type(requested) is str, "invalid_request", "A provider name must be a string.")
        workflows = [row for row in workflows if type(row) is dict and row.get("name") == requested]
    names = set()
    needed = set(configured) if requested is None else {requested} & set(configured)
    for workflow in workflows:
        name = workflow.get("name") if type(workflow) is dict else None
        require(type(name) is str and name not in _BUILTINS and name not in names, "invalid_workflow",
                "Workflow names must be unique and distinct from built-in providers.")
        names.add(name)
        steps = workflow.get("steps")
        require(type(steps) is list and 1 <= len(steps) <= 32 and all(
            type(step) is dict and type(step.get("provider")) is str for step in steps
        ), "invalid_workflow", "Invalid workflow step providers.")
        required = {step["provider"] for step in steps}
        require(required <= set(configured), "provider_unavailable", "A workflow step has no host-selected provider.")
        needed.update(required)
    return [name for name in configured if name in needed], workflows


def activate(policy, *, requested=None):
    """Load one host-selected provider and its workflow dependencies, or all for a trusted caller."""
    names, workflows = _selection(policy, requested)
    records = []
    for name in names:
        spec = _BUILTINS[name]
        options = policy.get("provider_options", {}).get(name, {})
        if name in _PRICE_OPTIONS:
            require(all(options.get(key) for key in _PRICE_OPTIONS[name]), "price_approval_required",
                    "The host policy must explicitly approve prices for this quotation provider.")
        row, artifact = _descriptor(spec, options)
        pinned = policy.get("provider_pins", {}).get(spec.name)
        require(pinned is None or pinned == row.artifact_sha256, "provider_changed",
                "A selected provider differs from its host artifact pin.")
        if spec.module == "office":
            require(all(Path(path).is_file() and access(path, X_OK) for path in ("/usr/bin/pdftotext", "/usr/bin/pdftoppm")),
                    "provider_unavailable", "Office verification requires Poppler tools.")
        try:
            factory = getattr(import_module(f"genesis_hands.{spec.module}"), spec.factory)
            provider = factory(**options)
            if name == "office.offer":
                provider.check_runtime()
        except (AttributeError, ImportError, OSError, ValueError, TypeError) as error:
            raise WorkshopError("provider_unavailable", "A selected provider could not initialize.") from error
        records.append((replace(row, version=provider.version), provider, artifact))
    catalog = Catalog(row for row, _, _ in records)
    for row, provider, artifact in records:
        catalog.activate(row.key, provider, artifact=artifact, grants={row.pin})
    return (*catalog.providers(), *(build_workflow(row, catalog) for row in workflows))
