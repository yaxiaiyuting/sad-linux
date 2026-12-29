// SPDX-License-Identifier: GPL-2.0
/*
 * g9209-modem-bringup.c - Android (no libgpiod, no python) MDM9635 bring-up
 *
 * Port of tools/g9209-modem-bringup.py for LineageOS/Android on SM-G9200.
 * Drives the modem control GPIOs through the GPIO v2 character device,
 * cold-boots the MDM9635, runs the Sahara uploader and binds PCIe0/MHI.
 *
 * Usage:
 *   g9209-modem-bringup [--stage status|poweron|sahara|full]
 *                       [--hard-reset] [--fw-dir DIR]
 *                       [--sahara BIN] [--companion BIN]
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/gpio.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define SAHARA_BIN_DEFAULT    "/data/local/tmp/modem/g9209-sahara"
#define COMPANION_BIN_DEFAULT "/data/local/tmp/modem/g9209-hsic-companion"
#define FW_DIR_DEFAULT        "/mnt/radio/image"
#define FW_DIR_FALLBACK       "/vendor/firmware/mdm9635qmi"
#define BRINGUP_LOG_PATH      "/run/g9209-modem/bringup.log"
#define WAKELOCK_PATH         "/sys/power/wake_lock"
#define WAKEUNLOCK_PATH       "/sys/power/wake_unlock"
#define WAKELOCK_BRINGUP      "mdm9635_bringup"
#define WAKELOCK_RESTART      "mdm9635_restart"
#define WAKELOCK_RESTART_MS   15000ULL

#define EHCI_DEV  "15510000.usb"
#define EHCI_DRV  "/sys/bus/platform/drivers/exynos-ehci"
#define PCIE0_DEV "155c0000.pcie"
#define PCIE_DRV  "/sys/bus/platform/drivers/exynos7420-pcie"
#define PCIE0_PARAM "/sys/module/pci_exynos7420/parameters/modem_pcie_enable"

struct pin {
	const char *name;
	const char *bank;
	int offset;
};

static const struct pin out_pins[] = {
	{ "AP2MDM_STATUS",     "gpf0", 4 },
	{ "AP2MDM_SOFT_RESET", "gpf5", 0 },
	{ "AP2MDM_ERRFATAL",   "gpa3", 4 },
	{ "AP2MDM_HSIC_READY", "gpf2", 3 },
	{ "AP2MDM_HOSTRDY",    "gpf3", 3 },
	{ "AP2MDM_VDDMIN",     "gpf2", 1 },
	{ "MHI_DEVICE_WAKE",   "gpf4", 2 },
};
#define NOUT (int)(sizeof(out_pins) / sizeof(out_pins[0]))

static const struct pin in_pins[] = {
	{ "MDM2AP_STATUS",    "gpa1", 0 },
	{ "MDM2AP_ERRFATAL",  "gpa3", 0 },
	{ "MDM2AP_PBLRDY",    "gpf2", 2 },
	{ "MDM2AP_DEVICERDY", "gpa1", 1 },
	{ "MDM2AP_HOSTWAKE",  "gpa3", 1 },
	{ "MDM2AP_VDDMIN",    "gpf2", 0 },
	{ "PCIE_CP2AP_WAKE",  "gpa3", 2 },
};
#define NIN (int)(sizeof(in_pins) / sizeof(in_pins[0]))

struct chip_map {
	char bank[32];
	char dev[32];	/* gpiochipN */
};

static struct chip_map chips[64];
static int nchips;
static int out_fd[NOUT];
static int kmsg_fd = -1;
static int log_fd = -1;
static volatile sig_atomic_t wl_held = 0;

static void log_open(void)
{
	struct stat st;

	if (kmsg_fd < 0)
		kmsg_fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
	if (log_fd < 0) {
		int flags = O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC;
		if (stat(BRINGUP_LOG_PATH, &st) == 0 && st.st_size > 262144)
			flags = O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC;
		log_fd = open(BRINGUP_LOG_PATH, flags, 0644);
	}
}

