"""Package a built AIOS console initramfs and Linux kernel as one BIOS boot CD."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


ISO = "aios-framework.iso"
GRUB_CFG = """serial --unit=0 --speed=115200
terminal_input serial console
terminal_output serial console
set timeout=0
set default=0

menuentry "AIOS Console" {
    linux /boot/vmlinuz console=ttyS0,115200 rdinit=/init loglevel=6 panic=-1
    initrd /boot/initramfs.cpio.gz
    boot
}
"""
PAYLOAD = {"vmlinuz": "kernel_sha256", "initramfs.cpio.gz": "initramfs_sha256"}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def executable(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        raise ValueError(f"executable not found: {name}")
    return str(Path(found).resolve())


def pack(image: Path, output: Path, grub: str, modules: Path, xorriso: str) -> Path:
    grub, xorriso = executable(grub), executable(xorriso)
    manifest_bytes = (image / "framework.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if output.exists():
        raise ValueError(f"choose a new output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        work = Path(scratch).resolve()
        boot = work / "tree" / "boot"
        grub_dir = boot / "grub"
        grub_dir.mkdir(parents=True)
        for name, key in PAYLOAD.items():
            shutil.copyfile(image / name, boot / name)
            if digest(boot / name) != manifest[key]:
                raise ValueError(f"framework hash mismatch: {name}")
        (grub_dir / "grub.cfg").write_bytes(GRUB_CFG.encode("ascii"))
        subprocess.run([grub, "-d", str(modules.resolve()), "-O", "i386-pc-eltorito",
                        "-o", "tree/boot/grub/bios.img", "-p", "/boot/grub",
                        "biosdisk", "iso9660", "linux", "normal", "serial", "terminal"],
                       cwd=work, check=True)
        ready = work / "release"
        ready.mkdir()
        # Relative file names also work with the MSYS xorriso on Windows.
        subprocess.run([xorriso, "-as", "mkisofs", "-R", "-V", "AIOS_FRAMEWORK",
                        "-b", "boot/grub/bios.img", "-no-emul-boot", "-boot-load-size", "4",
                        "-boot-info-table", "-o", "release/" + ISO, "tree"], cwd=work, check=True)
        subprocess.run([xorriso, "-osirrox", "on", "-indev", "release/" + ISO,
                        "-extract", "/boot", "readback"], cwd=work, check=True)
        for name in (*PAYLOAD, "grub/grub.cfg"):
            if digest(work / "readback" / name) != digest(boot / name):
                raise ValueError(f"ISO readback mismatch: {name}")
        receipt = {key: manifest[key] for key in PAYLOAD.values()}
        receipt.update(boot_method="bios-eltorito", iso_sha256=digest(ready / ISO),
                       framework_manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest())
        (ready / (ISO + ".json")).write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        ready.rename(output)
    return output / ISO


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, type=Path, help="built framework image directory")
    parser.add_argument("--out", required=True, type=Path, help="new directory for the CD and receipt")
    parser.add_argument("--grub-mkimage", default="grub-mkimage")
    parser.add_argument("--grub-modules", type=Path, required=True, help="GRUB i386-pc module directory")
    parser.add_argument("--xorriso", default="xorriso")
    args = parser.parse_args()
    try:
        target = pack(args.image, args.out, args.grub_mkimage, args.grub_modules, args.xorriso)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Could not build the AIOS boot CD: {exc}\n")
    print(target.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
