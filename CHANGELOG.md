# Changelog

## 2.1.0 (2026-12-29)

### Added
- Screen recording from the dashboard, saved as MP4 (up to 3 minutes, without sound).
- Bug reports: a screenshot, device details, logs and crashes in one zip, with a review
  step before saving.
- Logs for a single app, including lines from before it restarted, with crashes
  highlighted and a crashes-only view.

## 2.0.0 (2026-12-28)

### Added
- New web dashboard: live overview, screen control, file management, gallery, app
  management, processes, logs, terminal and connections, in light and dark themes.
- `web --demo`: try the dashboard with a made-up phone.
- Saved devices, pairing by code, `HOST:PORT` addresses and VPN help (`remote-help`).
- Unit tests.

### Changed
- `scan --connect` asks before each device; use `--yes` to skip that.
- `install` and `uninstall` exit with code 1 on failure. `install` does nothing if any
  of the given files is missing.
- scrcpy runs without an extra console window.
- The launchers work from any folder.

### Fixed
- Security: other websites could send commands to the web panel through the browser.
- Security: a crafted file or app name could run script in the web panel.
- Connecting to a public internet address now asks for confirmation.
- The phone's mobile-data address could be used instead of its Wi-Fi address.
- Connecting reported failure while the phone was still authorizing the computer.
- File names outside the system's code page crashed listings on Windows.
- An interrupted download broke every later run.
- Downloads of missing files, or of files with non-English names, were broken.
- A second panel could silently share a port on Windows.
