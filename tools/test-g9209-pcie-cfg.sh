#!/bin/bash
# Test the actual CFG0 wait loop, child ID wrapper, and cached report on the host.
set -euo pipefail
repo=$(realpath "$(dirname "$0")/..")
src=$(realpath "${1:?path to #16 kernel source}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
rel=drivers/pci/controller/dwc
dwc="$work/$rel"
mkdir -p "$dwc"
cp "$src/$rel"/{pcie-designware.c,pcie-designware-host.c,pcie-designware.h,pci-exynos7420.c} "$dwc/"
for change in 0005-g9209-wifi-config-atu 0006-g9209-wifi-dbi-history 0007-g9209-wifi-cfg-waits; do
    patch -p1 --batch --forward --fuzz=0 -s -d "$work" < "$repo/patches/peripheral/$change.patch"
done
cat > "$work/test.c" <<'C'
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
typedef uint32_t u32;
typedef unsigned long long u64;
#define BIT(n) (1U<<(n))
#define U32_MAX UINT32_MAX
#define unlikely(x) (x)
#define dw_pcie_cap_is(p, flag) ((p)->check)
#define atomic_read(p) (*(p))
#define atomic_inc(p) (++*(p))
#define dev_err_once(d, ...) ((void)0)
#define dev_err(d, ...) ((void)0)
#define mdelay(ms) (ticks += (ms)*1000000ULL)
#define dw_pcie_readl_atu_ob(p, idx, reg) (values[reads++])
#define dev_get_drvdata(dev) ((dev)->data)
#define sysfs_emit_at(p, off, ...) snprintf((p)+(off), 4096-(off), __VA_ARGS__)
#define sysfs_emit(p, ...) sysfs_emit_at(p, 0, __VA_ARGS__)
#define raw_spin_lock_irqsave(p, f) do { assert(!*(p)); *(p) = (f) = 1; } while (0)
#define raw_spin_unlock_irqrestore(p, f) do { assert(*(p) && (f)); *(p) = 0; } while (0)
C
grep -E '^#define PCIE_TLP_TYPE_CFG[01]_RDWR[[:space:]]' "$src/drivers/pci/pci.h" >> "$work/test.c"
grep -E '^#define[[:space:]]+(LINK_WAIT_IATU|LINK_WAIT_MAX_IATU_RETRIES|ATU_ENABLE)[[:space:]]' "$dwc/pcie-designware.h" >> "$work/test.c"
grep -E '^#define[[:space:]]+PCI_VENDOR_ID[[:space:]]' "$src/include/uapi/linux/pci_regs.h" >> "$work/test.c"
grep -E '^#define[[:space:]]+PCIBIOS_(SUCCESSFUL|DEVICE_NOT_FOUND)[[:space:]]' "$src/include/linux/pci.h" >> "$work/test.c"
sed -n '/^struct dw_pcie_cfg_id {/,/^};/p' "$dwc/pcie-designware.h" >> "$work/test.c"
cat >> "$work/test.c" <<'C'
struct dw_pcie;
struct ops { void (*cfg_id)(struct dw_pcie *, const struct dw_pcie_cfg_id *); };
struct dw_pcie { bool check; u32 cfg0_waits; struct ops *ops; };
struct pci_bus { int number; struct dw_pcie *pci; };
struct device { void *data; };
struct device_attribute { int dummy; };
struct exynos7420_dbi_history { struct dw_pcie_cfg_id prev_id, wait_id, bad_id; bool enabled; };
struct exynos7420_pcie { struct dw_pcie pci; struct exynos7420_dbi_history history; int dbi_lock; };
#define to_exynos7420_pcie(pci) ((struct exynos7420_pcie *)(pci))
static u32 values[LINK_WAIT_MAX_IATU_RETRIES], endpoint;
static unsigned int type, reads, generic, loads;
static u64 ticks;
static u64 ktime_get_ns(void) { return ++ticks; }
static int atu_poll(struct dw_pcie *pci)
{
	struct { unsigned int type; } region = {type}, *atu = &region;
	u32 val, retries;
C
sed -n '/^int dw_pcie_prog_outbound_atu(/,/^}$/p' "$dwc/pcie-designware.c" |
    sed -n '/for (retries = 0; retries < LINK_WAIT_MAX_IATU_RETRIES/,/^}$/p' >> "$work/test.c"
cat >> "$work/test.c" <<'C'
static int pci_generic_config_read(struct pci_bus *bus, unsigned int fn, int off, int size, u32 *val)
{
	generic++;
	reads = 0;
	if (atu_poll(bus->pci))
		return PCIBIOS_DEVICE_NOT_FOUND;
	loads++;
	*val = endpoint;
	return PCIBIOS_SUCCESSFUL;
}
C
sed -n '/^static void exynos7420_cfg_id(/,/^static DEVICE_ATTR_ADMIN_RO(wifi_cfg_history)/{ /^static DEVICE_ATTR_ADMIN_RO/!p; }' \
    "$dwc/pci-exynos7420.c" >> "$work/test.c"
sed -n '/^static int dw_pcie_read_cfg_id(/,/^}$/p' "$dwc/pcie-designware-host.c" >> "$work/test.c"
cat >> "$work/test.c" <<'C'
int main(void)
{
	struct ops ops = {exynos7420_cfg_id};
	struct exynos7420_pcie ep = {.pci.ops = &ops};
	struct exynos7420_dbi_history *h = &ep.history;
	struct dw_pcie *pci = &ep.pci;
	struct pci_bus bus = {1,pci};
	struct device device = {&ep};
	char buf[4096], copy[4096];
	unsigned int count;
	u32 val;
	u64 time;
#define READ() dw_pcie_read_cfg_id(pci, &bus, 0, 0, 4, &val)
	type = PCIE_TLP_TYPE_CFG0_RDWR;
	endpoint = 0x43e914e4;
	values[1] = ATU_ENABLE;
	assert(!READ() && !pci->cfg0_waits && ticks == 9000000);
	pci->check = true;
	type = PCIE_TLP_TYPE_CFG1_RDWR;
	assert(!READ() && !pci->cfg0_waits);
	type = PCIE_TLP_TYPE_CFG0_RDWR;
	values[0] = ATU_ENABLE;
	assert(!READ() && !h->prev_id.start);  /* cache not enabled at probe */
	h->enabled = true;
	time = ticks;
	assert(!dw_pcie_read_cfg_id(pci,&bus,1,0,4,&val));
	assert(!dw_pcie_read_cfg_id(pci,&bus,0,4,4,&val));
	assert(!dw_pcie_read_cfg_id(pci,&bus,0,0,2,&val));
	bus.number = 2;
	assert(!READ());
	bus.number = 1;
	pci->ops = NULL;
	assert(!READ());
	pci->ops = &ops;
	assert(ticks == time && !h->prev_id.start);
	assert(!READ() && val == endpoint && !h->prev_id.waits);
	assert(h->prev_id.end == h->prev_id.start+1);
	pci->cfg0_waits = U32_MAX;
	values[0] = 0;
	assert(!READ() && !pci->cfg0_waits && h->prev_id.waits == 1);
	assert(h->wait_id.end == h->wait_id.start+9000001 && h->wait_id.value == endpoint);
	values[1] = U32_MAX;
	val = 0x1234;
	count = loads;
	assert(READ() == PCIBIOS_DEVICE_NOT_FOUND);
	assert(reads == 2 && loads == count && val == 0x1234);
	assert(h->bad_id.value == U32_MAX && h->bad_id.status && h->bad_id.waits == 1);
	assert(h->wait_id.start == h->bad_id.start);
	count = generic;
	time = ticks;
	ssize_t length = wifi_cfg_history_show(&device,NULL,buf);
	assert(length == (ssize_t)strlen(buf));
	assert(!ep.dbi_lock && generic == count && time == ticks);
	values[0] = ATU_ENABLE;
	assert(!READ());
	wifi_cfg_history_show(&device,NULL,copy);
	assert(!strcmp(buf,copy));
	fputs(buf,stdout);
	*h = (struct exynos7420_dbi_history){.enabled=true};
	endpoint = U32_MAX;
	assert(!READ() && h->bad_id.value==U32_MAX && !h->bad_id.waits && !h->bad_id.status);
	assert(reads == 1 && loads > 0);
	*h = (struct exynos7420_dbi_history){.enabled=true};
	values[0] = U32_MAX;
	count = loads;
	assert(READ() && !h->bad_id.waits && h->bad_id.status && loads==count);
	*h = (struct exynos7420_dbi_history){.enabled=true};
	memset(values,0,sizeof(values));
	assert(READ() && h->bad_id.waits==5 && h->bad_id.status && loads==count);
	assert(h->bad_id.end == h->bad_id.start+45000001);
	puts("CFG0 mock passed: healthy, delayed, map error, all ones, timeout, freeze, wrap, exclusions");
}
C
cc -std=gnu11 -O2 -Wall -Wextra -Wno-unused-parameter -Werror "$work/test.c" -o "$work/test"
"$work/test"
