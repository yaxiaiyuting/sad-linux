// SPDX-License-Identifier: LGPL-2.1-or-later
/* Compare the serial and parallel 1080p paths using the actual ARM64 library.
 * No camera, device registers or files containing photos are accessed.
 */
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <dirent.h>
#include <fstream>
#include <memory>
#include <sys/mman.h>
#include <unistd.h>

#include <libcamera/base/shared_fd.h>
#include <libcamera/camera.h>
#include <libcamera/formats.h>
#include <libcamera/framebuffer.h>
#include <libcamera/stream.h>

#include "debayer_cpu.h"

using namespace libcamera;

struct Image {
	explicit Image(unsigned int length)
		: fd(memfd_create("preview-test", MFD_CLOEXEC)), size(length),
		  buffer({ { fd, 0, length } })
	{
		assert(fd.isValid() && ftruncate(fd.get(), size) == 0);
		data = mmap(nullptr, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd.get(), 0);
		assert(data != MAP_FAILED);
	}
	~Image() { munmap(data, size); }
	SharedFD fd;
	unsigned int size;
	FrameBuffer buffer;
	void *data;
};

static unsigned helpers()
{
	DIR *tasks = opendir("/proc/self/task");
	assert(tasks);
	unsigned count = 0;
	while (auto *entry = readdir(tasks)) {
		std::string name;
		std::ifstream comm(std::string("/proc/self/task/") + entry->d_name + "/comm");
		if (std::getline(comm, name) && name == "g9209-preview")
			++count;
	}
	closedir(tasks);
	return count;
}

static void waitForHelpers(unsigned expected)
{
	for (int i = 0; i < 50; ++i) {
		if (helpers() == expected)
			return;
		usleep(1000);
	}
	assert(helpers() == expected);
}

static SwIspStats stats(const SharedFD &fd, unsigned int sequence)
{
	SwIspStats result;
	off_t offset = (sequence % kSwIspHistory) * sizeof(result);
	assert(pread(fd.get(), &result, sizeof(result), offset) == sizeof(result));
	assert(result.frame == sequence);
	return result;
}

static void checkStatistics(const SwIspStats &a, const SwIspStats &b, bool rear)
{
	assert(a.sumR_ && a.sumR_ == b.sumR_ && a.sumG_ == b.sumG_ && a.sumB_ == b.sumB_);
	assert(a.yHistogram == b.yHistogram && a.raw10Peaks == b.raw10Peaks);
	assert(a.awbCount && a.awbCount == b.awbCount);
	assert(a.awbR == b.awbR && a.awbG == b.awbG && a.awbB == b.awbB);
	assert(a.focusEnergy == b.focusEnergy && a.focusEdges == b.focusEdges);
	assert(a.focusSamples == b.focusSamples && (a.focusSamples > 0) == rear);
	assert(!rear || (a.focusEnergy && a.focusEdges));
}

static std::unique_ptr<SwStatsCpu> makeStats(bool rear)
{
	auto stats = std::make_unique<SwStatsCpu>();
	stats->enableFocusStats(rear);
	return stats;
}

