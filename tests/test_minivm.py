"""Acceptance for VM command boundaries, KVM proof, and control handoff."""

import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from genesis_hands.minivm import BootMedia, Control, MachineError, Monitor, qemu_command


class MiniVMTest(unittest.TestCase):
    def test_two_commands_have_private_state_and_no_shared_host_services(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            kernel, initrd, iso, a_disk, b_disk = (root / name for name in ("kernel", "initrd", "image", "a.img", "b.img"))
            for path in (kernel, initrd, iso, a_disk, b_disk):
                path.touch()
            # Build argv only. No host QEMU, guest boot or KVM access is needed.
            binary = root / "qemu"
            binary.touch()
            media = BootMedia(kernel, initrd, iso)
            a = qemu_command(media, a_disk, root / "a", memory_mib=256, qemu=binary)
            b = qemu_command(media, b_disk, root / "b", memory_mib=256, qemu=binary)
            for command in (a, b):
                self.assertEqual(command[0], str(binary))
                self.assertIn("pc,accel=kvm", command)
                self.assertEqual(command[command.index("-nic") + 1], "none")
                self.assertIn("-no-user-config", command)
                self.assertNotIn("-virtfs", command)
                self.assertNotIn("-vnc", command)
                self.assertTrue(any(str(iso) in arg and "readonly=on" in arg for arg in command))
            self.assertNotIn(str(b_disk), " ".join(a))
            self.assertNotIn(str(a_disk), " ".join(b))
            self.assertNotEqual(a[a.index("-qmp") + 1], b[b.index("-qmp") + 1])

    def test_rejects_symlink_and_qemu_option_delimiters(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / "real"
            original.touch()
            (root / "alias").symlink_to(original)
            os.link(original, root / "linked")
            (root / "a,b").touch()
            for unsafe in (root / "alias", root / "linked", root / "a,b", root / "absent"):
                with self.subTest(path=unsafe), self.assertRaises(MachineError):
                    qemu_command(BootMedia(original, original, original), unsafe, root / "work", qemu=original)
            disk = root / "disk"
            disk.touch()
            for binary in (root / "alias", root / "a,b", root / "absent", root):
                with self.subTest(binary=binary), self.assertRaises(MachineError):
                    qemu_command(BootMedia(original, original, original), disk, root / "work", qemu=binary)

    def test_monitor_negotiates_and_ignores_events(self):
        with TemporaryDirectory() as folder:
            unix = Path(folder) / "qmp.sock"
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(str(unix))
                listener.listen(1)

                def peer():
                    sock, _ = listener.accept()
                    with sock, sock.makefile("rwb") as stream:
                        def emit(row):
                            stream.write(json.dumps(row).encode() + b"\r\n")
                            stream.flush()

                        emit({"QMP": {"version": {}, "capabilities": []}})
                        for expected, value in (("qmp_capabilities", {}), ("query-kvm", {"present": True, "enabled": True})):
                            request = json.loads(stream.readline())
                            if request["execute"] != expected:
                                return
                            emit({"event": "RESUME"})
                            emit({"return": value, "id": request["id"]})

                thread = Thread(target=peer, daemon=True)
                thread.start()
                with Monitor(unix) as monitor:
                    self.assertEqual(monitor.command("query-kvm"), {"present": True, "enabled": True})
                thread.join(2)

    def test_stale_control_tokens_and_cross_room_tokens_are_rejected(self):
        a, b = Control(), Control()
        original_a, original_b = a.agent_token, b.agent_token
        a.check(original_a)
        with self.assertRaises(MachineError):
            a.check(original_b)
        human = a.takeover()
        with self.assertRaises(MachineError):
            a.check(original_a)
        a.check(human)
        b.check(original_b)
        a.disconnect(human)
        for denied in (original_a, human):
            with self.assertRaises(MachineError):
                a.check(denied)
        a.release()
        with self.assertRaises(MachineError):
            a.check(a.agent_token)
        fresh = a.observed()
        a.check(fresh)
        with self.assertRaises(MachineError):
            a.check(original_a)


if __name__ == "__main__":
    unittest.main()
