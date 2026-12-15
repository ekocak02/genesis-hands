"""Built-in byte-copy and checksum providers for reusable workflows."""

from hashlib import sha256


class Copy:
    name = "workshop-copy"
    version = "1"

    def render(self, inputs, params):
        if set(inputs) != {"source"} or params:
            raise ValueError("Expected one source and no parameters.")
        return {"output": inputs["source"]}

    def verify(self, inputs, params, outputs):
        if outputs != self.render(inputs, params):
            raise ValueError("Copy verification failed.")
        return {"ok": True, "bytes": len(outputs["output"])}


class Checksum:
    name = "workshop-sha256"
    version = "1"

    def render(self, inputs, params):
        if set(inputs) != {"source"} or params:
            raise ValueError("Expected one source and no parameters.")
        return {"sha256.txt": (sha256(inputs["source"]).hexdigest() + "\n").encode("ascii")}

    def verify(self, inputs, params, outputs):
        if outputs != self.render(inputs, params):
            raise ValueError("Checksum verification failed.")
        return {"ok": True}
