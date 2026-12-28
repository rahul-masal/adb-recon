"""Device operations behind the dashboard: status, screen, input, files, apps, logs.

Everything that reaches the device shell is either a constant, checked against a
fixed list, or quoted with shlex.quote()."""

from __future__ import annotations

import re
import shlex
import stat

from .core import Adb


class DeviceError(RuntimeError):
    """A device operation failed; the message is shown to the user."""


PACKAGE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*")
KEYS = {"home": 3, "back": 4, "recents": 187, "power": 26, "volume_up": 24, "volume_down": 25,
        "mute": 164, "enter": 66, "delete": 67, "play_pause": 85, "next": 87, "previous": 88,
        "wake": 224, "sleep": 223, "notifications": 83, "menu": 82, "camera": 27}
LOG_LEVELS = ("V", "D", "I", "W", "E", "F")
# name -> (command when on, command when off)
TOGGLES = {
    "wifi": ("svc wifi enable", "svc wifi disable"),
    "bluetooth": ("svc bluetooth enable", "svc bluetooth disable"),
    "airplane": ("cmd connectivity airplane-mode enable", "cmd connectivity airplane-mode disable"),
    "dark_mode": ("cmd uimode night yes", "cmd uimode night no"),
    "show_touches": ("settings put system show_touches 1", "settings put system show_touches 0"),
    "stay_awake": ("svc power stayon true", "svc power stayon false"),
    "auto_rotate": ("settings put system accelerometer_rotation 1",
                    "settings put system accelerometer_rotation 0"),
}


def shell(adb: Adb, serial: str, cmd: str, what: str = "command failed", timeout: int = 20) -> str:
    """Run a shell command; DeviceError with the device's own message if it fails."""
    r = adb.run("-s", serial, "shell", cmd, timeout=timeout)
    if r.returncode != 0:
        raise DeviceError((r.stderr or "").strip() or (r.stdout or "").strip() or what)
    return r.stdout


def _sections(adb: Adb, serial: str, commands: dict, timeout: int = 20) -> dict:
    """Run several read-only commands in one round trip; a failing one gives ''."""
    script = "; ".join(f"echo '@@{name}'; {cmd} 2>/dev/null" for name, cmd in commands.items())
    r = adb.run("-s", serial, "shell", script + "; true", timeout=timeout)
    if r.returncode != 0:
        raise DeviceError((r.stderr or "").strip() or "device not reachable")
    found = dict.fromkeys(commands, "")
    for part in re.split(r"^@@", r.stdout, flags=re.M)[1:]:
        name, _, body = part.partition("\n")
        found[name.strip()] = body.strip()
    return found


def _int(text, default=None):
    try:
        return int(text)
    except (TypeError, ValueError):
        return default


def _package(name) -> str:
    if not isinstance(name, str) or not PACKAGE_RE.fullmatch(name):
        raise DeviceError(f"invalid package name: {name!r}")
    return name


# --------------------------------------------------------------------------- #
# status
# --------------------------------------------------------------------------- #
def overview(adb: Adb, serial: str) -> dict:
    s = _sections(adb, serial, {
        "prop": "getprop",
        "size": "wm size",
        "density": "wm density",
        "name": "settings get global device_name",
        "cores": "nproc",
        "kernel": "uname -r",
        "wifi": "settings get global wifi_on",
        "bluetooth": "settings get global bluetooth_on",
        "airplane": "settings get global airplane_mode_on",
        "dark_mode": "cmd uimode night",
        "show_touches": "settings get system show_touches",
        "stay_awake": "settings get global stay_on_while_plugged_in",
        "auto_rotate": "settings get system accelerometer_rotation",
    })
    prop = dict(re.findall(r"^\[(.+?)\]: \[(.*?)\]\r?$", s["prop"], re.M))
    size = re.findall(r"(\d+x\d+)", s["size"])
    density = re.findall(r"(\d+)", s["density"])
    name = s["name"] if s["name"] not in ("", "null") else ""
    model = prop.get("ro.product.model", "unknown")
    toggles = {k: s[k] not in ("", "0", "null") for k in TOGGLES if k != "dark_mode"}
    toggles["dark_mode"] = s["dark_mode"].endswith("yes")
    return {
        "name": name or model,
        "model": model,
        "manufacturer": prop.get("ro.product.manufacturer", ""),
        "android": prop.get("ro.build.version.release", ""),
        "details": [
            ["Model", model],
            ["Manufacturer", prop.get("ro.product.manufacturer", "")],
            ["Codename", prop.get("ro.product.device", "")],
            ["Android version", prop.get("ro.build.version.release", "")],
            ["API level", prop.get("ro.build.version.sdk", "")],
            ["Security patch", prop.get("ro.build.version.security_patch", "")],
            ["Build", prop.get("ro.build.display.id", "")],
            ["Build type", prop.get("ro.build.type", "")],
            ["Chipset", " ".join(filter(None, (prop.get("ro.soc.manufacturer"), prop.get("ro.soc.model"))))
             or prop.get("ro.board.platform", "")],
            ["CPU", " · ".join(filter(None, (prop.get("ro.product.cpu.abi"),
                                            s["cores"] and s["cores"] + " cores")))],
            ["Display", " · ".join(filter(None, (size and size[-1], density and density[-1] + " dpi")))],
            ["Kernel", s["kernel"]],
            ["Serial", serial],
        ],
        "toggles": toggles,
    }


