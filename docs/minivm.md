# Minimal KVM rooms

`genesis_hands.minivm.Machine` starts a local QEMU x86-64 guest with KVM, a writable raw state image, a read-only boot ISO, a separate serial terminal and a QMP display channel. It requires a local QEMU binary, an accessible `/dev/kvm`, and caller-supplied, verified boot media. The guest has no configured network interface, shared host filesystem, USB passthrough or remote display service. The launcher checks active KVM through `query-kvm` and gives each room a private Unix socket directory.

```python
from pathlib import Path
from genesis_hands.minivm import BootMedia, Machine

assets = Path("/absolute/path/to/verified-fixture")
media = BootMedia(assets / "vmlinuz64", assets / "hands-initrd.gz", assets / "boot.iso")
with Machine(media, assets / "a.raw", assets / "a-runtime") as room:
    initial = room.capture("initial")
    human = room.control.takeover()
    room.control.disconnect(human)
    room.control.release()
    current, resumed_agent = room.observe_handoff("after-user")
```

Display observations return a PNG without sending input. The terminal, key input and screenshots use separate operations. Handing off a room revokes its previous input lease. A lost user lease leaves input held, and a release requires a fresh screen capture before a new agent lease is issued. A UI or broker should expose only the intended capabilities to each caller. The underlying monitor and terminal are trusted local implementation details. A process running under the same host identity and able to read the private runtime directory is inside that trust boundary.

Use distinct writable image inodes for rooms. The fixture keeps room preferences on its ext4 state disk and places task files in the guest's temporary root filesystem. The launcher uses QEMU's process sandbox. QEMU, KVM and the guest kernel still share the host's hardware resources. The synthetic fixture exposes a guest root serial terminal to the private launcher. [QEMU monitor commands](https://www.qemu.org/docs/master/system/monitor.html) · [QMP protocol](https://www.qemu.org/docs/master/interop/qmp-spec.html)

## Reproduce the guest and graphical test

From the repository root on Linux, select a short, private local path with free disk space. Use Python 3.11 or later, QEMU with KVM and PNG support, and `mkfs.ext4`.

```sh
python3 -B -m examples.minivm.prepare /absolute/path/assets --fetch
python3 -B -m examples.minivm.run /absolute/path/assets /absolute/path/evidence-1
python3 -B -m examples.minivm.run /absolute/path/assets /absolute/path/evidence-2
```

`--fetch` retrieves only the fixed public Tiny Core Pure64 17.1 ISO and three Tiny Core extensions. The preparation step checks exact sizes and SHA-256 values, extracts the kernel and initramfs from the verified ISO, and builds the same guest boot media for both rooms. For an offline preparation, place the pinned ISO in `assets`, put the three pinned `.tcz` files in `assets/addons`, and omit `--fetch`. Guest additions are bundled into the initramfs. Each run creates and removes two separate state images and writes screenshots and metrics in its fresh evidence directory. [Tiny Core mirror](https://mirror.math.princeton.edu/pub/tinycorelinux/17.x/x86_64/) · [Preparation source](../examples/minivm/prepare.py)

QMP `send-key` reached the Tiny Core guest's PS/2 interrupt handler, but this Xfbdev session did not deliver the events to the editor. The tested GUI path invokes the pinned `xte` binary as the guest's desktop user over the private, lease-checked serial channel. `xte` generates XTEST events in that guest's own X server. The example enters text, uses the editor's save shortcut, and reads the saved bytes through the guest terminal. QMP still provides the screenshots and confirms active KVM. [Live example](../examples/minivm/run.py) · [Tiny Core Xfbdev](https://wiki.tinycorelinux.net/doku.php?id=xfbdev)

The example exercises two simultaneous editors, two independent clipboards, a lost user lease and a reopened guest with its own terminal preference. The other guest stays open during recovery. Its timing receipt includes initial serial/display/editor readiness, input plus save and readback, allocated disk growth, QEMU user and system CPU time, and the combined host RSS and PSS while both editors are open.
