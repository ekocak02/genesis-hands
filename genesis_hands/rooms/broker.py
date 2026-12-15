"""Provision bounded Linux rooms and broker input without sharing X11 access."""

from base64 import b64decode
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
from threading import RLock, Thread
from time import monotonic, sleep
from uuid import uuid4


_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_PROMPT = re.compile(r"[a-zA-Z0-9_-]{1,20}")
_ACCENT = re.compile(r"#[0-9a-fA-F]{6}")
_TERMINAL_ACTIONS = {"status", "list", "show", "count"}
_TERMINAL_NAMES = {"draft", "saved"}
_BOOT_TIMEOUT = 25
_MAX_REPLY = 2 * 1024 * 1024
_MAX_DRAFT_CHARS = 4096
_MAX_DRAFT_BYTES = _MAX_DRAFT_CHARS * 4
_WORKER = Path(__file__).with_name("_worker.py")


class RoomError(RuntimeError):
    """A room request failed or was rejected by its control state."""


@dataclass(frozen=True)
class RoomPreferences:
    prompt: str = "hands"
    accent: str = "#34536c"
    layout: str = "side"
    shortcut: str = "ctrl+s"

    def __post_init__(self):
        if not (isinstance(self.prompt, str) and _PROMPT.fullmatch(self.prompt)
                and isinstance(self.accent, str) and _ACCENT.fullmatch(self.accent)
                and self.layout in ("side", "stack")
                and self.shortcut in ("ctrl+s", "ctrl+enter")):
            raise RoomError("Invalid room presentation preferences")


@dataclass(frozen=True)
class Runtime:
    """Trusted caller-supplied Xvfb and TWM paths, provisioned outside the product."""

    xvfb: Path
    window_manager: Path

    def __post_init__(self):
        for path in (self.xvfb, self.window_manager):
            if not isinstance(path, Path) or not path.is_absolute() or not path.is_file() or path.is_symlink():
                raise RoomError("Runtime binaries must be direct local files")


@dataclass(frozen=True)
class Snapshot:
    revision: str
    text: str
    control: str
    screen: bytes
    saved_text: str | None
    clipboard_text: str | None


@dataclass(frozen=True)
class TerminalReceipt:
    prompt: str
    tty: bool
    cwd: str
    action: str
    output: str