BATTERY_STATUS = {2: "Charging", 3: "Discharging", 4: "Not charging", 5: "Full"}
BATTERY_HEALTH = {2: "Good", 3: "Overheating", 4: "Dead", 5: "Over voltage", 6: "Failure", 7: "Cold"}


def metrics(adb: Adb, serial: str) -> dict:
    """Live numbers. CPU and network are running totals; the page works out rates."""
    s = _sections(adb, serial, {
        "stat": "head -1 /proc/stat", "mem": "head -5 /proc/meminfo", "battery": "dumpsys battery",
        "df": "df -k /data", "uptime": "cat /proc/uptime", "net": "cat /proc/net/dev"})
    ticks = [int(x) for x in re.findall(r"\d+", s["stat"].replace("cpu", "", 1))][:8]
    mem = {k: int(v) * 1024 for k, v in re.findall(r"(\w+):\s+(\d+) kB", s["mem"])}
    batt = dict(re.findall(r"^\s*([A-Za-z ]+): (\S+)", s["battery"], re.M))
    disk = re.findall(r"\s(\d+)\s+(\d+)\s+(\d+)\s+\d+%", s["df"])
    rx = tx = 0
    for name, body in re.findall(r"^\s*([\w.-]+):\s*(.+)$", s["net"], re.M):
        cols = body.split()
        if re.match(r"wlan|ap\d|rmnet|ccmni|eth", name) and len(cols) >= 9:
            rx, tx = rx + int(cols[0]), tx + int(cols[8])
    level, scale = _int(batt.get("level")), _int(batt.get("scale"), 100) or 100
    temp = _int(batt.get("temperature"))
    return {
        "cpu": {"total": sum(ticks), "idle": ticks[3] + ticks[4]} if len(ticks) >= 5 else None,
        "memory": {"total": mem["MemTotal"], "used": mem["MemTotal"] - mem["MemAvailable"]}
        if "MemTotal" in mem and "MemAvailable" in mem else None,
        "storage": {"total": int(disk[-1][0]) * 1024, "used": (int(disk[-1][0]) - int(disk[-1][2])) * 1024}
        if disk else None,
        "battery": {
            "level": round(level * 100 / scale), "temperature": temp / 10 if temp is not None else None,
            "status": BATTERY_STATUS.get(_int(batt.get("status")), "Unknown"),
            "health": BATTERY_HEALTH.get(_int(batt.get("health")), "Unknown"),
            "charging": _int(batt.get("status")) in (2, 5)} if level is not None else None,
        "uptime": float(s["uptime"].split()[0]) if s["uptime"] else None,
        "network": {"rx": rx, "tx": tx} if s["net"] else None,
    }


def processes(adb: Adb, serial: str):
    out = shell(adb, serial, "ps -A -o PID,USER,RSS,PCPU,NAME", "cannot list processes")
    rows = []
    for line in out.splitlines()[1:]:
        c = line.split(None, 4)
        if len(c) == 5 and c[0].isdigit():
            rows.append({"pid": int(c[0]), "user": c[1], "memory": (_int(c[2], 0)) * 1024,
                         "cpu": float(c[3]) if re.fullmatch(r"[\d.]+", c[3]) else 0, "name": c[4]})
    return sorted(rows, key=lambda p: -p["memory"])


# --------------------------------------------------------------------------- #
# screen and input
# --------------------------------------------------------------------------- #
def screenshot(adb: Adb, serial: str) -> bytes:
    data = adb.exec_out(serial, "screencap -p", timeout=30)
    start = data.find(b"\x89PNG\r\n\x1a\n")  # some builds print a warning first
    if start < 0:
        raise DeviceError("the device did not return a screenshot")
    return data[start:]


def press(adb: Adb, serial: str, key: str) -> None:
    if key not in KEYS:
        raise DeviceError(f"unknown key: {key!r}")
    shell(adb, serial, f"input keyevent {KEYS[key]}")


