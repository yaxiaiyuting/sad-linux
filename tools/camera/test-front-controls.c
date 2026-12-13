// SPDX-License-Identifier: GPL-2.0-only
/* Exercise the actual S5K4E6 control functions with the kernel CCI error convention. */
#include <assert.h>
#include <errno.h>
#include <linux/videodev2.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

typedef uint32_t u32;
typedef uint16_t u16;
#define CCI_REG8(x) ((x) | 0x10000U)
#define CCI_REG16(x) ((x) | 0x20000U)
#define min_t(type, a, b) ((type)(a) < (type)(b) ? (type)(a) : (type)(b))
#define container_of(ptr, type, member) ((type *)(ptr))

struct v4l2_ctrl {
	void *handler;
	u32 id;
	int val;
};

struct mode { u32 height; };
struct s5k4e6 {
	struct mode *mode;
	struct v4l2_ctrl *exposure;
	void *regmap;
	bool controls_live;
};

static struct { u32 reg, value; } writes[4];
static unsigned count, fail;

static int cci_write(void *map, u32 reg, u32 value, int *err)
{
	int ret;

	assert(map == writes);
	if (err && *err)
		return *err;
	assert(count < 4);
	writes[count].reg = reg;
	writes[count++].value = value;
	ret = count == fail ? -EIO : 0;
	if (err)
		*err = ret;
	return ret;
}

static int __v4l2_ctrl_modify_range(struct v4l2_ctrl *ctrl, int min, int max, int step, int def)
{
	assert(ctrl && min == 4 && max == 1052 && step == 1 && def == 256);
	return 0;
}

#include "front-controls.h"

static void test_pair(struct v4l2_ctrl *ctrl, u32 id, int value, u32 reg, u32 other)
{
	ctrl->id = id;
	ctrl->val = value;
	for (fail = 0; fail <= 4; fail++) {
		count = 0;
		assert(s5k4e6_set_ctrl(ctrl) == (fail ? -EIO : 0));
		assert(count == (fail && fail < 4 ? fail + 1 : 4));
		assert(writes[0].reg == CCI_REG8(0x0104) && writes[0].value == 1);
		assert(writes[count - 1].reg == CCI_REG8(0x0104) && !writes[count - 1].value);
		if (count >= 3)
			assert(writes[1].reg == CCI_REG16(reg) && writes[1].value == (u32)value);
		if (count == 4)
			assert(writes[2].reg == CCI_REG16(other) && writes[2].value == (u32)value);
	}
}

int main(void)
{
	struct mode mode = { .height = 980 };
	struct s5k4e6 sensor = { .mode = &mode, .regmap = writes };
	struct v4l2_ctrl ctrl = { &sensor, V4L2_CID_EXPOSURE, 768 };

	sensor.exposure = &ctrl;
	assert(!s5k4e6_set_ctrl(&ctrl) && !count);
	sensor.controls_live = true;
	for (int n = 4; n <= 2032; n++)
		test_pair(&ctrl, V4L2_CID_EXPOSURE, n, 0x0202, 0x021e);
	for (int n = 32; n <= 512; n++)
		test_pair(&ctrl, V4L2_CID_ANALOGUE_GAIN, n, 0x0204, 0x0220);
	fail = count = 0;
	ctrl.id = V4L2_CID_VBLANK;
	ctrl.val = 80;
	assert(!s5k4e6_set_ctrl(&ctrl) && count == 1);
	assert(writes[0].reg == CCI_REG16(0x0340) && writes[0].value == 1060);
	puts("S5K4E6: paired exposure/gain, hold release on errors and VBLANK passed");
}
