# Local action engine

Use a private Linux workspace on one local filesystem. The host chooses the root, allowed actions and provider implementations. Both write permissions default to false. The core uses Python's standard library, including SQLite, and requires Linux `renameat2` support for no-replace publication and atomic exchange. It fails closed if the filesystem lacks a required operation.

## Create and verify a new package

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from genesis_hands.core import Engine

class Copy:
    name = "copy-one"
    version = "1"

    def render(self, inputs, params):
        return {"document.txt": inputs["source"]}

    def verify(self, inputs, params, outputs):
        if outputs != {"document.txt": inputs["source"]}:
            raise ValueError("copy differs")
        return {"ok": True}

with TemporaryDirectory() as root:
    Path(root, "source.txt").write_text("example", encoding="utf-8")
    engine = Engine(root, providers=[Copy()], allow_new=True)
    plan = engine.preview({
        "key": "copy-01", "provider": "copy-one", "target": "delivery",
        "inputs": {"source": "source.txt"}, "params": {},
    })
    receipt = engine.apply(plan)
    assert receipt["status"] == "completed"
    assert engine.apply(plan) == receipt
```

A provider receives logical names and bytes. Its `name` and `version` are nonempty strings. The host must pin the implementation and change its effective version when the artifact or dependencies change. The engine cannot identify a different implementation advertising the same version. Host-selected code runs in the host process with its privileges. Isolate untrusted programs outside this process.

`render(inputs, params)` returns a nonempty mapping from package-relative names to bytes. `verify(inputs, params, outputs)` must be read-only, repeatable and return a JSON object explicitly reporting `{"ok": true}`, `{"verified": true}` or `{"status": "verified"}`. Raise `ValueError` on failure. An empty response, measurements alone, a partial result or a contradictory verdict stops publication. Return only safe measurements. Verification runs on staged bytes and again on the published bytes. A directory appearing on disk is not a delivery signal. Release only after `apply` returns `completed`. On a failed post-publication check the engine keeps the visible package in place, raises `verify_failed` and records `verification_failed`. Read `status(key)` before deciding what to do next. Never delete a visible package to force a retry.

Preview reads inputs and binds their revisions, the relative target and its parent identity, provider version, parameters and host policy. It does not run the renderer or write a target. The host therefore authorizes production inside the specified new directory. If a specific file set, price or business rule must be enforced, pin it in trusted provider configuration and validate it against the request and actual output. Ordinary request fields cannot establish business authority. Use narrowly scoped providers without external writes. The local engine cannot undo a remote effect.

## Files and approvals

Use one `key` of 1–128 ASCII letters, digits, underscores or hyphens per action. All operations in a file request use distinct paths. Parent directories must already exist. No implicit overwrite of a copy or rename destination is allowed.

```json
{
  "key": "file-set-1",
  "operations": [
    {"op": "write", "path": "notes.txt", "text": "new UTF-8 content"},
    {"op": "copy", "path": "draft.txt", "to": "review.txt"},
    {"op": "rename", "path": "incoming.txt", "to": "received.txt"},
    {"op": "archive", "path": "old.txt", "to": "archive/old.txt"}
  ]
}
```

- `allow_new=True` permits creation of new files and packages. UTF-8 writes to existing files, renames, archival moves and undo require `allow_originals=True` and one explicit approval for the full preview. Mixed batches require both permissions. Archive moves a file to a free path. There is no permanent-delete action.
- Show the host the exact plan, including `request` and `diff`. For changes to originals pass the reviewed digest separately as `engine.apply(plan, confirm=approved_digest)`. An approval hash identifies a plan. Anyone holding that plan can read the hash. Protect the channel that supplies the confirmation, enforce user decisions there and never echo the digest automatically from untrusted input.
- Bump the host's `permission_version` after a policy change. Recreate the engine from trusted policy at each request. Use a separate root per authorization domain. An already running host must serialize revocation with active jobs.
- `engine.preview_undo(key)` compares current state to the recorded delivery. Inspect `restore` and `conflict` per file and approve the new plan separately through `apply`. Later edits are skipped with a `partial` receipt. A change since the undo preview invalidates that preview. Changed packages are refused as a unit. Withdrawn packages and new files move into the private recovery area.
- `changes` counts requested, applied, unchanged and failed items. A repeat returns the first operation's counts. `engine.status(key)` reads the journal summary. It is historical evidence, not a fresh inspection. To check current bytes, resubmit the same approved plan. Keep the original plan secure, since it can include request text. The status summary omits provider measurements.

## Recovery boundaries

The reserved `.hands/` directory is host-owned and mode 0700. Its SQLite journal stores operation metadata, logical paths, file stamps and hashes. It omits raw file bodies and request payloads. The **recovery and staging directories do contain bytes**. Protect both the workspace and its backups. Set `quota_bytes` to bound retained recovery file sizes (default 1 GiB). A replacement reserves space for the verified copy and the exchanged original. Scratch bytes, database overhead and free filesystem space are separate concerns. A quota failure calls for a host-managed archive. No journal or recovery history is automatically pruned.

| State | Handling |
|---|---|
| `intent` | Recorded before preparation. Interruption can leave partial staging or an unknown effect. Inspect it. The engine refuses to rerun the renderer automatically. |
| `ready` | Staged identity and expected content recorded. Resubmitting the exact plan checks location and identity. A missing or substituted package stops recovery. |
| `review` | Publication may have occurred. Delivery is blocked. Inspect the original package with the same plan. A missing or changed package cannot be recreated automatically. |
| `verification_failed` | Post-publication verification failed. The package remains visible with `delivery_allowed: false` in its status summary. Reapplying the same plan can only inspect the original identity and bytes. Successful verification completes the operation without rerendering or moving the package. |
| `completed` | Verified after publication. Replaying the same plan rechecks current output. A different plan with the key is refused. |
| `restoring` | Resume with the original undo plan and its separate confirmation. |
| `undone` / `partial` | Historical outcome of recovery. Review any conflicts before planning further work. |

The workspace lock serializes cooperating engines. A package becomes visible by a single directory rename. An in-place batch publishes **one file at a time**. All planned backups are checked first. A failure after publication may require reconciliation and is never proof that nothing happened. Preserve the journal and recovery area together. Do not remove a pending record just to allow a repeat.

The engine rejects unsafe relative paths, links and overlapping file operations. It checks file content, device, inode, modification and change times, and rechecks directory descriptors at rename. These checks are suitable for a private workspace with cooperative writers. A separate process can still race filesystem checks, particularly between the last stat and rename. Exclude other writers while executing. Filesystem identities can be reused and timestamps can be coarse. Require stronger storage generation controls where that matters. Ordinary content and Unix permission bits are in scope. ACLs, extended attributes, ownership transfer and special mode preservation are outside this interface. Keep files needing those features out of in-place edits.

See [Organize a folder](organize.md) for collision-aware discovery and undo.
