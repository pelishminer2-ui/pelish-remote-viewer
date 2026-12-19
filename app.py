"""Pelish Remote Viewer.

Windows desktop app for an Ubuntu computer.
Set up Ubuntu installs OpenSSH, TigerVNC, and XFCE over SSH.
Terminal is an SSH shell on port 22.
Desktop opens the Ubuntu XFCE screen on port 5900.
The user does not choose a port.
"""

from __future__ import annotations

import os
import sys

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import ctypes
import json
import re
import shutil
import subprocess
import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from ssh_session import SSH_PORT, SSH_UNREACHABLE, SSHSession, check_tcp, friendly_ssh_error
from ubuntu_setup import run_setup
from vnc_auth import obfuscate_password

APP_NAME = "Pelish Remote Viewer"
VNC_PORT = 5900
HEADER = "#0b2f86"
HEADER_FG = "#f4f7ff"
HEADER_MUTED = "#c5d4ff"

HELP_TEXT = """Enter the Ubuntu address, username, and password.
Click Set up Ubuntu once.
Then click Terminal or Desktop.

Set up Ubuntu connects from this Windows app and installs the rest.
It installs OpenSSH if it is missing, turns SSH on, installs the desktop,
and starts that desktop when Ubuntu boots.
You do not type commands on Ubuntu, and you do not choose a port.

Terminal opens the command line.
Desktop opens the Ubuntu screen in its own window.
Paste puts clipboard text in the command box. Enter sends it.
The password is not saved. The desktop uses that same password.

If Set up Ubuntu says Ubuntu is not reachable yet:
On a new Ubuntu Server install, check "Install OpenSSH server"
on the installer screen, reboot, then click Set up Ubuntu again.
"""


def _enable_dpi() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _set_app_id() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Pelish.RemoteViewer")
    except Exception:
        pass


def bundle_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def settings_dir() -> Path:
    root = os.environ.get("APPDATA") or str(Path.home())
    folder = Path(root) / "PelishRemoteViewer"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def settings_path() -> Path:
    return settings_dir() / "settings.json"


def error_path() -> Path:
    return settings_dir() / "last-error.txt"


def apply_window_icon(window: tk.Misc) -> None:
    """Use the Pelish icon for the title bar and later windows."""
    candidates = [bundle_dir() / "assets" / "pelish.ico"]
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable))
    for path in candidates:
        if not path.is_file():
            continue
        try:
            window.iconbitmap(default=str(path))
            return
        except tk.TclError:
            try:
                window.iconbitmap(str(path))
                return
            except tk.TclError:
                continue


def clean_host(raw: str) -> str:
    """Host only. A pasted port is ignored. Terminal is 22 and Desktop is 5900."""
    host = (raw or "").strip()
    host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", host, flags=re.IGNORECASE)
    host = host.split("/")[0].strip()
    if host.startswith("[") and "]" in host:
        return host[1 : host.index("]")].strip()
    if host.count(":") == 1:
        name, suffix = host.rsplit(":", 1)
        if suffix.isdigit():
            return name.strip()
    return host


def viewer_path() -> Path:
    """Copy the bundled TigerVNC viewer somewhere that stays after this app closes."""
    bundled = bundle_dir() / "vendor" / "vncviewer.exe"
    if not bundled.is_file():
        raise FileNotFoundError("The desktop viewer is missing from this app.")
    dest_dir = settings_dir() / "viewer"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "vncviewer.exe"
    try:
        if (not dest.is_file()) or dest.stat().st_size != bundled.stat().st_size:
            shutil.copy2(bundled, dest)
    except OSError:
        return bundled
    return dest


def launch_vnc(host: str, password: str) -> None:
    """Open the Ubuntu desktop. Clipboard sharing is turned on."""
    viewer = viewer_path()
    pass_path = settings_dir() / "vnc-passwd"
    pass_path.write_bytes(obfuscate_password(password))
    target = f"[{host}]::{VNC_PORT}" if ":" in host else f"{host}::{VNC_PORT}"
    subprocess.Popen(
        [
            str(viewer),
            "-Shared=1",
            "-AcceptClipboard=1",
            "-SendClipboard=1",
            "-PasswordFile",
            str(pass_path),
            target,
        ],
        cwd=str(viewer.parent),
    )


