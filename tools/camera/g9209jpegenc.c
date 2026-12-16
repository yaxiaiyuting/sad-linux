/* SPDX-License-Identifier: LGPL-2.1-or-later */
/*
 * Private SM-G9209 JPEG encoder wrapper for GNOME Snapshot (camerabin).
 *
 * Stock jpegenc advertises 18 video formats including RGBx (not RGBA), so
 * pipewiresrc's 1920x1080 RGBA stream forces:
 *   1. Expensive multi-format caps expansion across camerabin's cascaded
 *      videoconvert/videoscale elements on the pipewiresrc streaming thread
 *      during start-capture (~180-340 ms viewfinder freeze).
 *   2. An 8.3 MB software RGBA -> I420 conversion in videoconvert before
 *      libjpeg-turbo encodes the frame.
 *
 * This wrapper:
 *   - Accepts {RGBA, RGBx, I420} directly and relabels RGBA -> RGBx zero-copy
 *     (updating GstVideoMeta.format on a writable GstBuffer header without
 *     touching pixel memory or the tee'd viewfinder buffer).
 *   - When instantiated inside camerabin's image-encodebin with no forced
 *     profile resize/reformat, fast-paths CAPS/ACCEPT_CAPS queries on upstream
 *     videoconvert/videoscale pads for {RGBA, RGBx, I420} so they stay in
 *     zero-copy passthrough without blowing up 100+ formats per query.
 *     Non-matching formats (e.g. NV12/YUY2) fall through untouched.
 *
 * Default registry rank is GST_RANK_NONE; only snapshot-wayland enables it
 * via GST_PLUGIN_FEATURE_RANK.
 */
#include <gst/gst.h>
#include <gst/video/video.h>
#include <string.h>

#define PACKAGE "g9209-jpegenc"
#define MAX_FAST_PROBES 12

typedef struct {
    GstPad *pad;
    gulong id;
} FastProbe;

typedef struct {
    GstBin parent;
    GstElement *enc;
    gint relabel_rgba;
    FastProbe probes[MAX_FAST_PROBES];
    guint n_probes;
} G9209JpegEnc;

typedef struct {
    GstBinClass parent;
} G9209JpegEncClass;

G_DEFINE_TYPE(G9209JpegEnc, g9209_jpeg_enc, GST_TYPE_BIN)

static GstStaticPadTemplate sink_tmpl = GST_STATIC_PAD_TEMPLATE(
    "sink", GST_PAD_SINK, GST_PAD_ALWAYS,
    GST_STATIC_CAPS("video/x-raw, format=(string){ RGBA, RGBx, I420 }"));

static GstStaticPadTemplate src_tmpl = GST_STATIC_PAD_TEMPLATE(
    "src", GST_PAD_SRC, GST_PAD_ALWAYS,
    GST_STATIC_CAPS("image/jpeg"));

static gboolean is_factory(GstElement *e, const gchar *name)
{
    GstElementFactory *f = e ? gst_element_get_factory(e) : NULL;
    return f && strcmp(gst_plugin_feature_get_name(GST_PLUGIN_FEATURE(f)), name) == 0;
}

static gboolean vf_is_direct_format(G9209JpegEnc *self)
{
    GstObject *encbin = gst_object_get_parent(GST_OBJECT(self));
    if (!encbin)
        return FALSE;
    GstObject *cam = gst_object_get_parent(encbin);
    gst_object_unref(encbin);
    if (!cam)
        return FALSE;

    gboolean ok = FALSE;
    GstElement *camsrc = NULL;
    if (GST_IS_ELEMENT(cam) &&
        g_object_class_find_property(G_OBJECT_GET_CLASS(cam), "camera-source")) {
        g_object_get(cam, "camera-source", &camsrc, NULL);
    }
    if (camsrc) {
        GstPad *vfsrc = gst_element_get_static_pad(camsrc, "vfsrc");
        if (vfsrc) {
            GstCaps *cur = gst_pad_get_current_caps(vfsrc);
            if (cur) {
                GstCaps *supported = gst_static_pad_template_get_caps(&sink_tmpl);
                ok = gst_caps_can_intersect(cur, supported);
                gst_caps_unref(supported);
                gst_caps_unref(cur);
            }
            gst_object_unref(vfsrc);
        }
        gst_object_unref(camsrc);
    }
    gst_object_unref(cam);
    return ok;
}

