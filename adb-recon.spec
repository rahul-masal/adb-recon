# PyInstaller spec for adb-recon -> a single self-contained executable.
# Build:  pyinstaller adb-recon.spec   (output in ./dist)
# The embedded web UI is pure Python strings, so no data files are needed.

block_cipher = None

a = Analysis(
    ['adb_recon.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=[
        'adbrecon', 'adbrecon.cli', 'adbrecon.core', 'adbrecon.acquire',
        'adbrecon.apps', 'adbrecon.scan', 'adbrecon.mirror', 'adbrecon.webui',
        'adbrecon.util',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=['tkinter', 'test', 'unittest'],
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz, a.scripts, a.binaries, a.zipfiles, a.datas, [],
    name='adb-recon',
    debug=False,
    strip=False,
    upx=True,
    console=True,
)
