"""The framework smoke must reject stale inputs, mismatched replies and late failures."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock


SCRIPT = Path(__file__).resolve().parents[1] / "framework-boot.py"
SPEC = importlib.util.spec_from_file_location("framework_boot", SCRIPT)
boot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(boot)


class FrameworkBootTest(unittest.TestCase):
    def test_individual_response_and_lifecycle_identity(self):
        rows = boot.response_lines(b"hardware cpu\r\nCPU [observed] - startup snapshot\r\n"
                                   b"  Logical CPUs: 2; model: QEMU TCG\r\n", "hardware cpu")
        boot.smoke_answer("hardware cpu", rows, {})
        with self.assertRaises(ValueError):
            boot.response_lines(b"status\r\nCPU [observed] - startup snapshot\r\n", "hardware cpu")
        with self.assertRaises(ValueError):
            boot.smoke_answer("hardware cpu", rows + ["unexpected late error"], {})
        with self.assertRaises(ValueError):
            boot.smoke_answer("hardware memory", ["MEMORY [observed] - startup snapshot",
                              "  Linux usable RAM: 128.00 MiB", "  Available estimate: 200.00 MiB"], {})
        state = {}
        generation = ["AIOS console service: RUNNING; generation 1; instance deadbeef",
                      "  Observations: 1; identity: source-only / UNBOUND."]
        boot.smoke_answer("service start", generation, state)
        with self.assertRaises(ValueError):
            boot.smoke_answer("service status", [generation[0].replace("deadbeef", "bbbbbbbb"), generation[1]], state)

    def test_shutdown_must_be_unique_and_terminal(self):
        good = (boot.START + "\r\n" + boot.EXIT + "\r\n[   12.340] reboot: Power down\r\n").encode()
        boot.check_serial(good)
        for changed in (good + b"OOPS!\n", good.replace(boot.EXIT.encode(), boot.START.encode()),
                        good.replace(boot.EXIT.encode(), b"AIOS_FRAMEWORK_EXIT code=3"),
                        good.replace(boot.EXIT.encode(), b"Kernel panic - not syncing\n" + boot.EXIT.encode()),
                        good.replace(boot.EXIT.encode(), boot.EXIT.encode() + b"\nTraceback (most recent call last):"),
                        good.replace(boot.EXIT.encode(), boot.EXIT.encode() + b"\npoweroff: failed to stop"),
                        good.replace(boot.START.encode(), boot.START.encode() + b"\n" + boot.START.encode())):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                boot.check_serial(changed)

    def test_bytes_already_present_cannot_prove_a_future_request(self):
        guest = Mock()
        banner = (boot.START + "\n  Startup READY | 2 CPUs | RAM 478.20 MiB\naios> ").encode()
        guest.transcript = bytearray(banner + b"about\nold output\n")
        guest.cursor = len(banner)
        import re
        guest.wait.return_value = (re.search(boot.PROMPT, banner), 0)
        with self.assertRaisesRegex(ValueError, "unsolicited"):
            boot.drive(guest, False, [])
        guest.send.assert_not_called()

    def test_iso_and_direct_input_binding_and_offline_argv(self):
        with tempfile.TemporaryDirectory() as name:
            image = Path(name)
            for file in ("vmlinuz", "initramfs.cpio.gz", "boot.iso"):
                (image / file).write_bytes(file.encode())
            iso = image / "boot.iso"
            manifest = {"schema": "aios-hosted-framework-v1", "schema_version": 1,
                        "kernel_sha256": boot.digest(image / "vmlinuz"),
                        "initramfs_sha256": boot.digest(image / "initramfs.cpio.gz"),
                        "source_sha256": {f: boot.digest(boot.ROOT / "hosted/linux" / f) for f in boot.TASK_SOURCES}}
            boot.save(image / "framework.json", manifest)
            record = {"iso_sha256": boot.digest(iso), "framework_manifest_sha256": boot.digest(image / "framework.json"),
                      "kernel_sha256": manifest["kernel_sha256"], "initramfs_sha256": manifest["initramfs_sha256"]}
            sidecar = Path(str(iso) + ".json")
            boot.save(sidecar, record)
            self.assertEqual(boot.check_inputs(image, iso)[0]["iso"], record["iso_sha256"])
            for media in (None, iso):
                args = boot.qemu_argv("qemu", image, media)
                self.assertEqual(args[args.index("-nic") + 1], "none")
                self.assertNotIn("-drive", args)
                self.assertEqual("-kernel" in args, media is None)
                self.assertEqual("-cdrom" in args, media is not None)
            for key in record:
                boot.save(sidecar, dict(record, **{key: "0" * 64}))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    boot.check_inputs(image, iso)
            manifest["source_sha256"].pop("aios-console.py")
            boot.save(image / "framework.json", manifest)
            with self.assertRaisesRegex(ValueError, "source set"):
                boot.check_inputs(image, None)

    def test_bad_input_saves_fail_and_never_reuses_run(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            out = root / "run"
            self.assertEqual(boot.run(root / "no-image", out, "missing-qemu")["outcome"], "FAIL")
            self.assertEqual(json.loads((out / "verdict.json").read_bytes())["outcome"], "FAIL")
            self.assertFalse((out / "serial.log").exists())
            with self.assertRaises(FileExistsError):
                boot.run(root, out, "missing-qemu")


if __name__ == "__main__":
    unittest.main()