static GstPadProbeReturn on_fast_caps_query(GstPad *pad, GstPadProbeInfo *info, gpointer user)
{
    (void)pad;
    G9209JpegEnc *self = (G9209JpegEnc *)user;
    GstQuery *q = GST_PAD_PROBE_INFO_QUERY(info);
    if (!q || !gst_query_is_writable(q))
        return GST_PAD_PROBE_OK;

    if (GST_QUERY_TYPE(q) == GST_QUERY_CAPS) {
        GstCaps *filter = NULL;
        gst_query_parse_caps(q, &filter);
        GstCaps *supported = gst_static_pad_template_get_caps(&sink_tmpl);
        if (filter) {
            GstCaps *res = gst_caps_intersect_full(filter, supported, GST_CAPS_INTERSECT_FIRST);
            gst_caps_unref(supported);
            if (!gst_caps_is_empty(res)) {
                gst_query_set_caps_result(q, res);
                gst_caps_unref(res);
                return GST_PAD_PROBE_HANDLED;
            }
            gst_caps_unref(res);
            return GST_PAD_PROBE_OK;
        }
        if (vf_is_direct_format(self)) {
            gst_query_set_caps_result(q, supported);
            gst_caps_unref(supported);
            return GST_PAD_PROBE_HANDLED;
        }
        gst_caps_unref(supported);
        return GST_PAD_PROBE_OK;
    }

    if (GST_QUERY_TYPE(q) == GST_QUERY_ACCEPT_CAPS) {
        GstCaps *caps = NULL;
        gst_query_parse_accept_caps(q, &caps);
        if (caps) {
            GstCaps *supported = gst_static_pad_template_get_caps(&sink_tmpl);
            gboolean ok = gst_caps_can_intersect(caps, supported);
            gst_caps_unref(supported);
            if (ok) {
                gst_query_set_accept_caps_result(q, TRUE);
                return GST_PAD_PROBE_HANDLED;
            }
        }
        return GST_PAD_PROBE_OK;
    }

    return GST_PAD_PROBE_OK;
}

static void add_fast_probe(G9209JpegEnc *self, GstPad *pad)
{
    if (!pad)
        return;

    GST_OBJECT_LOCK(self);
    if (self->n_probes >= MAX_FAST_PROBES) {
        GST_OBJECT_UNLOCK(self);
        return;
    }
    for (guint i = 0; i < self->n_probes; i++) {
        if (self->probes[i].pad == pad) {
            GST_OBJECT_UNLOCK(self);
            return;
        }
    }
    GST_OBJECT_UNLOCK(self);

    gulong id = gst_pad_add_probe(pad, GST_PAD_PROBE_TYPE_QUERY_DOWNSTREAM,
                                  on_fast_caps_query, self, NULL);
    if (!id)
        return;

    GST_OBJECT_LOCK(self);
    if (self->n_probes < MAX_FAST_PROBES) {
        self->probes[self->n_probes].pad = gst_object_ref(pad);
        self->probes[self->n_probes].id = id;
        self->n_probes++;
        id = 0;
    }
    GST_OBJECT_UNLOCK(self);

    if (id)
        gst_pad_remove_probe(pad, id);
}

static void clear_fast_probes(G9209JpegEnc *self)
{
    FastProbe local[MAX_FAST_PROBES];
    guint n = 0;

    GST_OBJECT_LOCK(self);
    n = self->n_probes;
    if (n > 0) {
        memcpy(local, self->probes, n * sizeof(FastProbe));
        self->n_probes = 0;
    }
    GST_OBJECT_UNLOCK(self);

    for (guint i = 0; i < n; i++) {
        gst_pad_remove_probe(local[i].pad, local[i].id);
        gst_object_unref(local[i].pad);
    }
}

