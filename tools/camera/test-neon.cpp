/* SPDX-License-Identifier: LGPL-2.1-or-later */
/* Compare the SM-G9209 vector prefix with the scalar ISP, including its rounding. */
#include <cassert>
#include <cstdio>
#include <random>
#include <vector>

#include "g9209_neon.h"

using libcamera::Raw10Colour;
using libcamera::g9209::convertLine;

template<bool greenFirst, bool alpha>
static int checkLine(const Raw10Colour &colour, bool swap, const uint16_t *p,
                     const uint16_t *c, const uint16_t *n, int width, int expected)
{
	constexpr int stride = alpha ? 4 : 3;
	std::vector<uint8_t> actual(width * stride + 2, 0x5a);
	auto reference = actual;
	int count = convertLine<greenFirst, alpha>(colour, swap, actual.data() + 1,
	                                           p, c, n, width);
#if defined(__aarch64__) && defined(__ARM_NEON)
	assert(count == expected);
#else
	assert(count == 0);
#endif
	for (int i = 0; i < count; ++i) {
		int h = c[i - 1] + c[i + 1];
		int v = p[i] + n[i];
		int diag = (p[i - 1] + p[i + 1] + n[i - 1] + n[i + 1]) / 4;
		uint8_t *pixel = &reference[1 + i * stride];
		if (greenFirst && !(i & 1))
			colour.convert(pixel, v / 2, c[i], h / 2, swap);
		else if (greenFirst)
			colour.convert(pixel, diag, (h + v) / 4, c[i], swap);
		else if (!(i & 1))
			colour.convert(pixel, c[i], (h + v) / 4, diag, swap);
		else
			colour.convert(pixel, h / 2, c[i], v / 2, swap);
		if (alpha)
			pixel[3] = 255;
	}
	assert(actual == reference); /* Includes both guards and the unconverted tail. */
	return count;
}

int main()
{
	std::mt19937 random(9209);
	Raw10Colour colour;
	colour.enabled = true;
	for (auto &entry : colour.curve)
		entry = random();
	unsigned int tested = 0;
	for (int round = 0; round < 512; ++round) {
		const int width = round % 64;
		std::vector<uint16_t> rows[3];
		for (auto &row : rows) {
			row.resize(width + 2);
			for (auto &s : row) {
				switch ((round / 64) % 4) {
				case 0: s = random() % 1024; break;
				case 1: s = 895 + random() % 129; break;
				case 2: s = (random() & 1) ? 1023 : 0; break;
				case 3: s = 60 + random() % 10; break;
				}
			}
		}
		colour.black = round % 3 ? 64 : random() % 896;
		colour.matrix = { 1748, -632, -92, -243, 1590, -323, 112, -587, 1499 };
		if (round >= 256) {
			for (auto &m : colour.matrix)
				m = static_cast<int>(random() % 65536) - 32768;
			colour.matrix[0] = INT16_MAX;
			colour.matrix[8] = INT16_MIN;
		}
		for (bool swap : { false, true }) {
			auto run = [&](auto line) {
				tested += line(colour, swap, rows[0].data() + 1, rows[1].data() + 1,
				               rows[2].data() + 1, width, width & ~7);
			};
			run(checkLine<false, false>);
			run(checkLine<false, true>);
			run(checkLine<true, false>);
			run(checkLine<true, true>);
		}
	}
	uint16_t row[18]{};
	auto test = [&](int prefix) {
		checkLine<true, false>(colour, false, row + 1, row + 1, row + 1, 16, prefix);
	};
	row[17] = 1024;
	test(8);
	row[17] = 0;
	colour.matrix[0] = 32768;
	test(0);
	colour.matrix[0] = 1024;
	colour.separateLuts = true;
	test(0);
	colour.separateLuts = false;
	colour.black = 896;
	test(0);
	colour.black = 64;
	colour.enabled = false;
	test(0);
	std::printf("RAW10 scalar match: %u vector pixels, guards and fallback OK\n", tested);
}