static void logmsg(const char *fmt, ...)
{
	time_t now = time(NULL);
	struct tm tm;
	char ts[32];
	char msg[1024];
	char line[1120];
	va_list ap;
	int n;

	localtime_r(&now, &tm);
	strftime(ts, sizeof(ts), "%H:%M:%S", &tm);
	va_start(ap, fmt);
	vsnprintf(msg, sizeof(msg), fmt, ap);
	va_end(ap);

	n = snprintf(line, sizeof(line), "[%s] %s\n", ts, msg);
	if (n > 0) {
		size_t wlen = (size_t)n < sizeof(line) ? (size_t)n : sizeof(line) - 1;
		fwrite(line, 1, wlen, stderr);
		fflush(stderr);
		if (log_fd >= 0) {
			ssize_t wr = write(log_fd, line, wlen);
			(void)wr;
		}
	}
	if (kmsg_fd >= 0) {
		char kline[1152];
		int kn = snprintf(kline, sizeof(kline), "<6>mdm9635-bringup: %s\n", msg);
		if (kn > 0) {
			size_t kwlen = (size_t)kn < sizeof(kline) ? (size_t)kn : sizeof(kline) - 1;
			ssize_t wr = write(kmsg_fd, kline, kwlen);
			(void)wr;
		}
	}
}

static void msleep(int ms)
{
	struct timespec ts = { .tv_sec = ms / 1000, .tv_nsec = (long)(ms % 1000) * 1000000 };
	nanosleep(&ts, NULL);
}

static int read_file(const char *path, char *buf, size_t sz)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	ssize_t n;

	if (fd < 0)
		return -1;
	n = read(fd, buf, sz - 1);
	close(fd);
	if (n < 0)
		return -1;
	buf[n] = 0;
	return (int)n;
}

static int write_file(const char *path, const char *val)
{
	int fd = open(path, O_WRONLY | O_CLOEXEC);
	ssize_t n;

	if (fd < 0) {
		logmsg("WARN: open %s: %s", path, strerror(errno));
		return -1;
	}
	n = write(fd, val, strlen(val));
	if (n < 0)
		logmsg("WARN: write %s: %s", path, strerror(errno));
	close(fd);
	return n < 0 ? -1 : 0;
}

static int file_exists(const char *path)
{
	struct stat st;

	return stat(path, &st) == 0;
}

static int wakelock_acquire(const char *name)
{
	int rc = write_file(WAKELOCK_PATH, name);

	if (rc == 0) {
		if (!strcmp(name, WAKELOCK_BRINGUP))
			wl_held = 1;
		logmsg("wakelock acquired: %s", name);
	} else {
		logmsg("WARN: failed to acquire wakelock %s", name);
	}
	return rc;
}

static int wakelock_release(const char *name)
{
	int rc = write_file(WAKEUNLOCK_PATH, name);

	if (!strcmp(name, WAKELOCK_BRINGUP))
		wl_held = 0;
	if (rc == 0)
		logmsg("wakelock released: %s", name);
	else
		logmsg("WARN: failed to release wakelock %s", name);
	return rc;
}

static int wakelock_timed(const char *name, unsigned long long ms)
{
	char buf[128];
	unsigned long long ns = ms * 1000000ULL;
	int n, rc;

	n = snprintf(buf, sizeof(buf), "%s %llu", name, ns);
	if (n < 0 || (size_t)n >= sizeof(buf))
		return -1;
	rc = write_file(WAKELOCK_PATH, buf);
	if (rc == 0)
		logmsg("wakelock acquired (timed %llums): %s", ms, name);
	else
		logmsg("WARN: failed to acquire timed wakelock %s (%llums)", name, ms);
	return rc;
}

static void release_and_arm_restart(void)
{
	wakelock_release(WAKELOCK_BRINGUP);
	wakelock_timed(WAKELOCK_RESTART, WAKELOCK_RESTART_MS);
}