static gboolean bin_only_passthrough_converters(GstBin *bin)
{
    gboolean found_conv = FALSE;
    gboolean safe = TRUE;
    GstIterator *it = gst_bin_iterate_elements(bin);
    GValue item = G_VALUE_INIT;

    while (gst_iterator_next(it, &item) == GST_ITERATOR_OK) {
        GstElement *child = g_value_get_object(&item);
        if (is_factory(child, "videoconvert") || is_factory(child, "videoscale")) {
            found_conv = TRUE;
        } else if (!is_factory(child, "queue") && !is_factory(child, "identity")) {
            safe = FALSE;
        }
        g_value_unset(&item);
    }
    g_value_unset(&item);
    gst_iterator_free(it);
    return found_conv && safe;
}

static void probe_converter_bin(G9209JpegEnc *self, GstElement *elem)
{
    if (!elem)
        return;

    if (is_factory(elem, "videoconvert") || is_factory(elem, "videoscale")) {
        GstPad *sp = gst_element_get_static_pad(elem, "sink");
        if (sp) {
            add_fast_probe(self, sp);
            gst_object_unref(sp);
        }
        return;
    }

    if (GST_IS_BIN(elem) && bin_only_passthrough_converters(GST_BIN(elem))) {
        GstIterator *it = gst_bin_iterate_elements(GST_BIN(elem));
        GValue item = G_VALUE_INIT;
        while (gst_iterator_next(it, &item) == GST_ITERATOR_OK) {
            GstElement *child = g_value_get_object(&item);
            if (is_factory(child, "videoconvert") || is_factory(child, "videoscale")) {
                GstPad *sp = gst_element_get_static_pad(child, "sink");
                if (sp) {
                    add_fast_probe(self, sp);
                    gst_object_unref(sp);
                }
            }
            g_value_unset(&item);
        }
        g_value_unset(&item);
        gst_iterator_free(it);

        GstIterator *pit = gst_element_iterate_sink_pads(elem);
        GValue pitem = G_VALUE_INIT;
        while (gst_iterator_next(pit, &pitem) == GST_ITERATOR_OK) {
            GstPad *sp = g_value_get_object(&pitem);
            add_fast_probe(self, sp);
            g_value_unset(&pitem);
        }
        g_value_unset(&pitem);
        gst_iterator_free(pit);
    }
}

static void attach_camerabin_fast_probes(G9209JpegEnc *self)
{
    clear_fast_probes(self);

    GstObject *enc_obj = gst_object_get_parent(GST_OBJECT(self));
    if (!enc_obj || !GST_IS_BIN(enc_obj) || !is_factory(GST_ELEMENT(enc_obj), "encodebin")) {
        gst_clear_object(&enc_obj);
        return;
    }
    GstBin *encbin = GST_BIN(enc_obj);

    GstObject *cam_obj = gst_object_get_parent(enc_obj);
    if (!cam_obj || !GST_IS_ELEMENT(cam_obj) || !is_factory(GST_ELEMENT(cam_obj), "camerabin")) {
        gst_clear_object(&cam_obj);
        gst_object_unref(enc_obj);
        return;
    }

    /* Bail out if encodebin has a profile caps restriction (forced resize/reformat). */
    gboolean restricted = FALSE;
    GstIterator *it = gst_bin_iterate_elements(encbin);
    GValue item = G_VALUE_INIT;
    while (gst_iterator_next(it, &item) == GST_ITERATOR_OK) {
        GstElement *child = g_value_get_object(&item);
        if (is_factory(child, "capsfilter")) {
            GstCaps *c = NULL;
            g_object_get(child, "caps", &c, NULL);
            if (c && !gst_caps_is_any(c) && gst_caps_get_size(c) > 0) {
                const GstStructure *st = gst_caps_get_structure(c, 0);
                if (st && (gst_structure_has_field(st, "width") ||
                           gst_structure_has_field(st, "height") ||
                           gst_structure_has_field(st, "format"))) {
                    restricted = TRUE;
                }
            }
            gst_clear_caps(&c);
        }
        g_value_unset(&item);
    }
    g_value_unset(&item);
    gst_iterator_free(it);

    if (!restricted) {
        it = gst_bin_iterate_elements(encbin);
        while (gst_iterator_next(it, &item) == GST_ITERATOR_OK) {
            GstElement *child = g_value_get_object(&item);
            if (is_factory(child, "videoconvert") || is_factory(child, "videoscale")) {
                GstPad *sp = gst_element_get_static_pad(child, "sink");
                if (sp) {
                    add_fast_probe(self, sp);
                    gst_object_unref(sp);
                }
            }
            g_value_unset(&item);
        }
        g_value_unset(&item);
        gst_iterator_free(it);

        GstIterator *pit = gst_element_iterate_sink_pads(GST_ELEMENT(encbin));
        GValue pitem = G_VALUE_INIT;
        while (gst_iterator_next(pit, &pitem) == GST_ITERATOR_OK) {
            GstPad *sp = g_value_get_object(&pitem);
            add_fast_probe(self, sp);
            g_value_unset(&pitem);
        }
        g_value_unset(&pitem);
        gst_iterator_free(pit);

        if (g_object_class_find_property(G_OBJECT_GET_CLASS(cam_obj), "image-filter")) {
            GstElement *imf = NULL;
            g_object_get(cam_obj, "image-filter", &imf, NULL);
            probe_converter_bin(self, imf);
            gst_clear_object(&imf);
        }
    }

    gst_object_unref(cam_obj);
    gst_object_unref(enc_obj);
}

