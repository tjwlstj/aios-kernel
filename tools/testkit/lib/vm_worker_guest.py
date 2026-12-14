"""Shared boot preparation and QEMU serial transport for diskless Linux worker checks."""
import hashlib
import json
from pathlib import Path
import re
import shutil

from .vm_worker_pxe import mac_bytes


ROOT = Path(__file__).resolve().parents[3]


def save(path: Path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def prepare_boot(assets: Path, tftp: Path, *, session=None) -> dict:
    manifest = json.loads((assets / "boot.json").read_bytes())
    worker = ROOT / "hosted/linux/aios_vm_worker.py"
    require(digest(worker) == manifest["worker_sha256"], "guest source changed; rebuild the image")
    profile = manifest.get("profile", "serial")
    require(profile == ("network" if session is not None else "serial"), "transport and image profile differ")
    parameter = b""
    if session is not None:
        require(re.fullmatch("[0-9a-f]{32}", session), "invalid guest session")
        require(digest(worker.with_name("aios_vm_net_worker.py")) == manifest["network_worker_sha256"],
                "network guest source changed; rebuild the image")
        parameter = b" aios_session=" + session.encode("ascii")
    tftp.mkdir()
    for source, target, key in (("vmlinuz", "vmlinuz", "kernel_sha256"),
                                ("initramfs.cpio.gz", "initrd.gz", "initramfs_sha256")):
        shutil.copyfile(assets / source, tftp / target)
        require(digest(tftp / target) == manifest[key], target + " digest mismatch")
    (tftp / "boot.ipxe").write_bytes(
        b"#!ipxe\n"
        b"kernel tftp://10.0.2.2/vmlinuz initrd=initrd.gz console=ttyS0,115200n8 rdinit=/init panic=-1 loglevel=7"
        + parameter + b" || exit\n"
        b"initrd tftp://10.0.2.2/initrd.gz || exit\n"
        b"boot\n"
    )
    return manifest


def _keyval_path(path: Path) -> str:
    return path.resolve().as_posix().replace(",", ",,")


def receive(guest, timeout=20) -> dict:
    match, _ = guest.wait(rb'(?m)^(\{[^\r\n]+\})\r?\n', timeout)
    return json.loads(match.group(1))


def command(qemu: Path, tftp: Path, capture: Path, mac: str, *, forward_port=None) -> list[str]:
    net = "user,id=lab,restrict=on,ipv6=off,tftp=" + _keyval_path(tftp) + ",bootfile=boot.ipxe"
    device = f"e1000,netdev=lab,mac={mac_bytes(mac).hex(':')},bootindex=1"
    if forward_port is not None:
        require(type(forward_port) is int and 0 < forward_port < 65536, "invalid private master port")
        net += f",guestfwd=tcp:10.0.2.100:4100-tcp:127.0.0.1:{forward_port}"
        device += ",id=aiosnic"
    return [
        str(qemu), "-machine", "q35", "-accel", "tcg", "-cpu", "max",
        "-smp", "2", "-m", "512", "-display", "none", "-serial", "stdio",
        "-monitor", "none", "-no-reboot", "-boot", "strict=on",
        "-netdev", net,
        "-device", device,
        "-object", "filter-dump,id=wire,netdev=lab,file=" + _keyval_path(capture),
    ]
