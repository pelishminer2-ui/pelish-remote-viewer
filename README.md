# Pelish Remote Viewer

Free open-source Windows app that connects to an Ubuntu computer. It installs SSH and the desktop from Windows, then lets you paste commands into the Ubuntu terminal or open the Ubuntu screen. Both directions: you send input, Ubuntu sends the screen and command output back.

This software is open source and free for anyone to use, modify, and share under the MIT License. See [LICENSE](LICENSE).

A Windows app for an Ubuntu computer on your network.

1. On a new Ubuntu Server install, check **Install OpenSSH server** on the installer screen and reboot.
2. Open Pelish Remote Viewer.
3. Enter the Ubuntu address, username, and password.
4. Click **Set up Ubuntu** once.
5. Click **Terminal** or **Desktop**.

Set up Ubuntu installs OpenSSH if it is missing, turns SSH on, installs the XFCE desktop, and starts that desktop when Ubuntu boots. You do not paste commands on Ubuntu, and you do not choose a port.

- **Terminal** is the command line in this window. Copy a command in Windows, click **Paste**, then press **Enter**.
- **Desktop** opens the Ubuntu screen in its own window. Copy and paste works between Windows and the desktop.

The password is not saved.

Use this on the same home or office network as the Ubuntu computer.

## Start it on Windows

If `dist\Pelish Remote Viewer.exe` is present, open that. The installed app is `Pelish Remote Viewer.exe`. Shortcuts in the Start menu and on the desktop open the program directly.

Clicking **Set up Ubuntu**, **Terminal**, or **Desktop** remembers the host and username. The password is never saved. Settings are stored in `%APPDATA%\PelishRemoteViewer\settings.json`.

Press **F1** or **Help** for the same steps.

## Find the Ubuntu address

On Ubuntu, during installation or from a local login:

```bash
hostname -I
```

Use the address that looks like `192.168.x.x` or `10.x.x.x`.

## If it does not connect

**Ubuntu is not reachable yet**

Port 22 is closed. On a new Ubuntu Server install, check **Install OpenSSH server** on the installer screen, reboot, then click **Set up Ubuntu** again.

**Login rejected**

Check the username and password. Use the account you created while installing Ubuntu. That account must be able to use sudo.

**Desktop did not open**

Click **Set up Ubuntu**, wait until it says the desktop is ready, then click **Desktop**.

**Host key changed**

If you reinstalled Ubuntu, remove the old line for that address from `%APPDATA%\PelishRemoteViewer\known_hosts` and from `%USERPROFILE%\.ssh\known_hosts`, then connect again. If you did not reinstall, do not accept the new key.

## Settings file

`config.example.json` shows the shape of the saved settings. The running app writes `%APPDATA%\PelishRemoteViewer\settings.json` and does not read the example file. The password is not part of the file.

## Files in this repository

- `dist/Pelish Remote Viewer.exe` is the Windows app.
- `installer_out/setup.exe` is the Windows installer.
- `release/Pelish Remote Viewer Instructions.pdf` is the instructions.
- `ubuntu_host/` is the Ubuntu setup that Set up Ubuntu uploads. `release/Ubtuntu/` is the same scripts.
- `assets/pelish.ico` is the Pelish icon.

`vendor/vncviewer.exe` is TigerVNC Viewer, used to open the Ubuntu desktop. TigerVNC is licensed under the GNU GPL.
