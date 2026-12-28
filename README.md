<div align="center">

<img src="adbrecon/static/icon.svg" width="72" alt="">

# adb-recon

**Manage your Android test devices from a browser or the command line.**

A web dashboard, scrcpy mirroring and a CLI over ADB, for Windows, Linux and macOS.
Python standard library only: nothing to `pip install`.

[Quick start](#quick-start) · [Dashboard](#dashboard) · [Command line](#command-line) · [Security](#security) · [Troubleshooting](#troubleshooting)

</div>

![Overview page: battery, storage, memory and CPU with live charts](docs/screenshots/overview-dark.png)

> [!IMPORTANT]
> Use adb-recon only on devices you own or have permission to test. A device must
> accept this computer on its own screen ("Allow USB debugging?") before anything
> works. adb-recon does not bypass that prompt.

## Quick start

You need **Python 3.8 or later** and a phone with
[USB debugging](https://developer.android.com/studio/debug/dev-options#Enable-debugging) turned on.

```bash
git clone https://github.com/rahul-masal/adb-recon.git
cd adb-recon
```

| | Windows | Linux / macOS |
|---|---|---|
| Install adb and scrcpy | `.\adb-recon.cmd setup` | `./adb-recon setup` |
| Open the dashboard | `.\adb-recon.cmd web` | `./adb-recon web` |

**No phone at hand?** Explore the dashboard with a made-up one:

```bash
python -m adbrecon web --demo
```

All screenshots on this page come from demo mode.

## Dashboard

`adb-recon web` opens `http://127.0.0.1:8765`. It has light and dark themes, works on
small screens, and <kbd>Ctrl</kbd> <kbd>K</kbd> jumps to any page.

| Page | What you can do |
|---|---|
| **Overview** | Watch battery, storage, memory, CPU and network live; flip quick settings such as Wi-Fi and dark mode; restart; export a device report or CSV |
| **Screen** | See the screen, tap, swipe, type and press keys from the browser; save screenshots; record a video of up to 3 minutes; start scrcpy with your choice of size, quality and frame rate |
| **Files** | Browse, upload by drag and drop, download, rename, delete, create folders, preview images and text |
| **Gallery** | Browse photos by folder and view them full size |
| **Apps** | Install APKs, bundles and split APKs; open, stop, disable, clear or uninstall apps; see versions and permissions; save an app's APK |
| **Processes** | See what is using memory and CPU |
| **Logs** | Follow logcat live for the whole phone or one app, jump to crashes, filter, pause, save |
| **Terminal** | Run shell commands with history |
| **Bug report** | Collect a screenshot, device details, logs and crashes into one zip, and review it before saving |
| **Connections** | Connect over Wi-Fi, pair with a code (Android 11+), save devices by name, scan your network |

Anything that deletes data or cuts a connection asks first.

### Screen control

![Screen page: the phone's screen beside touch, typing and mirroring controls](docs/screenshots/screen-dark.png)

### Bug reports

![Bug report page: notes, chosen app and what to include](docs/screenshots/report-light.png)

Everything stays on your computer, and you can read each file before saving the zip. The
phone's name and serial number are left out of the device details, but screenshots and
logs can still contain private information, so check them before sharing.

### Files and apps

| Files | Apps |
|---|---|
| ![Files page](docs/screenshots/files-light.png) | ![Apps page](docs/screenshots/apps-light.png) |

### Gallery and logs

| Gallery | Logs |
|---|---|
| ![Gallery page](docs/screenshots/gallery-dark.png) | ![Logs page](docs/screenshots/logcat-dark.png) |

### Processes, terminal and connections

| Processes | Terminal |
|---|---|
| ![Processes page](docs/screenshots/processes-light.png) | ![Terminal page](docs/screenshots/terminal-dark.png) |

| Connections | Light theme |
|---|---|
| ![Connections page](docs/screenshots/devices-light.png) | ![Overview page in the light theme](docs/screenshots/overview-light.png) |

## Command line

Run `adb-recon` with no command for the automatic flow: find the USB phone, switch it
to Wi-Fi debugging, connect, and start mirroring.

| Command | What it does |
|---|---|
| `setup` | Install adb and scrcpy and add them to your PATH |
| `auto` (default) | USB to Wi-Fi to mirroring. Options: `--no-mirror`, `--scan`, `--subnet`, `--allow`, `--yes`, `--no-path-setup` |
| `web` | Open the dashboard. Options: `--port`, `--host`, `--no-browser`, `--demo` |
| `devices` | List connected devices |
| `connect TARGET` / `disconnect [TARGET]` | Connect to or drop an address or saved name |
| `remote add NAME TARGET`, `remote list`, `remote remove NAME` | Manage saved devices |
| `remote-help [tailscale\|wireguard]` | How to reach a phone safely from another network |
| `scan [--subnet] [--connect]` | Look for open adb ports; `--connect` asks for each one |
| `mirror [--serial]` | Start scrcpy |
| `apps [--system]` | List installed apps |
| `install FILE...` | Install an APK, a bundle (`.xapk`, `.apks`, `.apkm`) or split APKs together |
| `uninstall PACKAGE...` | Remove apps |

With one device connected, `--serial` is optional. Commands that fail exit with a
non-zero code, except `connect`, which prints adb's answer.

```bash
adb-recon install base.apk split_config.en.apk split_config.arm64_v8a.apk
adb-recon remote add tablet 192.168.1.37
adb-recon connect tablet
```

## Security

- **Local by default.** The dashboard listens on `127.0.0.1`. Requests made by other
  websites through your browser are refused.
- **Network access is opt-in.** With `--host 0.0.0.0`, every visitor needs the private
  link printed at start-up. The connection is not encrypted, so use a network you trust.
- **Device data is untrusted.** File, app and device names are shown as plain text, and
  the page only runs its own script.
- **Public addresses need a second yes.** adb over the internet is risky; prefer a VPN
  (`adb-recon remote-help`).
- **Wi-Fi debugging opens port 5555** on every network the phone is on, until it
  restarts. Choose **USB only** on the Connections page when you are done.
- **Downloads.** scrcpy v5.2 is checked against its published SHA-256. Google's
  platform-tools come over HTTPS, and incomplete downloads are rejected.

Other programs running on your computer can reach the dashboard while it is open.

## Troubleshooting

| Problem | What to do |
|---|---|
| Phone shows "Waiting for approval" | Unlock it and tap **Allow** on the debugging prompt |
| "no Wi-Fi or hotspot IP found" | Put the phone on the same Wi-Fi as the computer, or join the phone's hotspot |
| Wi-Fi connection gone after a restart | Expected. Plug in the cable and switch to Wi-Fi again |
| `INSTALL_FAILED_MISSING_SPLIT` | Install all the split APKs together, or the whole bundle |
| "cannot listen on 127.0.0.1:8765" | A dashboard is already open; close it or use `--port 8766` |
| PowerShell blocks `adb-recon.ps1` | Use `.\adb-recon.cmd` instead |
| No scrcpy build for Linux arm64 | Install it from your package manager; adb-recon will use it |

## Build a single executable

```bash
.\build.ps1     # Windows: dist\adb-recon.exe
./build.sh      # Linux / macOS: dist/adb-recon
```

Python is not needed on the machine that runs it. adb and scrcpy are still downloaded on
first use, into `vendor/` beside the executable.

## Development

```bash
python -m unittest discover -s tests    # no device or network needed
```

```
adbrecon/
  cli.py        commands and the automatic flow
  webui.py      dashboard server and JSON API
  device.py     status, screen, files, apps, logs
  capture.py    screen recordings and bug reports
  static/       dashboard front end (plain HTML, CSS, JavaScript)
  demo.py       the made-up phone behind --demo
  core.py       adb wrapper            remotes.py   saved devices, address checks
  apps.py       install / uninstall    scan.py      network scan
  mirror.py     scrcpy launcher        acquire.py   adb and scrcpy downloads, PATH
tests/          unit tests
```

See [CHANGELOG.md](CHANGELOG.md) for what changed.

## License

[MIT](LICENSE). adb-recon downloads and runs
[scrcpy](https://github.com/Genymobile/scrcpy) and Google's
[platform-tools](https://developer.android.com/tools/releases/platform-tools), which have
their own licenses.
