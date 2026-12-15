"""One cooperative local writer. No request bodies, document bytes or provider results in SQLite."""
import fcntl
import json
import os
import sqlite3
from contextlib import contextmanager, closing

from ._local import directory, encode, exists, flush, folder_fd, require


def private(path):
    if not exists(path):
        path.mkdir(mode=0o700)
        flush(path.parent)
    directory(path)
    info = path.stat()
    require(info.st_uid == os.geteuid() and not info.st_mode & 0o077, "unsafe_state")
    return path


@contextmanager
def session(root, create=False):
    with folder_fd(root) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = root / ".hands"
        if not create and not exists(state):
            yield None
            return
        private(state)
        dbfile = state / "operations.db"
        for suffix in ("", "-journal", "-shm", "-wal"):
            obj = state / (dbfile.name + suffix)
            if exists(obj):
                require(not obj.is_symlink() and obj.is_file() and obj.stat().st_nlink == 1, "unsafe_state")
        with closing(sqlite3.connect(dbfile, isolation_level=None)) as db:
            require(db.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",), "journal")
            db.execute("PRAGMA synchronous=EXTRA")
            db.execute("CREATE TABLE IF NOT EXISTS jobs (k TEXT PRIMARY KEY, info TEXT NOT NULL)")
            yield db


def find(db, key):
    if db is None:
        return None
    row = db.execute("SELECT info FROM jobs WHERE k=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def record(db, job, state):
    job["status"] = state
    db.execute("BEGIN IMMEDIATE")
    db.execute("INSERT INTO jobs VALUES(?,?) ON CONFLICT(k) DO UPDATE SET info=excluded.info",
               (job["key"], encode(job)))
    db.execute("COMMIT")
