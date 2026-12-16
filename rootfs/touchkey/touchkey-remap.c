// SPDX-License-Identifier: GPL-2.0
/*
 * G9209 three-button navigation remapper & passive touch CPU input-boost v5
 * (Denial Mobile native touch gestures + GNOME 48 + Exynos 7420 touch-boost)
 *
 * Why v5 adds passive touchscreen CPU input-boost:
 *   Kernel #25 does not enable CONFIG_UCLAMP_TASK, so Denial's semantic CPU
 *   hints / DENIAL_UI_CPU_MIN fail with EOPNOTSUPP. Without uclamp, every
 *   cold swipe after idle starts on Cortex-A57 at 800 MHz while schedutil
 *   ramps slowly, causing first-swipe frame drops. Monitoring `stmfts`
 *   passively (NEVER grabbed!) and temporarily raising A57/A53 scaling_min_freq
 *   for 1500 ms (clamped to current scaling_max_freq so thermal-guard and
 *   screen-off caps are always respected) delivers instant <1 ms Frame #1
 *   CPU responsiveness with zero idle power penalty.
 *
 * Hardware mapping on SM-G9209:
 *   - mbr-touchkey (Cypress CY8CMBR31x5, grabbed exclusively):
 *       KEY_BACK (158)      -> Denial Mobile short tap: native left-edge Back swipe
 *                           -> Denial Mobile long press (>=600ms): Super+K (CloseWindow)
 *                           -> GNOME / Desktop: Alt+Left / Alt+F4
 *       KEY_APPSELECT (580) / KEY_MENU (139):
 *                           -> Denial Mobile: native bottom-edge swipe-up & hold (Recents)
 *                           -> Denial Desktop: Super+A / GNOME: Super
 *   - gpio-keys (monitored passively, NEVER grabbed so power/vol/wake stay intact):
 *       KEY_HOMEPAGE (172)  -> screen On + Denial Mobile: native bottom-edge fast swipe-up (Home)
 *                           -> screen On + Desktop/GNOME: Super+Shift+M / Super
 *                           -> screen Off: immediately pre-boost CPU/GPU clocks (<2ms wake)
 *       KEY_POWER (116)     -> screen Off: immediately pre-boost CPU/GPU clocks so lockscreen
 *                              never lags at 266 MHz GPU / 600 MHz CPU during unlock!
 *   - stmfts (monitored passively, NEVER grabbed):
 *       Touch events        -> raise A57/A53 scaling_min_freq for 1500 ms (thermal-safe)
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#ifndef KEY_APPSELECT
#define KEY_APPSELECT 580
#endif

#define TOUCHKEY_NAME        "mbr-touchkey"
#define GPIOKEYS_NAME        "gpio-keys"
#define TOUCHSCREEN_NAME     "stmfts"
#define REMAP_KBD_NAME       "g9209-navkeys-remap"
#define REMAP_TOUCH_NAME     "g9209-navkeys-touch"
#define DENIAL_PORTAL_SOCK   "/run/user/0/denial/portal.sock"
#define DENIAL_CONTROL_SOCK  "/run/user/0/denial/control.sock"
#define DENIAL_SESSION_CONF  "/etc/denial/session.conf"
#define BACK_LONG_PRESS_MS   600
#define CHORD_STEP_US        18000
#define TOUCH_MAX            4095

/* Exynos 7420 passive touchscreen CPU input-boost parameters */
#define A53_MIN_PATH         "/sys/devices/system/cpu/cpufreq/policy0/scaling_min_freq"
#define A53_MAX_PATH         "/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq"
#define A53_HWMIN_PATH       "/sys/devices/system/cpu/cpufreq/policy0/cpuinfo_min_freq"
#define A57_MIN_PATH         "/sys/devices/system/cpu/cpufreq/policy1/scaling_min_freq"
#define A57_MAX_PATH         "/sys/devices/system/cpu/cpufreq/policy1/scaling_max_freq"
#define A57_HWMIN_PATH       "/sys/devices/system/cpu/cpufreq/policy1/cpuinfo_min_freq"
#define GPU_AUTOSUSPEND_PATH "/sys/devices/platform/soc@0/14ac0000.gpu/power/autosuspend_delay_ms"
#define TOUCH_BOOST_HOLD_MS  1500ULL
#define TOUCH_BOOST_A57_KHZ  1800000L
#define TOUCH_BOOST_A53_KHZ  1000000L
#define TOUCH_BOOST_WARM_A57 1200000L
#define TOUCH_BOOST_WARM_A53 800000L