def _report_exception(exc_type, exc, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        error_path().write_text(text, encoding="utf-8")
    except OSError:
        pass
    try:
        messagebox.showerror(
            APP_NAME,
            "Something went wrong.\n\n"
            f"{exc}\n\n"
            "Details were saved in last-error.txt under %APPDATA%\\PelishRemoteViewer.",
        )
    except Exception:
        pass


class RemoteViewer(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1040x740")
        self.minsize(820, 600)
        apply_window_icon(self)
        self._state = "idle"
        self._generation = 0
        self._loading = False
        self._help_win: tk.Toplevel | None = None
        self.session: SSHSession | None = None

        self.host = tk.StringVar()
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.show_password = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="Enter the address, username, and password.")

        self._build()
        self._loading = True
        try:
            self._load_settings()
        finally:
            self._loading = False
        self._sync_mode_ui()
        self._show_welcome()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.report_callback_exception = self._on_callback_exception
        self.bind("<F1>", lambda _event: self.open_help())

    def _on_callback_exception(self, exc_type, exc, tb) -> None:
        _report_exception(exc_type, exc, tb)

    def _build(self) -> None:
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")

        outer = ttk.Frame(self, padding=12)
        outer.grid(row=0, column=0, sticky="nsew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        header = tk.Frame(outer, bg=HEADER, padx=14, pady=10)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.columnconfigure(1, weight=1)
        self._logo_image = self._load_logo()
        if self._logo_image is not None:
            tk.Label(header, image=self._logo_image, bg=HEADER, borderwidth=0).grid(
                row=0, column=0, rowspan=2, sticky="w", padx=(0, 12)
            )
        tk.Label(
            header,
            text=APP_NAME,
            bg=HEADER,
            fg=HEADER_FG,
            font=("Segoe UI", 18, "bold"),
        ).grid(row=0, column=1, sticky="w")
        tk.Label(
            header,
            text="Enter the address and password. Click Set up Ubuntu once.",
            bg=HEADER,
            fg=HEADER_MUTED,
            font=("Segoe UI", 10),
        ).grid(row=1, column=1, sticky="w")
        tk.Button(
            header,
            text="Help",
            command=self.open_help,
            bg="#1d4ed8",
            fg="white",
            activebackground="#2563eb",
            activeforeground="white",
            relief="flat",
            padx=14,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
            borderwidth=0,
        ).grid(row=0, column=2, rowspan=2, sticky="e")

        form = ttk.Frame(outer)
        form.grid(row=1, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)

        ttk.Label(form, text="Host").grid(row=0, column=0, sticky="w", pady=3)
        self.host_entry = ttk.Entry(form, textvariable=self.host)
        self.host_entry.grid(row=0, column=1, sticky="ew", padx=(8, 16), pady=3)
        ttk.Label(form, text="Username").grid(row=0, column=2, sticky="w", pady=3)
        self.user_entry = ttk.Entry(form, textvariable=self.username)
        self.user_entry.grid(row=0, column=3, sticky="ew", padx=(8, 0), pady=3)

        ttk.Label(form, text="Password").grid(row=1, column=0, sticky="w", pady=3)
        pass_row = ttk.Frame(form)
        pass_row.grid(row=1, column=1, sticky="ew", padx=(8, 16), pady=3)
        pass_row.columnconfigure(0, weight=1)
        self.pass_entry = ttk.Entry(pass_row, textvariable=self.password, show="*")
        self.pass_entry.grid(row=0, column=0, sticky="ew")
        self.show_pass = ttk.Checkbutton(
            pass_row,
            text="Show",
            variable=self.show_password,
            command=self._toggle_password,
        )
        self.show_pass.grid(row=0, column=1, sticky="w", padx=(8, 0))

        action = ttk.Frame(outer)
        action.grid(row=2, column=0, sticky="ew", pady=(10, 4))
        self.setup_btn = ttk.Button(action, text="Set up Ubuntu", command=self.setup_ubuntu)
        self.setup_btn.pack(side="left")
        self.terminal_btn = ttk.Button(action, text="Terminal", command=self.connect_terminal)
        self.terminal_btn.pack(side="left", padx=(8, 0))
        self.desktop_btn = ttk.Button(action, text="Desktop", command=self.open_desktop)
        self.desktop_btn.pack(side="left", padx=(8, 0))
        self.disconnect_btn = ttk.Button(action, text="Disconnect", command=self.disconnect)
        self.disconnect_btn.pack(side="left", padx=(8, 0))
        ttk.Label(action, textvariable=self.status).pack(side="left", padx=(16, 0))

        term_wrap = ttk.Frame(outer)
        term_wrap.grid(row=3, column=0, sticky="nsew", pady=(6, 0))
        term_wrap.columnconfigure(0, weight=1)
        term_wrap.rowconfigure(0, weight=1)
        self.output = tk.Text(
            term_wrap,
            wrap="char",
            bg="#0c0c0c",
            fg="#d4d4d4",
            insertbackground="#d4d4d4",
            selectbackground="#1d4ed8",
            selectforeground="#ffffff",
            font=("Consolas", 11),
            relief="flat",
            padx=10,
            pady=8,
            undo=False,
        )
        scroll = ttk.Scrollbar(term_wrap, command=self.output.yview)
        self.output.configure(yscrollcommand=scroll.set)
        self.output.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.output.bind("<Key>", self._block_output_edit)
        for sequence in ("<<Paste>>", "<<Cut>>"):
            self.output.bind(sequence, lambda _event: "break")

        ttk.Label(outer, text="Command").grid(row=4, column=0, sticky="w", pady=(8, 0))
        command_row = ttk.Frame(outer)
        command_row.grid(row=5, column=0, sticky="ew", pady=(4, 0))
        command_row.columnconfigure(0, weight=1)
        self.command = tk.Text(
            command_row,
            height=3,
            font=("Consolas", 11),
            undo=True,
            wrap="word",
        )
        command_scroll = ttk.Scrollbar(command_row, command=self.command.yview)
        self.command.configure(yscrollcommand=command_scroll.set)
        self.command.grid(row=0, column=0, sticky="ew")
        command_scroll.grid(row=0, column=1, sticky="ns")
        self.command.bind("<Return>", self._on_enter)
        self.command.bind("<Control-Return>", self._on_ctrl_enter)
        self.command.bind("<Control-v>", self._paste_event)
        self.command.bind("<Control-V>", self._paste_event)
        self.command.bind("<Control-a>", self._select_all)
        self.command.bind("<Control-A>", self._select_all)

        action_row = ttk.Frame(outer)
        action_row.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        self.paste_btn = ttk.Button(action_row, text="Paste", command=self.paste_clipboard)
        self.paste_btn.pack(side="left")
        self.send_btn = ttk.Button(action_row, text="Send", command=self.send_command)
        self.send_btn.pack(side="left", padx=(8, 0))
        self.stop_btn = ttk.Button(action_row, text="Stop command", command=self.stop_command)
        self.stop_btn.pack(side="left", padx=(8, 0))
        ttk.Button(action_row, text="Copy output", command=self.copy_output).pack(side="left", padx=(8, 0))
        ttk.Button(action_row, text="Clear", command=self.clear_output).pack(side="left", padx=(8, 0))

        ttk.Label(
            outer,
            text="The password is used for setup, the terminal, and the desktop. It is not saved.",
        ).grid(row=7, column=0, sticky="w", pady=(8, 0))

        for entry in (self.host_entry, self.user_entry, self.pass_entry):
            entry.bind("<Return>", lambda _event: self.connect_terminal())
        self.host_entry.focus_set()

    def _load_logo(self) -> tk.PhotoImage | None:
        path = bundle_dir() / "assets" / "pelish.png"
        if not path.is_file():
            return None
        try:
            logo = tk.PhotoImage(file=str(path))
        except tk.TclError:
            return None
        target = 56
        if logo.width() > target:
            factor = max(1, round(logo.width() / target))
            logo = logo.subsample(factor, factor)
        return logo

    def _show_welcome(self) -> None:
        self._append(
            f"{APP_NAME}\n"
            "Enter the address, username, and password, then click Set up Ubuntu once.\n"
            "After that, click Terminal or Desktop. You do not type a port.\n"
            "Paste puts clipboard text in the command box. Enter sends it. "
            "The password is not saved. Press F1 for help.\n\n"
        )

    def _block_output_edit(self, event: tk.Event) -> str | None:
        ctrl = (event.state & 0x4) != 0
        key = event.keysym.lower()
        if ctrl and key == "a":
            self.output.tag_add("sel", "1.0", "end-1c")
            return "break"
        if ctrl and key == "v":
            self.paste_clipboard()
            return "break"
        if ctrl and key in {"c", "insert"}:
            return None
        if event.keysym in {
            "Left",
            "Right",
            "Up",
            "Down",
            "Home",
            "End",
            "Prior",
            "Next",
            "Shift_L",
            "Shift_R",
            "Control_L",
            "Control_R",
            "Alt_L",
            "Alt_R",
        }:
            return None
        return "break"

    def _select_all(self, event: tk.Event):
        event.widget.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _toggle_password(self) -> None:
        self.pass_entry.configure(show="" if self.show_password.get() else "*")

    def _sync_mode_ui(self) -> None:
        idle = self._state == "idle"
        connected = self._state == "connected"
        busy = self._state == "busy"
        for button in (self.send_btn, self.stop_btn):
            button.configure(state="normal" if connected else "disabled")
        for widget in (self.host_entry, self.user_entry, self.pass_entry, self.show_pass):
            widget.configure(state="normal" if idle else "disabled")
        self.paste_btn.configure(state="normal")
        self.command.configure(state="normal")
        self.setup_btn.configure(state="normal" if idle else "disabled")
        self.terminal_btn.configure(state="normal" if idle else "disabled")
        self.desktop_btn.configure(state="normal" if not busy else "disabled")
        self.disconnect_btn.configure(state="normal" if connected else "disabled")

    def _settings_dict(self) -> dict:
        # Host and username only. Never a port. Never the password.
        return {
            "host": self.host.get().strip(),
            "username": self.username.get().strip(),
        }

    def save_settings(self, *, quiet: bool = False, announce: bool = False) -> None:
        path = settings_path()
        payload = json.dumps(self._settings_dict(), indent=2) + "\n"
        tmp = path.with_suffix(".json.tmp")
        try:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            if not quiet:
                messagebox.showerror("Save settings", f"Could not save settings.\n\n{exc}", parent=self)
            return
        if announce:
            self.status.set("Saved the host and username. The password was not stored.")

    def _load_settings(self) -> None:
        path = settings_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            messagebox.showwarning(
                "Settings",
                "Could not read the saved settings. Starting blank.",
                parent=self,
            )
            return
        if not isinstance(data, dict):
            return
        self.host.set(str(data.get("host", "")))
        self.username.set(str(data.get("username", "")))

    def open_help(self) -> None:
        if self._help_win is not None and self._help_win.winfo_exists():
            self._help_win.lift()
            self._help_win.focus_set()
            return
        win = tk.Toplevel(self)
        win.title(f"{APP_NAME} — Help")
        win.geometry("760x640")
        win.minsize(560, 420)
        win.transient(self)
        apply_window_icon(win)
        frame = ttk.Frame(win, padding=12)
        frame.pack(fill="both", expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        text = tk.Text(frame, wrap="word", font=("Consolas", 10), padx=8, pady=8)
        scroll = ttk.Scrollbar(frame, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        text.insert("1.0", HELP_TEXT)
        text.configure(state="disabled")
        buttons = ttk.Frame(frame)
        buttons.grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Button(buttons, text="Close", command=win.destroy).pack(side="left")
        self._help_win = win
        win.bind("<Escape>", lambda _event: win.destroy())

    def _append(self, text: str) -> None:
        if not text:
            return
        at_bottom = self.output.yview()[1] >= 0.98
        self.output.insert("end", text)
        end_line = int(self.output.index("end-1c").split(".")[0])
        if end_line > 4000:
            self.output.delete("1.0", f"{end_line - 3000}.0")
        if at_bottom:
            self.output.see("end")

    def clear_output(self) -> None:
        self.output.delete("1.0", "end")

    def copy_output(self) -> None:
        text = self.output.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()
        self.status.set("Terminal output copied to the clipboard.")

    def _validated(self) -> tuple[str, str, str] | None:
        host = clean_host(self.host.get())
        username = self.username.get().strip()
        password = self.password.get()
        if not host or any(ch in host for ch in " \t\r\n\"'"):
            messagebox.showinfo(
                "Host",
                "Enter the Ubuntu IP address or host name, for example 192.168.1.50.",
                parent=self,
            )
            return None
        if not username:
            messagebox.showinfo("Username", "Enter the Ubuntu username.", parent=self)
            return None
        if not password or any(ch in password for ch in "\r\n"):
            messagebox.showinfo(
                "Password",
                "Enter the Ubuntu password. It is not saved.",
                parent=self,
            )
            return None
        return host, username, password

    def setup_ubuntu(self) -> None:
        if self._state != "idle":
            return
        parsed = self._validated()
        if parsed is None:
            return
        host, username, password = parsed
        self.save_settings(quiet=True)
        self._generation += 1
        generation = self._generation
        self._state = "busy"
        self._sync_mode_ui()
        self.status.set("Setting up Ubuntu. This can take a few minutes.")
        self._append(f"Setting up {username}@{host}.\nThis can take a few minutes.\n")
        worker = threading.Thread(
            target=self._setup_worker,
            args=(generation, host, username, password),
            name="pelish-setup",
            daemon=True,
        )
        worker.start()

    def connect_terminal(self) -> None:
        if self._state != "idle":
            return
        parsed = self._validated()
        if parsed is None:
            return
        host, username, password = parsed
        self.save_settings(quiet=True)
        self._generation += 1
        generation = self._generation
        self._state = "busy"
        self._sync_mode_ui()
        self.status.set(f"Connecting to {username}@{host}...")
        self._append(f"Connecting to {username}@{host}.\n")
        worker = threading.Thread(
            target=self._ssh_worker,
            args=(generation, host, username, password),
            name="pelish-ssh-connect",
            daemon=True,
        )
        worker.start()

    def open_desktop(self) -> None:
        if self._state == "busy":
            return
        parsed = self._validated()
        if parsed is None:
            return
        host, username, password = parsed
        self.save_settings(quiet=True)
        self._generation += 1
        generation = self._generation
        previous = self._state
        self._state = "busy"
        self._sync_mode_ui()
        self.status.set(f"Opening the desktop at {host}...")
        self._append(f"Opening the desktop at {host}.\n")
        worker = threading.Thread(
            target=self._desktop_worker,
            args=(generation, host, password, previous),
            name="pelish-vnc",
            daemon=True,
        )
        worker.start()

    def _setup_worker(self, generation: int, host: str, username: str, password: str) -> None:
        try:
            check_tcp(host, SSH_PORT)
        except Exception as exc:
            message = friendly_ssh_error(exc, mode="setup")
            self._ui(lambda message=message: self._connect_failed(generation, message))
            return
        if generation != self._generation:
            return

        def on_output(text: str) -> None:
            self._ui(lambda text=text: self._append(text if text.endswith("\n") else text))

        try:
            run_setup(
                host=host,
                username=username,
                password=password,
                ask_host_key=lambda hostname, key_type, fingerprint: self._ask_host_key(
                    generation, hostname, key_type, fingerprint
                ),
                on_output=on_output,
            )
        except Exception as exc:
            message = friendly_ssh_error(exc, mode="setup")
            if isinstance(exc, (FileNotFoundError, RuntimeError, TimeoutError)):
                message = str(exc)
            self._ui(lambda message=message: self._connect_failed(generation, message))
            return
        self._ui(lambda: self._setup_finished(generation))

    def _setup_finished(self, generation: int) -> None:
        if generation != self._generation:
            return
        self._state = "idle"
        self._sync_mode_ui()
        self.status.set("Desktop is ready. Click Desktop.")
        self._append("\nDesktop is ready. Click Desktop.\n")
        messagebox.showinfo(APP_NAME, "Desktop is ready. Click Desktop.", parent=self)

    def _desktop_worker(self, generation: int, host: str, password: str, previous: str) -> None:
        try:
            check_tcp(host, VNC_PORT)
            if generation != self._generation:
                return
            launch_vnc(host, password)
        except Exception as exc:
            message = friendly_ssh_error(exc, mode="desktop")
            if isinstance(exc, FileNotFoundError):
                message = str(exc)
            self._ui(lambda message=message: self._desktop_failed(generation, message, previous))
            return
        self._ui(lambda: self._desktop_started(generation, host, previous))

    def _desktop_failed(self, generation: int, message: str, previous: str) -> None:
        if generation != self._generation:
            return
        self._state = previous if previous == "connected" else "idle"
        self._sync_mode_ui()
        self.status.set("Desktop did not open")
        self._append(message + "\n")
        messagebox.showerror("Could not open the desktop", message, parent=self)

    def _desktop_started(self, generation: int, host: str, previous: str) -> None:
        if generation != self._generation:
            return
        self._state = previous if previous == "connected" else "idle"
        self._sync_mode_ui()
        self.status.set(f"Desktop is opening for {host}.")
        self._append(
            "The Ubuntu desktop window is opening. "
            "You can copy and paste between Windows and the desktop.\n\n"
        )

    def _ssh_worker(
        self,
        generation: int,
        host: str,
        username: str,
        password: str,
    ) -> None:
        session = SSHSession()
        try:
            check_tcp(host, SSH_PORT)
            if generation != self._generation:
                return
            session.connect(
                host=host,
                username=username,
                password=password,
                key_file="",
                ask_host_key=lambda hostname, key_type, fingerprint: self._ask_host_key(
                    generation, hostname, key_type, fingerprint
                ),
            )
        except Exception as exc:
            session.close()
            message = friendly_ssh_error(exc, mode="terminal")
            self._ui(lambda message=message: self._connect_failed(generation, message))
            return

        if generation != self._generation:
            session.close()
            return
        self._ui(lambda: self._ssh_started(generation, session, username, host))

    def _ask_host_key(self, generation: int, hostname: str, key_type: str, fingerprint: str) -> bool:
        if generation != self._generation:
            return False
        done = threading.Event()
        answer = {"ok": False}

        def ask() -> None:
            try:
                if generation != self._generation:
                    answer["ok"] = False
                    return
                answer["ok"] = bool(
                    messagebox.askyesno(
                        "New Ubuntu server",
                        "This is the first time this Windows PC is connecting to this server.\n\n"
                        f"Address: {hostname}\n"
                        f"Key type: {key_type}\n"
                        f"Fingerprint: {fingerprint}\n\n"
                        "On the Ubuntu computer, show the fingerprint with:\n"
                        "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub\n\n"
                        "Choose Yes only if you trust this computer.",
                        parent=self,
                    )
                )
            finally:
                done.set()

        try:
            self.after(0, ask)
        except tk.TclError:
            return False
        if not done.wait(180):
            return False
        return answer["ok"]

    def _ssh_started(self, generation: int, session: SSHSession, username: str, host: str) -> None:
        if generation != self._generation:
            session.close()
            return
        self.session = session
        self._state = "connected"
        self._sync_mode_ui()
        self.status.set(f"Connected to {username}@{host} on port {SSH_PORT}.")
        self._append(
            f"Connected to {username}@{host} on port {SSH_PORT}.\n"
            "Type a command and press Enter, or click Paste to insert clipboard text.\n\n"
        )

        def on_text(text: str, generation=generation) -> None:
            self._ui(lambda text=text: self._deliver_text(generation, text))

        def on_closed(reason: str, generation=generation) -> None:
            self._ui(lambda reason=reason: self._session_closed(generation, reason))

        session.start_reader(on_text, on_closed)
        self.command.focus_set()

    def _deliver_text(self, generation: int, text: str) -> None:
        if generation != self._generation or self._state != "connected":
            return
        self._append(text)

    def _session_closed(self, generation: int, reason: str) -> None:
        if generation != self._generation:
            return
        if self._state == "idle":
            return
        session = self.session
        self.session = None
        if session is not None:
            session.close()
        self._state = "idle"
        self._sync_mode_ui()
        self.status.set("Disconnected")
        if reason:
            self._append(f"\nConnection closed: {reason}\n")
            messagebox.showwarning("Connection closed", reason, parent=self)
        else:
            self._append("\nUbuntu closed the connection.\n")

    def _connect_failed(self, generation: int, message: str) -> None:
        if generation != self._generation:
            return
        self._state = "idle"
        self._sync_mode_ui()
        self.status.set("Not connected")
        self._append(message + "\n")
        messagebox.showerror("Could not connect", message, parent=self)

    def disconnect(self) -> None:
        self._generation += 1
        session = self.session
        self.session = None
        if session is not None:
            session.close()
        if self._state != "idle":
            self._append("\nDisconnected.\n")
        self._state = "idle"
        self.status.set("Disconnected")
        self._sync_mode_ui()

    def _require_terminal(self) -> SSHSession | None:
        if self._state != "connected" or self.session is None:
            self.status.set("Click Terminal first, then send the command.")
            messagebox.showinfo(
                "Not connected",
                "Click Terminal and wait until the shell is ready.",
                parent=self,
            )
            return None
        return self.session

    def send_command(self, *, allow_blank: bool = False) -> None:
        session = self._require_terminal()
        if session is None:
            return
        text = self.command.get("1.0", "end-1c").replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            if not allow_blank:
                self.status.set("Paste or type a command first.")
                return
            payload = "\n"
        else:
            payload = text.rstrip("\n") + "\n"
        try:
            session.send(payload)
        except Exception as exc:
            self.status.set("Could not send the command.")
            messagebox.showerror("Send failed", str(exc), parent=self)
            return
        self.command.delete("1.0", "end")
        self.status.set("Command sent to Ubuntu.")

    def paste_clipboard(self) -> None:
        try:
            clip = self.clipboard_get()
        except tk.TclError:
            self.status.set("The clipboard does not contain text.")
            return
        text = str(clip).replace("\x00", "")
        if not text:
            self.status.set("The clipboard is empty.")
            return
        if len(text) > 1_000_000:
            messagebox.showinfo("Clipboard", "That clipboard text is too large to paste.", parent=self)
            return
        self.command.insert("insert", text)
        self.command.focus_set()
        self.command.see("insert")
        self.status.set("Clipboard text inserted. Press Enter to send it.")

    def _paste_event(self, _event: tk.Event):
        self.paste_clipboard()
        return "break"

    def stop_command(self) -> None:
        session = self._require_terminal()
        if session is None:
            return
        try:
            session.send("\x03")
        except Exception as exc:
            messagebox.showerror("Stop command", str(exc), parent=self)
            return
        self.status.set("Sent Ctrl+C to Ubuntu.")

    def _on_enter(self, event: tk.Event):
        if event.state & 0x1:
            return None
        self.send_command(allow_blank=True)
        return "break"

    def _on_ctrl_enter(self, _event: tk.Event):
        self.send_command(allow_blank=True)
        return "break"

    def _ui(self, callback) -> None:
        try:
            self.after(0, callback)
        except tk.TclError:
            pass

    def _on_close(self) -> None:
        try:
            self.save_settings(quiet=True)
        except Exception:
            pass
        self._generation += 1
        session = self.session
        self.session = None
        if session is not None:
            session.close()
        self.destroy()


def main() -> None:
    _enable_dpi()
    _set_app_id()
    sys.excepthook = _report_exception
    threading.excepthook = lambda args: _report_exception(args.exc_type, args.exc_value, args.exc_traceback)
    app = RemoteViewer()
    app.mainloop()


if __name__ == "__main__":
    main()
