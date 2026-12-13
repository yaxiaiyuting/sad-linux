/* SPDX-License-Identifier: LGPL-2.1-or-later */
/*
 * A private Snapshot formatter for the two SM-G9209 sRGB streams.
 * Keep the distribution jifmux responsible for EXIF, XMP and orientation.
 * Only insert an APP2 marker in the compressed buffer, before filesink.
 */
#include <gst/gst.h>
#include <string.h>

#define PACKAGE "g9209-srgb"
#ifndef G9209_SRGB_PATH
#define G9209_SRGB_PATH "/usr/share/color/icc/colord/sRGB.icc"
#endif
#define PROFILE_SHA256 "45c0bf5b473acc3c4400ebca0a54ce272262ced8cd6f3fe917fb3b07c47098a1"
#define APP2_BYTES 18

/* Single-scan JPEG from jpegenc. Preserve the leading EXIF/APP markers.
 * Decline malformed, pre-tagged or incomplete images without modifying them.
 */
static gsize icc_offset(const guint8 *p, gsize size)
{
    gsize pos = 2, insert = 2;
    gboolean leading = TRUE;

    if (size < 8 || p[0] != 0xff || p[1] != 0xd8 ||
        p[size - 2] != 0xff || p[size - 1] != 0xd9)
        return 0;
    while (pos < size - 2) {
        guint type, len;

        if (p[pos++] != 0xff)
            return 0;
        while (pos < size && p[pos] == 0xff)
            pos++;
        if (size - pos < 3)
            return 0;
        type = p[pos++];
        if (!type || type == 1 || (type >= 0xd0 && type <= 0xd9))
            return 0;
        len = ((guint)p[pos] << 8) | p[pos + 1];
        if (len < 2 || len > size - 2 - pos)
            return 0;
        if (type == 0xe2 && len >= 14 && !memcmp(p + pos + 2, "ICC_PROFILE", 12))
            return 0;
        if (type == 0xda)
            return len >= 6 && pos + len < size - 2 ? insert : 0;
        pos += len;
        if (type < 0xe0 || type > 0xef)
            leading = FALSE;
        if (leading)
            insert = pos;
    }
    return 0;
}

static GBytes *srgb_marker(void)
{
    g_autofree gchar *data = NULL;
    g_autofree gchar *hash = NULL;
    gsize size;
    guint8 *marker;

    if (!g_file_get_contents(G9209_SRGB_PATH, &data, &size, NULL) ||
        size < 128 || size > 65535 - (APP2_BYTES - 2))
        return NULL;
    hash = g_compute_checksum_for_data(G_CHECKSUM_SHA256, (const guchar *)data, size);
    if (strcmp(hash, PROFILE_SHA256))
        return NULL;
    marker = g_malloc(size + APP2_BYTES);
    marker[0] = 0xff;
    marker[1] = 0xe2;
    marker[2] = (size + APP2_BYTES - 2) >> 8;
    marker[3] = (size + APP2_BYTES - 2) & 0xff;
    memcpy(marker + 4, "ICC_PROFILE", 12);
    marker[16] = marker[17] = 1;
    memcpy(marker + APP2_BYTES, data, size);
    return g_bytes_new_take(marker, APP2_BYTES + size);
}

static gboolean is_snapshot(const GstTagList *tags)
{
    const gchar *app, *model, *rotation;

    if (!tags ||
        !gst_tag_list_peek_string_index(tags, GST_TAG_APPLICATION_NAME, 0, &app) ||
        strcmp(app, "org.gnome.Snapshot") ||
        !gst_tag_list_peek_string_index(tags, GST_TAG_DEVICE_MODEL, 0, &model) ||
        !gst_tag_list_peek_string_index(tags, GST_TAG_IMAGE_ORIENTATION, 0, &rotation))
        return FALSE;
    if (!strcmp(rotation, "rotate-270"))
        return !strcmp(model, "内置前摄像头") || !strcmp(model, "s5k4e6") ||
               !strcmp(model, "Built-in Front Camera");
    if (!strcmp(rotation, "rotate-90"))
        return !strcmp(model, "内置后摄像头") || !strcmp(model, "s5k2p2") ||
               !strcmp(model, "Built-in Back Camera");
    return FALSE;
}