static GstPadProbeReturn on_sink_event(GstPad *pad, GstPadProbeInfo *info, gpointer user)
{
    (void)pad;
    G9209JpegEnc *self = (G9209JpegEnc *)user;
    GstEvent *ev = GST_PAD_PROBE_INFO_EVENT(info);

    if (!ev || GST_EVENT_TYPE(ev) != GST_EVENT_CAPS)
        return GST_PAD_PROBE_OK;

    GstCaps *caps = NULL;
    gst_event_parse_caps(ev, &caps);
    if (!caps || gst_caps_get_size(caps) == 0)
        return GST_PAD_PROBE_OK;

    const GstStructure *st = gst_caps_get_structure(caps, 0);
    const gchar *fmt = gst_structure_get_string(st, "format");
    if (fmt && strcmp(fmt, "RGBA") == 0) {
        GstCaps *rewritten = gst_caps_copy(caps);
        gst_structure_set(gst_caps_get_structure(rewritten, 0),
                          "format", G_TYPE_STRING, "RGBx", NULL);
        g_atomic_int_set(&self->relabel_rgba, 1);
        GST_PAD_PROBE_INFO_DATA(info) = gst_event_new_caps(rewritten);
        gst_caps_unref(rewritten);
        gst_event_unref(ev);
    } else {
        g_atomic_int_set(&self->relabel_rgba, 0);
    }
    return GST_PAD_PROBE_OK;
}

static GstPadProbeReturn on_sink_query(GstPad *pad, GstPadProbeInfo *info, gpointer user)
{
    (void)pad;
    (void)user;
    GstQuery *q = GST_PAD_PROBE_INFO_QUERY(info);
    if (!q || !gst_query_is_writable(q))
        return GST_PAD_PROBE_OK;

    if (GST_QUERY_TYPE(q) == GST_QUERY_CAPS) {
        GstCaps *filter = NULL;
        gst_query_parse_caps(q, &filter);
        GstCaps *supported = gst_static_pad_template_get_caps(&sink_tmpl);
        GstCaps *res = filter
            ? gst_caps_intersect_full(filter, supported, GST_CAPS_INTERSECT_FIRST)
            : gst_caps_ref(supported);
        gst_caps_unref(supported);
        gst_query_set_caps_result(q, res);
        gst_caps_unref(res);
        return GST_PAD_PROBE_HANDLED;
    }

    if (GST_QUERY_TYPE(q) == GST_QUERY_ACCEPT_CAPS) {
        GstCaps *caps = NULL;
        gst_query_parse_accept_caps(q, &caps);
        GstCaps *supported = gst_static_pad_template_get_caps(&sink_tmpl);
        gboolean ok = caps && gst_caps_can_intersect(caps, supported);
        gst_caps_unref(supported);
        gst_query_set_accept_caps_result(q, ok);
        return GST_PAD_PROBE_HANDLED;
    }

    return GST_PAD_PROBE_OK;
}

