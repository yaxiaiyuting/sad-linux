#!/bin/bash
# Run the actual DWC readback loop on a host, with mocked register values.
set -euo pipefail
repo=$(realpath "$(dirname "$0")/..")
src=$(realpath "${1:?path to #16 kernel source}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
rel=drivers/pci/controller/dwc
mkdir -p "$work/$rel"
cp "$src/$rel"/{pcie-designware.c,pcie-designware.h,pci-exynos7420.c} "$work/$rel/"
dwc=$work/$rel
cat > "$work/test.c" <<'C'
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
#define U32_MAX UINT32_MAX
#define BIT(x) (1U << (x))
#define unlikely(x) (x)
#define dw_pcie_cap_is(p, flag) ((p)->enabled)
#define dw_pcie_cap_set(p, flag) ((p)->enabled = 1)
#define of_machine_is_compatible(s) (!strcmp(board, (s)))
#define dev_err_once(d, ...) (++reports)
#define dev_err(d, ...) (++timeouts)
#define mdelay(x) (++delays)
#define dw_pcie_readl_atu_ob(p, i, reg) (samples[reads++])
struct endpoint { unsigned int ch_num; };
struct controller { int enabled; };
struct region { unsigned int type; };
static unsigned int reports, timeouts, delays, reads;
#include "test.h"
static u32 samples[LINK_WAIT_MAX_IATU_RETRIES];
#include "test.h"

static int check(unsigned int channel, const char *board, unsigned int type,
                 u32 first, u32 next)
{
    struct controller ctrl = {0}, *pci = &ctrl;
    struct endpoint end = {channel}, *ep = &end;
    struct region region = {type}, *atu = &region;
    u32 retries, val;
    (void)pci; (void)ep; (void)atu; (void)board;
    reports = timeouts = delays = reads = 0;
    memset(samples, 0, sizeof(samples));
    samples[0] = first;
    samples[1] = next;
#include "poll.inc"
}

int main(void)
{
    const char *board = "samsung,zeroflte";
    for (unsigned int type = PCIE_TLP_TYPE_CFG0_RDWR; type <= PCIE_TLP_TYPE_CFG1_RDWR; ++type) {
        assert(!check(1, board, type, ATU_ENABLE, 0));
        assert(reads == 1 && !reports && !delays);
        assert(!check(1, board, type, 0, ATU_ENABLE));
        assert(reads == 2 && !reports && delays == 1);
        assert(check(1, board, type, 0, 0) == -ETIMEDOUT);
        assert(timeouts == 1 && reads == LINK_WAIT_MAX_IATU_RETRIES);
        assert(!check(0, board, type, U32_MAX, 0) && !reports);
        assert(!check(1, "other", type, U32_MAX, 0) && !reports);
        assert(check(1, board, type, U32_MAX, ATU_ENABLE) == (PATCHED ? -EIO : 0));
        assert(reads == 1 && reports == PATCHED && !timeouts && !delays);
        assert(check(1, board, type, 0, U32_MAX) == (PATCHED ? -EIO : 0));
        assert(reads == 2 && reports == PATCHED && delays == 1);
    }
    assert(!check(1, board, 0, U32_MAX, 0) && !reports);
    assert(!check(1, board, 2, U32_MAX, 0) && !reports);
    puts(PATCHED ? "0005: Wi-Fi CFG0/CFG1 reject 0xffffffff with -EIO" :
                   "baseline: 0xffffffff satisfies ATU_ENABLE");
    return 0;
}
C
grep -E '^#define PCIE_TLP_TYPE_CFG[01]_RDWR[[:space:]]' "$src/drivers/pci/pci.h" > "$work/test.h"
grep -E '^#define +((ATU_ENABLE)|(LINK_WAIT_MAX_IATU_RETRIES))[[:space:]]' "$dwc/pcie-designware.h" >> "$work/test.h"
for patched in 0 1; do
    if (( patched )); then
        patch -s --batch --forward --fuzz=0 -p1 -d "$work" \
            < "$repo/patches/peripheral/0005-g9209-wifi-config-atu.patch"
    fi
    sed -n '/if (ep->ch_num == 1 && of_machine_is_compatible/,/dw_pcie_cap_set(pci, CHECK_CFG_ATU);/p' \
        "$dwc/pci-exynos7420.c" > "$work/poll.inc"
    sed -n '/^int dw_pcie_prog_outbound_atu(/,/^}$/p' "$dwc/pcie-designware.c" |
        sed -n '/for (retries = 0; retries < LINK_WAIT_MAX_IATU_RETRIES/,/^}$/ { /^}$/!p; }' >> "$work/poll.inc"
    "${HOSTCC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -DPATCHED="$patched" "$work/test.c" -o "$work/test"
    "$work/test"
done
