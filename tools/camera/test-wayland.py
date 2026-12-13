#!/usr/bin/env python3
"""Test the actual SM-G9209 GNOME session, using only our own Snapshot window.

Keep the camera data in a private directory under XDG_RUNTIME_DIR. Only count
Wayland events in memory, never save the protocol trace or any photo.
"""
import argparse
import base64
from collections import Counter
import fcntl
import gettext
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import tempfile
import threading
import time

import gi
gi.require_version("Atspi", "2.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Atspi, GdkPixbuf, Gio, GLib

from snapshot_check import APP, desktop_session, sample, summary

CLOCK = time.monotonic
START = CLOCK()
BUS_PATH = "/org/gnome/Snapshot"


def log(*parts):
    print(f"{CLOCK() - START:7.3f}", *parts, flush=True)


def check(condition, why):
    if not condition:
        raise RuntimeError(why)


class TestLimits:
    """Bound the load of this test only. Never change device thermal policy."""
    def __init__(self):
        self.next_check = 0
        self.zone = None
        for path in Path("/sys/class/thermal").glob("thermal_zone*"):
            if (path / "type").read_text().strip() == "cluster0-thermal":
                self.zone = path
                break

    def check(self):
        if not self.zone or CLOCK() < self.next_check:
            return
        self.next_check = CLOCK() + .25
        value = int((self.zone / "temp").read_text())
        check(value < 80000, f"stopping test at CPU temperature {value / 1000:g} C")


def owner(bus):
    try:
        return bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                             "org.freedesktop.DBus", "GetConnectionUnixProcessID",
                             GLib.Variant("(s)", (APP,)), None, 0, 2000, None).unpack()[0]
    except GLib.Error as err:
        if Gio.DBusError.get_remote_error(err) == "org.freedesktop.DBus.Error.NameHasNoOwner":
            return None
        raise


def children(widget, deadline, limits):
    limits.check()
    check(CLOCK() < deadline, "AT-SPI widget traversal timed out")
    yield widget
    for i in range(widget.get_child_count()):
        child = widget.get_child_at_index(i)
        if child:
            yield from children(child, deadline, limits)


def window_active(pid):
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if not app or app.get_process_id() != pid:
            continue
        states = []
        for j in range(app.get_child_count()):
            window = app.get_child_at_index(j)
            if window:
                state = window.get_state_set()
                if state.contains(Atspi.StateType.SHOWING):
                    states.append(state.contains(Atspi.StateType.ACTIVE))
        return any(states) if states else None
    return None


def activate(pid, label, limits):
    limits.check()
    deadline = CLOCK() + 6
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app is None or app.get_process_id() != pid:
            continue
        buttons = [w for w in children(app, deadline, limits) if w.get_role() == Atspi.Role.PUSH_BUTTON
                   and w.get_state_set().contains(Atspi.StateType.SHOWING)]
        matches = [w for w in buttons if label.lower() in
                   ((w.get_name() or "") + " " + (w.get_description() or "")).lower()]
        if len(matches) != 1:
            log("Snapshot buttons", [(w.get_name(), w.get_description()) for w in buttons])
            raise RuntimeError("missing or ambiguous button " + label)
        action = matches[0].get_action_iface()
        limits.check()
        check(CLOCK() < deadline, "AT-SPI button lookup timed out")
        clicked = CLOCK()
        log("click", label)
        check(action and action.get_n_actions() >= 1 and action.do_action(0), "click failed")
        log("button returned after", round(CLOCK() - clicked, 3))
        return clicked
    raise RuntimeError("Snapshot missing from AT-SPI")


def monitor(stream, events, attachments):
    # Look for non-null buffers and compositor frame callbacks. Do not log
    # protocol arguments, which include input and other unrelated events.
    for raw in stream:
        if b"wl_keyboard" in raw and b".enter(" in raw:
            events["focus"] += 1
        elif b"wl_surface" in raw and b".attach(wl_buffer" in raw:
            attachments.append(CLOCK())
            events["attach"] += 1
        elif b"wl_callback" in raw and b".done(" in raw:
            events["callback"] += 1
        elif b"gdk_subsurface_attach" in raw:
            events["subsurface"] += 1
        elif b"CRITICAL" in raw or b"Bus Error" in raw or b"panicked at" in raw:
            events["error"] += 1
        elif b"wl_display" in raw and b".error(" in raw:
            events["protocol-error"] += 1
        elif b"not-negotiated" in raw:
            events["not-negotiated"] += 1


