#!/bin/bash
# Build the actual patched DBI read path with host-only stubs. No device access.
set -euo pipefail
repo=$(realpath "$(dirname "$0")/..")
src=$(realpath "${1:?path to #16 kernel source}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
rel=drivers/pci/controller/dwc
mkdir -p "$work/$rel"
cp "$src/$rel"/{pcie-designware.c,pcie-designware.h,pci-exynos7420.c} "$work/$rel/"
for change in 0005-g9209-wifi-config-atu 0006-g9209-wifi-dbi-history; do
    patch -p1 --batch --forward --fuzz=0 -s -d "$work" < "$repo/patches/peripheral/$change.patch"
done
file="$work/$rel/pci-exynos7420.c"
cat > "$work/test.c" <<'C'
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
#define __iomem
#define U32_MAX UINT32_MAX
typedef unsigned long long u64;
typedef uint32_t u32;
struct device { void *drvdata; };
struct device_attribute { int attr; };
struct attribute { int v; };
struct attribute_group { struct attribute **attrs; };
#define DEVICE_ATTR_ADMIN_RO(a) struct { struct attribute attr; } dev_attr_##a
#define dev_get_drvdata(d) ((d)->drvdata)
#define dev_warn(d, ...) ((void)0)
#define sysfs_emit_at(p, off, ...) snprintf((p)+(off), 4096-(off), __VA_ARGS__)
#define sysfs_emit(p, ...) sysfs_emit_at(p, 0, __VA_ARGS__)
#define raw_spin_lock_irqsave(lock, flags) do { assert(!*(lock)); *(lock) = 1; (flags)=1; } while (0)
#define raw_spin_unlock_irqrestore(lock, flags) do { assert(*(lock) && (flags)); *(lock)=0; } while (0)
#define dw_pcie_cap_is(pci, name) ((pci)->name)
struct dw_pcie { void *dbi_base, *atu_base; struct device *dev; bool CHECK_CFG_ATU, IATU_UNROLL; };
static int adds, fail, reads, prepared;
static u32 fake_value;
static u64 ticks;
static int devm_device_add_group(struct device *dev, const struct attribute_group *group)
{
	assert(group->attrs[0] && !group->attrs[1]);
	adds++;
	return fail;
}
static u64 ktime_get_ns(void)
{
	assert(!prepared);
	return ++ticks;
}
C
grep -E '^#define[[:space:]]+(PCI_VENDOR_ID|ATU_VIEWPORT_BASE|ATU_REGION_CTRL2|PCIE_MSI_INTR0_STATUS)[[:space:]]' \
    "$work/$rel/pcie-designware.h" >> "$work/test.c"
grep -E '^#define[[:space:]]+PCI_VENDOR_ID[[:space:]]' "$src/include/uapi/linux/pci_regs.h" >> "$work/test.c"
sed -n '/^struct exynos7420_dbi_sample {/,/^struct exynos7420_dbi_history {/p; /^struct exynos7420_dbi_history {/,/^};/{ /^struct exynos7420_dbi_history {/!p; }' "$file" >> "$work/test.c"
cat >> "$work/test.c" <<'C'
struct exynos7420_pcie {
	struct dw_pcie pci;
	unsigned int ch_num;
	int dbi_lock;
	struct exynos7420_dbi_history history;
};
static struct exynos7420_pcie *to_exynos7420_pcie(struct dw_pcie *pci)
{
	return (struct exynos7420_pcie *)pci;
}
static void exynos7420_pcie_dbi_prepare(struct exynos7420_pcie *ep, bool on)
{
	assert(ep->dbi_lock && prepared != on);
	prepared = on;
}
static int dw_pcie_read(void *base, size_t size, u32 *value)
{
	assert(prepared);
	*value = fake_value;
	reads++;
	return 0;
}
C
sed -n '/^static void exynos7420_dbi_record(/,/^static void exynos7420_pcie_write_dbi(/{ /^static void exynos7420_pcie_write_dbi(/!p; }' "$file" >> "$work/test.c"
cat >> "$work/test.c" <<'C'
static void read_one(struct dw_pcie *pci, void *base, u32 offset, size_t size, u32 value)
{
	int previous = reads;
	fake_value = value;
	assert(exynos7420_pcie_read_dbi(pci, base, offset, size) == value);
	assert(!prepared && reads == previous+1);
}
int main(void)
{
	unsigned char dbi[4096], other[4096];
	struct exynos7420_pcie ep = { 0 };
	struct device device = { &ep };
	struct dw_pcie *pci = &ep.pci;
	char buf[4096];
	int previous;

	pci->dbi_base = dbi;
	pci->atu_base = dbi + ATU_VIEWPORT_BASE;
	pci->dev = &device;
	pci->CHECK_CFG_ATU = true;
	exynos7420_dbi_history_init(&ep);
	assert(!ep.history.enabled && !adds);
	read_one(pci, dbi, PCI_VENDOR_ID, 4, U32_MAX);
	ep.ch_num = 1;
	pci->CHECK_CFG_ATU = false;
	exynos7420_dbi_history_init(&ep);
	assert(!ep.history.enabled && !adds);
	pci->CHECK_CFG_ATU = true;
	fail = -1;
	exynos7420_dbi_history_init(&ep);
	assert(!ep.history.enabled && adds==1);
	fail = 0;
	exynos7420_dbi_history_init(&ep);
	assert(ep.history.enabled && adds==2);
	read_one(pci, dbi, 0, 2, 0x144d);
	read_one(pci, dbi, 0x904, 4, U32_MAX);
	read_one(pci, dbi, ATU_REGION_CTRL2, 4, U32_MAX);
	read_one(pci, other, 0, 4, U32_MAX);
	pci->IATU_UNROLL = true;
	read_one(pci, pci->atu_base, ATU_REGION_CTRL2, 4, U32_MAX);
	pci->IATU_UNROLL = false;
	pci->atu_base = other;
	read_one(pci, other, ATU_REGION_CTRL2, 4, U32_MAX);
	pci->atu_base = dbi + ATU_VIEWPORT_BASE;
	assert(!ticks);
	read_one(pci, dbi, 0, 4, 0xa574144d);
	read_one(pci, dbi, 0, 4, 0xa574144d);
	read_one(pci, dbi, PCIE_MSI_INTR0_STATUS, 4, 0);
	read_one(pci, pci->atu_base, ATU_REGION_CTRL2, 4, U32_MAX);
	read_one(pci, dbi, 0, 4, U32_MAX);
	read_one(pci, dbi, 0, 4, U32_MAX);
	read_one(pci, dbi, 0, 4, 0xa574144d);
	read_one(pci, dbi, 0, 4, 0);
	read_one(pci, dbi, 0, 4, U32_MAX);
	assert(ticks == 18);
	previous = reads;
	ssize_t n = wifi_dbi_history_show(&device, NULL, buf);
	assert(n == (ssize_t)strlen(buf) && ticks == 18 && previous == reads && !ep.dbi_lock);
	assert(!strcmp(buf, "v1 monotonic_ns\n"
		       "id 3 4 a574144d 9 10 13 14 a574144d\n"
		       "atu 0 0 00000000 7 8 0 0 00000000\n"
		       "msi 5 6 00000000 0 0 0 0 00000000\n"));
	fputs(buf, stdout);
	return 0;
}
C
cc -std=gnu11 -O2 -Wall -Wextra -Wno-unused-parameter -Werror "$work/test.c" -o "$work/test"
"$work/test"
