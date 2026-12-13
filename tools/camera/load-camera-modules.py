#!/usr/bin/env python3
"""Select the tested dual-camera modules on the matching SM-G9209 kernel."""

import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys


PACKAGE = Path(__file__).resolve().parents[1]
SYS_MODULE = Path("/sys/module")
MODEL = b"Samsung Galaxy S6 (SM-G9209 / zeroflte)"
MODULES = ("s5k4e6", "exynos7420_cam", "g9209_rear")
FILES = ("s5k4e6.ko", "exynos7420-cam.ko", "g9209-rear.ko")
UNLOAD = ("exynos7420_cam", "g9209_rear", "s5k4e6")
DMA_CONTROL = SYS_MODULE / "exynos7420_cam/parameters/rear_dma"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(*args):
    subprocess.run(args, check=True, timeout=30)


def loaded(name):
    return (SYS_MODULE / name).is_dir()


def compatible():
    kernel = os.uname()
    return (
        kernel.machine == "aarch64"
        and Path("/proc/device-tree/model").read_bytes().rstrip(b"\0") == MODEL
        and kernel.version == (PACKAGE / "bin/kernel-version").read_text().strip()
        and (PACKAGE / "modules" / kernel.release).is_dir()
    )


def idle():
    for pattern in ("video[0-9]*", "media[0-9]*", "v4l-subdev[0-9]*"):
        for node in sorted(Path("/dev").glob(pattern)):
            result = subprocess.run(("/usr/bin/fuser", "-s", node), timeout=5)
            check(result.returncode == 1, f"camera device in use or inaccessible: {node}")


def restore(inserted):
    for name in UNLOAD:
        if name in inserted and loaded(name):
            run("/usr/sbin/rmmod", name)
    run("/usr/sbin/modprobe", "-a", *MODULES[:2])
    run("/usr/bin/udevadm", "settle", "--timeout=8")
    check(all(loaded(name) for name in MODULES[:2]) and not DMA_CONTROL.exists(),
          "could not restore the installed front-camera modules")


def start():
    check(not loaded("g9209_rear") and not DMA_CONTROL.exists(),
          "a different camera candidate is active")
    subprocess.run(("/usr/bin/sha256sum", "--quiet", "--strict", "-c", "SHA256SUMS"),
                   cwd=PACKAGE, check=True, timeout=20)
    for firmware in (PACKAGE / "lib/firmware/samsung").iterdir():
        installed = Path("/lib/firmware/samsung") / firmware.name
        check(installed.read_bytes() == firmware.read_bytes(),
              f"installed firmware differs: {installed}")
    run("/usr/bin/udevadm", "settle", "--timeout=8")
    run("/usr/sbin/modprobe", "-a", *MODULES[:2])
    idle()
    inserted = []
    try:
        for name in reversed(MODULES[:2]):
            run("/usr/sbin/rmmod", name)
        directory = PACKAGE / "modules" / os.uname().release
        for name, filename in zip(MODULES, FILES):
            options = ("rear_dma=1",) if name == "exynos7420_cam" else ()
            run("/usr/sbin/insmod", directory / filename, *options)
            inserted.append(name)
        run("/usr/bin/udevadm", "settle", "--timeout=8")
        sides = [side.read_text().strip() for side in
                 Path("/sys/class/video4linux").glob("video*/g9209_side")]
        check(sorted(sides) == ["front", "rear"] and DMA_CONTROL.read_text().strip() == "Y",
              "dual-camera nodes did not register")
    except Exception:
        restore(inserted)
        raise
    print("SM-G9209 front and rear camera modules active")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("compatible", "start", "stop"))
    args = parser.parse_args()
    try:
        check(os.geteuid() == 0 and compatible(), "camera package requires its matching SM-G9209 kernel")
        if args.mode == "compatible":
            return 0
        with open("/run/g9209-camera-boot.lock", "a", encoding="ascii") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.mode == "start":
                start()
            elif DMA_CONTROL.exists():
                idle()
                restore(MODULES)
    except (OSError, RuntimeError, subprocess.SubprocessError) as err:
        print(f"Camera modules: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
