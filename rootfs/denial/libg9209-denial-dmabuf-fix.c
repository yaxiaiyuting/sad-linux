// SPDX-License-Identifier: MIT
/*
 * libg9209-denial-dmabuf-fix.c (v2.3)
 *
 * Workaround for GTK 4.18 (Debian 13 libgtk-4 4.18.6) on Denial 0.7.3:
 * Denial 0.7.3 advertises zwp_linux_dmabuf_v1 v6, where `main_device` is
 * deprecated-since="6" and omitted in favor of `tranche_target_device`.
 * GTK 4.18 expects `main_device` before `tranche_done`, so binding v6 causes
 * SIGSEGV at addr=0x8 inside gtk_init_check().
 *
 * v2.3:
 *   0. Resolves real libwayland-client symbols via RTLD_NEXT with automatic
 *      dlopen("libwayland-client.so.0", RTLD_LAZY | RTLD_NOLOAD) fallback so
 *      apps that dlopen libwayland-client with RTLD_LOCAL (notably Rust GPUI /
 *      Mesa Vulkan WSI in `denial-settings` & `denial-polkit-agent`) never get
 *      NULL from dlsym(RTLD_NEXT, ...).
 *   1. Strictly gates interception to GTK 4.14+ processes (checks for exported
 *      `gdk_dmabuf_texture_builder_new` symbol), so non-GTK4 Wayland apps pass
 *      straight through untouched.
 *   2. Clamps zwp_linux_dmabuf_v1 in wl_registry.global from >=6 to 5 and
 *      synthesizes `main_device` before `tranche_target_device` for GTK4.
 *   3. Tracks wrapped proxies cleanly for wl_proxy_get_user_data / destroy.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

struct wl_proxy;
struct wl_registry;
struct wl_array;
struct zwp_linux_dmabuf_feedback_v1;

struct wl_registry_listener {
	void (*global)(void *data, struct wl_registry *reg,
		       uint32_t name, const char *interface, uint32_t version);
	void (*global_remove)(void *data, struct wl_registry *reg, uint32_t name);
};

struct dmabuf_feedback_listener {
	void (*done)(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb);
	void (*format_table)(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
			     int32_t fd, uint32_t size);
	void (*main_device)(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
			    struct wl_array *device);
	void (*tranche_done)(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb);
	void (*tranche_target_device)(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
				      struct wl_array *device);
	void (*tranche_formats)(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
				struct wl_array *indices);
	void (*tranche_flags)(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
			      uint32_t flags);
};

typedef int (*add_listener_fn)(struct wl_proxy *proxy, void (**impl)(void), void *data);
typedef const char *(*get_class_fn)(struct wl_proxy *proxy);
typedef void *(*get_user_data_fn)(struct wl_proxy *proxy);
typedef void (*destroy_fn)(struct wl_proxy *proxy);

struct wrap_entry {
	struct wl_proxy *proxy;
	void *orig_data;
	void *ctx;
};

#define MAX_WRAPPED 128
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static struct wrap_entry g_wrapped[MAX_WRAPPED];

static void record_wrapped(struct wl_proxy *proxy, void *orig_data, void *ctx)
{
	pthread_mutex_lock(&g_lock);
	for (int i = 0; i < MAX_WRAPPED; i++) {
		if (g_wrapped[i].proxy == proxy || g_wrapped[i].proxy == NULL) {
			g_wrapped[i].proxy = proxy;
			g_wrapped[i].orig_data = orig_data;
			g_wrapped[i].ctx = ctx;
			break;
		}
	}
	pthread_mutex_unlock(&g_lock);
}

static int lookup_orig_data(struct wl_proxy *proxy, void **out)
{
	int found = 0;

	pthread_mutex_lock(&g_lock);
	for (int i = 0; i < MAX_WRAPPED; i++) {
		if (g_wrapped[i].proxy == proxy) {
			*out = g_wrapped[i].orig_data;
			found = 1;
			break;
		}
	}
	pthread_mutex_unlock(&g_lock);
	return found;
}

static void *remove_wrapped(struct wl_proxy *proxy)
{
	void *ctx = NULL;

	pthread_mutex_lock(&g_lock);
	for (int i = 0; i < MAX_WRAPPED; i++) {
		if (g_wrapped[i].proxy == proxy) {
			ctx = g_wrapped[i].ctx;
			g_wrapped[i].proxy = NULL;
			g_wrapped[i].orig_data = NULL;
			g_wrapped[i].ctx = NULL;
			break;
		}
	}
	pthread_mutex_unlock(&g_lock);
	return ctx;
}

struct reg_wrap_ctx {
	const struct wl_registry_listener *orig;
	void *orig_data;
};

struct fb_wrap_ctx {
	const struct dmabuf_feedback_listener *orig;
	void *orig_data;
	int seen_main_device;
};

static void wrapped_global(void *data, struct wl_registry *reg,
			   uint32_t name, const char *interface, uint32_t version)
{
	struct reg_wrap_ctx *ctx = (struct reg_wrap_ctx *)data;

	if (interface && strcmp(interface, "zwp_linux_dmabuf_v1") == 0 && version > 5)
		version = 5;
	if (ctx->orig && ctx->orig->global)
		ctx->orig->global(ctx->orig_data, reg, name, interface, version);
}

static void wrapped_global_remove(void *data, struct wl_registry *reg, uint32_t name)
{
	struct reg_wrap_ctx *ctx = (struct reg_wrap_ctx *)data;

	if (ctx->orig && ctx->orig->global_remove)
		ctx->orig->global_remove(ctx->orig_data, reg, name);
}

static const struct wl_registry_listener g_reg_listener = {
	.global = wrapped_global,
	.global_remove = wrapped_global_remove,
};

static void fb_done(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb)
{
	struct fb_wrap_ctx *ctx = (struct fb_wrap_ctx *)data;

	ctx->seen_main_device = 0;
	if (ctx->orig && ctx->orig->done)
		ctx->orig->done(ctx->orig_data, fb);
}

static void fb_format_table(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
			    int32_t fd, uint32_t size)
{
	struct fb_wrap_ctx *ctx = (struct fb_wrap_ctx *)data;

	if (ctx->orig && ctx->orig->format_table)
		ctx->orig->format_table(ctx->orig_data, fb, fd, size);
}

static void fb_main_device(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
			   struct wl_array *device)
{
	struct fb_wrap_ctx *ctx = (struct fb_wrap_ctx *)data;

	ctx->seen_main_device = 1;
	if (ctx->orig && ctx->orig->main_device)
		ctx->orig->main_device(ctx->orig_data, fb, device);
}

static void fb_tranche_done(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb)
{
	struct fb_wrap_ctx *ctx = (struct fb_wrap_ctx *)data;

	if (ctx->orig && ctx->orig->tranche_done)
		ctx->orig->tranche_done(ctx->orig_data, fb);
}

static void fb_tranche_target_device(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
				     struct wl_array *device)
{
	struct fb_wrap_ctx *ctx = (struct fb_wrap_ctx *)data;

	if (!ctx->seen_main_device && device) {
		ctx->seen_main_device = 1;
		if (ctx->orig && ctx->orig->main_device)
			ctx->orig->main_device(ctx->orig_data, fb, device);
	}
	if (ctx->orig && ctx->orig->tranche_target_device)
		ctx->orig->tranche_target_device(ctx->orig_data, fb, device);
}

static void fb_tranche_formats(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
			       struct wl_array *indices)
{
	struct fb_wrap_ctx *ctx = (struct fb_wrap_ctx *)data;

	if (ctx->orig && ctx->orig->tranche_formats)
		ctx->orig->tranche_formats(ctx->orig_data, fb, indices);
}

static void fb_tranche_flags(void *data, struct zwp_linux_dmabuf_feedback_v1 *fb,
			     uint32_t flags)
{
	struct fb_wrap_ctx *ctx = (struct fb_wrap_ctx *)data;

	if (ctx->orig && ctx->orig->tranche_flags)
		ctx->orig->tranche_flags(ctx->orig_data, fb, flags);
}

static const struct dmabuf_feedback_listener g_fb_listener = {
	.done = fb_done,
	.format_table = fb_format_table,
	.main_device = fb_main_device,
	.tranche_done = fb_tranche_done,
	.tranche_target_device = fb_tranche_target_device,
	.tranche_formats = fb_tranche_formats,
	.tranche_flags = fb_tranche_flags,
};

static void *resolve_wl_sym(const char *name)
{
	void *sym = dlsym(RTLD_NEXT, name);
	if (sym)
		return sym;
	static void *wl_handle = NULL;
	if (!wl_handle)
		wl_handle = dlopen("libwayland-client.so.0", RTLD_LAZY | RTLD_NOLOAD);
	if (!wl_handle)
		wl_handle = dlopen("libwayland-client.so.0", RTLD_LAZY | RTLD_LOCAL);
	return wl_handle ? dlsym(wl_handle, name) : NULL;
}

static int is_gtk4_process(void)
{
	/* Re-check lazily if not yet found (handles rare dlopen of libgtk-4),
	 * cache once positive so hot paths stay branch-free. */
	static int cached = -1;
	if (cached == 1)
		return 1;
	if (dlsym(RTLD_DEFAULT, "gdk_dmabuf_texture_builder_new") != NULL) {
		cached = 1;
		return 1;
	}
	return 0;
}

