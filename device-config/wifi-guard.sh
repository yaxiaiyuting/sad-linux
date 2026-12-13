#!/bin/bash
# Verify the gateway of the active Wi-Fi connection. A USB default route
# must not count as Wi-Fi connectivity. Leave association to NetworkManager.
set -u
IF=wlp1s0
CHECK=/usr/local/bin/g9209-pcie-samples.py
ST=/run/wifi-recover.state
previous=
fail=0

pcie_paused() {
    [[ -r "$ST" && $(cut -d' ' -f1 "$ST") == P ]]
}

active() {
    nmcli -t -f UUID,DEVICE connection show --active 2>/dev/null |
        awk -F: -v dev="$IF" '$2==dev { print $1; exit }'
}

while true; do
    if pcie_paused; then
        previous=
        fail=0
        sleep 20
        continue
    fi
    uuid=$(active)
    gw=$(ip -4 route show default dev "$IF" | awk '$2=="via" { print $3; exit }')
    current="$uuid/$gw"
    if [[ "$previous" != "$current" ]]; then
        previous=$current
        fail=0
    fi
    if [[ -z "$gw" || -z "$uuid" ]] || ping -I "$IF" -c2 -W2 "$gw" >/dev/null 2>&1; then
        fail=0
    else
        fail=$((fail+1))
        if (( fail >= 3 )); then
            if ! pcie_paused && [[ $(python3 -IB "$CHECK" --link-state) == ok &&
                                   $(active) == "$uuid" ]] && ! pcie_paused; then
                logger -t wifi-guard "Wi-Fi gateway failed three checks, retrying active profile"
                nmcli --wait 15 connection up uuid "$uuid" ifname "$IF" >/dev/null 2>&1
            fi
            fail=0
        fi
    fi
    sleep 20
done
