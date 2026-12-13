// SPDX-License-Identifier: GPL-2.0-only
/* Cancel the already configured, idle SM-G9209 rear preview before DQBUF.
 * Run with PipeWire stopped on a verified dual-camera #16 candidate only.
 * Neither map nor store image buffers.
 */
#include <errno.h>
#include <fcntl.h>
#include <linux/videodev2.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

static long long now(void)
{
	struct timespec t;

	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000000LL + t.tv_nsec / 1000;
}

static void checked(int fd, unsigned long request, void *arg, const char *operation)
{
	if (ioctl(fd, request, arg)) {
		perror(operation);
		exit(1);
	}
}

int main(int argc, char **argv)
{
	struct v4l2_capability cap = {};
	struct v4l2_format fmt = { .type = V4L2_BUF_TYPE_VIDEO_CAPTURE };
	struct v4l2_requestbuffers req = {
		.count = 2, .type = V4L2_BUF_TYPE_VIDEO_CAPTURE, .memory = V4L2_MEMORY_MMAP,
	};
	int fd;
	long long begin, running, end;

	if (argc != 2) {
		fprintf(stderr, "Usage: %s /dev/videoN\n", argv[0]);
		return 2;
	}
	fd = open(argv[1], O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) {
		perror("open");
		return 1;
	}
	checked(fd, VIDIOC_QUERYCAP, &cap, "QUERYCAP");
	if (strcmp((char *)cap.driver, "exynos7420-cam") ||
	    strcmp((char *)cap.card, "Exynos 7420 Rear Camera"))
		return 2;
	checked(fd, VIDIOC_G_FMT, &fmt, "G_FMT");
	if (fmt.fmt.pix.width != 2664 || fmt.fmt.pix.height != 1500 ||
	    fmt.fmt.pix.pixelformat != V4L2_PIX_FMT_SGRBG10)
		return 2;
	checked(fd, VIDIOC_REQBUFS, &req, "REQBUFS");
	if (req.count != 2)
		return 2;
	for (unsigned i = 0; i < req.count; i++) {
		struct v4l2_buffer buf = { .index = i, .type = req.type, .memory = req.memory };

		checked(fd, VIDIOC_QBUF, &buf, "QBUF");
	}
	begin = now();
	checked(fd, VIDIOC_STREAMON, &req.type, "STREAMON");
	running = now();
	checked(fd, VIDIOC_STREAMOFF, &req.type, "STREAMOFF");
	end = now();
	close(fd);
	printf("rear 2664x1500 immediate STREAMOFF: start %lld us, shutdown %lld us\n",
	       running - begin, end - running);
	return 0;
}