static void wakelock_atexit(void)
{
	if (wl_held) {
		wl_held = 0;
		if (write_file(WAKEUNLOCK_PATH, WAKELOCK_BRINGUP) == 0)
			logmsg("wakelock released on exit: %s", WAKELOCK_BRINGUP);
		else
			logmsg("WARN: failed to release wakelock on exit: %s",
			       WAKELOCK_BRINGUP);
	}
}

static void wakelock_sig_handler(int sig)
{
	if (wl_held) {
		int fd = open(WAKEUNLOCK_PATH, O_WRONLY | O_CLOEXEC);
		if (fd >= 0) {
			ssize_t wr = write(fd, WAKELOCK_BRINGUP,
					   sizeof(WAKELOCK_BRINGUP) - 1);
			(void)wr;
			close(fd);
		}
		wl_held = 0;
	}
	_exit(128 + sig);
}

static void detect_chips(void)
{
	DIR *d = opendir("/sys/bus/gpio/devices");
	struct dirent *e;

	if (!d)
		return;
	while ((e = readdir(d))) {
		char p[256], buf[512];
		char *of, *dev, *nl;
		if (strncmp(e->d_name, "gpiochip", 8))
			continue;
		snprintf(p, sizeof(p), "/sys/bus/gpio/devices/%s/uevent", e->d_name);
		if (read_file(p, buf, sizeof(buf)) < 0)
			continue;
		of = strstr(buf, "OF_NAME=");
		dev = strstr(buf, "DEVNAME=");
		if (!of || !dev)
			continue;
		of += 8;
		nl = strchr(of, '\n');
		if (nl)
			*nl = 0;
		if (strlen(of) <= strlen("-gpio-bank"))
			continue;
		if (strcmp(of + strlen(of) - strlen("-gpio-bank"), "-gpio-bank"))
			continue;
		* (of + strlen(of) - strlen("-gpio-bank")) = 0;
		dev += 8;
		nl = strchr(dev, '\n');
		if (nl)
			*nl = 0;
		if (nchips < (int)(sizeof(chips) / sizeof(chips[0]))) {
			strncpy(chips[nchips].bank, of, 31);
			strncpy(chips[nchips].dev, dev, 31);
			nchips++;
		}
	}
	closedir(d);
}

static const char *chip_for(const char *bank)
{
	int i;

	for (i = 0; i < nchips; i++)
		if (!strcmp(chips[i].bank, bank))
			return chips[i].dev;
	return NULL;
}

static int gpio_request(const char *chip, int offset, int output, int value,
			const char *consumer)
{
	char path[128];
	struct gpio_v2_line_request req;
	int cfd, lfd;

	snprintf(path, sizeof(path), "/dev/%s", chip);
	cfd = open(path, O_RDWR | O_CLOEXEC);
	if (cfd < 0) {
		logmsg("WARN: open %s: %s", path, strerror(errno));
		return -1;
	}
	memset(&req, 0, sizeof(req));
	req.offsets[0] = offset;
	strncpy(req.consumer, consumer, sizeof(req.consumer) - 1);
	req.num_lines = 1;
	req.config.flags = output ? GPIO_V2_LINE_FLAG_OUTPUT : GPIO_V2_LINE_FLAG_INPUT;
	if (output) {
		req.config.num_attrs = 1;
		req.config.attrs[0].attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES;
		req.config.attrs[0].attr.values = value ? 1 : 0;
		req.config.attrs[0].mask = 1;
	}
	if (ioctl(cfd, GPIO_V2_GET_LINE_IOCTL, &req) < 0) {
		logmsg("WARN: GPIO_V2_GET_LINE_IOCTL(%s:%d) failed: %s",
		       chip, offset, strerror(errno));
		close(cfd);
		return -1;
	}
	close(cfd);
	lfd = req.fd;
	return lfd;
}