static volatile sig_atomic_t g_stop;
static int g_tracking_id = 100;
static bool g_boost_active = false;
static uint64_t g_boost_until_ms = 0;
static long g_a53_hwmin = 600000L;
static long g_a57_hwmin = 800000L;

static void on_signal(int sig)
{
	(void)sig;
	g_stop = 1;
}

static uint64_t now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)ts.tv_nsec / 1000000ULL;
}

static bool is_denial_active(void)
{
	return access(DENIAL_PORTAL_SOCK, F_OK) == 0 ||
	       access(DENIAL_CONTROL_SOCK, F_OK) == 0;
}

static bool read_file_trimmed(const char *path, char *buf, size_t len)
{
	int fd = open(path, O_RDONLY);
	ssize_t n;

	if (fd < 0)
		return false;
	n = read(fd, buf, len - 1);
	close(fd);
	if (n <= 0)
		return false;
	buf[n] = '\0';
	while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' || buf[n - 1] == ' '))
		buf[--n] = '\0';
	return true;
}

static void write_str_file(const char *path, const char *val)
{
	int fd = open(path, O_WRONLY);

	if (fd < 0)
		return;
	(void)write(fd, val, strlen(val));
	close(fd);
}

static long read_long_file(const char *path, long fallback)
{
	char buf[32];

	if (!read_file_trimmed(path, buf, sizeof(buf)))
		return fallback;
	return strtol(buf, NULL, 10);
}

static void write_long_file(const char *path, long val)
{
	char buf[32];
	int len = snprintf(buf, sizeof(buf), "%ld\n", val);

	if (len > 0)
		write_str_file(path, buf);
}

static void touch_boost_release(void)
{
	if (!g_boost_active)
		return;
	write_long_file(A57_MIN_PATH, g_a57_hwmin);
	write_long_file(A53_MIN_PATH, g_a53_hwmin);
	g_boost_active = false;
	g_boost_until_ms = 0;
}

/*
 * Raise A57/A53 scaling_min_freq immediately on user touch, while strictly
 * respecting current scaling_max_freq set by g9209-thermal-guard and
 * g9209-cpu-idle-v2 (never fights thermal clamping or screen-off DVFS).
 */
static void touch_boost_trigger(uint64_t now)
{
	g_boost_until_ms = now + TOUCH_BOOST_HOLD_MS;
	if (g_boost_active)
		return;

	long a57_max = read_long_file(A57_MAX_PATH, 0);
	long a53_max = read_long_file(A53_MAX_PATH, 0);

	/* Screen-off DVFS or thermal emergency level 3: do not boost */
	if (a57_max <= g_a57_hwmin) {
		g_boost_until_ms = 0;
		return;
	}

	long target_a57 = (a57_max <= 1400000L) ? TOUCH_BOOST_WARM_A57 : TOUCH_BOOST_A57_KHZ;
	long target_a53 = (a57_max <= 1400000L) ? TOUCH_BOOST_WARM_A53 : TOUCH_BOOST_A53_KHZ;

	if (target_a57 > a57_max)
		target_a57 = a57_max;
	if (target_a57 < g_a57_hwmin)
		target_a57 = g_a57_hwmin;
	if (a53_max > 0 && target_a53 > a53_max)
		target_a53 = a53_max;
	if (target_a53 < g_a53_hwmin)
		target_a53 = g_a53_hwmin;

	write_long_file(A57_MIN_PATH, target_a57);
	write_long_file(A53_MIN_PATH, target_a53);
	g_boost_active = true;
}

/*
 * Immediately lift screen-off DVFS caps when waking the panel via Power/Home
 * so Denial's gpu_floor and Flutter lockscreen swipe start at full clocks
 * instead of waiting up to 2s for g9209-cpu-idle-v2's shell loop.
 */
