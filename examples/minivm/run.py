"""Exercise two real Tiny Core rooms using synthetic documents and guest XTEST."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
from shlex import quote
import struct
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from threading import Thread


from genesis_hands.minivm import BootMedia, Machine, MachineError

from .prepare import ISO_NAME, ISO_SHA, KERNEL_SHA


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def await_marker(room, pattern, *, timeout=15):
    data = b""
    end = monotonic() + timeout
    while monotonic() <= end:
        data += room.read_terminal()
        if found := pattern.search(data):
            return data[:found.start()].decode("utf-8", "replace"), found
        if len(data) > 65536 or room.process.poll() is not None:
            break
    raise RuntimeError("Terminal response missing: " + data[-1200:].decode("utf-8", "replace"))


def configure_shell(room):
    await_marker(room, re.compile(rb"HANDS-TERMINAL-READY"), timeout=35)
    ready = monotonic() - room.started
    room.send_terminal(room.control.agent_token, b"stty -echo; printf '\\n%s%s\\n' '__HANDS_' 'TTY__'\n")
    await_marker(room, re.compile(rb"\r?\n__HANDS_TTY__\r?\n"))
    return ready


def shell(room, command, lease=None, *, required=True):
    lease = room.control.agent_token if lease is None else lease
    # The split marker never appears in a command echo.
    room.send_terminal(lease, (command + "; r=$?; printf '\\n%s%s:%s\\n' '__VM_' 'DONE__' \"$r\"\n").encode("ascii"))
    output, match = await_marker(room, re.compile(rb"\r?\n__VM_DONE__:([0-9]+)\r?\n"))
    code = int(match[1])
    if required and code:
        raise RuntimeError(f"Fixture guest command failed ({code}): {output[-1000:]}")
    return code, output


def gui_ready(room):
    end = monotonic() + 35
    while monotonic() < end:
        code, _ = shell(room, "test -S /tmp/.X11-unix/X0 && test -x /usr/local/bin/editor", required=False)
        if code == 0:
            return monotonic() - room.started
        sleep(0.15)
    raise RuntimeError("Display server or real editor did not initialize")


def start_editor(room, prefix, base):
    shell(room, f"printf '%s' '{base}' > /home/tc/work/{prefix}.txt; chown tc:staff /home/tc/work/{prefix}.txt; "
                f"su -s /bin/sh -c 'DISPLAY=:0 /usr/local/bin/editor /home/tc/work/{prefix}.txt </dev/null >/tmp/editor.log 2>&1 &' tc")
    end = monotonic() + 8
    while monotonic() < end:
        code, _ = shell(room, f"ps | grep -q '[b]in/editor /home/tc/work/{prefix}.txt'", required=False)
        if code == 0:
            # Let the window manager focus the new mapped client.
            sleep(0.45)
            x11(room, room.control.agent_token, "xte 'mousemove 150 75' 'mouseclick 1'")
            return monotonic() - room.started
        sleep(0.1)
    _, log = shell(room, "cat /tmp/editor.log", required=False)
    raise RuntimeError(f"No real editor process started: {log}")


def x11(room, lease, command):
    return shell(room, f"su -s /bin/sh -c {quote('DISPLAY=:0 ' + command)} tc", lease)


def type_text(room, lease, text):
    if not re.fullmatch(r"[a-z ]+", text):
        raise ValueError("Expected fixed synthetic editor text")
    x11(room, lease, f"xte {quote('str ' + text)}")


def key(room, lease, *codes):
    names = {"home": "Home", "end": "End", "ret": "Return", "shift": "Shift_L", "ctrl": "Control_L"}
    if any(not re.fullmatch(r"[a-z]+", code) for code in codes):
        raise ValueError("Expected fixed editor keys")
    *modifiers, pressed = (names.get(code, code) for code in codes)
    actions = [*(f"keydown {key}" for key in modifiers), f"key {pressed}",
               *(f"keyup {key}" for key in reversed(modifiers))]
    x11(room, lease, "xte " + " ".join(quote(action) for action in actions))


def assert_document(room, label, expected, lease=None):
    _, output = shell(room, f"printf 'BODY:'; cat /home/tc/work/{label}.txt && printf ':END'", lease)
    match = re.search(r"BODY:(.*):END", output.replace("\r\n", "\n"), re.S)
    if match is None or match[1] != expected:
        raise RuntimeError(f"GUI edit mismatch in synthetic {label}: {output!r}")


def inactive(operation):
    try:
        operation()
    except MachineError:
        return True
    raise AssertionError("A stale or foreign control token was accepted")


def memory_cpu(room):
    status = Path(f"/proc/{room.process.pid}/status").read_text()
    rss_kib = int(re.search(r"^VmRSS:\s+([0-9]+)", status, re.M)[1])
    high_kib = int(re.search(r"^VmHWM:\s+([0-9]+)", status, re.M)[1])
    stat = Path(f"/proc/{room.process.pid}/stat").read_text().split(") ", 1)[1].split()
    rollup = Path(f"/proc/{room.process.pid}/smaps_rollup").read_text()
    pss_kib = int(re.search(r"^Pss:\s+([0-9]+)", rollup, re.M)[1])
    return {"rss_mib": rss_kib / 1024, "peak_rss_mib": high_kib / 1024, "pss_mib": pss_kib / 1024,
            "cpu_seconds": (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK")}


def store_screen(room, name, evidence, shot):
    final = evidence / f"{room.room.name}-{name}.png"
    final.write_bytes(shot.read_bytes())
    width, height = struct.unpack(">II", final.read_bytes()[16:24])
    if width < 640 or height < 480:
        raise AssertionError("Unexpected guest display dimensions")
    return {"path": final.name, "sha256": digest(final), "width": width, "height": height}


def screen(room, name, evidence):
    return store_screen(room, name, evidence, room.capture(name))


def dual(media, evidence, temporary, disks):
    with Machine(media, disks["a"], temporary / "a") as a, Machine(media, disks["b"], temporary / "b") as b:
        results = {}
        failures = []

        def start(room, name):
            try:
                results[name] = {"serial_seconds": configure_shell(room), "display_seconds": gui_ready(room)}
                _, proof = shell(room, "tty && grep -q '^/dev/vda /mnt/room ext4 ' /proc/mounts && "
                                 "printf 'ROLE:%s\\n' $(id -u) && "
                                 "for n in /sys/class/net/*; do if [ -e \"$n/device\" ]; then exit 7; fi; done; "
                                 "awk 'NR>1 && $2==\"00000000\" { exit 1 }' /proc/net/route && echo no-guest-link")
                assert "/dev/ttyS0" in proof and "ROLE:0" in proof and "no-guest-link" in proof, proof
                pref = "indigo" if name == "a" else "amber"
                shell(room, f"printf '{pref}\\n' > /mnt/room/terminal-prompt && "
                            f"printf \"PS1='{pref}> '\\\\nexport PS1\\\\n\" > /home/tc/.ashrc && "
                            "chown tc:staff /home/tc/.ashrc && sync")
                verify_prompt(room, pref)
                results[name]["editor_seconds"] = start_editor(room, name, "alpha" if name == "a" else "bravo")
                results[name]["before"] = screen(room, "before", evidence)
            except BaseException as error:
                failures.append(error)

        threads = [Thread(target=start, args=(room, name)) for room, name in ((a, "a"), (b, "b"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if failures:
            raise failures[0]

        agent_a, agent_b = a.control.agent_token, b.control.agent_token
        inactive(lambda: key(a, agent_b, "x"))
        start_time = monotonic()
        for room, lease, text in ((a, agent_a, " apple"), (b, agent_b, " berry")):
            key(room, lease, "end")
            type_text(room, lease, text)
            key(room, lease, "ctrl", "s")
        assert_document(a, "a", "alpha apple")
        assert_document(b, "b", "bravo berry")
        edit_seconds = monotonic() - start_time

        user = a.control.takeover()
        inactive(lambda: key(a, agent_a, "x"))
        type_text(a, user, " user")
        key(a, user, "ctrl", "s")
        type_text(b, agent_b, " alive")
        key(b, agent_b, "ctrl", "s")
        assert_document(a, "a", "alpha apple user", user)
        assert_document(b, "b", "bravo berry alive")
        a.control.disconnect(user)
        inactive(lambda: key(a, agent_a, "x"))
        a.control.release()
        inactive(lambda: key(a, agent_a, "x"))
        shot, fresh_a = a.observe_handoff("after-user")
        results["a"]["review"] = store_screen(a, "after-user", evidence, shot)
        inactive(lambda: key(a, agent_a, "x"))
        assert_document(a, "a", "alpha apple user", fresh_a)

        latency = monotonic()
        key(a, fresh_a, "x")
        key(a, fresh_a, "ctrl", "s")
        assert_document(a, "a", "alpha apple userx", fresh_a)
        single_input_to_verified_save = monotonic() - latency

        # A copies after B. A paste from a shared host clipboard would contaminate B.
        for room, lease in ((b, agent_b), (a, fresh_a)):
            key(room, lease, "home")
            key(room, lease, "shift", "end")
            key(room, lease, "ctrl", "c")
            key(room, lease, "end")
        for room, name, lease, current in ((b, "b", agent_b, "bravo berry alive"),
                                           (a, "a", fresh_a, "alpha apple userx")):
            key(room, lease, "ret")
            key(room, lease, "ctrl", "v")
            key(room, lease, "ctrl", "s")
            assert_document(room, name, current + "\n" + current, lease)

        for room, name, lease in ((a, "a", fresh_a), (b, "b", agent_b)):
            _, output = shell(room, f"test ! -f /home/tc/work/{'b' if name == 'a' else 'a'}.txt && echo private; "
                                   "grep '^ *lo:' /proc/net/dev", lease)
            assert "private" in output
            results[name]["after"] = screen(room, "after", evidence)
            assert results[name]["before"]["sha256"] != results[name]["after"]["sha256"]
            results[name]["memory_cpu"] = memory_cpu(room)
            shell(room, "sync", lease)
        sums = {"rss_mib": sum(room["memory_cpu"]["rss_mib"] for room in results.values()),
                "pss_mib": sum(room["memory_cpu"]["pss_mib"] for room in results.values()),
                "cpu_seconds": sum(room["memory_cpu"]["cpu_seconds"] for room in results.values())}
        a.close()
        recovery = reopen(media, evidence, temporary, disks["a"])
        assert_document(b, "b", "bravo berry alive\nbravo berry alive", agent_b)
        verify_prompt(b, "amber")
        return {"rooms": results, "simultaneous_host": sums, "edit_write_readback_seconds": edit_seconds,
                "single_input_to_verified_save_seconds": single_input_to_verified_save, "reopened": recovery,
                "handoff_preserved_user_and_other_room": True, "cross_room_token_and_file_separation": True,
                "two_independent_gui_clipboards_verified": True, "other_room_survived_reopen": True}


def verify_prompt(room, expected):
    _, proof = shell(room, "cat /mnt/room/terminal-prompt; cat /home/tc/.ashrc; "
                           "su -s /bin/ash -c '. /home/tc/.ashrc; printf \"ACTIVE:%s\\n\" \"$PS1\"' tc")
    if f"PS1='{expected}> '" not in proof or f"ACTIVE:{expected}> " not in proof:
        raise AssertionError("Guest preference differs from its private base")


def reopen(media, evidence, temporary, disk):
    with Machine(media, disk, temporary / "a-reopened") as a:
        time = configure_shell(a)
        gui_ready(a)
        verify_prompt(a, "indigo")
        shell(a, "test ! -e /home/tc/work/a.txt")
        x11(a, a.control.agent_token, "aterm -title 'Room A terminal' -geometry '48x10+40+60' "
            "-e /bin/ash -l </dev/null >/tmp/aterm.log 2>&1 &")
        sleep(0.4)
        shell(a, "ps | grep -q '[a]term -title Room A terminal'")
        return {"serial_seconds": time, "preference_persisted": True, "temporary_task_document_absent": True,
                "screen": screen(a, "reopened", evidence)}


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("assets", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    assets, evidence = args.assets.absolute(), args.evidence.absolute()
    if assets.resolve(strict=True) != assets or evidence.resolve() != evidence:
        raise ValueError("Use canonical paths for media and evidence")
    media = BootMedia(assets / "vmlinuz64", assets / "hands-xte-initrd.gz", assets / ISO_NAME)
    pins = [digest(path) for path in (media.kernel, media.initrd, media.iso)]
    manifest = (assets / "MEDIA.sha256").read_text(encoding="ascii")
    if (pins[0] != KERNEL_SHA or pins[2] != ISO_SHA or
            manifest != f"{ISO_SHA}  {ISO_NAME}\n{KERNEL_SHA}  vmlinuz64\n{pins[1]}  hands-xte-initrd.gz\n"):
        raise ValueError("The prepared boot media differs from its recorded hashes")
    evidence.mkdir(mode=0o700)
    with TemporaryDirectory(dir=evidence.parent, prefix="room-") as scratch:
        work = Path(scratch)
        disks = {room: work / f"{room}.img" for room in ("a", "b")}
        for disk in disks.values():
            with disk.open("xb") as stream:
                stream.truncate(24 * 1024 * 1024)
            subprocess.run(["/usr/sbin/mkfs.ext4", "-q", "-F", str(disk)], check=True)
        storage_before = {name: disk.stat().st_blocks * 512 for name, disk in disks.items()}
        result = dual(media, evidence, work, disks)
        result["per_room_disk_allocated_delta"] = {name: disk.stat().st_blocks * 512 - storage_before[name]
                                                   for name, disk in disks.items()}
    assert pins == [digest(path) for path in (media.kernel, media.initrd, media.iso)]
    result["same_base_sha256"] = pins
    result["active_kvm"] = True
    result["vm_memory_mib_each"] = 256
    body = json.dumps(result, sort_keys=True, indent=2) + "\n"
    (evidence / "RESULT.json").write_text(body, encoding="utf-8")
    print(body, end="")


if __name__ == "__main__":
    main()
