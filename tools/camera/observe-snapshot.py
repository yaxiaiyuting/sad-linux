#!/usr/bin/env python3
"""Observe one user-launched Snapshot session, then exit.

Wait for an existing name on the GNOME session bus. Never activate the
application, read input, access pictures, or open a video device. Only keep
timings, receiver counters and aggregated GTK response times.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import time

APP = "org.gnome.Snapshot"
PATH = "/org/gnome/Snapshot"


class Stream:
    def __init__(self, side, log):
        self.side = side
        self.log = log
        self.stream = None
        self.previous = None
        self.slow = False
        self.last_frame = None
        self.last_poll = None
        self.longest_poll = self.longest_gap = 0

    def sample(self, now, values):
        stream, frames, discarded, errors, lost, stop = values
        if self.stream != stream:
            if self.stream:
                old = self.previous if stream else values
                self.log("stop", side=self.side, frames=old[1], discard=old[2],
                         errors=old[3], syncLost=old[4], status=stop,
                         maxPollMs=round(self.longest_poll * 1000),
                         maxProgressGapMs=round(self.longest_gap * 1000))
            if stream:
                self.log("stream", side=self.side, startNs=stream)
            self.stream = stream
            self.slow = False
            self.last_frame = now
            self.longest_poll = self.longest_gap = 0
            self.previous = None
        if self.previous is None or values[3:] != self.previous[3:]:
            if errors or lost or stop:
                self.log("receiver-status", side=self.side, errors=errors, syncLost=lost, status=stop)
        if stream:
            # Keep the sampling delay alongside any apparent stall.
            # Exclude sensor startup and time after the stream stopped.
            if self.previous and self.previous[1]:
                self.longest_poll = max(self.longest_poll, now - self.last_poll)
                self.longest_gap = max(self.longest_gap, now - self.last_frame)
            if frames and (not self.previous or not self.previous[1]):
                self.log("first-buffer-seen", side=self.side, frames=frames)
            if frames and (not self.previous or frames != self.previous[1]):
                if self.slow:
                    self.log("resumed", side=self.side, seconds=round(now - self.last_frame, 2))
                self.slow = False
                self.last_frame = now
            if not self.slow and now - self.last_frame >= 2:
                self.slow = True
                self.log("no-frame-progress", side=self.side, frames=frames, discard=discarded)
        self.last_poll = now
        self.previous = values


def read_counts(node):
    fields = tuple(map(int, (node / "g9209_frame_counts").read_text().split()))
    if len(fields) != 5:
        raise ValueError("bad receiver counters")
    return fields + (int((node / "g9209_last_stop_status").read_text()),)


def observe(log, duration, nodes=None):
    import gi
    from gi.repository import Gio, GLib
    try:
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix
        add_signal = GLibUnix.signal_add
    except (ImportError, ValueError, AttributeError):
        add_signal = GLib.unix_signal_add
    if nodes is None:
        nodes = {x.read_text().strip(): x.parent for x in
                 Path("/sys/class/video4linux").glob("video*/g9209_side")}
    if set(nodes) != {"front", "rear"}:
        raise RuntimeError("expected both SM-G9209 receivers")
    streams = {s: Stream(s, log) for s in nodes}
    loop = GLib.MainLoop()
    owner = None
    started = None
    next_probe = 0
    replies = timeouts = 0
    longest = 0
    seen = warned = pending = False
    idle_since = None
    finished = False

    def finish(reason):
        nonlocal finished
        if finished:
            return False
        finished = True
        log("end", reason=reason, replies=replies, incomplete=timeouts,
            maxReplyMs=round(1000 * longest))
        loop.quit()
        return False

    def reply(bus, result, then):
        nonlocal pending, longest, replies, timeouts
        pending = False
        elapsed = time.monotonic() - then
        try:
            bus.call_finish(result)
        except GLib.Error as exc:
            if owner:
                timeouts += 1
                log("gtk-no-reply", ms=round(1000 * elapsed), code=exc.code)
            return
        replies += 1
        longest = max(longest, elapsed)
        if elapsed > .5:
            log("gtk-slow", ms=round(1000 * elapsed))

    def poll(bus):
        nonlocal next_probe, pending, seen, warned, idle_since
        now = time.monotonic()
        try:
            for side, node in nodes.items():
                values = read_counts(node)
                streams[side].sample(now, values)
                seen |= bool(values[0] and values[1])
        except (OSError, ValueError):
            return finish("receivers-unavailable")
        if not owner:
            return False
        if any(s.stream for s in streams.values()):
            idle_since = None
            warned = False
        elif not seen and not warned and now - started >= 8:
            warned = True
            log("waiting-for-preview")
        elif seen and idle_since is None:
            idle_since = now
        elif idle_since is not None and not warned and now - idle_since >= 4:
            warned = True
            log("idle-after-stream")
        if not pending and now >= next_probe:
            next_probe = now + 1
            pending = True
            # Address the unique owner only. Never start another instance.
            bus.call(owner, PATH, "org.gtk.Actions", "List", None, None,
                     Gio.DBusCallFlags.NO_AUTO_START, 2500, None, reply, now)
        return True

    def appeared(bus, name, unique):
        nonlocal started, owner
        if started is not None:
            finish("owner-changed")
            return
        started = time.monotonic()
        owner = unique
        log("application")
        GLib.timeout_add(100, poll, bus)

    def vanished(bus, name):
        nonlocal owner
        if owner:
            owner = None
            # STREAMOFF and the final DMA status can lag the bus release.
            GLib.timeout_add(900, after_close)

    def after_close():
        poll(None)
        return finish("application-closed")

    watch = Gio.bus_watch_name(Gio.BusType.SESSION, APP, Gio.BusNameWatcherFlags.NONE,
                               appeared, vanished)
    add_signal(GLib.PRIORITY_DEFAULT, signal.SIGTERM, finish, "stopped")
    GLib.timeout_add_seconds(duration, finish, "deadline")
    log("waiting", limitSeconds=duration, boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        unixTime=round(time.time(), 3))
    try:
        loop.run()
    finally:
        Gio.bus_unwatch_name(watch)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--seconds", type=int, default=18300)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 18300:
        parser.error("use a wait between 1 second and 5 hours 5 minutes")
    if Path("/proc/device-tree/model").read_bytes().rstrip(b"\0") != b"Samsung Galaxy S6 (SM-G9209 / zeroflte)":
        parser.error("wrong phone")
    os.umask(0o077)
    with args.log.open("x") as out:
        def log(event, **values):
            if out.tell() >= 256 * 1024:
                return
            print(json.dumps(dict(t=round(time.monotonic(), 3), event=event, **values)),
                  file=out, flush=True)
        observe(log, args.seconds)


if __name__ == "__main__":
    main()
