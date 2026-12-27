# adb-recon

A cross-platform (Windows / Linux / macOS) toolkit for driving **Android test
devices you own or are authorized to test** over ADB + scrcpy — with a CLI, a
local web control panel, and a one-file executable build.

```
adb-recon devices            list connected devices
adb-recon                    USB -> enable Wi-Fi debugging -> mirror (default)
adb-recon web                open the browser control panel
adb-recon install app.apk    install an APK
adb-recon mirror             scrcpy screen mirroring
```

## Features

- **Zero manual setup** — downloads + checksum-verifies **scrcpy v5.2** and
  Google's official **platform-tools (adb)** for your OS/arch, and adds them to
  your PATH.
- **USB → wireless** — enables `adb tcpip 5555`, reads the device Wi-Fi IP, and
  connects so you can unplug the cable.
- **Network discovery** — scans your subnet for hosts exposing adb on `:5555`.
- **scrcpy mirroring** — launches screen mirroring per device.
- **APK management** — install and uninstall, including **split App Bundles**:
  drop a `.xapk` / `.apks` / `.apkm`, or several split `.apk` parts, and the tool
  runs `install-multiple` (fixes `INSTALL_FAILED_MISSING_SPLIT`).
- **Web control panel** — browse the device filesystem, download files, view a
  **photo gallery** (DCIM / Pictures / Download / Movies), manage apps, connect,
  scan, and mirror — all from your browser. Served on `127.0.0.1` only.

## Authorization — read this

ADB only controls a device that has **accepted this machine's RSA key** — the
*"Allow USB debugging?"* prompt the device shows on first USB connection. That
on-device prompt is the consent gate; this tool does **not** bypass it, and a
host on `:5555` that has never trusted your machine will refuse. Use this only on
devices you own or have explicit permission to test. The network scan asks before
each connection for this reason.

## Install & run

Requires **Python 3.8+**. From this folder:

```bash
# Linux / macOS / Git-Bash
./adb-recon setup            # install adb + scrcpy, fix PATH
./adb-recon web

# Windows (cmd or PowerShell) — no execution-policy change needed
.\adb-recon.cmd setup
.\adb-recon.cmd web

# or directly, any OS
python -m adbrecon <command>
```

> **PowerShell note:** running `.\adb-recon.ps1` may fail with *"running scripts
> is disabled on this system"*. That's Windows' default execution policy. Either
> use `.\adb-recon.cmd` (not affected) / `python -m adbrecon`, or enable scripts
> once for your user: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Commands

| Command | What it does |
|---|---|
| `setup` | Install adb + scrcpy and add them to PATH |
| *(no command)* / `auto` | USB → enable Wi-Fi debugging → mirror. Flags: `--scan`, `--subnet CIDR`, `--allow ip,ip`, `--yes`, `--no-mirror`, `--no-path-setup` |
| `devices` | List adb devices with model / Android version / link type |
| `connect HOST [--port]` | `adb connect HOST:5555` |
| `disconnect [SERIAL]` | Disconnect one device, or all if omitted |
| `scan [--subnet] [--connect]` | Scan the local subnet for `:5555`; optionally connect to each |
| `mirror [--serial]` | Launch scrcpy (prefers the wireless device) |
| `apps [--serial] [--system]` | List installed packages |
| `install APK... [--serial]` | Install an APK, a bundle (`.xapk`/`.apks`/`.apkm`), or several split APKs together (auto `install-multiple`) |
| `uninstall PKG... [--serial]` | Uninstall one or more packages |
| `web [--port 8765] [--host] [--no-browser]` | Launch the web control panel |

When exactly one device is connected, `--serial` is optional.

## Web control panel

```bash
adb-recon web            # opens http://127.0.0.1:8765 in your browser
```

Tabs: **Devices** (connect / scan / enable Wi-Fi / disconnect / mirror),
**Files** (navigate the device, download, preview images), **Gallery** (photo
thumbnails pulled on demand), **Apps** (drag-drop APK install, filter, uninstall).
It binds to localhost only and talks to your local adb.

## PATH setup

By default `setup` / `auto` persist the adb + scrcpy folders to your PATH:

- **Windows** → user `Path` in the registry (`HKCU\Environment`); effective in
  **new** terminals.
- **Linux / macOS** → a marked block in `~/.zshrc` / `~/.bashrc` / `~/.profile`.

Idempotent and easy to undo. Opt out with `--no-path-setup`.

## Build a standalone executable

No Python needed on the target machine afterwards.

```bash
# Windows
.\build.ps1          # -> dist\adb-recon.exe

# Linux / macOS
./build.sh           # -> dist/adb-recon
```

This uses PyInstaller (`adb-recon.spec`). The launchers prefer `dist/adb-recon`
automatically when present. scrcpy/adb are still downloaded on first run into
`vendor/` next to the executable.

## Platform notes

- **Windows:** adb ships both inside the scrcpy zip and in platform-tools — no
  manual install.
- **Linux / macOS:** platform-tools (adb) is auto-downloaded. On **Linux arm64**
  there is no prebuilt scrcpy v5.2, so `apt install scrcpy` (the tool then uses
  the system binary).
- Reading the device IP prefers `wlan0`; the phone must share your Wi-Fi.
- `adb tcpip 5555` persists until the device reboots or you run `adb usb`.

## Layout

```
adbrecon/            package
  cli.py             argparse dispatch + the auto flow
  acquire.py         scrcpy/platform-tools download, PATH setup
  core.py            Adb wrapper (devices, shell, files)
  apps.py            install / uninstall / list
  scan.py            subnet discovery
  mirror.py          scrcpy launcher
  webui.py           http.server web UI (embedded frontend)
adb_recon.py         launcher / PyInstaller entry
adb-recon*           bash / PowerShell / cmd launchers
adb-recon.spec       PyInstaller build spec
```
