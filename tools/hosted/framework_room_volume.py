"""Create and identify an optional local ext4 data disk for the AIOS Room console."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from uuid import UUID, uuid4

from build_vm_worker_image import DISK_SHA256, digest
from qemu_image import ISO_SHA
from qemu_image_recovery import finish_owned_guest, start_owned_guest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hosted/linux"))
from aios_room.store import _private

LABEL = "AIOS_ROOM_DATA"
SIZE = 32 * 1024**2
SCHEMA = "aios-room-volume-v1"


def local_path(path):
    """Check every existing component before opening or resolving a device path."""
    path = Path(os.path.abspath(path))
    if os.name == "nt" and (path.drive.startswith("\\\\") or ":" in str(path)[2:]):
        raise ValueError("a local data directory is required")
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("linked volume path refused")
    return path


def create_private_directory(path):
    path = local_path(path)
    path.mkdir(parents=True, mode=0o700, exist_ok=False)
    if os.name == "nt":
        system = Path(os.environ["SystemRoot"]) / "System32"
        origin = subprocess.check_output([system / "whoami.exe", "/user", "/fo", "csv", "/nh"])
        sid = re.search(rb'"(S-1-[0-9-]+)"', origin)
        if not sid:
            raise ValueError("current Windows account SID unavailable")
        subprocess.run([system / "icacls.exe", str(path), "/inheritance:r", "/grant:r",
                        "*" + sid[1].decode("ascii") + ":(OI)(CI)F"], capture_output=True, check=True)
    _private(path, directory=True)
    return path


def filesystem_id(disk):
    if disk.stat().st_size != SIZE:
        raise ValueError("unexpected Room disk size")
    with disk.open("rb") as stream:
        stream.seek(1024)
        block = stream.read(1024)
    magic, = struct.unpack_from("<H", block, 56)
    compat, incompat = struct.unpack_from("<II", block, 92)
    blocks, = struct.unpack_from("<I", block, 4)
    shift, = struct.unpack_from("<I", block, 24)
    label = block[120:136].rstrip(b"\0")
    identity = UUID(bytes=block[104:120])
    if (magic != 0xef53 or not compat & 4 or not incompat & 0x40 or
            shift > 6 or blocks * (1024 << shift) != SIZE or
            label != LABEL.encode("ascii") or identity.version != 4):
        raise ValueError("expected a provisioned Room ext4 filesystem")
    return str(identity)


def inspect_volume(raw):
    disk = local_path(raw)
    if disk.name != "room.raw":
        raise ValueError("select the managed room.raw file")
    directory = disk.parent
    _private(directory, directory=True)
    _private(disk, directory=False)
    manifest = directory / "volume.json"
    _private(manifest, directory=False)
    record = json.loads(manifest.read_bytes())
    if (not isinstance(record, dict) or record.get("schema") != SCHEMA or
            record.get("serial") != LABEL or record.get("label") != LABEL or
            record.get("size_bytes") != SIZE or not isinstance(record.get("initial_sha256"), str) or
            not re.fullmatch("[0-9a-f]{64}", record["initial_sha256"]) or
            record.get("fs_uuid") != filesystem_id(disk)):
        raise ValueError("Room disk does not match its provisioning record")
    return record


def format_offline(disk, identity, base, iso, qemu):
    """Run the pinned local formatter in an offline guest with only one writable drive."""
    if digest(base) != DISK_SHA256 or digest(iso) != ISO_SHA:
        raise ValueError("unexpected base disk or Alpine installer SHA-256")
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        for member in ("vmlinuz-virt", "initramfs-virt"):
            with (scratch / member).open("xb") as target:
                subprocess.run(["tar", "-xOf", str(iso), "boot/" + member], stdout=target, check=True)
        def device(path):
            return path.resolve().as_posix().replace(",", ",,")
        cmd = [str(qemu), "-machine", "q35", "-accel", "tcg", "-m", "640M", "-smp", "2",
               "-nic", "none", "-display", "none", "-monitor", "none", "-serial", "stdio", "-no-reboot",
               "-kernel", str(scratch / "vmlinuz-virt"), "-initrd", str(scratch / "initramfs-virt"),
               "-append", "console=ttyS0,115200 modules=loop,squashfs,sd-mod,usb-storage", "-cdrom", str(iso),
               "-drive", "file=" + device(base) + ",if=none,id=base,format=raw,readonly=on",
               "-device", "virtio-blk-pci,drive=base,serial=AIOS_FORMATTER_RO",
               "-drive", "file=" + device(disk) + ",if=none,id=room,format=raw",
               "-device", "virtio-blk-pci,drive=room,serial=" + LABEL]
        vm = {"host_killed": False, "process_exit_code": None, "runner_error": None}
        guest = start_owned_guest(cmd, disk.parent / "provision-serial.log", vm)
        try:
            guest.wait(rb"login:\s*$", 120)
            guest.send("root")
            guest.wait(rb"localhost:~#")
            guest.process.stdin.write(b"\x1b[1;1R")
            guest.process.stdin.flush()
            guest.step("Prepare offline formatter", "export TERM=dumb; stty -echo; PS1=''")
            guest.step("Check read-only tools and new virtual disk",
                       'test "$(cat /sys/class/block/vda/serial)" = AIOS_FORMATTER_RO && '
                       'test "$(cat /sys/class/block/vda/ro)" = 1 && '
                       'test "$(cat /sys/class/block/vdb/serial)" = AIOS_ROOM_DATA && '
                       'test "$(cat /sys/class/block/vdb/ro)" = 0 && '
                       'test "$(cat /sys/class/block/vdb/size)" = 65536 && '
                       "modprobe ext4 && mkdir /mnt/base && mount -t ext4 -o ro,noload /dev/vda2 /mnt/base && "
                       "mount -o bind /dev /mnt/base/dev && mount -t proc proc /mnt/base/proc")
            guest.step("Format the new 32 MiB Room disk", "chroot /mnt/base /sbin/mkfs.ext4 -q -m 0 -L "
                       + LABEL + " -U " + identity + " /dev/vdb")
            guest.step("Release formatter", "sync && umount /mnt/base/proc && umount /mnt/base/dev && umount /mnt/base")
            guest.send("poweroff -f")
            guest.wait(rb"reboot: Power down", 45)
            guest.process.wait(timeout=30)
        finally:
            finish_owned_guest(guest, vm)
            (disk.parent / "provision-process.json").write_text(json.dumps(vm, indent=2) + "\n", encoding="utf-8")
        if vm["host_killed"] or vm["runner_error"] or vm["process_exit_code"] != 0:
            raise ValueError("offline formatter did not finish cleanly")


def create(output, formatter):
    directory = create_private_directory(output)
    disk = directory / "room.raw"
    with os.fdopen(os.open(disk, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.truncate(SIZE)
    identity = str(uuid4())
    formatter(disk, identity)
    if filesystem_id(disk) != identity:
        raise ValueError("formatter did not write the assigned filesystem UUID")
    record = {"schema": SCHEMA, "fs_uuid": identity, "serial": LABEL, "label": LABEL,
              "size_bytes": SIZE, "initial_sha256": digest(disk)}
    with os.fdopen(os.open(directory / "volume.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                   "w", encoding="utf-8") as stream:
        json.dump(record, stream, indent=2)
        stream.write("\n")
    inspect_volume(disk)
    return disk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new private directory for room.raw")
    parser.add_argument("--mke2fs", help="local e2fsprogs executable; otherwise use the pinned offline QEMU formatter")
    parser.add_argument("--base", type=Path, help="read-only Alpine image-07 system.raw")
    parser.add_argument("--alpine-iso", type=Path, help="local Alpine 3.24.1 installer ISO")
    parser.add_argument("--qemu", default=shutil.which("qemu-system-x86_64") or
                        (r"C:\Program Files\qemu\qemu-system-x86_64.exe" if os.name == "nt" else "qemu-system-x86_64"))
    args = parser.parse_args()
    if args.mke2fs:
        def formatter(disk, identity):
            subprocess.run([args.mke2fs, "-q", "-F", "-t", "ext4", "-m", "0", "-L", LABEL,
                            "-U", identity, str(disk)], check=True)
    elif args.base and args.alpine_iso:
        def formatter(disk, identity):
            format_offline(disk, identity, args.base, args.alpine_iso, args.qemu)
    else:
        parser.error("supply either --mke2fs or both --base and --alpine-iso")
    try:
        print(create(args.output, formatter))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Could not provision Room disk: {exc}\n")


if __name__ == "__main__":
    main()
