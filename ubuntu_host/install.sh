#!/bin/bash
# Pelish Remote Viewer — Ubuntu setup.
#
# Normal way (no commands to paste on Ubuntu):
#   On Windows, open Pelish Remote Viewer, enter the address, username,
#   and password, and click Set up Ubuntu. The app uploads this folder
#   and runs this script over SSH.
#
# What the app runs, noninteractive:
#   printf '%s\n' "$PASSWORD" | sudo -S -p '' \
#     VNC_PASSWORD="$PASSWORD" PELISH_USER="$USER" \
#     DEBIAN_FRONTEND=noninteractive bash install.sh
# stdin is the sudo password and is consumed by sudo -S.
# When VNC_PASSWORD is set, this script does not read stdin and does not prompt.
#
# This file must stay LF (Unix) line endings.

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo bash install.sh" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_MODE=l
export APT_LISTCHANGES_FRONTEND=none

if [ -z "${VNC_PASSWORD:-}" ]; then
  if [ -t 0 ]; then
    printf 'VNC password: ' >&2
    stty -echo
    read -r VNC_PASSWORD
    stty echo
    printf '\n' >&2
  fi
fi
if [ -z "${VNC_PASSWORD:-}" ]; then
  echo "A password is required." >&2
  exit 1
fi

TARGET_USER="${PELISH_USER:-${SUDO_USER:-}}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
  echo "Set PELISH_USER to the Ubuntu account that should own the desktop." >&2
  exit 1
fi
if ! id "$TARGET_USER" >/dev/null 2>&1; then
  echo "Ubuntu user ${TARGET_USER} does not exist." >&2
  exit 1
fi
TARGET_HOME=$(getent passwd "$TARGET_USER" | cut -d: -f6)
TARGET_GROUP=$(id -gn "$TARGET_USER")
if [ -z "$TARGET_HOME" ] || [ ! -d "$TARGET_HOME" ]; then
  echo "Could not find the home directory for ${TARGET_USER}." >&2
  exit 1
fi

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

echo "Installing OpenSSH, TigerVNC, and XFCE..."
apt-get update
apt-get install -y \
  -o Dpkg::Options::=--force-confdef \
  -o Dpkg::Options::=--force-confold \
  openssh-server \
  tigervnc-standalone-server \
  tigervnc-common \
  xfce4 \
  xfce4-goodies \
  dbus-x11 \
  avahi-daemon \
  xauth
if ! command -v vncpasswd >/dev/null 2>&1; then
  apt-get install -y tigervnc-tools
fi
if ! command -v vncpasswd >/dev/null 2>&1; then
  echo "vncpasswd was not installed." >&2
  exit 1
fi

echo "Turning on SSH..."
if systemctl cat ssh.service >/dev/null 2>&1; then
  systemctl enable --now ssh
elif systemctl cat sshd.service >/dev/null 2>&1; then
  systemctl enable --now sshd
else
  systemctl enable --now ssh
fi
systemctl enable --now avahi-daemon || true

if command -v ufw >/dev/null 2>&1; then
  echo "Opening firewall ports for the terminal and the desktop..."
  ufw allow 22/tcp
  ufw allow 5900/tcp
  ufw reload || true
fi

echo "Saving the desktop password..."
install -d -m 700 -o "$TARGET_USER" -g "$TARGET_GROUP" "$TARGET_HOME/.vnc"
umask 077
printf '%s\n' "$VNC_PASSWORD" | vncpasswd -f > "$TARGET_HOME/.vnc/passwd"
chown "$TARGET_USER:$TARGET_GROUP" "$TARGET_HOME/.vnc/passwd"
chmod 600 "$TARGET_HOME/.vnc/passwd"
unset VNC_PASSWORD

install -m 755 -o "$TARGET_USER" -g "$TARGET_GROUP" "$SCRIPT_DIR/xstartup" "$TARGET_HOME/.vnc/xstartup"
install -m 755 "$SCRIPT_DIR/pelish-vnc.sh" /usr/local/bin/pelish-vnc.sh
install -m 755 "$SCRIPT_DIR/pelish-connect.sh" /usr/local/bin/pelish-connect.sh

sed \
  -e "s|__USER__|${TARGET_USER}|g" \
  -e "s|__GROUP__|${TARGET_GROUP}|g" \
  -e "s|__HOME__|${TARGET_HOME}|g" \
  "$SCRIPT_DIR/pelish-vnc.service" > /etc/systemd/system/pelish-vnc.service
chmod 644 /etc/systemd/system/pelish-vnc.service

echo "Starting the desktop..."
systemctl daemon-reload
systemctl enable pelish-vnc.service
if ! systemctl restart pelish-vnc.service; then
  systemctl status pelish-vnc.service --no-pager || true
  journalctl -u pelish-vnc.service -n 40 --no-pager || true
  echo "The desktop service did not start." >&2
  exit 1
fi

ready=0
for _try in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  if ss -ltn | grep -E -q ':5900([^0-9]|$)'; then
    ready=1
    break
  fi
  if ! systemctl is-active --quiet pelish-vnc.service; then
    break
  fi
  sleep 1
done
if [ "$ready" -ne 1 ]; then
  systemctl status pelish-vnc.service --no-pager || true
  journalctl -u pelish-vnc.service -n 40 --no-pager || true
  echo "The desktop did not open port 5900." >&2
  exit 1
fi

bash /usr/local/bin/pelish-connect.sh || true
echo "PELISH_READY"