static int gpio_set(int idx, int value)
{
	struct gpio_v2_line_values vals;

	if (idx < 0 || idx >= NOUT)
		return -1;
	if (out_fd[idx] < 0) {
		const char *chip = chip_for(out_pins[idx].bank);
		if (!chip)
			return -1;
		out_fd[idx] = gpio_request(chip, out_pins[idx].offset, 1, value,
					   out_pins[idx].name);
		if (out_fd[idx] < 0)
			return -1;
		return 0;
	}
	memset(&vals, 0, sizeof(vals));
	vals.bits = value ? 1 : 0;
	vals.mask = 1;
	if (ioctl(out_fd[idx], GPIO_V2_LINE_SET_VALUES_IOCTL, &vals) < 0) {
		logmsg("WARN: GPIO SET %s failed: %s", out_pins[idx].name, strerror(errno));
		return -1;
	}
	return 0;
}

static int gpio_out_idx(const char *name)
{
	int i;

	for (i = 0; i < NOUT; i++)
		if (!strcmp(out_pins[i].name, name))
			return i;
	return -1;
}

static int gpio_set_named(const char *name, int value)
{
	int i = gpio_out_idx(name);

	return i < 0 ? -1 : gpio_set(i, value);
}

static void gpio_release_named(const char *name)
{
	int i = gpio_out_idx(name);

	if (i >= 0 && out_fd[i] >= 0) {
		close(out_fd[i]);
		out_fd[i] = -1;
	}
}

static int gpio_get_idx(int idx)
{
	struct gpio_v2_line_values vals;
	const char *chip;
	int fd, ret;

	if (idx < 0 || idx >= NIN)
		return -1;
	chip = chip_for(in_pins[idx].bank);
	if (!chip)
		return -1;
	fd = gpio_request(chip, in_pins[idx].offset, 0, 0, in_pins[idx].name);
	if (fd < 0)
		return -1;
	memset(&vals, 0, sizeof(vals));
	vals.mask = 1;
	ret = ioctl(fd, GPIO_V2_LINE_GET_VALUES_IOCTL, &vals);
	close(fd);
	if (ret < 0) {
		logmsg("WARN: GPIO GET %s failed: %s", in_pins[idx].name, strerror(errno));
		return -1;
	}
	return vals.bits & 1;
}

static int in_idx(const char *name)
{
	int i;

	for (i = 0; i < NIN; i++)
		if (!strcmp(in_pins[i].name, name))
			return i;
	return -1;
}

static int gpio_get_named(const char *name)
{
	return gpio_get_idx(in_idx(name));
}

static void dump_inputs(void)
{
	int i;

	for (i = 0; i < NIN; i++)
		logmsg("  %-18s = %d", in_pins[i].name, gpio_get_idx(i));
}

static void chomp(char *s)
{
	size_t n = strlen(s);

	while (n && (s[n - 1] == '\n' || s[n - 1] == '\r' || s[n - 1] == ' ' ||
		     s[n - 1] == '\t'))
		s[--n] = 0;
}

static int find_usb_dev(const char *vid, const char *pid, char *out, size_t outsz)
{
	DIR *d = opendir("/sys/bus/usb/devices");
	struct dirent *e;

	if (!d)
		return -1;
	while ((e = readdir(d))) {
		char p[256], buf[64];
		int bus, dev;
		if (e->d_name[0] == '.')
			continue;
		snprintf(p, sizeof(p), "/sys/bus/usb/devices/%s/idVendor", e->d_name);
		if (read_file(p, buf, sizeof(buf)) < 0)
			continue;
		chomp(buf);
		if (strcasecmp(buf, vid))
			continue;
		snprintf(p, sizeof(p), "/sys/bus/usb/devices/%s/idProduct", e->d_name);
		if (read_file(p, buf, sizeof(buf)) < 0)
			continue;
		chomp(buf);
		if (strcasecmp(buf, pid))
			continue;
		snprintf(p, sizeof(p), "/sys/bus/usb/devices/%s/busnum", e->d_name);
		if (read_file(p, buf, sizeof(buf)) < 0)
			continue;
		bus = atoi(buf);
		snprintf(p, sizeof(p), "/sys/bus/usb/devices/%s/devnum", e->d_name);
		if (read_file(p, buf, sizeof(buf)) < 0)
			continue;
		dev = atoi(buf);
		snprintf(out, outsz, "/dev/bus/usb/%03d/%03d", bus, dev);
		closedir(d);
		return 0;
	}
	closedir(d);
	return -1;
}

