# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [
    ('assets/pelish.ico', 'assets'),
    ('assets/pelish.png', 'assets'),
    ('vendor/vncviewer.exe', 'vendor'),
    ('ubuntu_host/install.sh', 'ubuntu_host'),
    ('ubuntu_host/xstartup', 'ubuntu_host'),
    ('ubuntu_host/pelish-vnc.sh', 'ubuntu_host'),
    ('ubuntu_host/pelish-vnc.service', 'ubuntu_host'),
    ('ubuntu_host/pelish-connect.sh', 'ubuntu_host'),
]
binaries = []
hiddenimports = ['paramiko.ed25519key', 'paramiko.ecdsakey']
tmp_ret = collect_all('paramiko')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('cryptography')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('bcrypt')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('nacl')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Pelish Remote Viewer',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/pelish.ico'],
)
