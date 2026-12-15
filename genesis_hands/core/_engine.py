"""Authorized Linux workspace transactions, addressed by an immutable plan digest."""
import errno
import functools
import re
import secrets
import sqlite3

from . import _files
from ._journal import find, private, record, session
from ._local import (HandsError, clone, digest, directory, exists, flush, inventory,
                     move, parent_id, read, relative, require, save, workspace)


def _point(tag):
    """Crash-test seam, not exposed to requests."""


def _checked(method):
    @functools.wraps(method)
    def checked(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except HandsError:
            raise
        except (FileNotFoundError, NotADirectoryError):
            raise HandsError("stale") from None
        except (OSError, sqlite3.Error) as error:
            if getattr(error, "errno", None) in (errno.ENOSPC, errno.EDQUOT) or getattr(
                    error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                raise HandsError("storage_full", "Storage full. Review and archive recovery data.") from None
            raise HandsError("storage_error") from None
    return checked


def _key(value):
    require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value))
    return value


def _seal(details):
    return dict(details, approval=digest(details))


def _counts(total, unchanged=0, failed=0):
    return dict(requested=total, applied=total-unchanged-failed, unchanged=unchanged, failed=failed)


def _summary(job):
    keys = ("key", "status", "approval", "target", "outputs", "changes", "provider", "version")
    summary = {k: job[k] for k in keys if k in job}
    if job["status"] in ("review", "verification_failed"):
        summary["delivery_allowed"] = False
    return summary


def _assert_verified(provider, inputs, params, outputs):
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