static int run_cmd(char *const argv[])
{
	int pfd[2];
	pid_t pid;
	int st;
	FILE *fp;
	char line[1024];

	if (pipe(pfd) < 0)
		return -1;
	pid = fork();
	if (pid < 0) {
		close(pfd[0]);
		close(pfd[1]);
		return -1;
	}
	if (pid == 0) {
		close(pfd[0]);
		if (dup2(pfd[1], STDOUT_FILENO) < 0 || dup2(pfd[1], STDERR_FILENO) < 0)
			_exit(127);
		close(pfd[1]);
		execv(argv[0], argv);
		fprintf(stderr, "exec %s: %s\n", argv[0], strerror(errno));
		_exit(127);
	}
	close(pfd[1]);
	fp = fdopen(pfd[0], "r");
	if (fp) {
		while (fgets(line, sizeof(line), fp)) {
			chomp(line);
			if (line[0])
				logmsg("child: %s", line);
		}
		fclose(fp);
	} else {
		close(pfd[0]);
	}
	if (waitpid(pid, &st, 0) < 0)
		return -1;
	if (WIFEXITED(st))
		return WEXITSTATUS(st);
	return -2;
}

static int check_fw_dir(const char *dir, const char **missing_out)
{
	static const char *const req[] = {
		"sbl1.mbn", "tz.mbn", "sdi.mbn", "rpm.mbn",
		"mba.mbn", "qdsp6sw.mbn", "dsp2.mbn", "apps.mbn", "acdb.mbn"
	};
	char path[256];
	int i;

	if (!dir || !dir[0])
		return 0;
	for (i = 0; i < (int)(sizeof(req) / sizeof(req[0])); i++) {
		snprintf(path, sizeof(path), "%s/%s", dir, req[i]);
		if (!file_exists(path)) {
			if (missing_out)
				*missing_out = req[i];
			return 0;
		}
	}
	return 1;
}

