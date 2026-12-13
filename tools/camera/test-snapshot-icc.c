/* SPDX-License-Identifier: LGPL-2.1-or-later */
/* Build only on the test host. No camera, display or saved photograph. */
#include <assert.h>
#include "g9209jpeg.c"

int main(int argc, char **argv)
{
    static const guint8 fixture[] = {
        0xff, 0xd8, 0xff, 0xe1, 0, 4, 1, 2,
        0xff, 0xdb, 0, 3, 0,
        0xff, 0xda, 0, 8, 1, 1, 0, 0, 63, 0, 7, 0xff, 0xd9
    };
    guint8 image[sizeof(fixture)];
    GstPadProbeInfo info = { .type = GST_PAD_PROBE_TYPE_BUFFER };
    GstMapInfo map;
    GstBuffer *buf;
    GstElement *mux;
    GstPad *src;
    GBytes *marker;
    gsize size;
    const guint8 *data;

    gst_init(&argc, &argv);
    marker = srgb_marker();
    assert(marker);
    data = g_bytes_get_data(marker, &size);
    assert(size == APP2_BYTES + 16508 && data[0] == 0xff && data[1] == 0xe2);
    assert(icc_offset(fixture, sizeof(fixture)) == 8);
    for (gsize n = 0; n < sizeof(fixture); n++)
        assert(!icc_offset(fixture, n));
    memcpy(image, fixture, sizeof(image));
    image[4] = 0xff;
    assert(!icc_offset(image, sizeof(image)));
    image[4] = 0;
    image[5] = 1;
    assert(!icc_offset(image, sizeof(image)));

    mux = gst_element_factory_make("jifmux", NULL);
    assert(mux);
    src = gst_element_get_static_pad(mux, "src");
    buf = gst_buffer_new_allocate(NULL, sizeof(fixture), NULL);
    gst_buffer_fill(buf, 0, fixture, sizeof(fixture));
    GST_BUFFER_PTS(buf) = 1234;
    info.data = buf;
    gst_tag_setter_add_tags(GST_TAG_SETTER(mux), GST_TAG_MERGE_REPLACE,
                            GST_TAG_APPLICATION_NAME, "org.gnome.Snapshot",
                            GST_TAG_DEVICE_MODEL, "unknown",
                            GST_TAG_IMAGE_ORIENTATION, "rotate-90", NULL);
    tag_jpeg(src, &info, marker);
    assert(info.data == buf);
    gst_tag_setter_add_tags(GST_TAG_SETTER(mux), GST_TAG_MERGE_REPLACE,
                            GST_TAG_DEVICE_MODEL, "内置前摄像头", NULL);
    tag_jpeg(src, &info, marker);
    assert(info.data == buf);
    gst_tag_setter_add_tags(GST_TAG_SETTER(mux), GST_TAG_MERGE_REPLACE,
                            GST_TAG_DEVICE_MODEL, "内置后摄像头", NULL);
    tag_jpeg(src, &info, marker);
    buf = info.data;
    assert(GST_BUFFER_PTS(buf) == 1234);
    assert(gst_buffer_map(buf, &map, GST_MAP_READ));
    assert(map.size == size + sizeof(fixture));
    assert(!memcmp(map.data, fixture, 8));
    assert(!memcmp(map.data + 8, data, size));
    assert(!memcmp(map.data + 8 + size, fixture + 8, sizeof(fixture) - 8));
    assert(!icc_offset(map.data, map.size));
    gst_buffer_unmap(buf, &map);
    tag_jpeg(src, &info, marker);
    assert(info.data == buf);
    gst_buffer_unref(buf);
    gst_object_unref(src);
    gst_object_unref(mux);
    g_bytes_unref(marker);
    gst_deinit();
    g_print("Snapshot ICC marker: truncation, bounds, identity, duplicate, original bytes and PTS passed\n");
    return 0;
}