def tap(adb: Adb, serial: str, x, y) -> None:
    shell(adb, serial, f"input tap {int(x)} {int(y)}")


def swipe(adb: Adb, serial: str, x1, y1, x2, y2, ms=250) -> None:
    ms = max(50, min(int(ms), 3000))
    shell(adb, serial, f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {ms}")


def type_text(adb: Adb, serial: str, text: str) -> None:
    if not text or not all(" " <= c <= "~" for c in text):
        raise DeviceError("Android's input command can only type plain English characters")
    shell(adb, serial, "input text " + shlex.quote(text.replace(" ", "%s")))


# --------------------------------------------------------------------------- #
# settings and power
# --------------------------------------------------------------------------- #
def toggle(adb: Adb, serial: str, name: str, on: bool) -> None:
    if name not in TOGGLES:
        raise DeviceError(f"unknown setting: {name!r}")
    shell(adb, serial, TOGGLES[name][0 if on else 1])


def reboot(adb: Adb, serial: str, mode: str = "") -> None:
    if mode not in ("", "recovery", "bootloader"):
        raise DeviceError(f"unknown reboot mode: {mode!r}")
    r = adb.run("-s", serial, "reboot", *([mode] if mode else []), timeout=20)
    if r.returncode != 0:
        raise DeviceError((r.stderr or r.stdout).strip() or "reboot failed")


# --------------------------------------------------------------------------- #
# files
# --------------------------------------------------------------------------- #
def _path(path) -> str:
    if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
        raise DeviceError("an absolute path is required")
    return path


def list_files(adb: Adb, serial: str, path: str):
    """Directory entries with size and modified time where the device allows it."""
    path = _path(path)
    folder = path.rstrip("/") + "/"  # follow a link such as /sdcard
    entries, err = adb.list_dir(serial, folder)
    if err:
        raise DeviceError(err)
    cmd = (f"find {shlex.quote(folder)} -mindepth 1 -maxdepth 1 "
           "-exec stat -L -c '%f|%s|%Y|%n' {} + 2>/dev/null; true")
    info = {}
    for line in adb.shell(serial, cmd, timeout=30).splitlines():
        parts = line.split("|", 3)
        if len(parts) == 4:
            info[parts[3].rsplit("/", 1)[-1]] = parts
    for e in entries:
        mode, size, when, _ = info.get(e["name"], ("", "", "", ""))
        if mode:
            e["is_dir"] = stat.S_ISDIR(int(mode, 16))
        e["size"] = None if e["is_dir"] else _int(size)
        e["modified"] = _int(when)
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return entries


def read_text(adb: Adb, serial: str, path: str, limit: int = 262144) -> dict:
    err = adb.read_error(serial, _path(path))
    if err:
        raise DeviceError(err)
    data = adb.exec_out(serial, f"head -c {limit + 1} {shlex.quote(path)}", timeout=60)
    if b"\0" in data[:4096]:
        raise DeviceError("this looks like a binary file; download it instead")
    return {"text": data[:limit].decode("utf-8", "replace"), "truncated": len(data) > limit}


def make_dir(adb: Adb, serial: str, path: str) -> None:
    shell(adb, serial, f"mkdir {shlex.quote(_path(path))}", "cannot create the folder")


def rename(adb: Adb, serial: str, path: str, new_path: str) -> None:
    src, dst = shlex.quote(_path(path)), shlex.quote(_path(new_path))
    shell(adb, serial, f"if [ -e {dst} ]; then echo 'that name is already taken' >&2; exit 1; fi; "
                       f"mv {src} {dst}", "cannot rename")


# Folders whose deletion would wipe far more than one item.
PROTECTED = {"/", "/sdcard", "/storage", "/storage/emulated", "/storage/emulated/0", "/data",
             "/data/local", "/data/local/tmp", "/system", "/vendor", "/mnt", "/mnt/sdcard",
             "/storage/self", "/storage/self/primary"}


def delete(adb: Adb, serial: str, path: str) -> None:
    clean = "/" + "/".join(p for p in _path(path).split("/") if p not in ("", "."))
    if ".." in clean.split("/") or clean in PROTECTED or clean.count("/") < 2:
        raise DeviceError(f"refusing to delete {path}")
    shell(adb, serial, f"rm -r {shlex.quote(clean)}", "cannot delete", timeout=120)


def upload(adb: Adb, serial: str, local: str, remote: str) -> None:
    r = adb.run("-s", serial, "push", local, _path(remote), timeout=1800)
    if r.returncode != 0:
        raise DeviceError((r.stderr or r.stdout).strip() or "upload failed")


# --------------------------------------------------------------------------- #
# apps
# --------------------------------------------------------------------------- #
def disabled_packages(adb: Adb, serial: str):
    out = adb.shell(serial, "pm list packages -d", timeout=30)
    return sorted(ln[8:].strip() for ln in out.splitlines() if ln.startswith("package:"))


def app_details(adb: Adb, serial: str, package: str) -> dict:
    out = shell(adb, serial, f"dumpsys package {_package(package)}", timeout=30)

    def first(pattern):
        m = re.search(pattern, out)
        return m.group(1).strip() if m else ""
    if not first(r"(versionName=)"):
        raise DeviceError(f"{package} is not installed")
    granted = sorted(set(re.findall(r"^\s+([\w.]+): granted=true", out, re.M)))
    return {
        "package": package,
        "details": [["Version", first(r"versionName=(.*)")], ["Version code", first(r"versionCode=(\d+)")],
                    ["Target SDK", first(r"targetSdk=(\d+)")], ["Minimum SDK", first(r"minSdk=(\d+)")],
                    ["Installed", first(r"firstInstallTime=(.*)")], ["Updated", first(r"lastUpdateTime=(.*)")],
                    ["Installed by", first(r"installerPackageName=(\S+)")]],
        "permissions": granted,
    }


def app_action(adb: Adb, serial: str, package: str, action: str) -> str:
    pkg = _package(package)
    commands = {
        "launch": f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1",
        "stop": f"am force-stop {pkg}",
        "clear": f"pm clear {pkg}",
        "enable": f"pm enable {pkg}",
        "disable": f"pm disable-user --user 0 {pkg}",
    }
    if action not in commands:
        raise DeviceError(f"unknown action: {action!r}")
    r = adb.run("-s", serial, "shell", commands[action], timeout=60)
    out = (r.stdout + r.stderr).strip()
    if action == "launch" and "No activities found" in out:
        raise DeviceError(f"{pkg} has no screen to open")
    if r.returncode != 0 or (action == "clear" and "Success" not in out):
        raise DeviceError(out.splitlines()[-1] if out else f"{action} failed")
    return {"launch": "Opened", "stop": "Stopped", "clear": "Cleared data for",
            "enable": "Enabled", "disable": "Disabled"}[action] + " " + pkg


def apk_paths(adb: Adb, serial: str, package: str):
    out = shell(adb, serial, f"pm path {_package(package)}", f"{package} is not installed")
    return [ln[8:].strip() for ln in out.splitlines() if ln.startswith("package:")]


# --------------------------------------------------------------------------- #
# logs
# --------------------------------------------------------------------------- #
LOG_RE = re.compile(r"(\d\d-\d\d) (\d\d:\d\d:\d\d\.\d+)\s+(\d+)\s+(\d+) ([VDIWEF]) (.*?)\s*: ?(.*)")


def check_installed(adb: Adb, serial: str, package: str) -> int:
    """The app's user id; DeviceError if it is not installed."""
    out = adb.shell(serial, f"pm list packages -U --user 0 {_package(package)}", timeout=30)
    m = re.search(rf"^package:{re.escape(package)} uid:(\d+)", out, re.M)
    if not m:
        raise DeviceError(f"{package} is not installed")
    return int(m.group(1))


def log_text(adb: Adb, serial: str, level: str = "I", lines: int = 400, package: str = "",
             crashes: bool = False) -> str:
    """Recent log lines, optionally from one app or from the crash log only.

    Filtering by the app's user id, not its process, keeps lines from before a restart."""
    if level not in LOG_LEVELS:
        raise DeviceError(f"unknown log level: {level!r}")
    args = ["logcat", "-d", "-v", "threadtime", "-t", str(max(1, min(int(lines), 5000)))]
    if crashes:
        args += ["-b", "crash"]
    if package:
        args.append(f"--uid={check_installed(adb, serial, package)}")
    r = adb.run("-s", serial, *args, f"*:{level}", timeout=30)
    if r.returncode != 0:
        raise DeviceError((r.stderr or "").strip() or "cannot read the log")
    return "\n".join(ln.rstrip() for ln in r.stdout.splitlines() if not ln.startswith("--------- "))


def logcat(adb: Adb, serial: str, level: str = "I", lines: int = 400, package: str = "", crashes: bool = False):
    text = log_text(adb, serial, level, lines, package, crashes)
    rows = (LOG_RE.fullmatch(ln) for ln in text.splitlines())
    return [{"time": m[2], "pid": m[3], "level": m[5], "tag": m[6], "message": m[7]} for m in rows if m]


def clear_logcat(adb: Adb, serial: str) -> None:
    r = adb.run("-s", serial, "logcat", "-c", timeout=20)
    if r.returncode != 0:
        raise DeviceError((r.stderr or "").strip() or "cannot clear the log")