class Engine:
    """One trusted root and host-selected providers. Authority never comes from request data."""

    def __init__(self, root, *, providers=(), allow_new=False, allow_originals=False,
                 permission_version="1", quota_bytes=1073741824):
        self.root = workspace(root)
        self._root_id = directory(self.root)
        require(type(allow_new) is bool and type(allow_originals) is bool)
        require(type(permission_version) is str and permission_version)
        require(type(quota_bytes) is int and quota_bytes >= 0)
        self.allow_new = allow_new
        self.allow_originals = allow_originals
        self.permission_version = permission_version
        self.quota_bytes = quota_bytes
        self.providers = {}
        for provider in providers:
            require(type(provider.name) is str and provider.name and provider.name not in self.providers)
            require(type(provider.version) is str and provider.version)
            require(callable(provider.render) and callable(provider.verify))
            self.providers[provider.name] = provider

    def _policy(self):
        require(directory(self.root) == self._root_id and self.root.resolve() == self.root, "stale")
        return dict(root=self._root_id, location=digest(str(self.root)), version=self.permission_version,
                    new=self.allow_new, originals=self.allow_originals, quota=self.quota_bytes)

    def _provider(self, name):
        require(type(name) is str and name in self.providers, "unknown_provider")
        provider = self.providers[name]
        require(provider.name == name and type(provider.version) is str and provider.version, "stale")
        return provider

    def _inputs(self, request):
        inputs, versions = {}, {}
        require(type(request["inputs"]) is dict and type(request["params"]) is dict)
        for label, path in request["inputs"].items():
            relative(label)
            parent = parent_id(self.root, path)
            inputs[label], stamp = read(self.root / path)
            versions[label] = [parent, stamp]
        return inputs, versions

    def _describe(self, req):
        require(type(req) is dict)
        plan = dict(key=_key(req.get("key")), action="apply", request=req, policy=self._policy())
        if "operations" in req:
            require(req.keys() == {"key", "operations"})
            require(self.allow_new or self.allow_originals, "denied")
            diff, parents = _files.describe(self.root, req["operations"])
            approval = any(map(_files.original, diff))
            require(not approval or self.allow_originals, "denied")
            require(self.allow_new or all(map(_files.original, diff)), "denied")
            plan.update(diff=diff, parents=parents, requires_approval=approval)
        else:
            require(req.keys() == {"key", "provider", "inputs", "params", "target"})
            require(self.allow_new, "denied")
            prov = self._provider(req["provider"])
            target = relative(req["target"])
            parent = parent_id(self.root, target)
            require(not exists(self.root / target), "occupied")
            _, versions = self._inputs(req)
            plan.update(provider=prov.name, version=prov.version, target=target, parent=parent,
                        sources=versions, requires_approval=False)
        return _seal(plan)

    @_checked
    def preview(self, request):
        """Read-only. Never execute a renderer just to preview a request."""
        return self._describe(clone(request))

    def _quota(self, additional):
        used = 0
        for folder in (self.root / ".hands").glob("work-*"):
            directory(folder)
            for path in folder.rglob("*"):
                require(not path.is_symlink(), "unsafe_state")
                if path.is_file():
                    used += path.stat().st_size
        require(used + additional <= self.quota_bytes, "quota_exceeded")

    @_checked
    def status(self, key):
        self._policy()
        require(self.allow_new or self.allow_originals, "denied")
        with session(self.root) as db:
            job = find(db, _key(key))
            require(job is not None, "missing")
            # A crash can occur between the namespace change and SQLite commit.
            if job["status"] == "ready" and "manifest" in job:
                if not exists(self.root / ".hands" / job["work"] / "package"):
                    job["status"] = "review"
            return _summary(job)

    @_checked
    def apply(self, plan, *, confirm=None):
        """Apply a host-approved preview or reconcile the same interrupted plan."""
        plan = clone(plan)
        require(type(plan) is dict)
        approval = plan.pop("approval", None)
        require(digest(plan) == approval, "invalid_plan")
        plan["approval"] = approval
        key = _key(plan.get("key"))
        require(plan.get("policy") == self._policy(), "stale")
        require(confirm is None or confirm == approval, "invalid_approval")
        if plan.get("requires_approval") is not False:
            require(self.allow_originals and confirm == approval, "approval_required")
        if plan.get("action") == "undo":
            require(self.allow_originals and confirm == approval, "approval_required")
            return self._undo(plan)
        require(plan.get("action") == "apply" and type(plan.get("request")) is dict)
        require(self.allow_new or self.allow_originals, "denied")
        if not exists(self.root / ".hands"):
            require(self._describe(plan["request"]) == plan, "stale")
        try:
            with session(self.root, create=True) as db:
                job = find(db, key)
                if job:
                    require(job["approval"] == approval, "key_conflict")
                    require(job["status"] in ("ready", "completed") or
                            ("manifest" in job and job["status"] in ("review", "verification_failed")), "unknown")
                else:
                    require(self._describe(plan["request"]) == plan, "stale")
                    job = {k: v for k, v in plan.items() if k != "request"}
                    job["work"] = "work-" + secrets.token_hex(16)
                    if "diff" in job:
                        needed = sum(item["before"][2] * (2 if item["op"] == "write" else 1)
                                     for item in job["diff"] if _files.original(item) and not item["unchanged"])
                        self._quota(needed)
                    record(db, job, "intent")
                    _point("intent")
                    work = private(self.root / ".hands" / job["work"])
                    if "diff" in job:
                        _files.prepare(self.root, work, job["diff"], plan["request"]["operations"])
                    else:
                        self._render(plan, job, work)
                    record(db, job, "ready")
                    _point("ready")
                work = self.root / ".hands" / job["work"]
                directory(work)
                if "diff" in job:
                    verification = self._commit_files(job, work)
                else:
                    verification = self._publish(db, plan, job, work)
                if job["status"] != "completed":
                    record(db, job, "completed")
                    _point("completed")
                return dict(_summary(job), verification=verification)
        except HandsError as error:
            if error.code == "quota_exceeded":
                raise HandsError(error.code, "Recovery quota exceeded. Review and archive previous versions.") from None
            raise

    def _render(self, plan, job, work):
        req = plan["request"]
        provider = self._provider(job["provider"])
        inputs, versions = self._inputs(req)
        require(versions == job["sources"] and provider.version == job["version"], "stale")
        outputs = provider.render(dict(inputs), clone(req["params"]))
        require(type(outputs) is dict and outputs, "invalid_output")
        stage = private(work / "package")
        folders = {stage}
        for name, data in outputs.items():
            require(type(data) is bytes, "invalid_output")
            path = stage / relative(name)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            folders.update(p for p in path.parents if p == stage or stage in p.parents)
            save(path, data)
        for folder in sorted(folders, key=lambda p: -len(p.parts)):
            flush(folder)
        flush(work)
        manifest, reread = inventory(stage)
        require(reread == outputs, "verify_failed")
        _assert_verified(provider, inputs, req["params"], reread)
        job["manifest"] = manifest
        job["outputs"] = {name: digest(data) for name, data in reread.items()}

    def _publish(self, db, plan, job, work):
        req = plan["request"]
        provider = self._provider(job["provider"])
        inputs, versions = self._inputs(req)
        require(versions == job["sources"] and provider.version == job["version"], "stale")
        require(parent_id(self.root, job["target"]) == job["parent"], "stale")
        target, stage = self.root / job["target"], work / "package"
        if exists(stage):
            require(job["status"] == "ready" and not exists(target), "occupied")
            require(inventory(stage)[0] == job["manifest"], "stale")
            require(self._policy() == job["policy"], "stale")
            move(stage, target, right_parent=job["parent"], before=job["manifest"]["directory"])
            _point("renamed")
        if job["status"] == "ready":
            record(db, job, "review")
            _point("published")
        require(exists(target), "unknown")
        actual, outputs = inventory(target)
        require(actual == job["manifest"], "unknown")
        try:
            verification = _assert_verified(provider, inputs, req["params"], outputs)
            require(inventory(target)[0] == actual and self._inputs(req)[1] == versions, "stale")
        except Exception:
            # Keep the visible object. Retry only inspection of the same manifest.
            job.pop("changes", None)
            record(db, job, "verification_failed")
            raise HandsError("verify_failed") from None
        job["changes"] = _counts(len(outputs))
        return verification

    def _commit_files(self, job, work):
        items = job["diff"]
        _files.check_parents(self.root, job["parents"])
        if job["status"] == "completed":
            _files.verify(self.root, items)
        else:
            require(self._policy() == job["policy"], "stale")
            _files.execute(self.root, work, items, job["parents"], _point)
            _point("published")
        job["changes"] = _counts(len(items), sum(r["unchanged"] for r in items))
        job["outputs"] = {r["to"]: r["sha256"] for r in items}
        return {"read_after_write": True}

    def _undo_plan(self, job):
        require(job is not None and job["status"] == "completed", "not_completed")
        plan = dict(action="undo", key=job["key"], policy=self._policy(),
                    original=job["approval"], requires_approval=True)
        if "diff" in job:
            _files.check_parents(self.root, job["parents"])
            plan["diff"] = _files.undo_view(self.root, job["diff"])
        else:
            require(parent_id(self.root, job["target"]) == job["parent"], "stale")
            require(inventory(self.root / job["target"])[0] == job["manifest"], "stale")
            plan["target"] = job["target"]
        return _seal(plan)

    @_checked
    def preview_undo(self, key):
        require(self.allow_originals, "denied")
        self._policy()
        with session(self.root) as db:
            return self._undo_plan(find(db, _key(key)))

    def _undo(self, plan):
        with session(self.root) as db:
            job = find(db, plan["key"])
            require(job and job["approval"] == plan.get("original"), "stale")
            work = self.root / ".hands" / job["work"]
            directory(work)
            if job["status"] == "completed":
                require(self._undo_plan(job) == plan, "stale")
                if "diff" in job:
                    needed = sum(item["after"][0][2] - (item["before"][2] if _files.original(item) else 0)
                                 for item, step in zip(job["diff"], plan["diff"])
                                 if step["restore"] and item["op"] in ("write", "copy"))
                else:
                    needed = sum(row[2] for row in job["manifest"]["files"].values())
                self._quota(max(0, needed))
                job["undo_approval"] = plan["approval"]
                record(db, job, "restoring")
            require(job.get("undo_approval") == plan["approval"], "stale")
            if job["status"] == "restoring":
                if "diff" in job:
                    _files.rollback(self.root, work, job["diff"], plan["diff"], job["parents"], _point)
                    job["changes"] = _counts(len(plan["diff"]), sum(i["unchanged"] for i in job["diff"]),
                                             sum(i["conflict"] for i in plan["diff"]))
                else:
                    target, archive = self.root / job["target"], work / "withdrawn"
                    require(parent_id(self.root, job["target"]) == job["parent"], "stale")
                    if exists(target):
                        require(inventory(target)[0] == job["manifest"], "stale")
                        move(target, archive, left_parent=job["parent"], before=job["manifest"]["directory"])
                    require(inventory(archive)[0] == job["manifest"], "unknown")
                record(db, job, "partial" if job["changes"]["failed"] else "undone")
            return dict(_summary(job), approval=plan["approval"], verification={"read_after_write": True})
