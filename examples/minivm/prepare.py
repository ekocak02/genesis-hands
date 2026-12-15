"""Prepare pinned Tiny Core boot media in a caller-selected directory."""

import argparse
import gzip
from hashlib import sha256
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


MIRROR = "https://mirror.math.princeton.edu/pub/tinycorelinux/17.x/x86_64/"
ISO_NAME = "TinyCorePure64-17.1.iso"
ISO_BYTES = 44_040_192
ISO_SHA = "5efd0a01e7014e4986738ea4e73348e3f5a71848079dbdad1c9b95c1ac3a3114"
KERNEL_SHA = "63149c393ce4b6dbb891a4770317a57f7698a8073d41c09648ac4bea8b86927c"
INITRD_SHA = "c75a316ba1962125cbe68d871e72517a6e086587291188cdc2db5b42cf937c38"
SECTOR = 2048
ADDONS = {
    "libXi.tcz": (28672, "58988a854875a28c851ac297f733e25c4c7c0a21039430d3f59b6a6fb3b86155"),
    "libXtst.tcz": (12288, "0655a31f6ed5955192baae89342281875b18ce9d3c4b76029db17d8442b31fb7"),
    "xautomation.tcz": (65536, "9c118c2e0591cfb0dc07dd2a93fe5c90ad05b69787e24be4ef26df0e29e85e2c"),
}


