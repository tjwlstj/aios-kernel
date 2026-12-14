"""Build a diskless x86_64 worker from the local, pinned Alpine image-07 without a guest or network."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import stat
import subprocess
import tempfile
from uuid import RFC_4122, UUID


ROOT = Path(__file__).resolve().parents[2]
DISK_SHA256 = "2cf3787fff5993d63b91a97b37ed5e5ecac63f70ebf872f47ed2301d1f2c1cd2"
KERNEL_SHA256 = "1e6bf9027720c75c3ed0d79171f21b5791ee40ca9795d07c7c6e04dc5ea2ae90"
WORKER = ROOT / "hosted/linux/aios_vm_worker.py"
NET_WORKER = ROOT / "hosted/linux/aios_vm_net_worker.py"
KERNEL_RELEASE = "6.18.35-0-virt"
MODULES = "lib/modules/" + KERNEL_RELEASE
MODLOOP_SHA256 = "78907e7cc812d555f08d4e1133d090cf11fa197370882adfe67b0a5986ccb3f9"
E1000_SHA256 = "08f56732983a2e936047209e73db59741260447020cee377abbf784fea8b8bf2"
E1000 = "kernel/drivers/net/ethernet/intel/e1000/e1000.ko"


def init_script(network):
    program = "/opt/aios_vm_net_worker.py" if network else "/opt/aios_vm_worker.py"
    setup = ""
    if network:
        setup = (f"$bb insmod /{MODULES}/{E1000} && "
                 "$bb ip addr add 10.0.2.15/24 dev eth0 && $bb ip link set eth0 up && ")
    return f"""#!/bin/busybox sh
set -eu
bb=/bin/busybox
$bb mount -t devtmpfs devtmpfs /dev
exec </dev/ttyS0 >/dev/ttyS0 2>&1
$bb stty raw -echo 115200
$bb mount -t proc proc /proc
$bb mount -t sysfs sysfs /sys
if {setup}/usr/bin/python3 -IBS -c 'import os; os.setgroups([]); os.setgid(1000); os.setuid(1000); os.execv("/usr/bin/python3", ["python3","-IBS","{program}"])'
then
    printf 'AIOS_VM_WORKER_POWEROFF\\n'
