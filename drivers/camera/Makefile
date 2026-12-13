# SPDX-License-Identifier: GPL-2.0-only
obj-m := g9209-rear.o
g9209-rear-y := g9209-camera-board.o s5k2p2.o
# The fast 73C2 writer shares the built-in controller's actual bank lock.
CFLAGS_g9209-camera-board.o += -I$(srctree)/drivers/pinctrl/samsung
