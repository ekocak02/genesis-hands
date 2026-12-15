"""Review a directory of regular files, then apply exact, non-destructive renames."""
import argparse
import json
import os
import re
import stat
import sys
import unicodedata
from collections import defaultdict

from .core import Engine, HandsError
from .core._local import clone, digest, directory, parent_id, read, relative, require

_GROUPS = {
    "documents": "pdf doc docx odt txt md rtf ppt pptx odp",
    "tables": "csv tsv xls xlsx ods",
    "images": "jpg jpeg png webp gif bmp tif tiff svg heic",
    "audio": "mp3 wav flac ogg m4a aac",
    "video": "mp4 avi webm mov mkv",
    "archives": "zip gz tgz bz2 tar xz 7z rar",
}
_TYPES = {ext: group for group, extensions in _GROUPS.items() for ext in extensions.split()}


def _fold(name):
    return unicodedata.normalize("NFKC", name).casefold()


def _destination(path, by_type):
    extension = _fold(path.suffix)
    group = _TYPES.get(extension[1:], "other")
    stem = _fold(path.stem)
    if not by_type:
        stem = stem.removeprefix(group + "--")
    slug = re.sub(r"[\W_]+", "-", stem).strip("-")
    if not slug or (extension and not extension[1:].isalnum()):
        return None
    filename = slug + extension
    if by_type:
        return path.parent / group / filename
    return path.parent / (group + "--" + filename)


class Organizer:
    """Scan one level. Never merge duplicate files, follow links or create folders."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def preview(self, folder, *, key, by_type=False):
        require(type(by_type) is bool and type(key) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key))
        require(self.engine.allow_originals, "denied")
        root = self.engine.root
        folder = relative(folder)
        ident = parent_id(root, folder + "/_")
        base = root / folder
        candidates, skipped, files = [], [], {}
        groups, targets = defaultdict(list), defaultdict(list)
        cache = {}

        def name(path):
            return path.relative_to(root).as_posix()

        def skip(path, reason):
            skipped.append({"path": name(path), "reason": reason})

        def occupied(parent):
            if parent not in cache:
                cache[parent] = {_fold(p.name) for p in parent.iterdir()}
            return cache[parent]

        for path in sorted(base.iterdir()):
            info = path.lstat()
            if path.name.startswith(".") or not path.name.isprintable() or "\\" in path.name:
                skip(path, "hidden_or_unsafe")
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                skip(path, "not_single_regular_file")
                continue
            stamp = read(path)[1]
            files[name(path)] = stamp
            groups[stamp[-1]].append(name(path))
            target = _destination(path, by_type)
            if target is None or len(target.name.encode()) > 255:
                skip(path, "invalid_name")
            elif target == path:
                skip(path, "already_standard")
            elif by_type and (target.parent.is_symlink() or not target.parent.is_dir()):
                skip(path, "missing_or_unsafe_category")
            else:
                candidates.append((path, target))
                targets[_fold(name(target))].append(name(path))

        moves = []
        for path, target in candidates:
            if len(targets[_fold(name(target))]) > 1 or _fold(target.name) in occupied(target.parent):
                skip(path, "collision")
                continue
            moves.append({"op": "rename", "path": name(path), "to": name(target)})
        plan = self.engine.preview({"key": key, "operations": moves}) if moves else None
        if plan:
            require(all(files[d["path"]] == d["before"] for d in plan["diff"]), "stale")
        require(directory(base) == ident, "stale")
        result = dict(folder=folder, key=key, by_type=by_type, discovered=len(files),
                      inventory=digest([ident, files]), moves=moves, skipped=skipped, plan=plan,
                      duplicates=[dict(sha256=sha, paths=paths) for sha, paths in groups.items() if len(paths) > 1])
        return dict(result, requires_approval=bool(moves), approval=digest(result) if moves else None)

    def apply(self, preview, *, confirm=None):
        data = clone(preview)
        require(type(data) is dict and data.get("requires_approval") is True, "no_moves")
        require(type(confirm) is str and data.get("approval") == confirm, "approval_required")
        body = {k: v for k, v in data.items() if k not in ("approval", "requires_approval")}
        require(digest(body) == confirm, "invalid_plan")
        plan = body["plan"]
        require(type(plan) is dict and plan.get("key") == body["key"] and plan.get("action") == "apply"
                and plan["request"] == {"key": body["key"], "operations": body["moves"]}
                and all(move["op"] == "rename" for move in body["moves"]), "invalid_plan")
        try:
            self.engine.status(body["key"])
        except HandsError as exc:
            if exc.code != "missing":
                raise
            fresh = self.preview(body["folder"], key=body["key"], by_type=body["by_type"])
            require(fresh == data, "stale")
        return self.engine.apply(plan, confirm=plan["approval"])


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("preview", "apply", "preview-undo", "undo"):
        command = actions.add_parser(name)
        command.add_argument("--root", required=True)
        if name in ("preview", "preview-undo"):
            command.add_argument("--key", required=True)
        else:
            command.add_argument("--confirm", required=True)
        if name == "preview":
            command.add_argument("--folder", required=True)
            command.add_argument("--by-type", action="store_true")
    args = parser.parse_args(argv)
    try:
        engine = Engine(args.root, allow_originals=True)
        organizer = Organizer(engine)
        if args.action == "preview":
            out = organizer.preview(args.folder, key=args.key, by_type=args.by_type)
        elif args.action == "preview-undo":
            out = engine.preview_undo(args.key)
        else:
            data = json.load(sys.stdin, object_pairs_hook=_unique)
            if args.action == "apply":
                out = organizer.apply(data, confirm=args.confirm)
            else:
                require(type(data) is dict and data.get("action") == "undo")
                out = engine.apply(data, confirm=args.confirm)
        print(json.dumps(out, ensure_ascii=True, allow_nan=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        print(json.dumps({"error": "Plan rejected. Check the root, permissions and current inventory."}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
