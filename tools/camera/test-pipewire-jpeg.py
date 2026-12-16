#!/usr/bin/env python3
"""Exercise both real SM-G9209 cameras through PipeWire and camerabin.

Run under the phone's existing graphical session with both cameras idle.
Uses the Snapshot JPEG metadata policy. Each image lives in a private
temporary directory on /run until checked. There is no display or GUI test.
"""
import base64
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gst, GdkPixbuf

sys.path.insert(0, "/opt/g9209-camera/bin")
from receiver_status import counters


def check(value, reason):
    if not value:
        raise RuntimeError(reason)


def photo_gaps(times, trigger, done):
    """Count each inter-frame interval once, including gaps spanning both events."""
    check(times[0] < trigger <= done < times[-1], "unbracketed photo")
    before, during, after = [], [], []
    for a, b in zip(times, times[1:]):
        check(a < b, "non-monotonic viewfinder")
        group = before if b <= trigger else after if a >= done else during
        group.append(b - a)
    check(before and during and after, "missing viewfinder interval")
    return dict(imageDoneMs=round(1000 * (done - trigger)),
                beforeMaxMs=round(1000 * max(before)), photoMaxMs=round(1000 * max(during)),
                afterMaxMs=round(1000 * max(after)), photoGaps=len(during),
                beforeFps=round(len(before) / sum(before), 2),
                afterFps=round(len(after) / sum(after), 2))


def temperature():
    return max(int(p.read_text()) for p in Path("/sys/class/thermal").glob("thermal_zone*/temp")) / 1000


def idle_camera(side):
    for _ in range(25):
        if temperature() < 57:
            break
        time.sleep(1)
    check(temperature() < 65, "phone too warm to start")
    check(subprocess.run(["pgrep", "-x", "snapshot"]).returncode == 1, "Snapshot in use")
    for camera in ("front", "rear"):
        counters(camera, running=False)
    graph = json.loads(subprocess.check_output(["pw-dump", "-N"], timeout=8))
    serials = []
    for obj in graph:
        if not obj["type"].endswith(":Node"):
            continue
        props = obj["info"].get("props", {})
        if props.get("media.class") != "Video/Source":
            continue
        check(obj["info"].get("state") != "running", "video source in use")
        if "i2c-camera-" + side in props.get("node.name", ""):
            serials.append(str(props["object.serial"]))
    check(len(serials) == 1, "cannot identify " + side)
    return serials[0]


def element(name):
    obj = Gst.ElementFactory.make(name)
    check(obj is not None, "missing " + name)
    return obj


def source(serial):
    src = element("pipewiresrc")
    src.set_property("target-object", serial)
    filt = element("capsfilter")
    # Keep the first candidate equal to the negotiated caps. Omitting the
    # interlace mode can make PipeWire reopen the sensor on RECONFIGURE.
    filt.props.caps = Gst.Caps.from_string(
        "video/x-raw,format=RGBA,interlace-mode=progressive,width=1920,height=1080")
    dec = element("decodebin3")
    output = element("identity")
    dec.connect("pad-added", lambda _, pad: pad.link(output.get_static_pad("sink")))
    video = Gst.Bin.new(None)
    for child in (src, filt, dec, output):
        video.add(child)
    check(src.link(filt) and filt.link(dec), "source link failed")
    check(video.add_pad(Gst.GhostPad.new("src", output.get_static_pad("src"))), "missing output")
    wrapper = element("wrappercamerabinsrc")
    wrapper.props.video_source = video
    return wrapper