static void exercise(bool rear, PixelFormat format)
{
	DebayerCpu serial(makeStats(rear), rear, false);
	DebayerCpu parallel(makeStats(rear), rear, true);
	StreamConfiguration input, output;
	input.pixelFormat = formats::SGRBG10;
	input.size = rear ? Size(2664, 1500) : Size(2608, 1960);
	input.stride = input.size.width * 2 + 16;
	input.frameSize = input.stride * input.size.height;
	output.pixelFormat = format;
	output.size = Size(1920, 1080);
	std::tie(output.stride, output.frameSize) = serial.strideAndFrameSize(format, output.size);
	assert(serial.configure(input, { std::ref(output) }) == 0);
	assert(parallel.configure(input, { std::ref(output) }) == 0);
	Image src(input.frameSize), ref(output.frameSize), result(output.frameSize);
	auto &metadata = const_cast<FrameMetadata &>(src.buffer.metadata());
	metadata.status = FrameMetadata::FrameSuccess;
	metadata.planes()[0].bytesused = input.frameSize;
	DebayerParams params{};
	auto &colour = params.colour;
	colour.enabled = true;
	colour.separateLuts = !rear;
	colour.matrix = { 1741, -534, -182, -53, 1161, -90, -323, -180, 1527 };
	for (unsigned int i = 0; i < 1024; ++i) {
		colour.curve[i] = i >> 2;
		colour.redCurve[i] = std::min(i / 3, 255U);
		colour.blueCurve[i] = std::min(i >> 1, 255U);
	}

	unsigned int received = 0, returned = 0;
	parallel.outputBufferReady.connect(&received, [&](FrameBuffer *buffer) {
		assert(buffer == &result.buffer);
		assert(buffer->metadata().sequence == metadata.sequence);
		assert(buffer->metadata().timestamp == metadata.timestamp);
		assert(buffer->metadata().status == FrameMetadata::FrameSuccess);
		assert(buffer->metadata().planes()[0].bytesused == output.frameSize);
		++received;
	});
	parallel.inputBufferReady.connect(&returned, [&](FrameBuffer *buffer) {
		assert(buffer == &src.buffer);
		++returned;
	});
	unsigned int seed = 173;
	double referenceMs = 0, parallelMs = 0;
	for (unsigned int i = 0; i < 5; ++i) {
		const unsigned int frame = kSwIspHistory - 2 + i;
		metadata.sequence = frame + 20;
		metadata.timestamp = 123456789ULL + i * 33333333ULL;
		colour.black = 60 + i;
		auto *raw = static_cast<uint16_t *>(src.data);
		for (unsigned int j = 0; j < input.frameSize / 2; ++j) {
			seed = seed * 1664525U + 1013904223U;
			/* Include edges, saturated highlights and neutral ramps. */
			raw[j] = (j / 1024) % 3 == 0 ? 180 + (seed >> 27) :
				 (j / 1024) % 3 == 1 ? 920 + (seed >> 26) : seed >> 22;
		}
		if (i == 1)
			raw[(input.size.height / 2) * input.stride / 2 + 999] = 1024;
		std::memset(ref.data, 0xe1, ref.size);
		std::memset(result.data, 0x1e, result.size);
		using Clock = std::chrono::steady_clock;
		auto start = Clock::now();
		serial.process(frame, &src.buffer, &ref.buffer, params);
		auto split = Clock::now();
		parallel.process(frame, &src.buffer, &result.buffer, params);
		auto end = Clock::now();
		referenceMs += std::chrono::duration<double, std::milli>(split - start).count();
		parallelMs += std::chrono::duration<double, std::milli>(end - split).count();
		waitForHelpers(1);
		assert(received == i + 1 && returned == i + 1);
		assert(!std::memcmp(ref.data, result.data, result.size));
		checkStatistics(stats(serial.getStatsFD(), frame), stats(parallel.getStatsFD(), frame), rear);
		if (i == 1 || i == 4) {
			parallel.drain();
			parallel.drain();
			waitForHelpers(0);
		}
		if (i == 3) {
			assert(parallel.configure(input, { std::ref(output) }) == 0);
			waitForHelpers(0);
		}
	}
	std::printf("%s %s 5 frames identical including AE/AWB/AF. Serial %.2f ms, parallel %.2f ms\n",
		    rear ? "rear" : "front", format.toString().c_str(), referenceMs / 5, parallelMs / 5);
}

int main()
{
	for (bool rear : { true, false })
		for (PixelFormat format : { formats::ABGR8888, formats::RGB888 })
			exercise(rear, format);
	std::puts("1080p 41472000 pixels verified, two sensors, padded input, reconfigure, drain and restart");
}

