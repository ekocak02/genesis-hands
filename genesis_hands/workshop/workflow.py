"""Compile a trusted ordered workflow into a deterministic Engine provider."""

from dataclasses import dataclass

from .catalog import NAME, digest, json_bytes, parse_json, require


def _name(value):
    return type(value) is str and NAME.fullmatch(value) is not None


def _bindings(mapping, sources):
    require(type(mapping) is dict and bool(mapping) and len(mapping) <= 64, "invalid_workflow",
            "Expected a nonempty workflow binding map.")
    for alias, ref in mapping.items():
        require(_name(alias) and type(ref) is str, "invalid_workflow", "Invalid file binding.")
        step, separator, output = ref.partition("/")
        require(bool(separator) and step in sources and _name(output)
                and (step != "input" or output in sources["input"]), "invalid_workflow",
                "A binding must refer to an available earlier output.")
    return tuple(sorted(mapping.items()))


def _files(value):
    require(type(value) is dict and value and all(_name(key) and type(body) is bytes for key, body in value.items()),
            "invalid_workflow_output", "A workflow provider must return named bytes.")
    return value


@dataclass(frozen=True)
class _Step:
    ident: str
    provider: object
    inputs: tuple
    parameters: bytes


@dataclass(frozen=True)
class _Workflow:
    name: str
    version: str
    inputs: tuple
    steps: tuple
    outputs: tuple

    def _evaluate(self, inputs, params):
        require(type(inputs) is dict and inputs.keys() == set(self.inputs)
                and all(type(value) is bytes for value in inputs.values()) and type(params) is dict and not params,
                "invalid_workflow_input", "Workflow input roles must match and parameters are fixed.")
        available = {f"input/{key}": value for key, value in inputs.items()}
        for step in self.steps:
            require(all(ref in available for _, ref in step.inputs), "missing_workflow_output",
                    "A provider omitted an output needed by the workflow.")
            step_inputs = {key: available[ref] for key, ref in step.inputs}
            options = parse_json(step.parameters)
            generated = _files(step.provider.render(dict(step_inputs), options))
            result = step.provider.verify(dict(step_inputs), parse_json(step.parameters), dict(generated))
            require(type(result) is dict and result.get("ok", True) is True and result.get("verified", True) is True
                    and result.get("status", "verified") in ("verified", "passed", "completed", "ok")
                    and (result.get("ok") is True or result.get("verified") is True or result.get("status") == "verified"),
                    "workflow_verification", "A workflow step did not pass verification.")
            available.update({f"{step.ident}/{key}": value for key, value in generated.items()})
        require(all(ref in available for _, ref in self.outputs), "missing_workflow_output",
                "A provider omitted a requested workflow output.")
        return {key: available[ref] for key, ref in self.outputs}

    def render(self, inputs, params):
        return self._evaluate(inputs, params)

    def verify(self, inputs, params, outputs):
        require(outputs == self._evaluate(inputs, params), "workflow_verification",
                "The saved workflow outputs differ from the verified outputs.")
        return {"ok": True, "verified_steps": len(self.steps), "outputs": len(self.outputs)}


def build_workflow(definition, catalog):
    """Build from host-owned data, without expressions, paths or implicit provider choices."""
    require(type(definition) is dict and definition.keys() == {"name", "inputs", "steps", "outputs"}
            and _name(definition["name"]), "invalid_workflow", "Invalid workflow definition.")
    inputs = definition["inputs"]
    require(type(inputs) is list and 0 < len(inputs) <= 64 and all(_name(part) for part in inputs)
            and len(set(inputs)) == len(inputs), "invalid_workflow", "Invalid workflow input roles.")
    steps = definition["steps"]
    require(type(steps) is list and 0 < len(steps) <= 32, "invalid_workflow", "Invalid workflow step count.")
    sources = {"input": set(inputs)}
    compiled = []
    for row in steps:
        require(type(row) is dict and row.keys() == {"id", "capability", "provider", "inputs", "params"}
                and all(_name(row[key]) for key in ("id", "capability", "provider")) and row["id"] not in sources
                and type(row["params"]) is dict, "invalid_workflow", "Invalid or repeated workflow step.")
        provider = catalog.select(row["capability"], row["provider"])
        require(provider.effects and set(provider.effects) <= {"read", "create"}, "invalid_workflow",
                "Workflows require a deterministic provider without external or in-place effects.")
        compiled.append(_Step(row["id"], provider, _bindings(row["inputs"], sources), json_bytes(row["params"])))
        sources[row["id"]] = None
    outputs = _bindings(definition["outputs"], sources)
    require(all(not ref.startswith("input/") for _, ref in outputs), "invalid_workflow",
            "Workflow outputs must come from verified steps.")
    effective = digest({"definition": definition, "provider_versions": [step.provider.version for step in compiled]})
    return _Workflow(definition["name"], f"1+{effective}", tuple(inputs), tuple(compiled), outputs)
