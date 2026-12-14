#!/usr/bin/env python3
"""Start the AIOS interactive userspace console on Linux."""
from aios_console.shell import main

if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["chesi"]:
        from aios_room.cli import main as chesi_main
        raise SystemExit(chesi_main(sys.argv[2:]))
    raise SystemExit(main())
