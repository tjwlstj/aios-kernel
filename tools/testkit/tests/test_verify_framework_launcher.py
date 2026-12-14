"""The ordinary launcher may exit cleanly at EOF without consuming its promised input."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import verify_framework_launcher as verify


class LauncherEvidenceTest(unittest.TestCase):
    def test_clean_eof_exit_is_not_eight_guest_responses(self):
        raw = ("Booting " + chr(96) + "AIOS Console'\nKernel command line: BOOT_IMAGE=/boot/vmlinuz\n" +
               verify.boot.START + "\n  Startup READY | 2 CPUs | RAM 468.31 MiB\naios> exit\n"
               "AIOS session closed.\n" + verify.room.EXIT + "\nreboot: Power down\n").encode()
        verify.boot.check_serial(raw)
        with self.assertRaisesRegex(ValueError,"1 of 8"):
            verify.serial_actions(raw,verify.boot.SMOKE,{},0,{},"")

    def test_os_chain_requires_live_runner_not_sibling_or_profile_override(self):
        stage = Path("stage").resolve()
        script = stage/"tools/testkit/framework-boot.py"
        out, image, iso = stage.parent/"basic/guest", stage/"image", stage/"boot.iso"
        qemu = str(stage/"qemu-system-x86_64.exe")
        cmd = ["cmd.exe","/d","/c","OPEN_AIOS_VM.cmd","--out","../basic/guest"]
        launcher = ["py","-3","-B","-X","utf8",str(script),"--image",str(image),"--iso",str(iso),"--interactive","--out","../basic/guest"]
        guest = [qemu,"-nic","none"]
        rows = [{"pid":100,"ppid":50,"argv":cmd},{"pid":101,"ppid":100,"argv":launcher},
                {"pid":102,"ppid":101,"argv":guest}]
        def check():
            return verify.process_tree({"pid":100,"processes":rows},{"pid":102},{"argv":guest},
                                       stage,verify.BASE_CMD,out,image,iso,None)
        self.assertEqual(check(),[100,101,102])
        rows[2]["ppid"] = 100
        with self.assertRaisesRegex(ValueError,"no delegated"):
            check()
        rows[2]["ppid"] = 101
        launcher.extend(["--room-volume","owner.raw"])
        with self.assertRaisesRegex(ValueError,"unexpected delegated runner option"):
            check()


if __name__ == "__main__":
    unittest.main()
