"""SSH session used by Pelish Remote Viewer.

The session opens a remote shell on port 22 and streams text back to the
window. It is meant for running pasted commands, not full-screen programs
such as vim or htop.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import socket
import threading
import time
from pathlib import Path

import paramiko

# Terminal mode always uses SSH. Callers cannot pick another port.
SSH_PORT = 22

# Shown when port 22 is closed. There is no setup script to paste.
SSH_UNREACHABLE = (
    'Ubuntu is not reachable yet. On a new Ubuntu Server install, check '
    '"Install OpenSSH server" on the installer screen, reboot, then click Set up Ubuntu again.'
)

_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07]*(?:\x07|\x1b\\)"
    r"|\x1b[@-Z\\-_]"
)


class HostKeyRejected(Exception):
    """The person using the app chose not to trust the server key."""


class TerminalCleaner:
    """Turn raw SSH bytes into plain text a text box can show."""

    def __init__(self) -> None:
        self._pending_cr = False

    def feed(self, data: bytes) -> str:
        text = data.decode("utf-8", errors="replace").replace("\x00", "")
        text = _ANSI_RE.sub("", text)
        if self._pending_cr:
            text = "\r" + text
            self._pending_cr = False

        out: list[str] = []
        for ch in text:
            if ch in "\b\x7f":
                if out:
                    out.pop()
                continue
            if ord(ch) < 32 and ch not in "\n\t\r":
                continue
            out.append(ch)

        text = "".join(out)
        if text.endswith("\r"):
            self._pending_cr = True
            text = text[:-1]
        return text.replace("\r\n", "\n").replace("\r", "\n")


def fingerprint_sha256(key: paramiko.PKey) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    encoded = base64.b64encode(digest).decode("ascii").rstrip("=")
    return "SHA256:" + encoded


def app_known_hosts() -> Path:
    """Fingerprints accepted in this app. The Windows OpenSSH file is left untouched."""
    root = os.environ.get("APPDATA") or str(Path.home())
    folder = Path(root) / "PelishRemoteViewer"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "known_hosts"


def user_known_hosts() -> Path:
    return Path.home() / ".ssh" / "known_hosts"


class _PromptPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, ask, known_hosts: Path) -> None:
        self._ask = ask
        self._known_hosts = known_hosts

    def missing_host_key(self, client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        fingerprint = fingerprint_sha256(key)
        if not self._ask(hostname, key.get_name(), fingerprint):
            raise HostKeyRejected()
        client.get_host_keys().add(hostname, key.get_name(), key)
        self._known_hosts.parent.mkdir(parents=True, exist_ok=True)
        client.save_host_keys(str(self._known_hosts))


def _load_private_key(path: str, passphrase: str | None) -> paramiko.PKey:
    key_types = (
        paramiko.Ed25519Key,
        paramiko.ECDSAKey,
        paramiko.RSAKey,
    )
    for cls in key_types:
        try:
            return cls.from_private_key_file(path, password=passphrase)
        except paramiko.PasswordRequiredException:
            raise
        except paramiko.SSHException as exc:
            if passphrase and "not encrypted" in str(exc).lower():
                try:
                    return cls.from_private_key_file(path, password=None)
                except paramiko.SSHException:
                    continue
            continue
    if passphrase:
        raise paramiko.SSHException(
            "Could not unlock that SSH key. Check the passphrase in the password box. "
            "If you log in with your Ubuntu password instead, clear the SSH key box."
        )
    raise paramiko.SSHException(
        "Could not read that SSH key. Use an OpenSSH private key such as id_ed25519, not a PuTTY .ppk file."
    )


def open_ssh_client(
    *,
    host: str,
    username: str,
    password: str,
    key_file: str,
    ask_host_key,
    known_hosts: Path | None = None,
    use_user_known_hosts: bool = True,
) -> paramiko.SSHClient:
    """Open an SSH connection on port 22. The caller closes the client."""
    known_hosts = known_hosts or app_known_hosts()
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    known_hosts.touch(exist_ok=True)
    client = paramiko.SSHClient()
    try:
        client.load_host_keys(str(known_hosts))
    except Exception as exc:
        raise paramiko.SSHException(
            f"Could not read the known hosts file at {known_hosts}. ({exc})"
        ) from exc
    if use_user_known_hosts:
        system_file = user_known_hosts()
        if system_file.exists():
            try:
                client.load_system_host_keys(str(system_file))
            except Exception:
                # A damaged OpenSSH known_hosts file should not block the app.
                # The user can still accept the fingerprint in the prompt.
                pass
    client.set_missing_host_key_policy(_PromptPolicy(ask_host_key, known_hosts))

    connect_kwargs: dict = {
        "hostname": host,
        "port": SSH_PORT,
        "username": username,
        "timeout": 12,
        "banner_timeout": 12,
        "auth_timeout": 20,
        "allow_agent": False,
        "look_for_keys": False,
    }

    if key_file:
        connect_kwargs["pkey"] = _load_private_key(key_file, password or None)
    elif password:
        connect_kwargs["password"] = password
    else:
        connect_kwargs["allow_agent"] = True
        connect_kwargs["look_for_keys"] = True

    try:
        client.connect(**connect_kwargs)
    except Exception:
        client.close()
        raise
    return client


class SSHSession:
    """One live shell on the Ubuntu machine."""

    def __init__(self) -> None:
        self.client: paramiko.SSHClient | None = None
        self.channel: paramiko.Channel | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._cleaner = TerminalCleaner()

    def connect(
        self,
        *,
        host: str,
        username: str,
        password: str,
        key_file: str,
        ask_host_key,
        known_hosts: Path | None = None,
        use_user_known_hosts: bool = True,
    ) -> None:
        client = open_ssh_client(
            host=host,
            username=username,
            password=password,
            key_file=key_file,
            ask_host_key=ask_host_key,
            known_hosts=known_hosts,
            use_user_known_hosts=use_user_known_hosts,
        )
        try:
            channel = client.invoke_shell(term="xterm", width=120, height=36)
        except Exception:
            client.close()
            raise
        channel.settimeout(0.0)
        transport = client.get_transport()
        if transport is not None:
            transport.set_keepalive(30)

        self.client = client
        self.channel = channel

    def start_reader(self, on_text, on_closed) -> None:
        thread = threading.Thread(
            target=self._read_loop,
            args=(on_text, on_closed),
            name="ubuntu-ssh-reader",
            daemon=True,
        )
        thread.start()

    def send(self, text: str) -> None:
        payload = text.encode("utf-8")
        with self._lock:
            channel = self.channel
            if channel is None or channel.closed:
                raise ConnectionError("Not connected to Ubuntu.")
            view = payload
            while view:
                sent = channel.send(view)
                if sent <= 0:
                    raise ConnectionError("Could not send the command. The connection may be closed.")
                view = view[sent:]

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            channel = self.channel
            client = self.client
            self.channel = None
            self.client = None
        if channel is not None:
            try:
                channel.close()
            except Exception:
                pass
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def _read_loop(self, on_text, on_closed) -> None:
        channel = self.channel
        try:
            while not self._stop.is_set():
                if channel is None or channel.closed:
                    break
                if channel.recv_ready():
                    data = channel.recv(65535)
                    if not data:
                        break
                    text = self._cleaner.feed(data)
                    if text:
                        on_text(text)
                    continue
                if channel.exit_status_ready():
                    break
                time.sleep(0.04)
        except Exception as exc:
            if not self._stop.is_set():
                on_closed(str(exc) or "The SSH connection ended.")
            return
        if not self._stop.is_set():
            on_closed("")


def check_tcp(host: str, port: int, timeout: float = 6) -> None:
    with socket.create_connection((host, port), timeout=timeout):
        return


def friendly_ssh_error(exc: Exception, *, mode: str) -> str:
    """Short explanation for the connection dialog."""
    if isinstance(exc, HostKeyRejected):
        return (
            "Connection cancelled. This server was not saved because "
            "the fingerprint was not accepted."
        )

    if isinstance(exc, paramiko.BadHostKeyException):
        return (
            "The Ubuntu server key changed since the last connection, so this app stopped. "
            "That can happen after Ubuntu is reinstalled. If you expected that, remove the old "
            "line for this address from %APPDATA%\\PelishRemoteViewer\\known_hosts and from "
            "%USERPROFILE%\\.ssh\\known_hosts, then try again. "
            "If you did not expect a change, do not continue."
        )

    if isinstance(exc, paramiko.PasswordRequiredException) or (
        "encrypted" in str(exc).lower() and "passphrase" in str(exc).lower()
    ):
        return (
            "That SSH key needs a passphrase. Type the key passphrase in the password box. "
            "It is not saved to disk."
        )

    message = str(exc)
    lowered = message.lower()
    if isinstance(exc, paramiko.SSHException) and (
        "bad passphrase" in lowered or "cannot decrypt" in lowered or "decrypt" in lowered
    ):
        return (
            "The SSH key passphrase was not accepted. "
            "If you normally log in with your Ubuntu password, clear the SSH key box and try again."
        )

    if isinstance(exc, paramiko.AuthenticationException) or "authentication failed" in lowered:
        if "not encrypted" in lowered:
            return (
                "Could not use that SSH key. If you log in with your Ubuntu password, "
                "clear the SSH key box and try again."
            )
        return "Ubuntu rejected the login. Check the username and password."

    network = _friendly_network_error(exc, mode=mode)
    if network:
        return network

    if isinstance(exc, paramiko.SSHException) and message.strip():
        if message.strip().startswith("Could not"):
            return message.strip()
        if "not encrypted" in lowered or "private key" in lowered or "openssh" in lowered:
            return (
                "Could not use that SSH key. Use an OpenSSH private key such as id_ed25519 "
                "(not a PuTTY .ppk file). Or clear the key box and use your Ubuntu password.\n\n"
                + message.strip()
            )
        return message.strip()

    network_fallback = _friendly_network_error(exc, mode=mode)
    if network_fallback:
        return network_fallback
    return message.strip() or "Could not connect to Ubuntu."


def _friendly_network_error(exc: Exception, *, mode: str) -> str | None:
    text = str(exc).lower()
    winerror = getattr(exc, "winerror", None)
    errno = getattr(exc, "errno", None)
    timed_out = (
        isinstance(exc, (TimeoutError, socket.timeout))
        or winerror in (10060,)
        or errno in (110, 10060)
        or "timed out" in text
    )
    refused = (
        isinstance(exc, ConnectionRefusedError)
        or winerror in (10061,)
        or errno in (111, 10061)
        or "refused" in text
        or "10061" in text
    )
    unknown_host = (
        isinstance(exc, socket.gaierror)
        or winerror in (11001, 11002)
        or "getaddrinfo" in text
        or "name or service not known" in text
        or "no such host" in text
        or "nodename nor servname" in text
        or "temporary failure in name resolution" in text
    )
    no_route = winerror in (10065, 10051) or "unreachable" in text or "no route" in text

    if mode == "desktop":
        where = "Could not reach the Ubuntu desktop."
    else:
        where = "Could not reach Ubuntu."

    if unknown_host:
        return "Could not find that address. Type the Ubuntu IP address, for example 192.168.1.50."
    if refused or timed_out or no_route:
        if mode == "desktop" and refused:
            return "The desktop is not running yet. Click Set up Ubuntu, then click Desktop."
        if mode == "desktop":
            return (
                where
                + " Check the address, that the Ubuntu computer is turned on, and that both computers are on the same network."
            )
        return SSH_UNREACHABLE
    if isinstance(exc, OSError) and text:
        return where + " " + str(exc).strip()
    return None
