#!/usr/bin/env bash
# Runs a command with stand-ins for NetworkManager and BlueZ on a bus of their own. The machine's own network is not touched.
set -euo pipefail
sudo apt-get install -y -qq python3-dbusmock dbus libglib2.0-bin
# Unpacked, not installed: the service of the package would take over the machine's network.
tools=$(mktemp -d)
(cd "$tools" && apt-get download -qq network-manager libnm0 && for package in *.deb; do dpkg -x "$package" .; done)
export PATH="$tools/usr/bin:$PATH" LD_LIBRARY_PATH="$tools/usr/lib/x86_64-linux-gnu"
DBUS_SYSTEM_BUS_ADDRESS=$(dbus-daemon --session --print-address --fork)
export DBUS_SYSTEM_BUS_ADDRESS
/usr/bin/python3 -m dbusmock --system --template networkmanager &
/usr/bin/python3 -m dbusmock --system --template bluez5 &
trap 'kill $(jobs -p)' EXIT
gdbus wait --system --timeout 20 org.freedesktop.NetworkManager
gdbus wait --system --timeout 20 org.bluez
manager=(--system --dest org.freedesktop.NetworkManager --object-path /org/freedesktop/NetworkManager --method)
gdbus call "${manager[@]}" org.freedesktop.DBus.Mock.AddWiFiDevice wlan0 wlan0 30
gdbus call "${manager[@]}" org.freedesktop.DBus.Mock.AddMethod org.freedesktop.NetworkManager GetPermissions '' 'a{ss}' \
  'ret = {"org.freedesktop.NetworkManager.enable-disable-wifi": "yes"}'
# Without this flag nmcli says that the Wi-Fi hardware is missing.
gdbus call "${manager[@]}" org.freedesktop.DBus.Mock.AddProperty org.freedesktop.NetworkManager RadioFlags '<uint32 1>'
gdbus call --system --dest org.bluez --object-path / --method org.bluez.Mock.AddAdapter hci0 simulated
OSD_SIMULATED_RADIOS=1 "$@"