int main(int argc, char **argv)
{
	const char *stage = "full";
	const char *fw_dir = FW_DIR_DEFAULT;
	const char *fw_fallback = FW_DIR_FALLBACK;
	const char *sahara = SAHARA_BIN_DEFAULT;
	const char *companion = COMPANION_BIN_DEFAULT;
	const char *missing = NULL;
	int hard_reset = 0;
	int fw_dir_explicit = 0;
	int i, pblrdy, st, ef;
	char usbfs[128], usbfs909e[128], path[256];
	int rc;

	for (i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "--stage") && i + 1 < argc)
			stage = argv[++i];
		else if (!strcmp(argv[i], "--fw-dir") && i + 1 < argc) {
			fw_dir = argv[++i];
			fw_dir_explicit = 1;
		} else if (!strcmp(argv[i], "--fallback-fw-dir") && i + 1 < argc)
			fw_fallback = argv[++i];
		else if (!strcmp(argv[i], "--sahara") && i + 1 < argc)
			sahara = argv[++i];
		else if (!strcmp(argv[i], "--companion") && i + 1 < argc)
			companion = argv[++i];
		else if (!strcmp(argv[i], "--hard-reset"))
			hard_reset = 1;
		else if (!strcmp(argv[i], "--help") || !strcmp(argv[i], "-h")) {
			printf("usage: %s [--stage status|poweron|sahara|runtime|full] [--hard-reset] [--fw-dir DIR] [--fallback-fw-dir DIR] [--sahara BIN] [--companion BIN]\n", argv[0]);
			return 0;
		}
	}
	for (i = 0; i < NOUT; i++)
		out_fd[i] = -1;

	mkdir("/run/g9209-modem", 0755);
	log_open();
	atexit(wakelock_atexit);
	{
		struct sigaction sa;
		memset(&sa, 0, sizeof(sa));
		sa.sa_handler = wakelock_sig_handler;
		sigemptyset(&sa.sa_mask);
		sigaction(SIGTERM, &sa, NULL);
		sigaction(SIGINT, &sa, NULL);
	}
	logmsg("=== g9209-modem-bringup starting (stage=%s hard_reset=%d) ===", stage, hard_reset);

	detect_chips();
	logmsg("GPIO banks found: %d (%s -> %s)", nchips,
	       nchips ? chips[0].bank : "-", nchips ? chips[0].dev : "-");

	if (!strcmp(stage, "status")) {
		dump_inputs();
		return 0;
	}

	/* /dev/disk/by-partlabel symlinks for the Sahara tool / companion */
	mkdir("/dev/disk", 0755);
	mkdir("/dev/disk/by-partlabel", 0755);
	{
		const char *parts[] = { "m9kefs1", "m9kefs2", "m9kefs3" };
		for (i = 0; i < 3; i++) {
			char dst[128], src[128];
			snprintf(src, sizeof(src), "/dev/block/by-name/%s", parts[i]);
			snprintf(dst, sizeof(dst), "/dev/disk/by-partlabel/%s", parts[i]);
			if (!file_exists(dst) && file_exists(src))
				symlink(src, dst);
		}
	}
	mkdir("/data/local/tmp/modem", 0755);
	mkdir("/data/local/tmp/modem/efs-sync", 0755);

	/* Resolve firmware directory (primary -> fallback) */
	if (check_fw_dir(fw_dir, &missing)) {
		logmsg("Using firmware dir: %s", fw_dir);
	} else if (fw_fallback && fw_fallback[0] && strcmp(fw_dir, fw_fallback) != 0 &&
		   check_fw_dir(fw_fallback, &missing)) {
		logmsg("WARN: firmware dir %s incomplete/missing (%s); falling back to %s",
		       fw_dir, missing ? missing : "?", fw_fallback);
		fw_dir = fw_fallback;
	} else if (!fw_dir_explicit && check_fw_dir(FW_DIR_FALLBACK, &missing)) {
		fw_dir = FW_DIR_FALLBACK;
		logmsg("Using fallback firmware dir: %s", fw_dir);
	} else {
		logmsg("ERROR: firmware missing in %s (missing %s) and fallback %s",
		       fw_dir, missing ? missing : "?",
		       (fw_fallback && fw_fallback[0]) ? fw_fallback : "(none)");
		return 1;
	}

	/*
	 * Hold a kernel wakelock across Stage 1-4 bring-up (cold boot, Sahara
	 * upload, PCIe0/EHCI bind, companion startup) so suspend cannot break
	 * the sequence. Released once entering steady-state supervision.
	 */
	wakelock_acquire(WAKELOCK_BRINGUP);

	if (strcmp(stage, "runtime") != 0) {
	/* Unbind stale PCIe0 / EHCI */
	snprintf(path, sizeof(path), "%s/%s", PCIE_DRV, PCIE0_DEV);
	if (file_exists(path))
		write_file(PCIE_DRV "/unbind", PCIE0_DEV);
	snprintf(path, sizeof(path), "%s/%s", EHCI_DRV, EHCI_DEV);
	if (file_exists(path))
		write_file(EHCI_DRV "/unbind", EHCI_DEV);

	logmsg("Stage 1: cold-booting MDM9635...");
	dump_inputs();
	gpio_set_named("AP2MDM_ERRFATAL", 0);
	gpio_set_named("AP2MDM_HSIC_READY", 0);
	gpio_set_named("AP2MDM_VDDMIN", 0);
	gpio_set_named("AP2MDM_HOSTRDY", 0);
	gpio_set_named("MHI_DEVICE_WAKE", 1);
	gpio_set_named("AP2MDM_STATUS", 0);

	gpio_set_named("AP2MDM_SOFT_RESET", 0);
	msleep(hard_reset ? 450 : 50);
	gpio_set_named("AP2MDM_SOFT_RESET", 1);
	msleep(50);
	gpio_set_named("AP2MDM_STATUS", 1);

	pblrdy = 0;
	for (i = 0; i < 100; i++) {
		pblrdy = gpio_get_named("MDM2AP_PBLRDY");
		if (pblrdy == 1)
			break;
		msleep(50);
	}
	logmsg("MDM2AP_PBLRDY=%d", pblrdy);
	msleep(200);

	logmsg("Binding HSIC EHCI (%s)...", EHCI_DEV);
	/* Release AP2MDM_HOSTRDY so ehci-exynos can acquire host-ready-gpios */
	gpio_release_named("AP2MDM_HOSTRDY");
	write_file(EHCI_DRV "/bind", EHCI_DEV);
	usbfs[0] = 0;
	for (i = 0; i < 60; i++) {
		if (find_usb_dev("05c6", "9008", usbfs, sizeof(usbfs)) == 0 &&
		    file_exists(usbfs))
			break;
		usbfs[0] = 0;
		msleep(250);
	}
	if (!usbfs[0]) {
		logmsg("ERROR: 05c6:9008 did not enumerate");
		dump_inputs();
		release_and_arm_restart();
		return 1;
	}
	logmsg("Stage 1 SUCCESS: Qualcomm PBL 05c6:9008 at %s", usbfs);
	if (!strcmp(stage, "poweron"))
		return 0;

	logmsg("Stage 2: running %s %s --fw-dir %s", sahara, usbfs, fw_dir);
	{
		char *av[] = { (char *)sahara, usbfs, "--fw-dir", (char *)fw_dir, NULL };
		rc = run_cmd(av);
	}
	logmsg("sahara exited rc=%d", rc);
	if (rc != 0) {
		release_and_arm_restart();
		return rc ? rc : 1;
	}
	if (!strcmp(stage, "sahara"))
		return 0;
	}

	logmsg("Stage 3: waiting for MDM2AP_STATUS=1 ...");
	for (i = 0; i < 3000; i++) {
		if (gpio_get_named("MDM2AP_STATUS") == 1)
			break;
		msleep(20);
	}
	if (i == 3000) {
		logmsg("ERROR: MDM2AP_STATUS never went HIGH");
		release_and_arm_restart();
		return 1;
	}
	logmsg("MDM2AP_STATUS=1, enabling PCIe0 and binding...");
	/* Release MHI_DEVICE_WAKE so mhi_pci_generic can acquire device-wake-gpios */
	gpio_release_named("MHI_DEVICE_WAKE");
	write_file(PCIE0_PARAM, "1\n");
	write_file(PCIE_DRV "/bind", PCIE0_DEV);

	/* rebind EHCI in runtime mode */
	snprintf(path, sizeof(path), "%s/%s", EHCI_DRV, EHCI_DEV);
	if (file_exists(path)) {
		write_file(EHCI_DRV "/unbind", EHCI_DEV);
		msleep(10);
	}
	/* Set and release AP2MDM_HOSTRDY before bind so ehci-exynos acquires it HIGH */
	gpio_set_named("AP2MDM_HOSTRDY", 1);
	gpio_release_named("AP2MDM_HOSTRDY");
	write_file(EHCI_DRV "/bind", EHCI_DEV);
	gpio_set_named("AP2MDM_HSIC_READY", 0);
	msleep(15);
	gpio_set_named("AP2MDM_HSIC_READY", 1);

	usbfs909e[0] = 0;
	for (i = 0; i < 100; i++) {
		if (file_exists("/dev/wwan0qmi0") &&
		    find_usb_dev("05c6", "909e", usbfs909e, sizeof(usbfs909e)) == 0)
			break;
		usbfs909e[0] = 0;
		msleep(100);
	}
	if (!usbfs909e[0] || !file_exists("/dev/wwan0qmi0")) {
		logmsg("ERROR: MHI/HSIC runtime devices missing (wwan0qmi0=%d, 909e=%s)",
		       file_exists("/dev/wwan0qmi0"), usbfs909e[0] ? usbfs909e : "none");
		release_and_arm_restart();
		return 1;
	}
	logmsg("Runtime devices ready: 05c6:909e at %s, /dev/wwan0qmi0 present", usbfs909e);

	if (!strcmp(stage, "full")) {
		const char *st_chip = chip_for(in_pins[in_idx("MDM2AP_STATUS")].bank);
		const char *ef_chip = chip_for(in_pins[in_idx("MDM2AP_ERRFATAL")].bank);
		char stpath[64], efpath[64], stoff[16], efoff[16];
		pid_t cpid;

		snprintf(stpath, sizeof(stpath), "/dev/%s", st_chip ? st_chip : "gpiochip0");
		snprintf(efpath, sizeof(efpath), "/dev/%s", ef_chip ? ef_chip : "gpiochip0");
		snprintf(stoff, sizeof(stoff), "%d", in_pins[in_idx("MDM2AP_STATUS")].offset);
		snprintf(efoff, sizeof(efoff), "%d", in_pins[in_idx("MDM2AP_ERRFATAL")].offset);

		logmsg("Stage 4: launching companion %s (status %s:%s, errfatal %s:%s)",
		       companion, stpath, stoff, efpath, efoff);
		cpid = fork();
		if (cpid == 0) {
			char *av[] = { (char *)companion, usbfs909e, stpath, stoff, efpath, efoff, NULL };
			execv(companion, av);
			fprintf(stderr, "exec %s: %s\n", companion, strerror(errno));
			_exit(127);
		}
		if (cpid < 0) {
			logmsg("ERROR: fork companion failed");
			release_and_arm_restart();
			return 1;
		}
		msleep(400);
		/* Allow deep sleep during steady-state companion supervision. */
		wakelock_release(WAKELOCK_BRINGUP);
		/*
		 * Supervise the companion without restarting the whole modem.
		 * After an AP suspend/resume the HSIC PHY/EHCI loses its state
		 * and the modem may re-present 05c6:909e; this is expected.
		 * If 909e is gone for a few seconds, rearm only the HSIC side
		 * (EHCI rebind + HSIC_READY/HOSTRDY handshake) while keeping
		 * PCIe/MHI and the modem firmware alive.  The companion itself
		 * reopens the new usbfs node and resumes its URBs.
		 */
		int missing = 0, rearmed = 0;
		for (;;) {
			pid_t w = waitpid(cpid, &st, WNOHANG);
			if (w == cpid) {
				logmsg("companion exited, status=%d",
				       WIFEXITED(st) ? WEXITSTATUS(st) : -1);
				break;
			}
			if (w < 0) {
				logmsg("waitpid(companion): %s", strerror(errno));
				break;
			}
			usbfs909e[0] = 0;
			if (find_usb_dev("05c6", "909e", usbfs909e,
					 sizeof(usbfs909e)) == 0 &&
			    file_exists(usbfs909e)) {
				missing = 0;
				rearmed = 0;
			} else {
				missing++;
				if (missing >= 6) {
					logmsg("HSIC 909e missing %d ticks; rearming EHCI/HSIC_READY (attempt %d)",
					       missing, rearmed + 1);
					wakelock_acquire(WAKELOCK_BRINGUP);
					write_file(EHCI_DRV "/unbind", EHCI_DEV);
					msleep(10);
					gpio_set_named("AP2MDM_HOSTRDY", 1);
					gpio_release_named("AP2MDM_HOSTRDY");
					write_file(EHCI_DRV "/bind", EHCI_DEV);
					gpio_set_named("AP2MDM_HSIC_READY", 0);
					msleep(15);
					gpio_set_named("AP2MDM_HSIC_READY", 1);
					missing = 0;
					rearmed++;
					msleep(1500);
					wakelock_release(WAKELOCK_BRINGUP);
				}
			}
			msleep(500);
		}
		/* Cover init's respawn gap with an auto-expiring wakelock. */
		wakelock_timed(WAKELOCK_RESTART, WAKELOCK_RESTART_MS);
		(void)ef;
	}
	return 0;
}
