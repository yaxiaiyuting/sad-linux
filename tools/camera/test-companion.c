// SPDX-License-Identifier: GPL-2.0-only
/* Exercise the production bulk writer with a changing simulated GPC3 bank. */
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
#define BIT(n) (1U << (n))
#define __iomem
#define PINCFG_TYPE_DAT 0
struct pin_type { u8 reg_offset[1]; };
struct drv { int *pclk; };
struct samsung_pin_bank {
	void *pctl_base;
	unsigned pctl_offset;
	struct pin_type *type;
	int slock;
	struct drv *drvdata;
};
struct rear_board { int *cs; };
static u32 port, sampled, edges, delays, locks;
static bool selected, locked, legacy;
static int clock_users, fail_clock, fail_cs;
#define raw_spin_lock_irqsave(lock, flags) do { \
	assert(!locked && selected && clock_users); \
	locked = true; flags = locks++; port ^= BIT(2); \
} while (0)
#define raw_spin_unlock_irqrestore(lock, flags) do { \
	assert(locked && (flags) + 1 == locks); locked = false; \
} while (0)
#define udelay(n) assert(!locked && (n == 2 || n == 5))
#define ndelay(n) do { assert(locked && n > 0); ++delays; } while (0)
static int clk_enable(int *p) { if (fail_clock) return -EIO; ++*p; return 0; }
static void clk_disable(int *p) { assert(*p == 1); --*p; }
static void comp_spi_xfer(struct rear_board *p, const u8 *data, u8 *rx, size_t len)
{
	assert(p && data && !rx && len && !selected && !clock_users);
	legacy = true;
}
static int gpiod_set_value(int *cs, int value)
{
	assert(cs && clock_users && !locked);
	if (value && fail_cs)
		return -EIO;
	selected = value;
	if (selected)
		port &= ~BIT(5);
	else
		port |= BIT(5);
	return 0;
}

static u32 readl(void *dat)
{
	assert(locked && selected && dat == &port);
	return port;
}

static void writel_relaxed(u32 value, void *dat)
{
	assert(locked && selected && dat == &port && !(value & BIT(5)));
	assert(!((port ^ value) & ~(BIT(4) | BIT(7))));
	if ((value | port) & BIT(4))
		assert(!((value ^ port) & BIT(7)));
	if (value & BIT(4)) {
		assert(!(port & BIT(4)));
		sampled = (sampled << 1) | !!(value & BIT(7));
		edges++;
	}
	port = value;
}

#include "companion.h"

int main(void)
{
	struct pin_type type = {};
	struct drv driver = { &clock_users };
	struct samsung_pin_bank bank = { &port, 0, &type, 0, &driver };
	int cs = 0;
	struct rear_board board = { &cs };
	u8 data[259] = { 0x02, 0x6f, 0x12 };

	for (unsigned i = 0; i < 256; ++i) {
		data[3+i] = i;
		sampled = edges = delays = locks = 0;
		port = 0x5b00aa69;
		assert(comp_upload_packet(&board, &bank, data+3+i, 1) == 0);
		assert(edges == 8 && sampled == i && delays == 16 && locks == 1);
		assert(!selected && !clock_users && !locked && !(port & BIT(4)));
	}
	locks = edges = 0;
	assert(!comp_upload_packet(&board, &bank, data, sizeof(data)));
	assert(locks == 259 && edges == 259 * 8 && sampled == 0xfcfdfeff);
	assert(!legacy && !comp_upload_packet(&board, NULL, data, sizeof(data)) && legacy);
	port |= BIT(4);
	assert(comp_upload_packet(&board, &bank, data, 1) == -EIO);
	port &= ~BIT(4);
	fail_cs = 1;
	assert(comp_upload_packet(&board, &bank, data, 1) == -EIO);
	fail_cs = 0;
	fail_clock = 1;
	assert(comp_upload_packet(&board, &bank, data, 1) == -EIO);
	assert(!selected && !clock_users && !locked && edges == 259 * 8);
	puts("73C2 SPI: 256 byte values, 259-byte packet, bank sharing, fallback and errors passed");
}