static void wake_preboost_clocks(void)
{
	char val[32];

	if (read_file_trimmed("/sys/devices/system/cpu/cpufreq/policy0/cpuinfo_max_freq",
			      val, sizeof(val)))
		write_str_file(A53_MAX_PATH, val);
	if (read_file_trimmed("/sys/devices/system/cpu/cpufreq/policy1/cpuinfo_max_freq",
			      val, sizeof(val)))
		write_str_file(A57_MAX_PATH, val);
	write_str_file("/sys/class/devfreq/14ac0000.gpu/max_freq", "700000000");
	write_str_file("/sys/class/devfreq/14ac0000.gpu/min_freq", "266000000");
	write_str_file(GPU_AUTOSUSPEND_PATH, "2000");
	touch_boost_trigger(now_ms());
}

static bool is_denial_mobile(void)
{
	char buf[2048];
	int fd;
	ssize_t n;

	if (!is_denial_active())
		return false;
	fd = open(DENIAL_SESSION_CONF, O_RDONLY);
	if (fd < 0)
		return false;
	n = read(fd, buf, sizeof(buf) - 1);
	close(fd);
	if (n <= 0)
		return false;
	buf[n] = '\0';
	return strstr(buf, "DENIAL_SHELL_PROFILE=mobile") != NULL;
}

static bool screen_is_on(void)
{
	DIR *d = opendir("/sys/class/drm");
	struct dirent *de;
	char status_path[320], dpms_path[320], val[32];
	bool found = false;

	if (!d)
		return true;

	while ((de = readdir(d))) {
		if (strncmp(de->d_name, "card", 4) != 0 || !strchr(de->d_name, '-'))
			continue;
		snprintf(status_path, sizeof(status_path), "/sys/class/drm/%s/status", de->d_name);
		if (!read_file_trimmed(status_path, val, sizeof(val)) || strcmp(val, "connected") != 0)
			continue;
		snprintf(dpms_path, sizeof(dpms_path), "/sys/class/drm/%s/dpms", de->d_name);
		if (read_file_trimmed(dpms_path, val, sizeof(val))) {
			found = true;
			closedir(d);
			return strcmp(val, "On") == 0;
		}
	}
	closedir(d);
	return !found;
}

static int open_evdev_by_name(const char *target_name, bool grab)
{
	DIR *dir = opendir("/dev/input");
	struct dirent *de;
	char path[300], name[256];

	if (!dir)
		return -1;

	while ((de = readdir(dir))) {
		int fd;

		if (strncmp(de->d_name, "event", 5) != 0)
			continue;
		snprintf(path, sizeof(path), "/dev/input/%s", de->d_name);
		fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0)
			continue;
		memset(name, 0, sizeof(name));
		if (ioctl(fd, EVIOCGNAME(sizeof(name) - 1), name) >= 0 &&
		    strcmp(name, target_name) == 0) {
			if (grab && ioctl(fd, EVIOCGRAB, 1) < 0) {
				fprintf(stderr, "%s: grab %s (%s) failed: %s\n",
					REMAP_KBD_NAME, target_name, path, strerror(errno));
				close(fd);
				closedir(dir);
				return -1;
			}
			fprintf(stderr, "%s: opened %s at %s%s\n",
				REMAP_KBD_NAME, target_name, path, grab ? " (grabbed)" : " (passive)");
			closedir(dir);
			return fd;
		}
		close(fd);
	}
	closedir(dir);
	return -1;
}

