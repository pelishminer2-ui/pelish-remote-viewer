"""Upload the Ubuntu host files and run install.sh with sudo."""

from __future__ import annotations

import posixpath
import sys
import time
from pathlib import Path

import paramiko

from ssh_session import open_ssh_client

HOST_FILES = (
    "install.sh",
    "xstartup",
    "pelish-vnc.sh",
    "pelish-vnc.service",
    "pelish-connect.sh",
)

RUNNER = """#!/bin/bash
set -eu
umask 077
passfile="$HOME/.pelish/vnc.pass"
script="$HOME/.pelish/install.sh"
cleanup() { rm -f "$passfile"; }
trap cleanup EXIT
if [ ! -f "$passfile" ] || [ ! -f "$script" ]; then
  echo "The setup files were not uploaded." >&2
  exit 1
fi
p=$(cat "$passfile")
rm -f "$passfile"
if [ -z "$p" ]; then
  echo "A password is required." >&2
  exit 1
fi
printf '%s\\n' "$p" | sudo -S -p '' \\
  VNC_PASSWORD="$p" \\
  PELISH_USER="$USER" \\
  DEBIAN_FRONTEND=noninteractive \\
  NEEDRESTART_MODE=l \\
  APT_LISTCHANGES_FRONTEND=none \\
  bash "$script"
status=$?
unset p
exit $status
"""


def host_dir() -> Path:
    if getattr(sys, "frozen", False):
        root = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    else:
        root = Path(__file__).resolve().parent
    return root / "ubuntu_host"


def _bash_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _mkdir_p(sftp: paramiko.SFTPClient, path: str) -> None:
    parts: list[str] = []
    current = path
    while current not in ("", "/"):
        parts.append(current)
        current = posixpath.dirname(current)
    for directory in reversed(parts):
        try:
            sftp.stat(directory)
        except OSError:
            sftp.mkdir(directory)


def _redact(text: str, password: str) -> str:
    if password and len(password) >= 4 and password in text:
        return text.replace(password, "********")
    return text


def run_setup(*, host: str, username: str, password: str, ask_host_key, on_output) -> None:
    client = open_ssh_client(
        host=host,
        username=username,
        password=password,
        key_file="",
        ask_host_key=ask_host_key,
    )
    try:
        _run_on_client(client, password, on_output)
    finally:
        client.close()


def _run_on_client(client: paramiko.SSHClient, password: str, on_output) -> None:
    transport = client.get_transport()
    if transport is not None:
        transport.set_keepalive(15)

    _stdin, stdout, stderr = client.exec_command('printf %s "$HOME"')
    home = stdout.read().decode("utf-8", "replace").strip()
    err = stderr.read().decode("utf-8", "replace").strip()
    if stdout.channel.recv_exit_status() != 0 or not home.startswith("/"):
        raise RuntimeError(err or "Could not find the Ubuntu home directory.")

    remote_dir = posixpath.join(home, ".pelish")
    folder = host_dir()
    sftp = client.open_sftp()
    try:
        _mkdir_p(sftp, remote_dir)
        for name in HOST_FILES:
            local = folder / name
            if not local.is_file():
                raise FileNotFoundError(f"Missing setup file {name}.")
            data = local.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            remote = posixpath.join(remote_dir, name)
            with sftp.file(remote, "wb") as handle:
                handle.write(data)
            sftp.chmod(remote, 0o755)
        with sftp.file(posixpath.join(remote_dir, "vnc.pass"), "wb") as handle:
            handle.write(password.encode("utf-8"))
        sftp.chmod(posixpath.join(remote_dir, "vnc.pass"), 0o600)
        runner_path = posixpath.join(remote_dir, "run.sh")
        with sftp.file(runner_path, "wb") as handle:
            handle.write(RUNNER.encode("utf-8"))
        sftp.chmod(runner_path, 0o700)
    finally:
        sftp.close()

    _stdin, stdout, _stderr = client.exec_command(
        "bash --noprofile --norc " + _bash_quote(runner_path),
        get_pty=False,
        timeout=None,
    )
    try:
        _stdin.close()
    except Exception:
        pass
    channel = stdout.channel
    deadline = time.monotonic() + 20 * 60
    chunks: list[str] = []

    def take(data: bytes) -> None:
        if not data:
            return
        text = _redact(data.decode("utf-8", "replace"), password)
        chunks.append(text)
        on_output(text)

    while True:
        if time.monotonic() > deadline:
            channel.close()
            raise TimeoutError("Setup is taking too long. Click Set up Ubuntu again.")
        if channel.recv_ready():
            take(channel.recv(65535))
            continue
        if channel.recv_stderr_ready():
            take(channel.recv_stderr(65535))
            continue
        if channel.exit_status_ready():
            break
        time.sleep(0.1)
    while channel.recv_ready():
        take(channel.recv(65535))
    while channel.recv_stderr_ready():
        take(channel.recv_stderr(65535))

    code = channel.recv_exit_status()
    output = "".join(chunks)
    if code == 0 and "PELISH_READY" in output:
        return
    lowered = output.lower()
    if (
        "sorry, try again" in lowered
        or "incorrect password" in lowered
        or "no password was provided" in lowered
        or "a password is required" in lowered
    ):
        raise RuntimeError("Ubuntu rejected the password. Check the username and password.")
    if "not in the sudoers" in lowered or "not allowed to run sudo" in lowered:
        raise RuntimeError(
            "That Ubuntu user cannot run sudo. Use the account created during installation."
        )
    tail = output.strip()[-800:]
    if not tail:
        tail = f"Setup stopped (exit {code}). Click Set up Ubuntu again."
    raise RuntimeError(tail)
