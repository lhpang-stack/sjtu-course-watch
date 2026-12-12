"""Compile the Windows GUI host for an isolated CPython runtime."""
from pathlib import Path
import os
import struct
import subprocess
from make_app_icon import generate_windows

ROOT = Path(__file__).resolve().parents[2]


def icon_resource(icon):
    """Convert our single-frame ICO to RT_ICON and RT_GROUP_ICON records."""
    if struct.unpack_from("<HHH", icon) != (0, 1, 1):
        raise ValueError("Expected a single-frame icon")
    size, offset = struct.unpack_from("<II", icon, 14)
    if offset != 22 or size != len(icon) - offset:
        raise ValueError("Invalid icon frame bounds")

    def record(kind, ordinal, payload):
        header = struct.pack("<II4HIHHII", len(payload), 32, 65535, kind, 65535,
                             ordinal, 0, 0x1030 if kind else 0, 0, 0, 0)
        return header + payload + bytes(-len(payload) % 4)

    group = icon[:18] + struct.pack("<H", 1)
    return record(0, 0, b"") + record(3, 1, icon[offset:]) + record(14, 1, group)


def compile_host(work):
    work = Path(work).resolve()
    icon = work / "app.ico"
    generate_windows(icon)
    (work / "app.res").write_bytes(icon_resource(icon.read_bytes()))
    output = work / "SJTU选课助手.exe"
    subprocess.run([work / "toolchain/ziglang/zig", "cc", "-target", "x86_64-windows-gnu",
                    "-municode", "-Wl,--subsystem,windows", "-Os", "-s",
                    ROOT / "packaging/windows/entry.c", "app.res", "-o", output],
                   env={**os.environ, "ZIG_GLOBAL_CACHE_DIR": str(work / "cache")},
                   cwd=work, check=True)
    return output


if __name__ == "__main__":
    print(compile_host(ROOT / "build/win-tools"))