static int create_uinput_kbd(void)
{
	struct uinput_setup setup;
	int fd;
	static const int extra_keys[] = {
		KEY_LEFTMETA, KEY_LEFTSHIFT, KEY_LEFTALT, KEY_LEFTCTRL,
		KEY_LEFT, KEY_RIGHT, KEY_UP, KEY_DOWN, KEY_F4, KEY_TAB,
		KEY_A, KEY_K, KEY_M, KEY_W,
	};

	fd = open("/dev/uinput", O_WRONLY | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0)
		return -1;

	ioctl(fd, UI_SET_EVBIT, EV_KEY);
	for (int k = KEY_ESC; k <= KEY_M; k++)
		ioctl(fd, UI_SET_KEYBIT, k);
	for (size_t i = 0; i < sizeof(extra_keys) / sizeof(extra_keys[0]); i++)
		ioctl(fd, UI_SET_KEYBIT, extra_keys[i]);

	memset(&setup, 0, sizeof(setup));
	snprintf(setup.name, UINPUT_MAX_NAME_SIZE, REMAP_KBD_NAME);
	setup.id.bustype = BUS_USB;
	setup.id.vendor = 0x1209;
	setup.id.product = 0x9209;

	if (ioctl(fd, UI_DEV_SETUP, &setup) < 0 ||
	    ioctl(fd, UI_DEV_CREATE) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

static int create_uinput_touch(void)
{
	struct uinput_setup setup;
	struct uinput_abs_setup abs_setup;
	static const struct { uint16_t code; int32_t min; int32_t max; } axes[] = {
		{ ABS_X,              0, TOUCH_MAX },
		{ ABS_Y,              0, TOUCH_MAX },
		{ ABS_MT_SLOT,        0, 9 },
		{ ABS_MT_POSITION_X,  0, TOUCH_MAX },
		{ ABS_MT_POSITION_Y,  0, TOUCH_MAX },
		{ ABS_MT_TRACKING_ID, 0, 65535 },
	};
	int fd = open("/dev/uinput", O_WRONLY | O_NONBLOCK | O_CLOEXEC);

	if (fd < 0)
		return -1;

	ioctl(fd, UI_SET_EVBIT, EV_KEY);
	ioctl(fd, UI_SET_EVBIT, EV_ABS);
	ioctl(fd, UI_SET_KEYBIT, BTN_TOUCH);
	ioctl(fd, UI_SET_PROPBIT, INPUT_PROP_DIRECT);

	for (size_t i = 0; i < sizeof(axes) / sizeof(axes[0]); i++) {
		ioctl(fd, UI_SET_ABSBIT, axes[i].code);
		memset(&abs_setup, 0, sizeof(abs_setup));
		abs_setup.code = axes[i].code;
		abs_setup.absinfo.minimum = axes[i].min;
		abs_setup.absinfo.maximum = axes[i].max;
		if (ioctl(fd, UI_ABS_SETUP, &abs_setup) < 0) {
			close(fd);
			return -1;
		}
	}

	memset(&setup, 0, sizeof(setup));
	snprintf(setup.name, UINPUT_MAX_NAME_SIZE, REMAP_TOUCH_NAME);
	setup.id.bustype = BUS_USB;
	setup.id.vendor = 0x1209;
	setup.id.product = 0x920a;

	if (ioctl(fd, UI_DEV_SETUP, &setup) < 0 ||
	    ioctl(fd, UI_DEV_CREATE) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

static void emit(int fd, int type, int code, int value)
{
	struct input_event ev;

	memset(&ev, 0, sizeof(ev));
	ev.type = type;
	ev.code = code;
	ev.value = value;
	if (write(fd, &ev, sizeof(ev)) < 0)
		perror("write uinput");
}

static void syn(int fd)
{
	emit(fd, EV_SYN, SYN_REPORT, 0);
}

static void swipe_touch(int tfd, int x0, int y0, int x1, int y1,
			int steps, int step_us, int hold_end_ms)
{
	if (tfd < 0)
		return;
	int tid = ++g_tracking_id;
	if (tid > 60000)
		tid = g_tracking_id = 100;

	emit(tfd, EV_ABS, ABS_MT_SLOT, 0);
	emit(tfd, EV_ABS, ABS_MT_TRACKING_ID, tid);
	emit(tfd, EV_ABS, ABS_MT_POSITION_X, x0);
	emit(tfd, EV_ABS, ABS_MT_POSITION_Y, y0);
	emit(tfd, EV_ABS, ABS_X, x0);
	emit(tfd, EV_ABS, ABS_Y, y0);
	emit(tfd, EV_KEY, BTN_TOUCH, 1);
	syn(tfd);

	for (int i = 1; i <= steps; i++) {
		usleep((useconds_t)step_us);
		int x = x0 + ((x1 - x0) * i) / steps;
		int y = y0 + ((y1 - y0) * i) / steps;
		emit(tfd, EV_ABS, ABS_MT_POSITION_X, x);
		emit(tfd, EV_ABS, ABS_MT_POSITION_Y, y);
		emit(tfd, EV_ABS, ABS_X, x);
		emit(tfd, EV_ABS, ABS_Y, y);
		syn(tfd);
	}

	if (hold_end_ms > 0) {
		/* Keep slight motion heartbeat while paused so gesture stays active */
		int ticks = hold_end_ms / 40;
		for (int i = 0; i < ticks; i++) {
			usleep(40000);
			int jitter = (i & 1) ? 1 : -1;
			emit(tfd, EV_ABS, ABS_MT_POSITION_Y, y1 + jitter);
			emit(tfd, EV_ABS, ABS_Y, y1 + jitter);
			syn(tfd);
		}
	} else {
		usleep(12000);
	}

	emit(tfd, EV_ABS, ABS_MT_TRACKING_ID, -1);
	emit(tfd, EV_KEY, BTN_TOUCH, 0);
	syn(tfd);
}

static void tap_chord(int ufd, int mod1, int mod2, int key)
{
	if (mod1) {
		emit(ufd, EV_KEY, mod1, 1);
		syn(ufd);
		usleep(CHORD_STEP_US);
	}
	if (mod2) {
		emit(ufd, EV_KEY, mod2, 1);
		syn(ufd);
		usleep(CHORD_STEP_US);
	}

	emit(ufd, EV_KEY, key, 1);
	syn(ufd);
	usleep(CHORD_STEP_US);

	emit(ufd, EV_KEY, key, 0);
	syn(ufd);
	usleep(CHORD_STEP_US);

	if (mod2) {
		emit(ufd, EV_KEY, mod2, 0);
		syn(ufd);
		usleep(CHORD_STEP_US);
	}
	if (mod1) {
		emit(ufd, EV_KEY, mod1, 0);
		syn(ufd);
	}
}

static void trigger_home(int ufd, int tfd)
{
	if (is_denial_mobile() && tfd >= 0) {
		fprintf(stderr, "%s: HOME -> Denial Mobile bottom swipe-up\n", REMAP_KBD_NAME);
		swipe_touch(tfd, 2048, 4092, 2048, 1850, 10, 9000, 0);
	} else if (is_denial_active()) {
		fprintf(stderr, "%s: HOME -> Super+Shift+M\n", REMAP_KBD_NAME);
		tap_chord(ufd, KEY_LEFTMETA, KEY_LEFTSHIFT, KEY_M);
	} else {
		fprintf(stderr, "%s: HOME -> Super\n", REMAP_KBD_NAME);
		tap_chord(ufd, 0, 0, KEY_LEFTMETA);
	}
}

static void trigger_recent(int ufd, int tfd)
{
	if (is_denial_mobile() && tfd >= 0) {
		fprintf(stderr, "%s: RECENT -> Denial Mobile bottom swipe-up & hold\n", REMAP_KBD_NAME);
		swipe_touch(tfd, 2048, 4092, 2048, 3050, 12, 12000, 380);
	} else if (is_denial_active()) {
		fprintf(stderr, "%s: RECENT -> Super+A\n", REMAP_KBD_NAME);
		tap_chord(ufd, KEY_LEFTMETA, 0, KEY_A);
	} else {
		fprintf(stderr, "%s: RECENT -> Super\n", REMAP_KBD_NAME);
		tap_chord(ufd, 0, 0, KEY_LEFTMETA);
	}
}

static void trigger_back_short(int ufd, int tfd)
{
	if (is_denial_mobile() && tfd >= 0) {
		fprintf(stderr, "%s: BACK(short) -> Denial Mobile left-edge swipe\n", REMAP_KBD_NAME);
		swipe_touch(tfd, 4, 2048, 1250, 2048, 10, 10000, 0);
	} else {
		fprintf(stderr, "%s: BACK(short) -> Alt+Left\n", REMAP_KBD_NAME);
		tap_chord(ufd, KEY_LEFTALT, 0, KEY_LEFT);
	}
}

static void trigger_back_long(int ufd)
{
	bool denial = is_denial_active();
	fprintf(stderr, "%s: BACK(long) -> %s\n", REMAP_KBD_NAME, denial ? "Super+K" : "Alt+F4");
	if (denial)
		tap_chord(ufd, KEY_LEFTMETA, 0, KEY_K);
	else
		tap_chord(ufd, KEY_LEFTALT, 0, KEY_F4);
}

int main(void)
{
	struct sigaction sa;
	int tk_fd = -1, gk_fd = -1, ts_fd = -1, ufd = -1, tfd = -1;
	bool back_down = false, back_long_fired = false;
	uint64_t back_down_ms = 0;

	setvbuf(stderr, NULL, _IOLBF, 0);
	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_signal;
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);

	g_a53_hwmin = read_long_file(A53_HWMIN_PATH, 600000L);
	g_a57_hwmin = read_long_file(A57_HWMIN_PATH, 800000L);
	fprintf(stderr, "%s: touch-boost ready (A57 %ld->%ld kHz, A53 %ld->%ld kHz, hold %llums)\n",
		REMAP_KBD_NAME, g_a57_hwmin, TOUCH_BOOST_A57_KHZ,
		g_a53_hwmin, TOUCH_BOOST_A53_KHZ, (unsigned long long)TOUCH_BOOST_HOLD_MS);

	ufd = create_uinput_kbd();
	if (ufd < 0) {
		fprintf(stderr, "%s: cannot create uinput kbd: %s\n",
			REMAP_KBD_NAME, strerror(errno));
		return 1;
	}
	tfd = create_uinput_touch();
	if (tfd < 0) {
		fprintf(stderr, "%s: warning: cannot create uinput touch: %s\n",
			REMAP_KBD_NAME, strerror(errno));
	}
	usleep(200000);

	while (!g_stop) {
		if (tk_fd < 0)
			tk_fd = open_evdev_by_name(TOUCHKEY_NAME, true);
		if (gk_fd < 0)
			gk_fd = open_evdev_by_name(GPIOKEYS_NAME, false);
		if (ts_fd < 0)
			ts_fd = open_evdev_by_name(TOUCHSCREEN_NAME, false);

		struct pollfd pfds[3];
		int nfds = 0;
		int tk_idx = -1, gk_idx = -1, ts_idx = -1;

		if (tk_fd >= 0) {
			tk_idx = nfds;
			pfds[nfds].fd = tk_fd;
			pfds[nfds].events = POLLIN;
			pfds[nfds].revents = 0;
			nfds++;
		}
		if (gk_fd >= 0) {
			gk_idx = nfds;
			pfds[nfds].fd = gk_fd;
			pfds[nfds].events = POLLIN;
			pfds[nfds].revents = 0;
			nfds++;
		}
		if (ts_fd >= 0) {
			ts_idx = nfds;
			pfds[nfds].fd = ts_fd;
			pfds[nfds].events = POLLIN;
			pfds[nfds].revents = 0;
			nfds++;
		}

		uint64_t now = now_ms();
		int timeout_ms = (tk_fd < 0 || gk_fd < 0 || ts_fd < 0) ? 1000 : -1;
		if (back_down && !back_long_fired) {
			uint64_t elapsed = now - back_down_ms;
			int rem = (elapsed >= BACK_LONG_PRESS_MS)
				? 0
				: (int)(BACK_LONG_PRESS_MS - elapsed);
			if (timeout_ms < 0 || rem < timeout_ms)
				timeout_ms = rem;
		}
		if (g_boost_active) {
			int rem = (now >= g_boost_until_ms)
				? 0
				: (int)(g_boost_until_ms - now);
			if (timeout_ms < 0 || rem < timeout_ms)
				timeout_ms = rem;
		}

		int ret = (nfds > 0) ? poll(pfds, (nfds_t)nfds, timeout_ms) : (usleep(500000), 0);
		if (ret < 0) {
			if (errno == EINTR)
				continue;
			break;
		}

		now = now_ms();

		if (g_boost_active && now >= g_boost_until_ms)
			touch_boost_release();

		if (back_down && !back_long_fired && (now - back_down_ms) >= BACK_LONG_PRESS_MS) {
			back_long_fired = true;
			if (screen_is_on()) {
				touch_boost_trigger(now);
				trigger_back_long(ufd);
			}
		}

		if (ts_idx >= 0 && (pfds[ts_idx].revents & (POLLERR | POLLHUP | POLLNVAL))) {
			fprintf(stderr, "%s: %s disconnected, will retry\n", REMAP_KBD_NAME, TOUCHSCREEN_NAME);
			close(ts_fd);
			ts_fd = -1;
		} else if (ts_idx >= 0 && (pfds[ts_idx].revents & POLLIN)) {
			struct input_event evs[32];
			ssize_t n;
			bool touched = false;

			while ((n = read(ts_fd, evs, sizeof(evs))) > 0) {
				size_t count = (size_t)n / sizeof(evs[0]);
				for (size_t i = 0; i < count; i++) {
					if (evs[i].type == EV_ABS ||
					    (evs[i].type == EV_KEY && evs[i].code == BTN_TOUCH))
						touched = true;
				}
			}
			if (touched)
				touch_boost_trigger(now);
			if (n < 0 && errno != EAGAIN && errno != EINTR) {
				close(ts_fd);
				ts_fd = -1;
			}
		}

		if (tk_idx >= 0 && (pfds[tk_idx].revents & (POLLERR | POLLHUP | POLLNVAL))) {
			fprintf(stderr, "%s: %s disconnected, will retry\n", REMAP_KBD_NAME, TOUCHKEY_NAME);
			close(tk_fd);
			tk_fd = -1;
			back_down = false;
			back_long_fired = false;
		} else if (tk_idx >= 0 && (pfds[tk_idx].revents & POLLIN)) {
			struct input_event ev;
			ssize_t n;

			while ((n = read(tk_fd, &ev, sizeof(ev))) == (ssize_t)sizeof(ev)) {
				if (ev.type != EV_KEY)
					continue;
				if (ev.code == KEY_BACK) {
					if (ev.value == 1) {
						back_down = true;
						back_long_fired = false;
						back_down_ms = now;
						if (screen_is_on())
							touch_boost_trigger(now);
					} else if (ev.value == 0) {
						if (back_down && !back_long_fired && screen_is_on()) {
							touch_boost_trigger(now);
							trigger_back_short(ufd, tfd);
						}
						back_down = false;
						back_long_fired = false;
					}
				} else if (ev.code == KEY_APPSELECT || ev.code == KEY_MENU) {
					if (ev.value == 1 && screen_is_on()) {
						touch_boost_trigger(now);
						trigger_recent(ufd, tfd);
					}
				}
			}
			if (n < 0 && errno != EAGAIN && errno != EINTR) {
				close(tk_fd);
				tk_fd = -1;
				back_down = false;
				back_long_fired = false;
			}
		}

		if (gk_idx >= 0 && (pfds[gk_idx].revents & (POLLERR | POLLHUP | POLLNVAL))) {
			fprintf(stderr, "%s: %s disconnected, will retry\n", REMAP_KBD_NAME, GPIOKEYS_NAME);
			close(gk_fd);
			gk_fd = -1;
		} else if (gk_idx >= 0 && (pfds[gk_idx].revents & POLLIN)) {
			struct input_event ev;
			ssize_t n;

			while ((n = read(gk_fd, &ev, sizeof(ev))) == (ssize_t)sizeof(ev)) {
				if (ev.type != EV_KEY || ev.value != 1)
					continue;
				if (ev.code == KEY_POWER) {
					if (!screen_is_on())
						wake_preboost_clocks();
					else
						touch_boost_release();
				} else if (ev.code == KEY_HOMEPAGE) {
					if (screen_is_on()) {
						touch_boost_trigger(now);
						trigger_home(ufd, tfd);
					} else {
						wake_preboost_clocks();
					}
				}
			}
			if (n < 0 && errno != EAGAIN && errno != EINTR) {
				close(gk_fd);
				gk_fd = -1;
			}
		}
	}

	touch_boost_release();
	if (ts_fd >= 0)
		close(ts_fd);
	if (tk_fd >= 0) {
		ioctl(tk_fd, EVIOCGRAB, 0);
		close(tk_fd);
	}
	if (gk_fd >= 0)
		close(gk_fd);
	if (tfd >= 0) {
		ioctl(tfd, UI_DEV_DESTROY);
		close(tfd);
	}
	if (ufd >= 0) {
		ioctl(ufd, UI_DEV_DESTROY);
		close(ufd);
	}
	return 0;
}
