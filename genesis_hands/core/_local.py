"""Local, same-filesystem primitives for a trusted private Linux workspace."""
import ctypes
import errno
import hashlib
import json
import math
import os
import stat
from contextlib import contextmanager
from pathlib import Path


class HandsError(ValueError):
    """A classified refusal. No automatic retry is implied."""

    def __init__(self, code, detail=None):
        self.code = code
        super().__init__(detail or code)


def require(condition, code="invalid_request"):
    if not condition:
        raise HandsError(code)


def encode(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def clone(obj):
    def visit(x, depth):
        require(depth < 64)
        if type(x) is dict:
            for k, v in x.items():
                require(type(k) is str)
                visit(v, depth + 1)
        elif type(x) is list:
            for v in x:
                visit(v, depth + 1)
        else:
            require(x is None or type(x) in (bool, int, str) or type(x) is float and math.isfinite(x))
    visit(obj, 0)
    return json.loads(encode(obj).encode())


def digest(data):
    return hashlib.sha256(data if type(data) is bytes else encode(data).encode()).hexdigest()


def relative(name):
    require(type(name) is str and name and name.isprintable() and "\\" not in name, "unsafe_path")
    parts = name.split("/")
    require(len(parts) <= 64 and len(name.encode()) < 4096 and
            all(p not in ("", ".", "..", ".hands") and len(p.encode()) <= 255 for p in parts), "unsafe_path")
    return name


def directory(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode), "unsafe_path")
    return [info.st_dev, info.st_ino]


def workspace(value):
    root = Path(value).absolute()
    require(root.resolve(strict=True) == root, "unsafe_root")
    directory(root)
    return root


def parent_id(root, name):
    folder = root
    ident = directory(folder)
    for part in relative(name).split("/")[:-1]:
        folder /= part
        ident = directory(folder)
    require(ident[0] == root.stat().st_dev, "different_device")
    return ident


def exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def identity(st):
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "unsafe_path")
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode & 0o777]


@contextmanager
def folder_fd(folder):
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        yield fd
    finally:
        os.close(fd)


def flush(folder):
    with folder_fd(folder) as fd:
        os.fsync(fd)


def read(path):
    expected = identity(path.lstat())
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        require(identity(os.fstat(fd)) == expected, "stale")
        data = stream.read()
        require(identity(os.fstat(fd)) == expected == identity(path.lstat()), "stale")
    return data, expected + [digest(data)]


def save(path, data, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(fd, mode)
        os.fsync(fd)
    _, stamp = read(path)
    require(stamp[-1] == digest(data), "verify_failed")
    return stamp


def same_move(before, after):
    # Linux rename changes ctime on the renamed inode.
    return before[:4] == after[:4] and before[5:] == after[5:]


def move(source, dest, *, swap=False, left_parent=None, right_parent=None, before=None, replacing=None):
    try:
        syscall = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        raise HandsError("unsupported_filesystem") from None
    with folder_fd(source.parent) as left, folder_fd(dest.parent) as right:
        for fd, expected in ((left, left_parent), (right, right_parent)):
            if expected is not None:
                st = os.fstat(fd)
                require([st.st_dev, st.st_ino] == expected, "stale")
        for fd, name, expected in ((left, source.name, before), (right, dest.name, replacing)):
            if expected is not None:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if len(expected) == 2:
                    require(stat.S_ISDIR(st.st_mode) and [st.st_dev, st.st_ino] == expected, "stale")
                else:
                    require(identity(st) == expected[:-1], "stale")
        if syscall(left, os.fsencode(source.name), right, os.fsencode(dest.name), 2 if swap else 1):
            code = ctypes.get_errno()
            if code == errno.EEXIST:
                raise HandsError("occupied")
            raise OSError(code, os.strerror(code))
        os.fsync(left)
        os.fsync(right)


def inventory(root):
    result = {"directory": directory(root), "folders": {}, "files": {}}
    outputs = {}

    def walk(folder):
        for path in sorted(folder.iterdir()):
            name = relative(path.relative_to(root).as_posix())
            if stat.S_ISDIR(path.lstat().st_mode):
                result["folders"][name] = directory(path)
                walk(path)
            else:
                outputs[name], result["files"][name] = read(path)
    walk(root)
    return result, outputs
