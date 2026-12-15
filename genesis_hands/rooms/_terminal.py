"""Fixed workspace actions, executed through the room's real PTY."""

import json
import os
from pathlib import Path
import stat
import sys
import termios

_FOLDER = Path("/work")
_NAMES = {"draft", "saved"}
_ACTIONS = {"status", "list", "show", "count"}
_LIMIT = 16_384


def content(name):
    path = _FOLDER / name
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("The workspace object is not a regular file")
        body = source.read(_LIMIT + 1)
        if len(body) > _LIMIT:
            raise ValueError("The workspace text exceeds its size limit")
        return body.decode("utf-8")


def evaluate(action, name):
    if type(action) is not str or action not in _ACTIONS:
        raise ValueError("Unsupported terminal action")
    if action in ("show", "count"):
        if type(name) is not str or name not in _NAMES:
            raise ValueError("Use the workspace name draft or saved")
        text = content(name)
        if action == "show":
            return text
        return f"{len(text.splitlines())} lines, {len(text.split())} words, {len(text.encode('utf-8'))} bytes"
    if name is not None:
        raise ValueError("This terminal action accepts no file name")
    if action == "list":
        return "\n".join(name for name in sorted(_NAMES) if (_FOLDER / name).is_file()) or "(empty)"
    return ""


def reply(record):
    temporary = _FOLDER / "terminal.staged"
    temporary.write_text(json.dumps(record), encoding="utf-8")
    temporary.replace(_FOLDER / "terminal")


def main():
    prompt = sys.argv[1]
    tty = os.isatty(0)
    if not tty or Path.cwd() != _FOLDER:
        raise RuntimeError("The workspace PTY did not initialize")
    mode = termios.tcgetattr(0)
    mode[3] &= ~termios.ECHO
    termios.tcsetattr(0, termios.TCSANOW, mode)
    print(f"{prompt}> ", end="", flush=True)
    base = {"prompt": prompt, "tty": True, "cwd": "/work"}
    reply(base | {"action": "status", "output": ""})
    while raw := sys.stdin.buffer.readline(513):
        try:
            if len(raw) > 512:
                raise ValueError("The terminal request exceeds the size limit")
            row = json.loads(raw)
            if type(row) is not dict or row.keys() != {"action", "name"}:
                raise ValueError("Malformed terminal request")
            output = evaluate(row["action"], row["name"])
            reply(base | {"action": row["action"], "output": output})
            if row["action"] != "status":
                print(row["action"] + (" " + row["name"] if row["name"] else ""))
                # Render controls as text instead of passing escape sequences into the PTY.
                safe = "".join(char if char.isprintable() or char == "\n" else "�" for char in output)
                print(safe)
                print(f"{prompt}> ", end="", flush=True)
        except (OSError, TypeError, ValueError) as error:
            reply({"error": str(error)})


if __name__ == "__main__":
    main()
