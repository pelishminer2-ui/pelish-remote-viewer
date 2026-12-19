#!/bin/sh
# TigerVNC on TCP port 5900, then the XFCE session in ~/.vnc/xstartup.
# install.sh copies this to /usr/local/bin/pelish-vnc.sh.
# The systemd service pelish-vnc.service runs it as the Ubuntu user.

set -eu

DISPLAY_NUM=1
export DISPLAY=":${DISPLAY_NUM}"
export XDG_SESSION_TYPE=x11
export XDG_CURRENT_DESKTOP=XFCE
export XDG_SESSION_DESKTOP=xfce
unset SESSION_MANAGER || true
unset DBUS_SESSION_BUS_ADDRESS || true

if [ ! -f "$HOME/.vnc/passwd" ]; then
  echo "Missing VNC password file." >&2
  exit 1
fi
if [ ! -x "$HOME/.vnc/xstartup" ]; then
  echo "Missing xstartup." >&2
  exit 1
fi

XBIN=""
if [ -x /usr/bin/Xtigervnc ]; then
  XBIN=/usr/bin/Xtigervnc
elif [ -x /usr/bin/Xvnc ]; then
  XBIN=/usr/bin/Xvnc
else
  echo "TigerVNC is not installed." >&2
  exit 1
fi

mkdir -p "$HOME/.vnc"
chmod 700 "$HOME/.vnc"
AUTH="$HOME/.vnc/xauthority"
umask 077
: > "$AUTH"
chmod 600 "$AUTH"

COOKIE=$(od -An -tx1 -N16 /dev/urandom | tr -d ' \n')
HOST=$(hostname)
xauth -f "$AUTH" add "${HOST}:${DISPLAY_NUM}" . "$COOKIE"
xauth -f "$AUTH" add "${HOST}/unix:${DISPLAY_NUM}" . "$COOKIE"
export XAUTHORITY="$AUTH"

LOCK="/tmp/.X${DISPLAY_NUM}-lock"
SOCK="/tmp/.X11-unix/X${DISPLAY_NUM}"
if [ -f "$LOCK" ]; then
  oldpid=$(tr -cd '0-9' < "$LOCK" || true)
  if [ -n "$oldpid" ] && kill -0 "$oldpid" 2>/dev/null; then
    kill "$oldpid" 2>/dev/null || true
    sleep 0.4
  fi
fi
rm -f "$LOCK" "$SOCK"

"$XBIN" ":${DISPLAY_NUM}" \
  -localhost=0 \
  -rfbport 5900 \
  -SecurityTypes VncAuth \
  -PasswordFile "$HOME/.vnc/passwd" \
  -geometry 1920x1080 \
  -depth 24 \
  -AlwaysShared \
  -desktop Pelish \
  -auth "$AUTH" &
XPID=$!

cleanup() {
  kill "$XPID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

i=0
while [ "$i" -lt 50 ]; do
  if ! kill -0 "$XPID" 2>/dev/null; then
    echo "TigerVNC stopped before the desktop opened." >&2
    exit 1
  fi
  if [ -S "$SOCK" ]; then
    break
  fi
  i=$((i + 1))
  sleep 0.2
done

if [ ! -S "$SOCK" ]; then
  echo "TigerVNC did not open a display." >&2
  exit 1
fi

"$HOME/.vnc/xstartup" &
SESSION=$!
set +e
wait "$SESSION"
status=$?
kill "$XPID" 2>/dev/null || true
wait "$XPID" 2>/dev/null || true
exit "$status"
