// SPDX-License-Identifier: GPL-2.0
/*
 * g9209-thermal-guard.c
 *
 * Fast userspace safety ceiling for SM-G9209 (Exynos 7420) cluster0-thermal.
 *
 * Why needed:
 *   Kernel #25 cluster0-thermal uses step_wise with 1000 ms polling_delay_passive
 *   and lower=0 on every cooling map, so a sudden burst (>300% CPU) can jump A57
 *   from 50 C to 115 C (HARDWARE PROTECTION shutdown -> frozen display for 60s)
 *   before step_wise finishes ramping state 0->6.
 *
 * What this daemon does:
 *   1. On startup, tightens writable trip_point_0..6_temp on cluster0-thermal
 *      to 68 / 74 / 80 / 85 / 90 / 95 / 100 C (15-20 C margin below 115 C).
 *   2. Samples cluster0-thermal every 200 ms when screen is On (2000 ms when Off):
 *        - >= 88 C (level 1): cap A57 <= 1400 MHz
 *        - >= 93 C (level 2): cap A57 <= 1000/1200 MHz, A53 <= 1000 MHz, GPU <= 544 MHz
 *        - >= 98 C (level 3): emergency clamp A57 <= 800 MHz, A53 <= 600 MHz, GPU <= 266 MHz
 *      Hysteresis (-8 C) steps back down cleanly and restores full hardware limits
 *      when cool (< 80 C) and screen is On (never overriding screen-off DVFS).
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define GPU_MAX_PATH "/sys/class/devfreq/14ac0000.gpu/max_freq"
#define GPU_MIN_PATH "/sys/class/devfreq/14ac0000.gpu/min_freq"
#define A53_MIN_PATH "/sys/devices/system/cpu/cpufreq/policy0/scaling_min_freq"
#define A53_MAX_PATH "/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq"
#define A53_HWMAX    "/sys/devices/system/cpu/cpufreq/policy0/cpuinfo_max_freq"
#define A57_MIN_PATH "/sys/devices/system/cpu/cpufreq/policy1/scaling_min_freq"
#define A57_MAX_PATH "/sys/devices/system/cpu/cpufreq/policy1/scaling_max_freq"
#define A57_HWMAX    "/sys/devices/system/cpu/cpufreq/policy1/cpuinfo_max_freq"

static volatile sig_atomic_t g_stop;

static void on_sig(int s)
{
	(void)s;
	g_stop = 1;
}

static bool read_str(const char *path, char *buf, size_t len)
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

static long read_long(const char *path, long fallback)
{
	char buf[64];

	if (!read_str(path, buf, sizeof(buf)))
		return fallback;
	return strtol(buf, NULL, 10);
}

static void write_long(const char *path, long val)
{
	char buf[32];
	int fd = open(path, O_WRONLY);
	int len;

	if (fd < 0)
		return;
	len = snprintf(buf, sizeof(buf), "%ld\n", val);
	if (len > 0)
		(void)write(fd, buf, (size_t)len);
	close(fd);
}

static bool find_cluster0_zone(char *out, size_t len)
{
	DIR *d = opendir("/sys/class/thermal");
	struct dirent *de;
	char p[320], type[64];

	if (!d)
		return false;
	while ((de = readdir(d))) {
		if (strncmp(de->d_name, "thermal_zone", 12) != 0)
			continue;
		snprintf(p, sizeof(p), "/sys/class/thermal/%s/type", de->d_name);
		if (read_str(p, type, sizeof(type)) && strcmp(type, "cluster0-thermal") == 0) {
			snprintf(out, len, "/sys/class/thermal/%s", de->d_name);
			closedir(d);
			return true;
		}
	}
	closedir(d);
	return false;
}

static bool screen_is_on(void)
{
	DIR *d = opendir("/sys/class/drm");
	struct dirent *de;
	char p[320], val[32];

	if (!d)
		return true;
	while ((de = readdir(d))) {
		if (strncmp(de->d_name, "card", 4) != 0 || !strchr(de->d_name, '-'))
			continue;
		snprintf(p, sizeof(p), "/sys/class/drm/%s/status", de->d_name);
		if (!read_str(p, val, sizeof(val)) || strcmp(val, "connected") != 0)
			continue;
		snprintf(p, sizeof(p), "/sys/class/drm/%s/dpms", de->d_name);
		if (read_str(p, val, sizeof(val))) {
			closedir(d);
			return strcmp(val, "On") == 0;
		}
	}
	closedir(d);
	return true;
}

static void tune_kernel_trips(const char *zone_dir)
{
	static const long trips[7] = { 68000, 74000, 80000, 85000, 90000, 95000, 100000 };
	char p[384], type[32];

	for (int i = 0; i < 7; i++) {
		snprintf(p, sizeof(p), "%s/trip_point_%d_type", zone_dir, i);
		if (!read_str(p, type, sizeof(type)) || strcmp(type, "passive") != 0)
			continue;
		snprintf(p, sizeof(p), "%s/trip_point_%d_temp", zone_dir, i);
		write_long(p, trips[i]);
	}
}

static void apply_level(int level, long a53_hwmax, long a57_hwmax)
{
	if (level == 0) {
		if (screen_is_on()) {
			write_long(A57_MAX_PATH, a57_hwmax);
			write_long(A53_MAX_PATH, a53_hwmax);
			write_long(GPU_MAX_PATH, 700000000L);
		}
		return;
	}
	if (level == 1) {
		if (read_long(A57_MIN_PATH, 800000L) > 1400000L)
			write_long(A57_MIN_PATH, 1200000L);
		write_long(A57_MAX_PATH, 1400000L);
		write_long(A53_MAX_PATH, a53_hwmax);
		write_long(GPU_MAX_PATH, 700000000L);
	} else if (level == 2) {
		if (read_long(A57_MIN_PATH, 800000L) > 1200000L)
			write_long(A57_MIN_PATH, 800000L);
		if (read_long(A53_MIN_PATH, 600000L) > 1000000L)
			write_long(A53_MIN_PATH, 600000L);
		write_long(A57_MAX_PATH, 1200000L);
		write_long(A53_MAX_PATH, 1000000L);
		if (read_long(GPU_MIN_PATH, 266000000L) > 544000000L)
			write_long(GPU_MIN_PATH, 266000000L);
		write_long(GPU_MAX_PATH, 544000000L);
	} else {
		if (read_long(A57_MIN_PATH, 800000L) > 800000L)
			write_long(A57_MIN_PATH, 800000L);
		if (read_long(A53_MIN_PATH, 600000L) > 600000L)
			write_long(A53_MIN_PATH, 600000L);
		write_long(A57_MAX_PATH, 800000L);
		write_long(A53_MAX_PATH, 600000L);
		if (read_long(GPU_MIN_PATH, 266000000L) > 266000000L)
			write_long(GPU_MIN_PATH, 266000000L);
		write_long(GPU_MAX_PATH, 266000000L);
	}
}

int main(void)
{
	struct sigaction sa;
	char zone_dir[320], temp_path[384];
	long a53_hwmax = read_long(A53_HWMAX, 1400000L);
	long a57_hwmax = read_long(A57_HWMAX, 2100000L);
	int level = 0;

	setvbuf(stderr, NULL, _IOLBF, 0);
	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_sig;
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);

	if (!find_cluster0_zone(zone_dir, sizeof(zone_dir))) {
		fprintf(stderr, "g9209-thermal-guard: cluster0-thermal not found\n");
		return 1;
	}
	snprintf(temp_path, sizeof(temp_path), "%s/temp", zone_dir);
	tune_kernel_trips(zone_dir);
	fprintf(stderr, "g9209-thermal-guard: monitoring %s (a53=%ld a57=%ld)\n",
		temp_path, a53_hwmax, a57_hwmax);

	while (!g_stop) {
		long t = read_long(temp_path, 45000L);
		int next = level;

		if (t >= 98000L)
			next = 3;
		else if (t >= 93000L && level < 2)
			next = 2;
		else if (t >= 88000L && level < 1)
			next = 1;
		else if (level == 3 && t <= 90000L)
			next = 2;
		else if (level == 2 && t <= 84000L)
			next = 1;
		else if (level == 1 && t <= 78000L)
			next = 0;

		if (next != level) {
			fprintf(stderr, "g9209-thermal-guard: temp=%ld mC level %d -> %d\n",
				t, level, next);
			level = next;
			apply_level(level, a53_hwmax, a57_hwmax);
		} else if (level >= 2) {
			/* Re-assert clamp in case another writer bumped scaling_max_freq */
			apply_level(level, a53_hwmax, a57_hwmax);
		}

		usleep((level > 0 || screen_is_on()) ? 200000 : 2000000);
	}

	if (level > 0)
		apply_level(0, a53_hwmax, a57_hwmax);
	return 0;
}
