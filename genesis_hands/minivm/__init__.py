"""Local, networkless QEMU/KVM rooms with separate serial and display channels."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
from threading import Lock, RLock
from time import monotonic, sleep


class MachineError(RuntimeError):
    """A VM rejected an operation or failed its runtime checks."""


@dataclass(frozen=True)
class BootMedia:
    kernel: Path
    initrd: Path
    iso: Path


def _path(value):
    path = Path(value)
    if not path.is_absolute() or path != path.resolve() or any(char in str(path) for char in (",", "\n", "\r")):
        raise MachineError("Expected a canonical absolute QEMU path")
    return path


def _regular(value):
    path = _path(value)
    if not path.is_file() or path.is_symlink():
        raise MachineError("Expected an existing regular VM file")
    return path


def qemu_command(media, disk, room, *, memory_mib=256, qemu="/usr/bin/qemu-system-x86_64"):
    """Build a fixed device configuration without a shared filesystem or NIC."""
    room = _path(room)
    kernel, initrd, iso, state = map(_regular, (media.kernel, media.initrd, media.iso, disk))
    if type(memory_mib) is not int or not 128 <= memory_mib <= 2048:
        raise MachineError("Unsupported guest memory size")
    if state.stat().st_nlink != 1 or any(state.samefile(path) for path in (kernel, initrd, iso)):
        raise MachineError("The writable guest disk must have its own inode")
    if any(len(os.fsencode(room / name)) > 100 for name in ("qmp.sock", "serial.sock")):
        raise MachineError("VM socket path is too long")
    return [str(_regular(qemu)), "-no-user-config", "-nodefaults", "-no-reboot", "-machine", "pc,accel=kvm",
            "-cpu", "host", "-smp", "1", "-m", str(memory_mib), "-nic", "none", "-display", "none",
            "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
            "-device", "VGA", "-qmp", f"unix:{room / 'qmp.sock'},server=on,wait=off",
            "-serial", f"unix:{room / 'serial.sock'},server=on,wait=off",
            "-kernel", str(kernel), "-initrd", str(initrd), "-append", "loglevel=3 cde vga=791 console=ttyS0,115200 console=tty0",
            "-drive", f"file={iso},if=ide,media=cdrom,format=raw,readonly=on",
            "-drive", f"file={state},if=virtio,media=disk,format=raw"]


class Monitor:
    """Private QMP client with one ordered request in flight."""

    def __init__(self, path):
        self._socket = socket.socket(socket.AF_UNIX)
        self._socket.settimeout(5)
        try:
            self._socket.connect(str(path))
            self._stream = self._socket.makefile("rwb")
            self._counter = 0
            self._lock = Lock()
            if "QMP" not in self._read():
                raise MachineError("Unexpected QEMU monitor greeting")
            self.command("qmp_capabilities")
        except BaseException:
            self.close()
            raise

    def _read(self):
        line = self._stream.readline(1048577)
        if not line or len(line) > 1048576:
            raise MachineError("QEMU monitor disconnected or exceeded its response limit")
        return json.loads(line)

    def command(self, name, **arguments):
        with self._lock:
            self._counter += 1
            request = {"execute": name, "arguments": arguments, "id": self._counter}
            self._stream.write(json.dumps(request).encode("ascii") + b"\r\n")
            self._stream.flush()
            while True:
                message = self._read()
                if "event" in message:
                    continue
                if message.get("id") != self._counter or "return" not in message:
                    raise MachineError(f"QEMU rejected {name}")
                return message["return"]

    def close(self):
        if (stream := getattr(self, "_stream", None)) is not None:
            stream.close()
        self._socket.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class Control:
    """Per-room input ownership. A lost user lease leaves the room paused."""

    def __init__(self):
        self._lock = RLock()
        self.agent_token = secrets.token_hex(16)
        self._token = self.agent_token
        self.state = "agent"

    def check(self, token):
        with self._lock:
            if self.state not in ("agent", "user") or token != self._token:
                raise MachineError("This control lease cannot send input")

    def takeover(self):
        with self._lock:
            if self.state != "agent":
                raise MachineError("This VM already has a pending or active handoff")
            self._token = secrets.token_hex(16)
            self.state = "user"
            return self._token

    def disconnect(self, token):
        with self._lock:
            self.check(token)
            if self.state != "user":
                raise MachineError("Only the user lease can disconnect")
            self.state = "held"
            self._token = None

    def release(self):
        with self._lock:
            if self.state not in ("user", "held"):
                raise MachineError("There is no user handoff to release")
            self.state = "review"
            self._token = None

    def observed(self):
        with self._lock:
            if self.state != "review":
                raise MachineError("A handoff observation is not pending")
            self.agent_token = secrets.token_hex(16)
            self._token = self.agent_token
            self.state = "agent"
            return self.agent_token


class Machine:
    """One running guest. Its Unix sockets live in a mode-0700 control directory."""

    def __init__(self, media, disk, room, *, memory_mib=256):
        self.room = _path(room)
        self.control = Control()
        argv = qemu_command(media, disk, self.room, memory_mib=memory_mib)
        self.room.mkdir(mode=0o700)
        self.started = monotonic()
        with (self.room / "qemu.log").open("xb") as log:
            self.process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=self.room,
                                            env={"HOME": str(self.room), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                                            start_new_session=True)
        self.monitor = self.serial = None
        try:
            end = self.started + 10
            while not all((self.room / name).exists() for name in ("qmp.sock", "serial.sock")):
                if self.process.poll() is not None or monotonic() >= end:
                    raise MachineError("QEMU did not expose its private monitor and terminal")
                sleep(0.025)
            self.monitor = Monitor(self.room / "qmp.sock")
            if self.monitor.command("query-kvm") != {"enabled": True, "present": True}:
                raise MachineError("This VM does not have active KVM acceleration")
            self.serial = socket.socket(socket.AF_UNIX)
            self.serial.settimeout(1)
            self.serial.connect(str(self.room / "serial.sock"))
        except BaseException:
            self.close()
            raise

    def read_terminal(self):
        """Receive terminal bytes, or return empty on a read timeout."""
        try:
            return self.serial.recv(65536)
        except TimeoutError:
            return b""

    def send_terminal(self, lease, body):
        with self.control._lock:
            self.control.check(lease)
            if not isinstance(body, bytes) or not 0 < len(body) <= 4096:
                raise MachineError("Invalid terminal input")
            self.serial.sendall(body)

    def key(self, lease, *keys):
        with self.control._lock:
            self.control.check(lease)
            if not 1 <= len(keys) <= 4 or any(not re.fullmatch(r"[a-z0-9_-]+", key) for key in keys):
                raise MachineError("Invalid display key")
            self.monitor.command("send-key", keys=[{"type": "qcode", "data": key} for key in keys],
                                 **{"hold-time": 35})
            sleep(0.055)

    def capture(self, name):
        """Save a read-only observation of the guest VGA display."""
        if not re.fullmatch(r"[a-z0-9-]{1,48}", name):
            raise MachineError("Invalid screenshot name")
        output = self.room / f"{name}.png"
        with output.open("xb"):
            pass
        try:
            self.monitor.command("screendump", filename=str(output), format="png")
            if not output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
                raise MachineError("QEMU did not return a PNG screenshot")
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        return output

    def observe_handoff(self, name):
        """Read the current display before issuing the replacement agent lease."""
        with self.control._lock:
            if self.control.state != "review":
                raise MachineError("A handoff observation is not pending")
            return self.capture(name), self.control.observed()

    def close(self):
        if self.serial is not None:
            self.serial.close()
        if self.monitor is not None:
            self.monitor.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(3)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
