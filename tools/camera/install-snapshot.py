#!/usr/bin/env python3
"""Install the SM-G9209 Wayland workaround for GNOME Camera only.

Run next to snapshot-wayland. Leave the distribution desktop file untouched.
An existing launcher or wrapper with different contents is never replaced.
"""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from gi.repository import Gio

APP = "org.gnome.Snapshot.desktop"
VENDOR = Path("/usr/share/applications") / APP
DESKTOP = Path("/usr/local/share/applications") / APP
WRAPPER = Path("/opt/g9209-camera/bin/snapshot-wayland")
FORMATTER = WRAPPER.parents[1] / "lib/gstreamer-1.0/libgstg9209jpeg.so"
PROFILE = Path("/usr/share/color/icc/colord/sRGB.icc")


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def add(path, data, mode, created):
    if path.is_symlink():
        raise RuntimeError(f"launcher path is a symlink: {path}")
    if path.exists():
        check(path.is_file() and path.read_bytes() == data and
              (path.stat().st_mode & 0o777) == mode, f"existing file differs: {path}")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fchmod(tmp.fileno(), mode)
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)
        created.append((path, os.fstat(tmp.fileno()).st_ino, data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--icc-plugin", type=Path, help="private arm64 libgstg9209jpeg.so")
    args = parser.parse_args()
    check(os.geteuid() == 0 and Path("/proc/device-tree/model").read_bytes().rstrip(b"\0") ==
          b"Samsung Galaxy S6 (SM-G9209 / zeroflte)", "wrong target")
    check(WRAPPER.parent.is_dir() and os.access("/usr/bin/snapshot", os.X_OK),
          "install Snapshot and the camera bundle first")
    source = VENDOR.read_text()
    check(source.splitlines().count("Exec=snapshot") == 1 and "DBusActivatable=true" not in source,
          "unexpected distribution launcher")
    desktop = source.replace("\nExec=snapshot\n", f"\nExec={WRAPPER}\n").encode()
    wrapper = Path(__file__).with_name("snapshot-wayland").read_bytes()
    created = []
    try:
        DESKTOP.parent.mkdir(mode=0o755, exist_ok=True)
        if args.icc_plugin:
            data = args.icc_plugin.read_bytes()
            check(data[:6] == b"\x7fELF\x02\x01" and data[16:20] == b"\x03\0\xb7\0",
                  "expected an arm64 shared library")
            check(hashlib.sha256(PROFILE.read_bytes()).hexdigest() ==
                  "45c0bf5b473acc3c4400ebca0a54ce272262ced8cd6f3fe917fb3b07c47098a1",
                  "unexpected colord profile")
            check(not FORMATTER.parent.is_symlink(), "plugin directory is a symlink")
            FORMATTER.parent.mkdir(mode=0o755, exist_ok=True)
            add(FORMATTER, data, 0o644, created)
        add(WRAPPER, wrapper, 0o755, created)
        add(DESKTOP, desktop, 0o644, created)
        subprocess.run(["desktop-file-validate", DESKTOP], check=True)
        app = Gio.DesktopAppInfo.new(APP)
        check(app and app.get_filename() == str(DESKTOP) and app.get_commandline() == str(WRAPPER),
              "another launcher takes precedence")
        print("Resolved", APP, app.get_filename(), app.get_commandline())
    except BaseException:
        for path, inode, data in reversed(created):
            if path.is_file() and not path.is_symlink() and path.stat().st_ino == inode and path.read_bytes() == data:
                path.unlink()
        raise


if __name__ == "__main__":
    main()
