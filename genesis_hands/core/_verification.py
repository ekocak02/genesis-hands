"""Apply the same provider verdict rules to direct calls and workflow steps."""
from ._local import clone, require


def verify_provider(provider, inputs, params, outputs):
    result = clone(provider.verify(dict(inputs), clone(params), dict(outputs)))
    require(type(result) is dict and result, "verify_failed")
    for field in ("ok", "verified", "passed", "success"):
        require(field not in result or result[field] is True, "verify_failed")
    require(result.get("status", "verified") == "verified"
            and not any(result.get(k) for k in ("error", "errors", "failed", "unknown", "partial", "uncertain")),
            "verify_failed")
    require(result.get("ok") is True or result.get("verified") is True
            or result.get("status") == "verified", "verify_failed")
    return result
