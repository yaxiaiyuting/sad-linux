#!/bin/bash
# Count software writes implied by one #16 ID pair. Host-side stubs only.
set -euo pipefail
src=$(realpath "${1:?path to #16 kernel source}")
dtb=$(realpath "${2:?path to the #16 DTB}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
dwc=$src/drivers/pci/controller/dwc
h=$dwc/pcie-designware.h
c=$dwc/pcie-designware.c
exynos=$dwc/pci-exynos7420.c
python3 -IB - "$dtb" "$dwc" <<'PY'
from pathlib import Path
import subprocess, sys
dtb, dwc = sys.argv[1], Path(sys.argv[2])
def prop(key, fmt='x'):
    raw=subprocess.check_output(['fdtget','-t',fmt,dtb,'/pcie@157b0000',key],text=True)
    return [int(s,16) for s in raw.split()] if fmt=='x' else raw.split()
i=prop('reg-names','s').index('config')*4
assert prop('reg')[i:i+4]==[0,0x1c000000,0,4096]
assert prop('bus-range')==[0,255]
assert prop('ranges')==[0x82000000,0,0x1c011000,0,0x1c011000,0,0x3feefff]
host=(dwc/'pcie-designware-host.c').read_text()
assert 'if (!IS_256MB_ALIGNED(config_res->start))' in host
assert 'pp->bridge->child_ops = &dw_child_pcie_ops;' in host
assert 'pp->bridge->child_ops' not in (dwc/'pci-exynos7420.c').read_text()
print('#16 config 0x1c000000 size 4096, not 256 MiB aligned, memory range only')
PY
cat > "$work/test.c" <<'C'
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdbool.h>
#define BIT(x) (1U << (x))
#define __iomem
#define upper_32_bits(x) ((u32)((x) >> 32))
#define lower_32_bits(x) ((u32)(x))
#define IS_ALIGNED(x,a) (!((x) & ((a)-1)))
#define dev_err(...) ((void)0)
#define dw_pcie_ver_is_ge(pci,ver) ((pci)->newer)
#define dw_pcie_cap_is(pci,cap) 0
#define ATU_UNROLL_BASE(dir, idx) 0
#define raw_spin_lock_irqsave(p,f) do {assert(!*(p)); *(p) = (f) = 1;} while (0)
#define raw_spin_unlock_irqrestore(p,f) do {assert(*(p) && (f)); *(p) = 0;} while (0)
#define mdelay(ms) (delay += (ms))
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
struct dw_pcie;
struct ops {
	u32 (*read_dbi)(struct dw_pcie *,void *,u32,size_t);
	void (*write_dbi)(struct dw_pcie *,void *,u32,size_t,u32);
};
struct dw_pcie {
	void *dbi_base,*atu_base;
	struct ops *ops;
	int num_ob_windows, region_align;
	u64 region_limit;
	bool newer;
};
struct exynos7420_pcie {struct dw_pcie pci; void *elbi_base; int dbi_lock;};
#define to_exynos7420_pcie(p) ((struct exynos7420_pcie *)(p))
static u8 dbi[4096], elbi[4096];
static int writes, reads, select_count, elbi_count, delay, retries_wanted;
C
grep -E '^#define EXYNOS7420_PCIE_APP_REQ_EXIT_L1(_MODE)?[[:space:]]' "$exynos" >> "$work/test.c"
grep -E '^#define PCIE_TLP_TYPE_(CFG0_RDWR|MSG)[[:space:]]' "$src/drivers/pci/pci.h" >> "$work/test.c"
grep -E '^#define[[:space:]]+(IATU_VIEWPORT|ATU_VIEWPORT_BASE|ATU_REGION_DIR_OB|LINK_WAIT_MAX_IATU_RETRIES|LINK_WAIT_IATU)[[:space:]]' "$h" >> "$work/test.c"
sed -n '/^#define ATU_REGION_CTRL1[[:space:]]/,/^#define ATU_UPPER_LIMIT[[:space:]]/p; /^struct dw_pcie_ob_atu_cfg {/,/^};/p' "$h" >> "$work/test.c"
cat >> "$work/test.c" <<'C'
static void writel(u32 value, void *ptr)
{
	const int mode = EXYNOS7420_PCIE_APP_REQ_EXIT_L1_MODE;
	const int req = EXYNOS7420_PCIE_APP_REQ_EXIT_L1;
	const int offset[] = {req,mode,mode,req};
	assert(ptr == elbi+offset[elbi_count%4] && value == !(elbi_count%2));
	elbi_count++;
}
static int dw_pcie_read(void *ptr, size_t size, u32 *value)
{
	assert(size==4 && elbi_count%4==2);
	if (!reads)
		assert(ptr==dbi);
	else
		assert(ptr==dbi+ATU_VIEWPORT_BASE+ATU_REGION_CTRL2);
	*value = reads ? (reads<=retries_wanted ? 0 : ATU_ENABLE) : 0xa574144d;
	reads++;
	return 0;
}
static int dw_pcie_write(void *ptr, size_t size, u32 val)
{
	assert(size==4 && elbi_count%4==2);
	if (ptr==dbi+IATU_VIEWPORT) {
		assert(!val);
		select_count++;
	}
	writes++;
	return 0;
}
C
sed -n '/^static void exynos7420_pcie_dbi_prepare(/,/^}$/p; /^static u32 exynos7420_pcie_read_dbi(/,/^}$/p; /^static void exynos7420_pcie_write_dbi(/,/^}$/p' "$exynos" >> "$work/test.c"
sed -n '/^u32 dw_pcie_read_dbi(/,/^}$/p; /^void dw_pcie_write_dbi(/,/^}$/p' "$c" >> "$work/test.c"
sed -n '/^static inline void dw_pcie_writel_dbi(/,/^}$/p' "$h" >> "$work/test.c"
sed -n '/^static inline void __iomem \*dw_pcie_select_atu(/,/^int dw_pcie_prog_outbound_atu(/{ /^int dw_pcie_prog_outbound_atu(/!p; }; /^int dw_pcie_prog_outbound_atu(/,/^}$/p' "$c" >> "$work/test.c"
cat >> "$work/test.c" <<'C'
int main(void)
{
	struct ops ops = {exynos7420_pcie_read_dbi,exynos7420_pcie_write_dbi};
	struct exynos7420_pcie ep = {.elbi_base=elbi};
	struct dw_pcie *pci = &ep.pci;
	struct dw_pcie_ob_atu_cfg atu = {.type=PCIE_TLP_TYPE_CFG0_RDWR,
		.parent_bus_addr=0x1c000000, .pci_addr=0x1000000, .size=4096};
	pci->ops=&ops;
	pci->dbi_base=dbi;
	pci->atu_base=dbi+ATU_VIEWPORT_BASE;
	pci->num_ob_windows=3;
	pci->region_limit=0xffffffff;
	pci->region_align=4096;
	for (int version=0;version<2;version++) {
		for (retries_wanted=0;retries_wanted<=1;retries_wanted++) {
			select_count=reads=writes=elbi_count=delay=0;
			pci->newer=version;
			assert(dw_pcie_read_dbi(pci,0,4)==0xa574144d);
			assert(!dw_pcie_prog_outbound_atu(pci,&atu));
			assert(!ep.dbi_lock && elbi_count == 4*(writes+reads));
			assert(reads==2+retries_wanted && select_count==8+version+retries_wanted);
			assert(writes==15+2*version+retries_wanted && delay==9*retries_wanted);
			printf("upper-limit-write=%d poll-delay=%dms viewport-writes=%d DBI-writes=%d DBI-reads=%d ELBI-writes=%d\n",
			       version,delay,select_count,writes,reads,elbi_count);
		}
	}
}
C
cc -std=gnu11 -O2 -Wall -Wextra -Werror "$work/test.c" -o "$work/test"
"$work/test"
