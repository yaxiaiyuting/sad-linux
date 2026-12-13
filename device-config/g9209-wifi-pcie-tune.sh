#!/bin/bash
# SM-G9209 Wi-Fi only. Linux PCI core owns the link power controls.
# Leave direct configuration writes, the modem (domain 0001) and UFS alone.
set -u
export LC_ALL=C
EP=0000:01:00.0
RP=0000:00:00.0
CPU=2
pci=/sys/bus/pci/devices
log() { echo "g9209-wifi-pcie-tune: $*"; }

# Read cached IDs only. Never reapply tuning while the outage is latched.
if [[ -r /run/wifi-recover.state && $(cut -d' ' -f1 /run/wifi-recover.state) == P ]]; then
    log 'PCIe loss latched, skipped'
    exit 0
fi
if [[ ! -e "$pci/$EP" || ! -e "$pci/$RP" ||
      $(cat "$pci/$RP/vendor") != 0x144d || $(cat "$pci/$RP/device") != 0xa574 ||
      $(cat "$pci/$EP/vendor") != 0x14e4 || $(cat "$pci/$EP/device") != 0x43e9 ||
      ! "$pci/$RP/$EP" -ef "$pci/$EP" ||
      ! /sys/bus/platform/devices/157b0000.pcie/pci0000:00/0000:00:00.0 -ef "$pci/$RP" ]]; then
    log 'unrecognised Wi-Fi topology, skipped'
    exit 0
fi

apply_value() {
    local file=$1 value=$2
    [[ -w "$file" ]] || return 0
    if ! printf '%s\n' "$value" > "$file"; then
        log "could not set $file to $value"
    fi
}

# The attributes at the downstream endpoint control the whole link.
# Do not guess PCI capability offsets or bypass the kernel's ASPM state.
for f in l1_aspm l0s_aspm clkpm; do
    apply_value "$pci/$EP/link/$f" 0
done
for d in "$RP" "$EP"; do
    apply_value "$pci/$d/power/control" on
done

# SPI 205 is GIC hwirq 237. IRQ numbers and enumeration order vary.
wifi_irq() {
    awk -v kind="$1" '
        NR == 1 { cpus = NF; next }
        $1 ~ /^[0-9]+:$/ &&
        ((kind == "parent" && $(cpus+2) ~ /^GIC(-[0-9]+)?$/ &&
          $(cpus+3) == "237" && $NF == "exynos7420-pcie") ||
         (kind == "msi" && $(cpus+2) == "DW-PCI-MSI-0000:01:00.0" &&
          $NF == "brcmf_pcie_intr")) {
            sub(/:$/, "", $1)
            irq = $1
            count++
        }
        END { if (cpus > 0 && count == 1) print irq }
    ' /proc/interrupts
}

for kind in parent msi; do
    irq=$(wifi_irq "$kind")
    if [[ ! "$irq" =~ ^[0-9]+$ ]]; then
        log "$kind IRQ missing or ambiguous, skipped"
        continue
    fi
    apply_value "/proc/irq/$irq/smp_affinity_list" "$CPU"
    effective=$(cat "/proc/irq/$irq/effective_affinity_list" 2>/dev/null || echo unknown)
    log "$kind IRQ $irq effective_affinity=$effective"
done
for f in l1_aspm l0s_aspm clkpm; do
    if [[ -r "$pci/$EP/link/$f" ]]; then
        log "$f=$(cat "$pci/$EP/link/$f")"
    fi
done
