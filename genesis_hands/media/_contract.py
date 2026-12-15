"""Shared checks for local byte-to-byte providers."""

from importlib import import_module


MAX_BYTES = 16 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def payload(mapping, role):
    require(type(mapping) is dict and mapping.keys() == {role}, f"Expected only the {role!r} role")
    value = mapping[role]
    require(type(value) is bytes and 0 < len(value) <= MAX_BYTES, f"Invalid or oversized {role!r} bytes")
    return value


def parameters(params, allowed=()):
    require(type(params) is dict and set(params) <= set(allowed), "Unsupported provider parameters")
    return params


def optional(module):
    try:
        return import_module(module)
    except (ImportError, OSError) as error:
        raise ValueError(f"Optional runtime {module!r} is unavailable") from error
