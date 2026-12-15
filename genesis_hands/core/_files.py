"""Non-overlapping file operations. A batch is resumable, not globally atomic."""
from ._local import (digest, exists, flush, move, parent_id, read,
                     relative, require, same_move, save)


def describe(root, operations):
    require(type(operations) is list and operations)
    items, parents, used = [], {}, set()
    for op in operations:
        require(type(op) is dict)
        kind = op.get("op")
        require(kind in ("copy", "write", "rename", "archive"))
        require(op.keys() == {"op", "path", "text" if kind == "write" else "to"})
        src = relative(op["path"])
        dest = relative(op["to"]) if kind != "write" else src
        if kind != "write":
            require(src != dest)
        for name in {src, dest}:
            require(name not in used, "overlap")
            used.add(name)
            parents[name] = parent_id(root, name)
        old = read(root / src)[1] if exists(root / src) else None
        if kind == "write":
            require(type(op["text"]) is str)
            after = digest(op["text"].encode())
        else:
            require(old is not None, "missing")
            require(not exists(root / dest), "occupied")
            after = old[-1]
        items.append(dict(op=kind, path=src, to=dest, before=old, sha256=after,
                          unchanged=bool(kind == "write" and old and old[-1] == after)))
    return items, parents


def original(item):
    return item["op"] in ("rename", "archive") or item["op"] == "write" and item["before"] is not None


def check_parents(root, parents):
    for name, stamp in parents.items():
        require(parent_id(root, name) == stamp, "stale")


def prepare(root, work, items, operations):
    for i, (item, op) in enumerate(zip(items, operations)):
        if item["unchanged"]:
            continue
        if item["before"]:
            raw, stamp = read(root / item["path"])
            require(stamp == item["before"], "stale")
        if original(item):
            # Validate a separate private copy before the first original changes.
            item["saved"] = save(work / f"save-{i}", raw, stamp[5])
        if op["op"] in ("copy", "write"):
            data = raw if op["op"] == "copy" else op["text"].encode()
            mode = item["before"][5] if original(item) else 0o600
            item["prepared"] = save(work / f"next-{i}", data, mode)
    flush(work)


def observe(root, item):
    path = root / item["to"]
    target = read(path)[1] if exists(path) else None
    if item["op"] == "write":
        return [target, None]
    src = root / item["path"]
    return [target, read(src)[1] if exists(src) else None]


def preflight(root, work, i, item):
    """Resolve an interrupted rename by identity, never by matching text alone."""
    kind, before = item["op"], item["before"]
    dest, source = observe(root, item)
    if item["unchanged"]:
        require(dest == before, "stale")
        return False
    if original(item):
        require(read(work / f"save-{i}")[1] == item["saved"], "backup_changed")
    if kind in ("rename", "archive"):
        if source == before and dest is None:
            return True
        require(source is None and dest and same_move(before, dest), "unknown")
        return False
    if kind == "copy":
        require(source == before, "stale")
    tmp = work / f"next-{i}"
    staged = read(tmp)[1] if exists(tmp) else None
    if staged == item["prepared"]:
        require(dest == (before if kind == "write" else None), "stale")
        return True
    require(dest and same_move(item["prepared"], dest), "unknown")
    if original(item):
        require(staged and same_move(before, staged), "unknown")
    else:
        require(staged is None, "unknown")
    return False


def execute(root, work, items, parents, point):
    check_parents(root, parents)
    pending = [preflight(root, work, i, item) for i, item in enumerate(items)]
    for i, item in enumerate(items):
        if pending[i]:
            check_parents(root, {name: parents[name] for name in (item["path"], item["to"])})
            require(preflight(root, work, i, item), "stale")
            src = root / item["path"] if item["op"] in ("rename", "archive") else work / f"next-{i}"
            dest = root / item["to"]
            swap = item["op"] == "write" and original(item)
            move(src, dest, swap=swap, right_parent=parents[item["to"]],
                 left_parent=None if "prepared" in item else parents[item["path"]],
                 before=item.get("prepared", item["before"]), replacing=item["before"] if swap else None)
            point("file_published")
            require(not preflight(root, work, i, item), "verify_failed")
        item["after"] = observe(root, item)
        require(item["after"][0] and item["after"][0][-1] == item["sha256"], "verify_failed")
    check_parents(root, parents)
    verify(root, items)


def verify(root, items):
    require(all(observe(root, item) == item["after"] for item in items), "stale")


def undo_view(root, items):
    view = []
    for i, item in enumerate(items):
        current = observe(root, item)
        eligible = not item["unchanged"] and current == item["after"]
        view.append(dict(index=i, path=item["to"], current=current, restore=eligible,
                         conflict=not eligible and not item["unchanged"]))
    return view


def rollback(root, work, items, view, parents, point):
    check_parents(root, parents)
    for i, (item, entry) in enumerate(zip(items, view)):
        if not entry["restore"]:
            continue
        check_parents(root, {name: parents[name] for name in (item["path"], item["to"])})
        current = observe(root, item)
        dest = root / item["to"]
        if item["op"] in ("archive", "rename"):
            if current == entry["current"]:
                require(read(work / f"save-{i}")[1] == item["saved"], "backup_changed")
                move(dest, root / item["path"], left_parent=parents[item["to"]],
                     right_parent=parents[item["path"]], before=item["after"][0])
            now, src = observe(root, item)
            require(now is None and src and same_move(item["after"][0], src), "unknown")
        elif original(item):
            saved = work / f"save-{i}"
            if current == entry["current"]:
                require(read(saved)[1] == item["saved"], "backup_changed")
                move(saved, dest, swap=True, right_parent=parents[item["to"]],
                     before=item["saved"], replacing=item["after"][0])
            require(same_move(item["saved"], read(dest)[1]) and
                    same_move(item["after"][0], read(saved)[1]), "unknown")
        else:
            archive = work / f"undo-{i}"
            if current == entry["current"]:
                move(dest, archive, left_parent=parents[item["to"]], before=item["after"][0])
            require(not exists(dest) and same_move(item["after"][0], read(archive)[1]), "unknown")
        point("file_restored")