def attachment_metrics(attachments, start, end):
    """Client log arrival times only. Compositor presentation times are unknown."""
    observed = [t for t in attachments.copy() if start <= t <= end]
    edges = [start, *observed, end]
    return {"attachments": len(observed), "seconds": round(end - start, 3),
            "longestGapMs": round(max(b - a for a, b in zip(edges, edges[1:])) * 1000)}


def responsiveness(bus, stopped, results):
    while not stopped.wait(.2):
        then = CLOCK()
        try:
            bus.call_sync(APP, BUS_PATH, "org.gtk.Actions", "List", None, None,
                          Gio.DBusCallFlags.NO_AUTO_START, 12000, None)
            results.append(CLOCK() - then)
            if results[-1] > .4:
                log("UI busy for", round(results[-1], 3))
        except GLib.Error as err:
            if not stopped.is_set():
                log("UI probe failed", err.message)
                results.append(12.0)


def photo(pid, directory, side, label, require_icc, limits):
    def jpegs():
        return {p for p in directory.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg")}

    old = jpegs()
    activate(pid, label, limits)
    until = CLOCK() + 12
    while CLOCK() < until:
        limits.check()
        candidates = jpegs() - old
        if len(candidates) == 1:
            path = next(iter(candidates))
            if path.is_file() and path.stat().st_size > 1024:
                with path.open("rb") as handle:
                    handle.seek(-2, 2)
                    if handle.read() == b"\xff\xd9":
                        pix = GdkPixbuf.Pixbuf.new_from_file(str(path))
                        orient = pix.get_option("orientation")
                        check(orient == ("8" if side == "front" else "6"), "JPEG orientation")
                        check((pix.get_width(), pix.get_height()) == (1920, 1080), "JPEG size")
                        profile = pix.get_option("icc-profile")
                        colour = "no embedded ICC"
                        if profile:
                            data = base64.b64decode(profile, validate=True)
                            check(len(data) >= 128 and data[36:40] == b"acsp", "invalid ICC header")
                            srgb = Path("/usr/share/color/icc/colord/sRGB.icc")
                            colour = ("colord sRGB ICC" if srgb.is_file() and srgb.read_bytes() == data
                                      else "other embedded ICC")
                        thumb = pix.scale_simple(64, 36, GdkPixbuf.InterpType.BILINEAR)
                        pixels = thumb.get_pixels()
                        light = []
                        for y in range(thumb.get_height()):
                            for x in range(thumb.get_width()):
                                i = y * thumb.get_rowstride() + x * thumb.get_n_channels()
                                r, g, b = pixels[i:i + 3]
                                light.append((54 * r + 183 * g + 19 * b) // 256)
                        light.sort()
                        log("JPEG decoded", side, pix.get_width(), pix.get_height(), orient, colour,
                            "luma p01/p50/p99", *(light[len(light) * p // 100] for p in (1, 50, 99)))
                        check(not require_icc or colour == "colord sRGB ICC", "missing sRGB ICC")
                        check(light[-1] > light[0], "uniform JPEG, check scene and preview")
                        return
        time.sleep(.1)
    raise RuntimeError("no complete private JPEG")


class DesktopProcess:
    """Use the same desktop ID as the GNOME icon, retaining our child's PID."""
    def __init__(self, env):
        app = Gio.DesktopAppInfo.new(APP + ".desktop")
        check(app and app.get_commandline() == "/opt/g9209-camera/bin/snapshot-wayland",
              "expected the installed GNOME Camera launcher")
        log("desktop launcher", app.get_filename(), app.get_commandline())
        ctx = Gio.AppLaunchContext()
        for name, value in env.items():
            ctx.setenv(name, value)
        self.returncode = None
        rfd, wfd = os.pipe()
        self.stderr = os.fdopen(rfd, "rb")
        pids = []
        try:
            with open(os.devnull, "r+b") as null:
                check(app.launch_uris_as_manager_with_fds(
                    [], ctx, GLib.SpawnFlags.DO_NOT_REAP_CHILD, None, None,
                    lambda app, pid, data: pids.append(pid), None,
                    null.fileno(), null.fileno(), wfd), "desktop launch failed")
        finally:
            os.close(wfd)
        check(len(pids) == 1, "unexpected number of children")
        self.pid = pids[0]

    def poll(self):
        if self.returncode is None:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.returncode = os.waitstatus_to_exitcode(status)
        return self.returncode

    def terminate(self):
        if self.poll() is None:
            os.kill(self.pid, signal.SIGTERM)

    def wait(self, timeout):
        end = CLOCK() + timeout
        while self.poll() is None:
            if CLOCK() >= end:
                raise sp.TimeoutExpired(APP, timeout)
            time.sleep(.05)


def test(bus, args, tmp, nodes):
    limits = TestLimits()
    limits.check()
    pictures = tmp / "pictures"
    videos = tmp / "videos"
    pictures.mkdir()
    videos.mkdir()
    (tmp / "user-dirs.dirs").write_text(
        f'XDG_PICTURES_DIR="{pictures}"\nXDG_VIDEOS_DIR="{videos}"\n')
    keys = ("GSK_RENDERER", "GDK_DISABLE", "PAN_MESA_DEBUG", "WAYLAND_DISPLAY",
            "DISPLAY", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "XDG_DATA_DIRS")
    env = dict(os.environ)
    if args.private_display:
        desktop_display = sp.check_output(["systemctl", "--user", "show-environment"], text=True)
        check(env.get("WLR_BACKENDS") in ("headless", "x11") and
              "WAYLAND_DISPLAY=" + env.get("WAYLAND_DISPLAY", "") not in desktop_display.splitlines(),
              "select a private Wayland display")
        log("private Wayland test, does not validate the GNOME compositor or panel")
    else:
        desktop = sp.check_output(["systemctl", "--user", "show-environment"], text=True)
        env.update({line.split("=", 1)[0]: line.split("=", 1)[1]
                    for line in desktop.splitlines() if line.split("=", 1)[0] in keys})
    check(env.get("XDG_SESSION_TYPE") == "wayland" and env.get("WAYLAND_DISPLAY"), "no Wayland")
    env.update(LC_ALL="C.UTF-8", LANGUAGE="en", GDK_BACKEND="wayland", GTK_A11Y="atspi",
               XDG_CONFIG_HOME=str(tmp), XDG_DATA_HOME=str(tmp), XDG_STATE_HOME=str(tmp),
               XDG_CACHE_HOME=str(tmp), GSETTINGS_BACKEND="keyfile")
    if args.chinese:
        env.update(LC_ALL="zh_CN.UTF-8", LANGUAGE="zh_CN:zh")
    lang = gettext.translation("snapshot", languages=[env["LANGUAGE"].split(":")[0]], fallback=True)
    switch = lang.pgettext("Switch between front and back camera button", "Switch Camera")
    shutter = lang.gettext("Take Picture")
    if args.warm_cache:
        env.pop("XDG_CACHE_HOME")
    if args.prime_gstreamer:
        start = CLOCK()
        sp.run(["python3", "-IB", "-c", "import gi;gi.require_version('Gst','1.0');"
                "from gi.repository import Gst;Gst.init(None)"], env=env, check=True, timeout=20)
        log("private GStreamer registry initialized in", round(CLOCK() - start, 3))
    path = sp.check_output(["python3", "-c", "from gi.repository import GLib;"
                            "print(GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES))"],
                           env=env, text=True).strip()
    check(path == str(pictures), "wrong photo path")
    for name, value in [("play-shutter-sound", "false"), ("is-maximized", "true"),
                        ("last-camera-id", args.camera_id)]:
        if value:
            sp.run(["gsettings", "set", APP, name, value], env=env, check=True)
    env["WAYLAND_DEBUG"] = "client"
    check(owner(bus) is None, "Snapshot already running")
    events = Counter()
    attachments = []
    results = []
    stopped = threading.Event()
    log("start", args.program or APP, "session", {k: env.get(k) for k in keys[:4]})
    launched = CLOCK()
    proc = (sp.Popen([args.program], env=env, stderr=sp.PIPE, stdout=sp.DEVNULL)
            if args.program else DesktopProcess(env))
    reader = threading.Thread(target=monitor, args=(proc.stderr, events, attachments), daemon=True)
    reader.start()
    probe = threading.Thread(target=responsiveness, args=(bus, stopped, results), daemon=True)
    try:
        end = CLOCK() + 12
        while owner(bus) != proc.pid:
            check(proc.poll() is None and CLOCK() < end, "could not own test instance")
            time.sleep(.1)
        probe.start()
        seen = set()
        previous_stream = None
        clicked = CLOCK()
        log("application registered after", round(clicked - launched, 3), "s")
        target = args.first
        for i in range(args.switches + 1):
            begin = len(results)
            if i:
                check(args.private_display or window_active(proc.pid) is True, "Snapshot lost focus")
                clicked = activate(proc.pid, switch, limits)
                if i == 1 and args.switch_back_after:
                    # Keep the previous side as the expected result but
                    # require a different receiver stream after the pair.
                    time.sleep(max(0, clicked + args.switch_back_after - CLOCK()))
                    check(args.private_display or window_active(proc.pid) is True, "Snapshot lost focus")
                    second = activate(proc.pid, switch, limits)
                    log("switch back after", round(second - clicked, 3))
                    clicked = second
                else:
                    target = "rear" if target == "front" else "front"
            wait = args.launch_timeout if not i else 22
            reported = False
            while CLOCK() - clicked < wait:
                limits.check()
                check(proc.poll() is None, "Snapshot exited")
                stats = {s: [int(x) for x in (p / "g9209_frame_counts").read_text().split()]
                         for s, p in nodes.items()}
                live = [s for s, v in stats.items() if v[0] and v[1] > 0]
                check(len(live) <= 1, "concurrent capture")
                if (live and (target is None or live == [target]) and
                        stats[live[0]][0] != previous_stream):
                    target = live[0]
                    previous_stream = stats[target][0]
                    break
                if not i and not live and not reported and CLOCK() - clicked > 6:
                    # Snapshot 48.0.1 calls camera.start only on first activation.
                    reported = True
                    log("waiting for first preview, window active", window_active(proc.pid))
                time.sleep(.03)
            else:
                if not i and not live and not events["focus"] and window_active(proc.pid) is False:
                    raise RuntimeError("Snapshot never received focus, no camera was started")
                raise RuntimeError("no live frames")
            delay = CLOCK() - clicked
            log("first buffer", target, round(delay, 3), "s", dict(events))
            if not i:
                log("launch to first buffer including registry", round(CLOCK() - launched, 3), "s")
            time.sleep(2 if not i else .7)
            before = events.copy()
            interval = CLOCK()
            samples = [sample(target, True)]
            for _ in range(args.seconds):
                time.sleep(1)
                limits.check()
                samples.append(sample(target, True))
            change = events - before
            log("preview", json.dumps(summary(samples)), "Wayland", dict(change),
                "max UI delay", round(max(results[begin:], default=0), 3))
            log("preview attachments", target, json.dumps(attachment_metrics(attachments, interval, CLOCK())))
            check(change["attach"] >= args.seconds * 2 and change["callback"] >= args.seconds,
                  "Wayland stalled")
            if args.photos and target not in seen:
                check(args.private_display or window_active(proc.pid) is True, "Snapshot lost focus")
                interval = CLOCK()
                counts = nodes[target] / "g9209_frame_counts"
                session, frames, *_ = map(int, counts.read_text().split())
                check(session == previous_stream, "sensor restarted during preview")
                photo(proc.pid, pictures, target, shutter, args.require_icc, limits)
                time.sleep(1)
                after = counts.read_text().split()
                log("photo attachments", target, json.dumps(attachment_metrics(attachments, interval, CLOCK())),
                    "same sensor stream", int(after[0]) == previous_stream)
                check(int(after[0]) == previous_stream and int(after[1]) > frames,
                      "sensor restarted or stopped at shutter")
            if i and args.max_switch:
                check(delay <= args.max_switch, "slow switch")
            seen.add(target)
    finally:
        stopped.set()
        if proc.poll() is None:
            try:
                if owner(bus) == proc.pid:
                    sp.run(["gapplication", "action", APP, "quit"], timeout=4, check=False)
                else:
                    proc.terminate()
                proc.wait(timeout=6)
            except sp.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=6)
        reader.join(2)
        log("exit", proc.poll(), "events", dict(events), "UI replies", len(results),
            "max duration", round(max(results, default=0), 3))
        time.sleep(.6)
        for side, node in nodes.items():
            counts = (node / "g9209_frame_counts").read_text().strip()
            status = (node / "g9209_last_stop_status").read_text().strip()
            log("shutdown", side, counts, status)
            check(counts.split()[0] == "0" and counts.split()[3:] == ["0", "0"] and
                  status == "0", side + " receiver shutdown error")
    check(proc.returncode == 0 and results and max(results) < 3, "UI did not respond")
    check(not (events["error"] or events["subsurface"] or events["protocol-error"]
               or events["not-negotiated"]),
          "Snapshot rendering error")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--program", help="run a specific binary instead of the GNOME launcher")
    parser.add_argument("--private-display", action="store_true",
                        help="use a separate Wayland compositor with the existing desktop portal")
    parser.add_argument("--first", choices=("front", "rear"), help="require this camera at launch")
    parser.add_argument("--chinese", action="store_true")
    cache = parser.add_mutually_exclusive_group()
    cache.add_argument("--warm-cache", action="store_true", help="reuse the desktop's plugin caches")
    cache.add_argument("--prime-gstreamer", action="store_true",
                       help="measure private registry creation separately, keep the shader cache empty")
    parser.add_argument("--camera-id", help="PipeWire name of the initial camera")
    parser.add_argument("--switches", type=int, default=2, choices=range(1, 13))
    parser.add_argument("--seconds", type=int, default=3, choices=range(2, 11))
    parser.add_argument("--max-switch", type=float, default=0)
    parser.add_argument("--launch-timeout", type=int, default=22, choices=range(10, 121),
                        metavar="10..120", help="seconds to allow for initial activation and streaming")
    parser.add_argument("--photos", action="store_true")
    parser.add_argument("--require-icc", action="store_true",
                        help="require the exact colord sRGB profile in each private test photo")
    parser.add_argument("--switch-back-after", type=float, metavar="SECONDS",
                        help="press Switch again during the first change, require a restarted stream")
    args = parser.parse_args()
    if args.require_icc:
        args.photos = True
    if args.switch_back_after is not None and not .1 <= args.switch_back_after <= 5:
        parser.error("choose a switch-back delay of 0.1 to 5 seconds")
    desktop_session()
    check(Path("/proc/device-tree/model").read_bytes().rstrip(b"\0") ==
          b"Samsung Galaxy S6 (SM-G9209 / zeroflte)", "wrong device")
    nodes = {x.read_text().strip(): x.parent for x in
             Path("/sys/class/video4linux").glob("video*/g9209_side")}
    check(set(nodes) == {"front", "rear"}, "missing cameras")
    with open("/run/g9209-camera-boot.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check(all((p / "g9209_frame_counts").read_text().split()[0] == "0"
                  for p in nodes.values()), "camera busy")
        check(Atspi.init() in (0, 1), "AT-SPI unavailable")
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        with tempfile.TemporaryDirectory(dir=os.environ["XDG_RUNTIME_DIR"]) as tmp:
            test(bus, args, Path(tmp), nodes)


if __name__ == "__main__":
    main()