def capture(side, path):
    model, expected, orient = (("s5k4e6", "rotate-270", "8") if side == "front"
                               else ("s5k2p2", "rotate-90", "6"))
    camera = element("camerabin")
    camera.props.camera_source = source(idle_camera(side))
    camera.props.audio_source = element("fakesrc")
    camera.props.video_filter = element("videoconvert")
    camera.props.image_filter = element("videoconvert")
    sink = element("fakesink")
    sink.set_property("sync", False)
    sink.set_property("async", False)
    sink.set_property("enable-last-sample", False)
    sink.set_property("signal-handoffs", True)
    tags, times = [], []

    def observe(pad, info):
        event = info.get_event()
        if event.type == Gst.EventType.TAG:
            found, tag = event.parse_tag().get_string(Gst.TAG_IMAGE_ORIENTATION)
            if found:
                tags.append(tag)
        return Gst.PadProbeReturn.OK

    sink.get_static_pad("sink").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, observe)
    sink.connect("handoff", lambda *args: times.append(time.monotonic()))
    camera.props.viewfinder_sink = sink
    camera.props.mode = 1
    # Match the two tags used by the private formatter. The orientation
    # must travel from the actual PipeWire source, never from this script.
    meta = Gst.TagList.new_empty()
    meta.add_value(Gst.TagMergeMode.REPLACE, Gst.TAG_DEVICE_MODEL, model)
    meta.add_value(Gst.TagMergeMode.REPLACE, Gst.TAG_APPLICATION_NAME, "org.gnome.Snapshot")
    camera.merge_tags(meta, Gst.TagMergeMode.REPLACE)
    camera.props.location = str(path)
    bus = camera.get_bus()
    session = None
    trigger = done = None
    after_index = None
    peak = temperature()
    start = time.monotonic()
    try:
        check(camera.set_state(Gst.State.PLAYING) != Gst.StateChangeReturn.FAILURE, "camera start")
        while time.monotonic() - start < 12:
            peak = max(peak, temperature())
            check(peak <= 75, "thermal limit")
            msg = bus.timed_pop_filtered(100 * Gst.MSECOND, Gst.MessageType.ERROR | Gst.MessageType.ELEMENT)
            if msg and msg.type == Gst.MessageType.ERROR:
                raise RuntimeError(msg.parse_error())
            if msg and msg.get_structure() and msg.get_structure().get_name() == "image-done":
                check(trigger is not None and done is None, "unexpected image-done")
                done = time.monotonic()
                after_index = len(times)
            if len(times) > 30 and session is None:
                check(tags and tags[-1] == expected, "source orientation")
                session = counters(side, minimum=30)[0]
                trigger = time.monotonic()
                camera.emit("start-capture")
            if done is not None and len(times) >= max(66, after_index + 31):
                check(counters(side, minimum=60)[0] == session, "sensor restarted at capture")
                break
        else:
            raise TimeoutError(f"{side} delivered {len(times)} frames, image-done={done}")
    finally:
        camera.set_state(Gst.State.NULL)
        camera.get_state(2 * Gst.SECOND)
    for _ in range(20):
        try:
            _, frames, discarded = counters(side, running=False, minimum=60)
            break
        except ValueError:
            time.sleep(.1)
    else:
        raise RuntimeError("receiver did not stop cleanly")
    image = GdkPixbuf.Pixbuf.new_from_file(str(path))
    check((image.get_width(), image.get_height()) == (1920, 1080), "JPEG size")
    check(image.get_option("orientation") == orient, "EXIF orientation")
    icc = base64.b64decode(image.get_option("icc-profile") or "", validate=True)
    check(icc == Path("/usr/share/color/icc/colord/sRGB.icc").read_bytes(), "sRGB profile")
    thumb = image.scale_simple(64, 36, GdkPixbuf.InterpType.BILINEAR)
    check(len(set(thumb.get_pixels()[::thumb.get_n_channels()])) > 1, "uniform frame")
    path.unlink()
    print(json.dumps(dict(side=side, size="1920x1080", tag=tags[-1], exif=orient, iccBytes=len(icc),
                          firstMs=round(1000 * (times[0] - start)), frames=frames, discarded=discarded,
                          fps=round((len(times) - 1) / (times[-1] - times[0]), 2),
                          maxMs=round(max(b - a for a, b in zip(times, times[1:])) * 1000),
                          temperature=temperature(), peakC=peak, session=session,
                          **photo_gaps(times, trigger, done))), flush=True)


def main():
    check(b"SM-G9209" in Path("/proc/device-tree/model").read_bytes(), "wrong phone")
    os.umask(0o077)
    os.environ["GST_PLUGIN_PATH_1_0"] = "/opt/g9209-camera/lib/gstreamer-1.0"
    ranks = "g9209jpeg:257"
    if Path("/opt/g9209-camera/lib/gstreamer-1.0/libgstg9209jpegenc.so").is_file():
        ranks += ",g9209jpegenc:257"
    os.environ["GST_PLUGIN_FEATURE_RANK"] = os.environ.get("GST_PLUGIN_FEATURE_RANK", ranks)
    Gst.init(None)
    formatter = Gst.ElementFactory.find("g9209jpeg")
    check(formatter and formatter.get_rank() > Gst.ElementFactory.find("jifmux").get_rank(),
          "missing Snapshot formatter")
    with open("/run/g9209-camera-boot.lock", "a") as lock, TemporaryDirectory(dir="/run") as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for side in ("rear", "front", "rear"):
            capture(side, Path(tmp) / (side + ".jpg"))


if __name__ == "__main__":
    main()
