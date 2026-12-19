#!/bin/bash
# Print the Pelish connection box. Run anytime: pelish-connect.sh

set -u

echo "========================================"
echo " Pelish Remote Viewer"
echo "========================================"
short=$(hostname -s 2>/dev/null || hostname)
echo "Name: ${short}.local"
echo "IP addresses:"
if command -v hostname >/dev/null 2>&1; then
  hostname -I 2>/dev/null | tr ' ' '\n' | sed '/^$/d' | sed 's/^/  /'
fi
echo
if systemctl is-active --quiet ssh 2>/dev/null || systemctl is-active --quiet sshd 2>/dev/null; then
  echo "Terminal: ready"
else
  echo "Terminal: not ready"
fi
if ss -ltn 2>/dev/null | grep -E -q ':5900([^0-9]|$)'; then
  echo "Desktop: ready"
else
  echo "Desktop: not ready"
fi
echo
echo "On Windows, open Pelish Remote Viewer and type one of the addresses above."
echo "Click Terminal or Desktop. You do not type a port."
echo "========================================"