int wl_proxy_add_listener(struct wl_proxy *proxy, void (**implementation)(void), void *data)
{
	static add_listener_fn real_add = NULL;
	static get_class_fn real_class = NULL;

	if (!real_add)
		real_add = (add_listener_fn)resolve_wl_sym("wl_proxy_add_listener");
	if (!real_class)
		real_class = (get_class_fn)resolve_wl_sym("wl_proxy_get_class");
	if (!real_add)
		return -1;

	if (!is_gtk4_process())
		return real_add(proxy, implementation, data);

	if (proxy && implementation && real_class) {
		const char *cls = real_class(proxy);
		if (cls && strcmp(cls, "wl_registry") == 0) {
			struct reg_wrap_ctx *ctx = (struct reg_wrap_ctx *)malloc(sizeof(*ctx));
			if (ctx) {
				ctx->orig = (const struct wl_registry_listener *)implementation;
				ctx->orig_data = data;
				int rc = real_add(proxy, (void (**)(void))&g_reg_listener, ctx);
				if (rc == 0)
					record_wrapped(proxy, data, ctx);
				else
					free(ctx);
				return rc;
			}
		} else if (cls && strcmp(cls, "zwp_linux_dmabuf_feedback_v1") == 0) {
			struct fb_wrap_ctx *ctx = (struct fb_wrap_ctx *)calloc(1, sizeof(*ctx));
			if (ctx) {
				ctx->orig = (const struct dmabuf_feedback_listener *)implementation;
				ctx->orig_data = data;
				int rc = real_add(proxy, (void (**)(void))&g_fb_listener, ctx);
				if (rc == 0)
					record_wrapped(proxy, data, ctx);
				else
					free(ctx);
				return rc;
			}
		}
	}
	return real_add(proxy, implementation, data);
}

void *wl_proxy_get_user_data(struct wl_proxy *proxy)
{
	static get_user_data_fn real_get = NULL;
	void *orig = NULL;

	if (proxy && lookup_orig_data(proxy, &orig))
		return orig;
	if (!real_get)
		real_get = (get_user_data_fn)resolve_wl_sym("wl_proxy_get_user_data");
	return real_get ? real_get(proxy) : NULL;
}

void wl_proxy_destroy(struct wl_proxy *proxy)
{
	static destroy_fn real_destroy = NULL;
	void *ctx = proxy ? remove_wrapped(proxy) : NULL;

	if (!real_destroy)
		real_destroy = (destroy_fn)resolve_wl_sym("wl_proxy_destroy");
	if (real_destroy)
		real_destroy(proxy);
	free(ctx);
}
