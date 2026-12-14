"""Build a diskless, offline x86_64 image of the checkout's Linux-hosted AIOS console."""
import argparse
import gzip
import hashlib
import inspect
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

from build_vm_worker_image import (
    DISK_SHA256, KERNEL_RELEASE, KERNEL_SHA256, MODLOOP_SHA256, MODULES, ROOT,
    cpio, digest, export_runtime, run7,
)
from verify_console import TASK_SOURCES


HOSTED = ROOT / "hosted/linux"
USB_MODULES = {
    "kernel/drivers/usb/common/usb-common.ko": "2970f4ef2483570d25e2a0e1cced76cdc720781bc913d1c76929fe64d065dec4",
    "kernel/drivers/usb/core/usbcore.ko": "e1ba275617760673591b39d648585ea8d56237920b273a11641f5d6631947da5",
}
ROOM_MODULES = {
    # virtio_pci is built into this kernel. Dependencies precede consumers in modules.dep order.
    "kernel/lib/crc/crc16.ko": "1b5fd1173215d9c04e6a64e62898a6e531680dd16523da080a28227b28c38423",
    "kernel/fs/mbcache.ko": "8298471918ce32a480952a419865571b4373d338ed76226f8b8dc7c0f018110e",
    "kernel/fs/jbd2/jbd2.ko": "55c21d077817dbcc3d58b9d9c352f9ace2527b17a054f1749385735ddd5f65cd",
    "kernel/fs/ext4/ext4.ko": "39468e84954c533d4857401ce78609ad45fadafedd0fef4b2fb0919b1e3de35e",
    "kernel/drivers/block/virtio_blk.ko": "2229ae30e4205a9ddb57ffb242517c1108f9ddb31fc481ca5d68f1335637cd5f",
}
ROOM_SOURCES = ("aios_console/room_console.py", "aios_room/__init__.py", "aios_room/store.py")


def filesystem_uuid(header):
    """Identify the provisioned ext4 volume from its 1024-byte on-disk superblock."""
    from uuid import UUID

    if (len(header) != 1024 or header[56:58] != b"\x53\xef"
            or not int.from_bytes(header[96:100], "little") & 0x40
            or header[120:136] != b"AIOS_ROOM_DATA".ljust(16, b"\0")):
        raise ValueError("filesystem-identity")
    value = UUID(bytes=header[104:120])
    if value.int == 0:
        raise ValueError("filesystem-identity")
    return str(value)


def prepare_room(root):
    """Create a new private Room, or require the unchanged private existing inode."""
    import os
    import stat

    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root_fd = os.open(root, directory)
    try:
        info = os.fstat(root_fd)
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("volume-root")
        try:
            os.mkdir("room", 0o700, dir_fd=root_fd)
            created = True
        except FileExistsError:
            created = False
        try:
            room_fd = os.open("room", directory, dir_fd=root_fd)
        except OSError as exc:
            raise ValueError("room-directory") from exc
        try:
            if created:
                os.fchmod(room_fd, 0o700)
                os.fchown(room_fd, 1000, 1000)
                os.fsync(room_fd)
                os.fsync(root_fd)
            info = os.fstat(room_fd)
            if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (1000, 1000, 0o700):
                raise ValueError("room-directory")
        finally:
            os.close(room_fd)
    finally:
        os.close(root_fd)