fi
exec $bb poweroff -f
""".encode("ascii")


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def run7(executable, *args):
    return subprocess.check_output([str(executable), *map(str, args)])


def network_driver(executable, iso, staging):
    # The boot kernel is from the ISO, while the disk supplies the userspace runtime.
    modloop = staging / "modloop-virt"
    modloop.write_bytes(run7(executable, "x", "-so", iso, "boot/modloop-virt"))
    if digest(modloop) != MODLOOP_SHA256:
        raise ValueError("wrong Alpine boot/modloop-virt")
    prefix = f"modules/{KERNEL_RELEASE}/"
    dependency_index = run7(executable, "x", "-so", modloop, prefix + "modules.dep")
    if f"{E1000}:".encode() not in dependency_index.splitlines():
        raise ValueError("expected the pinned standalone e1000 module")
    module = run7(executable, "x", "-so", modloop, prefix + E1000)
    if (hashlib.sha256(module).hexdigest() != E1000_SHA256
            or ("vermagic=" + KERNEL_RELEASE + " ").encode() not in module):
        raise ValueError("wrong e1000 module for boot kernel")
    return module


def package_files(database):
    # Only package-owned program/stdlib files and the shared libraries supplied
    # by Python and BusyBox dependencies. No site packages, configuration, or home contents.
    packages, providers = {}, {}
    for section in database.strip().split("\n\n"):
        fields = {}
        names = []
        directory = ""
        for line in section.splitlines():
            key, value = line.split(":", 1)
            if key == "F":
                directory = value
            elif key == "R":
                names.append(posixpath.join(directory, value))
            elif key in {"P", "p", "D"}:
                fields[key] = value
        name = fields["P"]
        packages[name] = (fields.get("D", "").split(), names)
        for alias in [name, *fields.get("p", "").split()]:
            providers[alias.split("=")[0]] = name

    todo = ["busybox", "python3"]
    visited = set()
    result = set()
    while todo:
        name = todo.pop()
        if name in visited:
            continue
        visited.add(name)
        dependencies, names = packages[name]
        for requirement in dependencies:
            capability = re.split("[<>=~]", requirement, maxsplit=1)[0]
            todo.append(providers[capability])
        for path in names:
            stdlib = (name == "python3" and path.startswith("usr/lib/python3.14/")
                      and "/site-packages/" not in path and path.endswith((".py", ".so")))
            library = re.fullmatch(r"(?:usr/)?lib/[^/]+\.so(?:\.[^/]+)*", path)
            if stdlib or library or path in {"bin/busybox", "usr/bin/python3", "usr/bin/python3.14"}:
                result.add(path)
    return sorted(result)


def export_runtime(executable, partition, staging):
    db = run7(executable, "x", "-so", partition, "lib/apk/db/installed").decode()
    names = package_files(db)
    selection = staging / "selected.txt"
    selection.write_text("\n".join(names) + "\n", encoding="utf-8")
    listing = run7(executable, "l", "-slt", "-ba", "-sccUTF-8", partition,
                   "@" + str(selection)).decode("utf-8")
    regular, links = {}, {}
    for entry in listing.replace("\r\n", "\n").strip().split("\n\n"):
        fields = dict(line.split(" = ", 1) for line in entry.splitlines())
        name = fields["Path"].replace("\\", "/")
        if name not in names:
            raise ValueError("unexpected archive member " + name)
        mode = fields["Mode"]
        if mode.startswith("l"):
            target = fields["Symbolic Link"].replace("\\", "/")
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), target)).lstrip("/")
            if resolved not in names:
                raise ValueError("link outside the packaged runtime: " + name)
            links[name] = target.encode()
        elif mode.startswith("-"):
            regular[name] = 0o755 if "x" in mode else 0o644
        else:
            raise ValueError("unexpected archive mode: " + name)
    if set(names) != set(links) | set(regular):
        raise ValueError("missing selected files")
    selection.write_text("\n".join(regular) + "\n", encoding="utf-8")
    tree = staging / "runtime"
    run7(executable, "x", "-y", "-bso0", "-o" + str(tree), partition, "@" + str(selection))
    entries = {p: (stat.S_IFREG | mode, (tree / p).read_bytes()) for p, mode in regular.items()}
    entries.update({p: (stat.S_IFLNK | 0o777, target) for p, target in links.items()})
    return entries


def cpio(entries):
    """Deterministic SVR4 newc with explicit ownership, modes and /dev/console."""
    directory = (stat.S_IFDIR | 0o755, b"")
    for name in ("dev", "proc", "sys"):
        entries[name] = directory
    entries["dev/console"] = (stat.S_IFCHR | 0o600, b"")
    for name in list(entries):
        for parent in PurePosixPath(name).parents:
            if str(parent) != ".":
                entries.setdefault(str(parent), directory)
    output = io.BytesIO()
    for inode, name in enumerate([*sorted(entries), "TRAILER!!!"], 1):
        mode, data = entries.get(name, (0, b""))
        encoded = name.encode() + b"\0"
        rdev = (5, 1) if name == "dev/console" else (0, 0)
        fields = [inode, mode, 0, 0, 2 if stat.S_ISDIR(mode) else 1, 0, len(data),
                  0, 0, *rdev, len(encoded), 0]
        output.write(b"070701" + b"".join(f"{field:08x}".encode() for field in fields) + encoded)
        output.write(b"\0" * (-output.tell() % 4))
        output.write(data)
        output.write(b"\0" * (-output.tell() % 4))
    output.write(b"\0" * (-output.tell() % 512))
    return output.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", type=Path, required=True, help="local pinned Alpine image-07 system.raw (MBR)")
    parser.add_argument("--kernel", type=Path, required=True, help="Alpine 3.24.1 boot/vmlinuz-virt")
    parser.add_argument("--sevenzip", default="7z", help="7-Zip CLI with MBR and Ext handlers")
    parser.add_argument("--worker-id", type=UUID, required=True, help="provisioned VM identity")
    parser.add_argument("--output", type=Path, required=True, help="new output directory")
    parser.add_argument("--network", action="store_true",
                        help="provision the e1000 IPv4 guest and its network worker")
    parser.add_argument("--alpine-iso", type=Path,
                        help="network profile's local Alpine ISO (default: ../alpine.iso relative to the kernel directory)")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output directory already exists")
    if args.worker_id.variant != RFC_4122:
        parser.error("worker ID must be an RFC 4122 UUID")
    if digest(args.disk) != DISK_SHA256 or digest(args.kernel) != KERNEL_SHA256:
        parser.error("source disk or kernel SHA-256 does not match the pinned source")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        run7(args.sevenzip, "x", "-y", "-bso0", "-o" + str(work), args.disk, "1.img")
        entries = export_runtime(args.sevenzip, work / "1.img", work)
        if args.network:
            iso = args.alpine_iso or args.kernel.parent.parent / "alpine.iso"
            driver = network_driver(args.sevenzip, iso, work)
            entries[f"{MODULES}/{E1000}"] = (stat.S_IFREG | 0o444, driver)
            net_worker = NET_WORKER.read_bytes()
            entries["opt/aios_vm_net_worker.py"] = (stat.S_IFREG | 0o444, net_worker)
    worker = WORKER.read_bytes()
    entries.update({
        "init": (stat.S_IFREG | 0o755, init_script(args.network)),
        "etc/aios-vm-worker-id": (stat.S_IFREG | 0o444, (str(args.worker_id) + "\n").encode()),
        "opt/aios_vm_worker.py": (stat.S_IFREG | 0o444, worker),
    })
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        ready = Path(temp) / "image"
        ready.mkdir()
        image = ready / "initramfs.cpio.gz"
        with image.open("wb") as handle, gzip.GzipFile(filename="", fileobj=handle, mode="wb", mtime=0) as packed:
            packed.write(cpio(entries))
        shutil.copyfile(args.kernel, ready / "vmlinuz")
        manifest = {"worker_id": str(args.worker_id), "kernel": "vmlinuz", "kernel_sha256": digest(ready / "vmlinuz"),
                    "initramfs": image.name, "initramfs_sha256": digest(image),
                    "worker_sha256": hashlib.sha256(worker).hexdigest(), "source_disk_sha256": DISK_SHA256}
        if args.network:
            manifest.update(profile="network", network_worker_sha256=hashlib.sha256(net_worker).hexdigest(),
                            kernel_release=KERNEL_RELEASE, source_modloop_sha256=MODLOOP_SHA256,
                            e1000_sha256=E1000_SHA256)
        (ready / "boot.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.rename(ready, args.output)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