def members(iso, record):
    extent = int.from_bytes(record[2:6], "little") * SECTOR
    end = extent + int.from_bytes(record[10:14], "little")
    while extent < end:
        length = iso[extent]
        if not length:
            extent = (extent // SECTOR + 1) * SECTOR
            continue
        child = iso[extent:extent + length]
        extent += length
        if child[33:34] not in (b"\0", b"\1"):
            name = child[33:33 + child[32]].decode("ascii").split(";", 1)[0].rstrip(".")
            yield name, child


def extract(iso, record, digest):
    offset = int.from_bytes(record[2:6], "little") * SECTOR
    size = int.from_bytes(record[10:14], "little")
    body = iso[offset:offset + size]
    if sha256(body).hexdigest() != digest:
        raise ValueError("Tiny Core boot artifact hash differs")
    return body


def pack(files):
    result = bytearray()
    for number, (name, mode, contents) in enumerate([*files, ("TRAILER!!!", 0, b"")], 1):
        entered = name.encode("ascii") + b"\0"
        fields = (number, mode, 0, 0, 1, 0, len(contents), 0, 0, 0, 0, len(entered), 0)
        result += b"070701" + "".join(f"{value:08x}" for value in fields).encode("ascii") + entered
        result += b"\0" * (-len(result) % 4)
        result += contents
        result += b"\0" * (-len(result) % 4)
    return gzip.compress(result, mtime=0)


BOOT = b"""#!/bin/sh
/usr/bin/sethostname hands-room
modprobe virtio_pci >/dev/null 2>&1
modprobe virtio_blk >/dev/null 2>&1
mkdir -p /mnt/room /home/tc/work
if mount -t ext4 /dev/vda /mnt/room; then
    chown tc:staff /mnt/room /home/tc/work
    if [ -f /mnt/room/terminal-prompt ]; then
        prompt=$(cat /mnt/room/terminal-prompt)
        case "$prompt" in (*[!a-zA-Z0-9-]*|'') prompt=hands;; esac
        printf "PS1='%s> '\\nexport PS1\\n" "$prompt" > /home/tc/.ashrc
        chown tc:staff /home/tc/.ashrc
    fi
fi
mkdir -p /tmp/hands-addon
for addon in libXi libXtst xautomation; do
    if mount -t squashfs -o loop,ro "/opt/hands-addons/$addon.tcz" /tmp/hands-addon; then
        cp -a /tmp/hands-addon/usr/local/. /usr/local/
        umount /tmp/hands-addon
    fi
done
ldconfig
/opt/bootlocal.sh &
"""
INITTAB = b"""::sysinit:/etc/init.d/rcS
tty1::respawn:/sbin/getty -nl /sbin/autologin 38400 tty1
ttyS0::respawn:/bin/hands-terminal
::restart:/etc/init.d/rc.shutdown
::restart:/sbin/init
::ctrlaltdel:/sbin/reboot
::shutdown:/etc/init.d/rc.shutdown
"""
TERMINAL = b"""#!/bin/sh
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/local/sbin:/usr/sbin:/sbin
export TERM=vt100
printf '\\nHANDS-TERMINAL-READY\\n'
exec /bin/ash -i
"""


def write(path, body):
    if path.is_symlink():
        raise ValueError("Expected a regular media file")
    if path.exists():
        if path.read_bytes() != body:
            raise ValueError("The prepared media already contains different bytes")
    else:
        with NamedTemporaryFile(dir=path.parent) as pending:
            pending.write(body)
            pending.flush()
            # Publish an immutable copy only after the complete file is present.
            path.hardlink_to(pending.name)
        path.chmod(0o444)


def verified(path, url, size, digest, fetch):
    if path.is_symlink():
        raise ValueError(f"Unexpected symbolic link for {path.name}")
    if path.is_file():
        if path.stat().st_size != size:
            raise ValueError(f"Media size differs for {path.name}")
        body = path.read_bytes()
    elif fetch:
        with urlopen(url, timeout=30) as source:
            body = source.read(size + 1)
    else:
        raise FileNotFoundError(f"Supply {path.name} or opt in with --fetch")
    if len(body) != size or sha256(body).hexdigest() != digest:
        raise ValueError(f"Media integrity check failed for {path.name}")
    if not path.exists():
        write(path, body)
    return body


def prepare(root, *, fetch=False):
    iso = verified(root / ISO_NAME, MIRROR + "release/" + ISO_NAME, ISO_BYTES, ISO_SHA, fetch)
    pvd = iso[16 * SECTOR:17 * SECTOR]
    if pvd[:7] != b"\x01CD001\x01":
        raise ValueError("Unexpected ISO9660 descriptor")
    boot = dict(members(iso, pvd[156:190]))["BOOT"]
    entries = dict(members(iso, boot))
    write(root / "vmlinuz64", extract(iso, entries["VMLINUZ64"], KERNEL_SHA))
    base = extract(iso, entries["COREPURE64.GZ"], INITRD_SHA)
    entries = [("etc/inittab", stat.S_IFREG | 0o644, INITTAB), ("opt/bootsync.sh", stat.S_IFREG | 0o755, BOOT),
               ("bin/hands-terminal", stat.S_IFREG | 0o755, TERMINAL), ("opt/hands-addons", stat.S_IFDIR | 0o755, b"")]
    addons = root / "addons"
    if addons.is_symlink():
        raise ValueError("Expected a local addons directory")
    addons.mkdir(mode=0o700, exist_ok=True)
    for name, (size, expected) in ADDONS.items():
        body = verified(addons / name, MIRROR + "tcz/" + name, size, expected, fetch)
        entries.append((f"opt/hands-addons/{name}", stat.S_IFREG | 0o444, body))
    additions = pack(entries)
    initrd = sha256(base + additions).hexdigest()
    write(root / "hands-xte-initrd.gz", base + additions)
    write(root / "MEDIA.sha256", (f"{ISO_SHA}  {ISO_NAME}\n{KERNEL_SHA}  vmlinuz64\n"
                                   f"{initrd}  hands-xte-initrd.gz\n").encode("ascii"))
    return initrd


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("assets", type=Path)
    parser.add_argument("--fetch", action="store_true", help="fetch the fixed public ISO and guest extensions")
    args = parser.parse_args()
    root = args.assets.absolute()
    if root.resolve() != root:
        raise ValueError("Use a canonical asset directory")
    root.mkdir(mode=0o700, exist_ok=True)
    print(prepare(root, fetch=args.fetch), "hands-xte-initrd.gz")


if __name__ == "__main__":
    main()