def guest_room_volume(stage):
    """PID 1's volume helper. Resolve an exact guest device and unmount before poweroff."""
    import os
    from pathlib import Path
    import stat
    import subprocess
    import time
    from uuid import UUID

    root = Path("/mnt/aios-room")
    receipt = Path("/run/aios-room-uuid")
    boot_id = UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip())

    def busybox(*args):
        subprocess.run(["/bin/busybox", *args], check=True, timeout=10)

    if stage == "unmount":
        volume = UUID(receipt.read_text().strip())
        busybox("umount", str(root))
        receipt.unlink()
        print(f"AIOS_ROOM_VOLUME_UNMOUNTED uuid={volume} boot_id={boot_id}", flush=True)
        return
    if stage != "mount":
        raise ValueError("volume-operation")

    deadline = time.monotonic() + 3
    while True:
        devices = []
        for block in Path("/sys/class/block").glob("vd*"):
            if (block / "partition").exists() or not (block / "serial").is_file():
                continue
            if ((block / "device/driver").resolve(strict=True).name == "virtio_blk"
                    and (block / "serial").read_text().strip() == "AIOS_ROOM_DATA"):
                devices.append(block)
        if devices or time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    if len(devices) != 1:
        raise ValueError("duplicate-device" if devices else "missing-device")
    block = devices[0]
    device = Path("/dev") / block.name
    major, minor = map(int, (block / "dev").read_text().split(":"))
    fd = os.open(device, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISBLK(info.st_mode) or info.st_rdev != os.makedev(major, minor):
            raise ValueError("device-identity")
        volume = filesystem_uuid(os.pread(fd, 1024, 1024))
    finally:
        os.close(fd)
    root.mkdir(parents=True)
    receipt.parent.mkdir(exist_ok=True)
    busybox("mount", "-t", "ext4", "-o", "rw,nosuid,nodev,noexec", str(device), str(root))
    try:
        if root.stat().st_dev != os.makedev(major, minor) or os.statvfs(root).f_flag & os.ST_RDONLY:
            raise ValueError("mount-identity")
        prepare_room(root)
        with receipt.open("x", encoding="ascii") as stream:
            stream.write(volume)
    except BaseException:
        busybox("umount", str(root))
        raise
    print(f"AIOS_ROOM_VOLUME_MOUNTED uuid={volume} boot_id={boot_id} path={root}/room", flush=True)


def volume_program():
    body = "\n\n".join(inspect.getsource(fn) for fn in (filesystem_uuid, prepare_room, guest_room_volume))
    return (body + """
import sys
try:
    guest_room_volume(sys.argv[1])
except Exception as exc:
    reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    print("AIOS_ROOM_VOLUME_ERROR reason=" + reason, flush=True)
    sys.exit(1)
""").encode("utf-8")


def init_script(room_volume=False):
    # Alpine's USB bus is modular. Register the real subsystem so inventory can
    # distinguish a present but empty bus from missing/unreadable sysfs.
    modules = {**USB_MODULES, **ROOM_MODULES} if room_volume else USB_MODULES
    insmod = "\n".join(f'    "$bb" insmod /{MODULES}/{module}' for module in modules)
    mount = unmount = ""
    if room_volume:
        mount = """
    /usr/bin/python3 -IBS /opt/aios-room-volume.py mount
    export AIOS_ROOM_DIR=/mnt/aios-room/room"""
        unmount = """
if [ -f /run/aios-room-uuid ]; then
    /usr/bin/python3 -IBS /opt/aios-room-volume.py unmount || code=1
fi"""
    return f"""#!/bin/busybox sh
bb=/bin/busybox
(
    set -eu
    "$bb" mount -t devtmpfs devtmpfs /dev
    exec </dev/ttyS0 >/dev/ttyS0 2>&1
    "$bb" stty sane 115200 icanon echo
    "$bb" mount -t proc proc /proc
    "$bb" mount -t sysfs sysfs /sys
{insmod}{mount}
    "$bb" mkdir -p /home/aios /tmp
    "$bb" chmod 1777 /tmp
    "$bb" chown 1000:1000 /home/aios
    "$bb" chmod 0700 /home/aios
    export HOME=/home/aios USER=aios LOGNAME=aios PATH=/usr/bin:/bin LANG=C.UTF-8
    umask 077
    cd "$HOME"
    exec /usr/bin/python3 -IBS -c '
import os
os.setgroups([])
os.setgid(1000)
os.setuid(1000)
print("AIOS_FRAMEWORK_START uid=%d gid=%d" % (os.getuid(), os.getgid()), flush=True)
os.execv("/usr/bin/python3", ["python3", "-EBSu", "-X", "utf8", "/opt/aios/aios-console.py",
    "--artifact-dir", "/home/aios/session", "--service-dir", "/home/aios/service",
    "--agent-dir", "/home/aios/agent", "--backend-dir", "/home/aios/backend"])'
)
code=$?
"$bb" sync{unmount}
printf 'AIOS_FRAMEWORK_EXIT code=%d\\n' "$code"
exec "$bb" poweroff -f
""".encode("ascii")


def console_files(hosted, names=TASK_SOURCES):
    entries = {}
    hashes = {}
    for name in sorted(names):
        data = (hosted / name).read_bytes()
        entries["opt/aios/" + name] = (stat.S_IFREG | 0o444, data)
        hashes[name] = hashlib.sha256(data).hexdigest()
    return entries, hashes


def usb_files(sevenzip, iso, staging, room_volume=False):
    modloop = staging / "modloop-virt"
    modloop.write_bytes(run7(sevenzip, "x", "-so", iso, "boot/modloop-virt"))
    if digest(modloop) != MODLOOP_SHA256:
        raise ValueError("wrong Alpine boot/modloop-virt")
    files = {}
    modules = {**USB_MODULES, **ROOM_MODULES} if room_volume else USB_MODULES
    for name, expected in modules.items():
        data = run7(sevenzip, "x", "-so", modloop, f"modules/{KERNEL_RELEASE}/{name}")
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("wrong pinned kernel module: " + name)
        files[f"{MODULES}/{name}"] = (stat.S_IFREG | 0o444, data)
    return files


def build_image(disk, kernel, sevenzip, iso, output, *, room_volume=False):
    if output.exists():
        raise FileExistsError("output directory already exists: " + str(output))
    if digest(disk) != DISK_SHA256 or digest(kernel) != KERNEL_SHA256:
        raise ValueError("source disk or kernel SHA-256 does not match the pinned source")

    sources, hashes = console_files(HOSTED)
    room_hashes = {}
    if room_volume:
        room_files, room_hashes = console_files(HOSTED, ROOM_SOURCES)
        sources.update(room_files)
        sources["opt/aios-room-volume.py"] = (stat.S_IFREG | 0o444, volume_program())
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        modules = usb_files(sevenzip, iso, work, room_volume)
        run7(sevenzip, "x", "-y", "-bso0", "-o" + str(work), disk, "1.img")
        entries = export_runtime(sevenzip, work / "1.img", work)

    init = init_script(room_volume)
    entries.update(modules)
    entries.update(sources)
    entries.update({
        "init": (stat.S_IFREG | 0o755, init),
        "bin/sh": (stat.S_IFLNK | 0o777, b"busybox"),
        "etc/passwd": (stat.S_IFREG | 0o444, b"root:x:0:0:root:/root:/bin/sh\naios:x:1000:1000:AIOS:/home/aios:/bin/sh\n"),
        "etc/group": (stat.S_IFREG | 0o444, b"root:x:0:\naios:x:1000:\n"),
    })
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        ready = Path(temporary) / "image"
        ready.mkdir()
        image = ready / "initramfs.cpio.gz"
        with image.open("wb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as packed:
            packed.write(cpio(entries))
        shutil.copyfile(kernel, ready / "vmlinuz")
        if digest(ready / "vmlinuz") != KERNEL_SHA256:
            raise ValueError("copied kernel SHA-256 does not match the pinned kernel")
        manifest = {
            "schema": "aios-hosted-framework-v1", "schema_version": 1,
            "kernel": "vmlinuz", "kernel_release": KERNEL_RELEASE, "kernel_sha256": KERNEL_SHA256,
            "initramfs": image.name, "initramfs_sha256": digest(image),
            "init_sha256": hashlib.sha256(init).hexdigest(), "source_sha256": hashes,
            "source_disk_sha256": DISK_SHA256, "source_modloop_sha256": MODLOOP_SHA256,
            "usb_module_sha256": USB_MODULES,
        }
        if room_volume:
            manifest.update(profile="room-volume-v1", room_source_sha256=room_hashes,
                            room_module_sha256=ROOM_MODULES,
                            room_volume_helper_sha256=hashlib.sha256(sources["opt/aios-room-volume.py"][1]).hexdigest())
        (ready / "framework.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.rename(ready, output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", required=True, type=Path, help="local pinned Alpine image-07 system.raw")
    parser.add_argument("--kernel", required=True, type=Path, help="Alpine 3.24.1 boot/vmlinuz-virt")
    parser.add_argument("--sevenzip", default="7z", help="7-Zip CLI with MBR, Ext and SquashFS support")
    parser.add_argument("--alpine-iso", type=Path, help="source of the kernel-matched USB modules (default: ../alpine.iso relative to the kernel directory)")
    parser.add_argument("--output", required=True, type=Path, help="fresh destination directory")
    parser.add_argument("--room-volume", action="store_true",
                        help="require a dedicated virtio-blk disk with serial and ext4 label AIOS_ROOM_DATA")
    args = parser.parse_args()
    try:
        manifest = build_image(args.disk, args.kernel, args.sevenzip,
                               args.alpine_iso or args.kernel.parent.parent / "alpine.iso", args.output,
                               room_volume=args.room_volume)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
