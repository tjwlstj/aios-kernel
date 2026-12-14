"""Run hosted tests with account-owned fixtures on GitHub's Windows runner.

An elevated runner can create files owned by the Administrators group.
Room requires the account itself to own every file, including SQLite journals.
Keep that requirement, the test list and the runner's privileges unchanged.
"""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import sys
import tempfile


@contextmanager
def account_owned_files():
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    token = w.HANDLE()
    token_user, token_owner = 1, 4
    query, adjust_default = 0x0008, 0x0080

    def read(kind):
        size = w.DWORD()
        adv.GetTokenInformation(token, kind, None, 0, ctypes.byref(size))
        if not size.value:
            raise ctypes.WinError(ctypes.get_last_error())
        data = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, kind, data, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        # TOKEN_USER and TOKEN_OWNER both begin with a SID pointer.
        # from_buffer keeps its underlying buffer alive.
        return ctypes.c_void_p.from_buffer(data)

    def set_owner(sid):
        if not adv.SetTokenInformation(token, token_owner, ctypes.byref(sid), ctypes.sizeof(sid)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not adv.EqualSid(read(token_owner), sid):
            raise RuntimeError("Unexpected default owner on the Windows test process")

    if not adv.OpenProcessToken(w.HANDLE(-1), query | adjust_default, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        user, original = read(token_user), read(token_owner)
        if adv.EqualSid(user, original):
            yield
            return
        if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
            raise RuntimeError("Use an ordinary user account for local Room tests")
        try:
            set_owner(user)
            print("Using account ownership for Windows test fixtures", flush=True)
            yield
        finally:
            set_owner(original)
    finally:
        kernel.CloseHandle(token)


def main():
    if os.name != "nt":
        raise SystemExit("Windows test launcher only")
    from framework_room_volume import create_private_directory
    from aios_room.store import _private

    with account_owned_files(), tempfile.TemporaryDirectory() as tmp:
        # Limit ACL setup to one newly created test directory.
        root = create_private_directory(Path(tmp) / "fixtures")
        env = dict(os.environ, TEMP=str(root), TMP=str(root), TMPDIR=str(root))
        probe = root / "child"
        subprocess.run([sys.executable, "-I", "-c",
                        "import pathlib, tempfile; (pathlib.Path(tempfile.gettempdir()) / 'child').touch()"],
                       env=env, check=True)
        _private(probe, directory=False)
        probe.unlink()
        return subprocess.run([sys.executable, "-m", "unittest", "discover",
                               "-s", "tools/hosted/tests", "-p", "test_*.py", "-v"],
                              env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