class _Backend:
    """One process tree and one bounded, private JSON pipe."""

    def __init__(self, runtime, room, preferences, app):
        self._lock = RLock()
        self._replies = Queue(maxsize=2)
        self._errors = (room / "stderr").open("w+b")
        args = [
            "/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--cap-drop", "ALL",
            "--die-with-parent", "--new-session", "--clearenv", "--hostname", "hands-room",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--tmpfs", "/run", "--tmpfs", "/dev/shm", "--ro-bind", "/etc/fonts", "/etc/fonts",
            "--ro-bind", str(runtime.xvfb), "/native/Xvfb",
            "--ro-bind", str(runtime.window_manager), "/native/twm",
            "--ro-bind", str(_WORKER), "/worker.py",
            "--ro-bind", str(_WORKER.with_name("_terminal.py")), "/terminal.py",
            "--ro-bind", str(room / "machine-id"), "/etc/machine-id",
            "--ro-bind", str(room / "passwd"), "/etc/passwd",
            "--ro-bind", str(room / "group"), "/etc/group",
            "--bind", str(room / "work"), "/work", "--chdir", "/work",
            "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "LANG", "C.UTF-8",
            "--setenv", "HOME", "/tmp/home", "--setenv", "XDG_RUNTIME_DIR", "/tmp/run",
            "--setenv", "XDG_CONFIG_HOME", "/tmp/config", "--setenv", "XDG_CACHE_HOME", "/tmp/cache",
            "--setenv", "XDG_DATA_HOME", "/tmp/data", "--setenv", "GSETTINGS_BACKEND", "memory",
            "--setenv", "NO_AT_BRIDGE", "1", "--setenv", "GDK_BACKEND", "x11",
            "--setenv", "LIBGL_ALWAYS_SOFTWARE", "1",
            "--setenv", "WEBKIT_DISABLE_DMABUF_RENDERER", "1",
            "--", "/usr/bin/python3", "-IB", "/worker.py", app, json.dumps(asdict(preferences)),
        ]
        self.process = None
        try:
            self.process = subprocess.Popen(args, cwd=room, env={}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=self._errors, start_new_session=True)
            self._reader = Thread(target=self._read, name="hands-room-replies", daemon=True)
            self._reader.start()
            ready = self._receive(_BOOT_TIMEOUT)
            if ready.get("ready") is not True:
                raise RoomError("The graphical room did not become ready")
            self.namespaces = ready["namespaces"]
            self.terminal_seconds = ready["terminal_seconds"]
            self.worker_pid = ready["pid"]
        except BaseException:
            self.close()
            raise

    def _read(self):
        while True:
            line = self.process.stdout.readline(_MAX_REPLY + 1)
            try:
                self._replies.put(line, timeout=1)
            except Full:
                return
            if not line or len(line) > _MAX_REPLY:
                return

    def _receive(self, timeout):
        try:
            line = self._replies.get(timeout=timeout)
        except Empty:
            raise RoomError("The room worker timed out") from None
        if not line or len(line) > _MAX_REPLY:
            self._errors.seek(0, 2)
            self._errors.seek(max(0, self._errors.tell() - 1200))
            tail = self._errors.read().decode("utf-8", "replace").strip()
            raise RoomError(f"The room worker ended or exceeded the reply limit. {tail}")
        try:
            result = json.loads(line)
        except (UnicodeError, ValueError):
            raise RoomError("Invalid room worker reply") from None
        if type(result) is not dict or "error" in result:
            raise RoomError(result.get("error", "Invalid room worker reply") if type(result) is dict else "Invalid room worker reply")
        return result

    def request(self, op, **fields):
        with self._lock:
            try:
                self.process.stdin.write(json.dumps({"op": op, **fields}).encode() + b"\n")
                self.process.stdin.flush()
            except (BrokenPipeError, ValueError):
                raise RoomError("The room worker is closed") from None
            return self._receive(8)

    def close(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
            self.process.stdin.close()
            self.process.stdout.close()
        self._errors.close()


class _Viewer:
    __slots__ = ("_room",)

    def __init__(self, room):
        self._room = room

    def observe(self):
        return self._room.observe()


class _Controller:
    __slots__ = ("_room", "_role", "_ticket")

    def __init__(self, room, role, ticket=None):
        self._room = room
        self._role = role
        self._ticket = ticket

    def type_text(self, text, *, expected_revision):
        self._room.type_text(self, text, expected_revision)

    def terminal(self, action="status", name=None):
        return self._room.terminal(self, action, name)

    def save_draft(self, *, expected_revision):
        self._room.save_draft(self, expected_revision)

    def copy_draft(self, *, expected_revision):
        self._room.copy_draft(self, expected_revision)


class _HumanController(_Controller):
    __slots__ = ()

    def disconnect(self):
        self._room.disconnect(self)

    def click(self, x, y, *, expected_revision):
        self._room.human_event(self, "click", expected_revision, x=x, y=y)

    def key(self, key, *, expected_revision):
        self._room.human_event(self, "key", expected_revision, key=key)

    def input_text(self, text, *, expected_revision):
        self._room.human_event(self, "human_text", expected_revision, text=text)


class Room:
    """One isolated task. Only the trusted room owner receives this handle."""

    def __init__(self, runtime, scratch, preferences, app):
        started = monotonic()
        self._lock = RLock()
        self._scratch = TemporaryDirectory(dir=scratch, prefix="room-")
        folder = Path(self._scratch.name)
        try:
            uid, gid = folder.stat().st_uid, folder.stat().st_gid
            (folder / "work").mkdir(mode=0o700)
            (folder / "machine-id").write_text(uuid4().hex + "\n")
            (folder / "passwd").write_text(f"room:x:{uid}:{gid}:Room:/tmp/home:/bin/sh\n")
            (folder / "group").write_text(f"room:x:{gid}:\n")
            self._backend = _Backend(runtime, folder, preferences, app)
        except BaseException:
            self._scratch.cleanup()
            raise
        self._closed = False
        self._mode = "agent"
        self._epoch = uuid4().hex
        self._generation = 0
        self._text = ""
        self._saved = None
        self._clipboard = None
        self._saved_path = folder / "work/saved"
        self._human_ticket = None
        self.preferences = preferences
        self.namespaces = self._backend.namespaces.copy()
        self.process_id = self._backend.process.pid
        self.startup_seconds = monotonic() - started
        self.terminal_seconds = self._backend.terminal_seconds
        self.viewer = _Viewer(self)
        self.agent = _Controller(self, "agent")

    def _require_open(self):
        if self._closed:
            raise RoomError("The room is closed")

    def _revision(self):
        return f"{self._epoch}.{self._generation}"

    def _require_control(self, controller):
        self._require_open()
        if (controller._room is not self or controller._role != self._mode
                or (self._mode == "human" and controller._ticket is not self._human_ticket)):
            raise RoomError("The controller has no current input authority")

    def _read_saved(self):
        try:
            fd = os.open(self._saved_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        except OSError:
            raise RoomError("The saved room draft could not be opened") from None
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_DRAFT_BYTES:
                raise RoomError("The saved room draft is invalid")
            saved = stream.read(_MAX_DRAFT_BYTES + 1).decode("utf-8")
            if len(saved) > _MAX_DRAFT_CHARS:
                raise RoomError("The saved room draft is invalid")
            return saved

    def _refresh_state(self, observed):
        state = (observed["text"], self._read_saved(), observed["clipboard_text"])
        if (self._text, self._saved, self._clipboard) != state:
            self._text, self._saved, self._clipboard = state
            self._generation += 1

    def _check_revision(self, expected_revision):
        self._refresh_state(self._backend.request("state"))
        if expected_revision != self._revision():
            raise RoomError("The room revision changed")

    def _wait_for(self, attribute, expected):
        deadline = monotonic() + 3
        while monotonic() < deadline:
            self._refresh_state(self._backend.request("state"))
            if getattr(self, attribute) == expected:
                return
            sleep(.02)
        raise RoomError("The graphical application did not verify the expected effect")

    def _mutate(self, action, attribute, expected, **arguments):
        try:
            self._backend.request(action, **arguments)
            self._wait_for(attribute, expected)
        except RoomError:
            self._mode = "suspended"
            self._human_ticket = None
            self._generation += 1
            raise

    def observe(self):
        with self._lock:
            self._require_open()
            observed = self._backend.request("observe")
            self._refresh_state(observed)
            return Snapshot(self._revision(), self._text, self._mode, b64decode(observed["png"], validate=True),
                            self._saved, self._clipboard)

    def type_text(self, controller, text, expected_revision):
        with self._lock:
            self._require_control(controller)
            self._validate_text(text)
            self._check_revision(expected_revision)
            planned = self._text + text
            if len(planned) > _MAX_DRAFT_CHARS:
                raise RoomError("The room draft limit was reached")
            self._mutate("type", "_text", planned, text=text)

    def save_draft(self, controller, expected_revision):
        with self._lock:
            self._require_control(controller)
            self._check_revision(expected_revision)
            if self._saved == self._text:
                return
            self._mutate("save", "_saved", self._text)

    def copy_draft(self, controller, expected_revision):
        with self._lock:
            self._require_control(controller)
            self._check_revision(expected_revision)
            if self._clipboard != self._text:
                self._mutate("copy", "_clipboard", self._text)

    @staticmethod
    def _validate_text(text):
        if type(text) is not str or not 1 <= len(text) <= 128 or not text.isprintable():
            raise RoomError("Use 1–128 printable characters per action")

    def human_event(self, controller, operation, expected_revision, **event):
        with self._lock:
            self._require_control(controller)
            if controller._role != "human":
                raise RoomError("Only the human controller can send raw input")
            self._check_revision(expected_revision)
            if operation == "click":
                if (type(event["x"]) is not int or type(event["y"]) is not int
                        or not 0 <= event["x"] < 800 or not 0 <= event["y"] < 600):
                    raise RoomError("The pointer is outside the room screen")
            elif operation == "key":
                if event["key"] not in ("Home", "End", "Left", "Right", "Up", "Down", "Backspace", "Delete", "Enter"):
                    raise RoomError("Unsupported room key")
            elif operation == "human_text":
                self._validate_text(event["text"])
                if len(self._text) + len(event["text"]) > _MAX_DRAFT_CHARS:
                    raise RoomError("The room draft limit was reached")
            else:
                raise RoomError("Unsupported input")
            try:
                self._backend.request(operation, **event)
                self._refresh_state(self._backend.request("state"))
            except RoomError:
                self._mode = "suspended"
                self._human_ticket = None
                self._generation += 1
                raise
            self._generation += 1

    def terminal(self, controller, action, name):
        with self._lock:
            self._require_control(controller)
            if type(action) is not str or action not in _TERMINAL_ACTIONS:
                raise RoomError("Unsupported terminal action")
            if action in ("show", "count"):
                if type(name) is not str or name not in _TERMINAL_NAMES:
                    raise RoomError("Use the workspace name draft or saved")
            elif name is not None:
                raise RoomError("This terminal action accepts no file name")
            row = self._backend.request("terminal", action=action, name=name)
            return TerminalReceipt(row["prompt"], row["tty"], row["cwd"], row["action"], row["output"])

    def take_control(self):
        with self._lock:
            self._require_open()
            if self._mode != "agent":
                raise RoomError("Control is already held or suspended")
            self._human_ticket = object()
            self._mode = "human"
            self._generation += 1
            return _HumanController(self, "human", self._human_ticket)

    def disconnect(self, controller):
        with self._lock:
            self._require_control(controller)
            if controller._role != "human":
                raise RoomError("Only the human controller can disconnect")
            self._mode = "suspended"
            self._human_ticket = None
            self._generation += 1

    def release_control(self):
        with self._lock:
            self._require_open()
            if self._mode not in ("human", "suspended"):
                raise RoomError("There is no control transfer to release")
            self._mode = "agent"
            self._human_ticket = None
            self._generation += 1

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._backend.close()
            finally:
                self._scratch.cleanup()


class Rooms:
    """Trusted owner of room lifetimes and presentation preferences."""

    def __init__(self, state, runtime):
        self._lock = RLock()
        self._rooms = {}
        self._closed = False
        self._runtime = runtime
        state = Path(state)
        if not state.is_dir() or state.is_symlink():
            raise RoomError("Supply a direct local room state directory")
        self._profiles = state.resolve() / "profiles"
        self._scratch = state.resolve() / "scratch"
        for directory in (self._profiles, self._scratch):
            directory.mkdir(mode=0o700, exist_ok=True)
            if not directory.is_dir() or directory.is_symlink():
                raise RoomError("Room state contains an indirect directory")

    def _profile(self, name):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise RoomError("Invalid room name")
        target = self._profiles / f"{name}.json"
        if target.is_symlink():
            raise RoomError("Invalid room profile")
        return target

    def save_preferences(self, name, preferences, *, replace=True):
        with self._lock:
            if self._closed or type(preferences) is not RoomPreferences or type(replace) is not bool:
                raise RoomError("Expected preferences and an open room owner")
            target = self._profile(name)
            with TemporaryDirectory(dir=self._profiles) as staging:
                path = Path(staging) / "profile.json"
                path.write_text(json.dumps(asdict(preferences)) + "\n", encoding="utf-8")
                if replace:
                    path.replace(target)
                else:
                    try:
                        os.link(path, target, follow_symlinks=False)
                    except FileExistsError:
                        return False
                return True

    def open(self, name, *, app="editor"):
        with self._lock:
            if self._closed or app not in ("editor", "browser"):
                raise RoomError("Select an application from the open room owner")
            path = self._profile(name)
            if name in self._rooms and not self._rooms[name]._closed:
                raise RoomError("The room is already open")
            try:
                preferences = RoomPreferences(**json.loads(path.read_text())) if path.exists() else RoomPreferences()
            except (OSError, TypeError, ValueError):
                raise RoomError("The room profile is invalid") from None
            room = Room(self._runtime, self._scratch, preferences, app)
            self._rooms[name] = room
            return room

    def close(self):
        with self._lock:
            self._closed = True
            for room in self._rooms.values():
                room.close()

    def __enter__(self):
        return self

    def __exit__(self, *_unused):
        self.close()