static GstPadProbeReturn tag_jpeg(GstPad *pad, GstPadProbeInfo *info, gpointer user)
{
    GstBuffer *in = GST_PAD_PROBE_INFO_BUFFER(info);
    GstMapInfo map;
    GBytes *marker = user;
    GstElement *mux = GST_ELEMENT(GST_OBJECT_PARENT(pad));
    gsize size, pos;
    const guint8 *data;
    GstBuffer *out = NULL;

    if (!mux || !in || !is_snapshot(gst_tag_setter_get_tag_list(GST_TAG_SETTER(mux))) ||
        !gst_buffer_map(in, &map, GST_MAP_READ))
        return GST_PAD_PROBE_OK;
    pos = icc_offset(map.data, map.size);
    data = g_bytes_get_data(marker, &size);
    if (pos && map.size <= G_MAXSIZE - size) {
        out = gst_buffer_new_allocate(NULL, map.size + size, NULL);
        if (out &&
            (!gst_buffer_copy_into(out, in, GST_BUFFER_COPY_METADATA, 0, -1) ||
             gst_buffer_fill(out, 0, map.data, pos) != pos ||
             gst_buffer_fill(out, pos, data, size) != size ||
             gst_buffer_fill(out, pos + size, map.data + pos, map.size - pos) != map.size - pos))
            gst_clear_buffer(&out);
    }
    gst_buffer_unmap(in, &map);
    if (out) {
        GST_PAD_PROBE_INFO_DATA(info) = out;
        gst_buffer_unref(in);
    }
    return GST_PAD_PROBE_OK;
}

typedef struct { GstBin parent; } G9209Jpeg;
typedef struct { GstBinClass parent; } G9209JpegClass;
G_DEFINE_TYPE(G9209Jpeg, g9209_jpeg, GST_TYPE_BIN)

static GstStaticPadTemplate sink_template = GST_STATIC_PAD_TEMPLATE(
    "sink", GST_PAD_SINK, GST_PAD_ALWAYS, GST_STATIC_CAPS("image/jpeg"));
static GstStaticPadTemplate src_template = GST_STATIC_PAD_TEMPLATE(
    "src", GST_PAD_SRC, GST_PAD_ALWAYS, GST_STATIC_CAPS("image/jpeg"));

static void g9209_jpeg_class_init(G9209JpegClass *klass)
{
    GstElementClass *element = GST_ELEMENT_CLASS(klass);
    gst_element_class_set_static_metadata(element, "SM-G9209 Snapshot JPEG formatter",
        "Video/Formatter", "Tag SM-G9209 JPEG pictures with sRGB", "SM-G9209 port");
    gst_element_class_add_static_pad_template(element, &sink_template);
    gst_element_class_add_static_pad_template(element, &src_template);
}

static void g9209_jpeg_init(G9209Jpeg *self)
{
    GstElement *mux = gst_element_factory_make("jifmux", NULL);
    GstPad *sink, *src;
    GBytes *marker;

    if (!mux || !gst_bin_add(GST_BIN(self), mux)) {
        if (mux)
            gst_object_unref(mux);
        return;
    }
    /* The same formatter survives a switch. Replace the previous sensor tags. */
    gst_tag_setter_set_tag_merge_mode(GST_TAG_SETTER(mux), GST_TAG_MERGE_REPLACE);
    sink = gst_element_get_static_pad(mux, "sink");
    src = gst_element_get_static_pad(mux, "src");
    marker = srgb_marker();
    if (marker)
        gst_pad_add_probe(src, GST_PAD_PROBE_TYPE_BUFFER, tag_jpeg, marker,
                          (GDestroyNotify)g_bytes_unref);
    gst_element_add_pad(GST_ELEMENT(self), gst_ghost_pad_new("sink", sink));
    gst_element_add_pad(GST_ELEMENT(self), gst_ghost_pad_new("src", src));
    gst_object_unref(sink);
    gst_object_unref(src);
}

static gboolean register_plugin(GstPlugin *plugin)
{
    /* Only the private launcher raises this rank. */
    return gst_element_register(plugin, "g9209jpeg", GST_RANK_NONE, g9209_jpeg_get_type());
}

GST_PLUGIN_DEFINE(GST_VERSION_MAJOR, GST_VERSION_MINOR, g9209jpeg,
    "SM-G9209 camera", register_plugin, "1.0", "LGPL", PACKAGE, "local")