static GstPadProbeReturn on_sink_buffer(GstPad *pad, GstPadProbeInfo *info, gpointer user)
{
    (void)pad;
    G9209JpegEnc *self = (G9209JpegEnc *)user;
    if (!g_atomic_int_get(&self->relabel_rgba))
        return GST_PAD_PROBE_OK;

    GstBuffer *buf = GST_PAD_PROBE_INFO_BUFFER(info);
    if (!buf)
        return GST_PAD_PROBE_OK;

    GstVideoMeta *vmeta = gst_buffer_get_video_meta(buf);
    if (vmeta && vmeta->format == GST_VIDEO_FORMAT_RGBA) {
        buf = gst_buffer_make_writable(buf);
        vmeta = gst_buffer_get_video_meta(buf);
        if (vmeta)
            vmeta->format = GST_VIDEO_FORMAT_RGBx;
        GST_PAD_PROBE_INFO_DATA(info) = buf;
    }
    return GST_PAD_PROBE_OK;
}

static GstStateChangeReturn g9209_jpeg_enc_change_state(GstElement *element,
                                                        GstStateChange transition)
{
    G9209JpegEnc *self = (G9209JpegEnc *)element;
    if (transition == GST_STATE_CHANGE_READY_TO_PAUSED)
        attach_camerabin_fast_probes(self);

    GstStateChangeReturn ret =
        GST_ELEMENT_CLASS(g9209_jpeg_enc_parent_class)->change_state(element, transition);

    if (transition == GST_STATE_CHANGE_PAUSED_TO_READY)
        clear_fast_probes(self);
    return ret;
}

static void g9209_jpeg_enc_dispose(GObject *obj)
{
    clear_fast_probes((G9209JpegEnc *)obj);
    G_OBJECT_CLASS(g9209_jpeg_enc_parent_class)->dispose(obj);
}

static void g9209_jpeg_enc_class_init(G9209JpegEncClass *klass)
{
    GObjectClass *oc = G_OBJECT_CLASS(klass);
    GstElementClass *ec = GST_ELEMENT_CLASS(klass);
    oc->dispose = g9209_jpeg_enc_dispose;
    ec->change_state = g9209_jpeg_enc_change_state;
    gst_element_class_set_static_metadata(ec,
        "SM-G9209 zero-copy RGBA JPEG encoder",
        "Codec/Encoder/Image",
        "Accept RGBA directly without videoconvert and fast-path camerabin caps queries",
        "SM-G9209 port");
    gst_element_class_add_static_pad_template(ec, &sink_tmpl);
    gst_element_class_add_static_pad_template(ec, &src_tmpl);
}

static void g9209_jpeg_enc_init(G9209JpegEnc *self)
{
    GstElement *enc = gst_element_factory_make("jpegenc", NULL);
    GstPad *sink, *src, *gsink, *gsrc;

    if (!enc || !gst_bin_add(GST_BIN(self), enc)) {
        if (enc)
            gst_object_unref(enc);
        return;
    }
    self->enc = enc;
    g_atomic_int_set(&self->relabel_rgba, 0);
    self->n_probes = 0;

    sink = gst_element_get_static_pad(enc, "sink");
    src = gst_element_get_static_pad(enc, "src");
    gsink = gst_ghost_pad_new("sink", sink);
    gsrc = gst_ghost_pad_new("src", src);

    gst_pad_add_probe(gsink, GST_PAD_PROBE_TYPE_QUERY_DOWNSTREAM, on_sink_query, self, NULL);
    gst_pad_add_probe(sink, GST_PAD_PROBE_TYPE_EVENT_DOWNSTREAM, on_sink_event, self, NULL);
    gst_pad_add_probe(sink, GST_PAD_PROBE_TYPE_BUFFER, on_sink_buffer, self, NULL);

    gst_element_add_pad(GST_ELEMENT(self), gsink);
    gst_element_add_pad(GST_ELEMENT(self), gsrc);
    gst_object_unref(sink);
    gst_object_unref(src);
}

static gboolean register_plugin(GstPlugin *plugin)
{
    /* Only the private Snapshot launcher raises this rank. */
    return gst_element_register(plugin, "g9209jpegenc", GST_RANK_NONE, g9209_jpeg_enc_get_type());
}

GST_PLUGIN_DEFINE(GST_VERSION_MAJOR, GST_VERSION_MINOR, g9209jpegenc,
    "SM-G9209 camera fast JPEG encoder", register_plugin, "1.0", "LGPL", PACKAGE, "local")
