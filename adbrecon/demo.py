"""A made-up phone for `adb-recon web --demo`: no adb, no device, nothing real."""

from __future__ import annotations

import math
import re
import shlex
import subprocess
import time
from pathlib import Path

from .core import Adb

ART = Path(__file__).resolve().parent / "static" / "demo"
USB, WIFI = "DEMO-0001", "192.168.1.24:5555"
PROPS = {
    "ro.product.model": "Aurora X1", "ro.product.manufacturer": "Demo Devices", "ro.product.device": "aurora",
    "ro.build.version.release": "16", "ro.build.version.sdk": "36", "ro.build.type": "user",
    "ro.build.version.security_patch": "2026-12-01", "ro.build.display.id": "DEMO.261201.004",
    "ro.soc.manufacturer": "Demo", "ro.soc.model": "D9400", "ro.product.cpu.abi": "arm64-v8a"}
USER_APPS = ["com.example.budget", "com.example.camera.pro", "com.example.chess", "com.example.fieldnotes",
             "com.example.fitness", "com.example.mail", "com.example.maps.offline", "com.example.music",
             "com.example.podcasts", "com.example.recipes", "com.example.weather", "org.example.reader"]
SYSTEM_APPS = ["android", "com.android.bluetooth", "com.android.camera2", "com.android.phone",
               "com.android.providers.media", "com.android.settings", "com.android.shell",
               "com.android.systemui", "com.android.vending"]
PROCESSES = [("system", 912, 14.2, "system_server"), ("u0_a112", 611, 6.1, "com.android.systemui"),
             ("u0_a201", 438, 9.7, "com.example.maps.offline"), ("u0_a187", 352, 2.4, "com.example.music"),
             ("u0_a166", 297, 1.2, "com.example.mail"), ("u0_a143", 241, 0.4, "com.example.weather"),
             ("graphics", 188, 7.9, "surfaceflinger"), ("u0_a210", 176, 0.0, "com.example.fieldnotes"),
             ("radio", 129, 0.6, "com.android.phone"), ("bluetooth", 104, 0.3, "com.android.bluetooth"),
             ("audioserver", 61, 1.8, "audioserver"), ("root", 24, 0.2, "adbd"), ("root", 11, 0.1, "init")]
LOGS = [("I", "ActivityManager", "Start proc 8123:com.example.weather/u0a143 for activity"),
        ("D", "WeatherSync", "Refreshing forecast for 3 saved places"),
        ("I", "WifiService", "RSSI -52 dBm, link speed 866 Mbps"),
        ("W", "AudioTrack", "Underrun count increased to 2"),
        ("I", "MusicPlayer", "Now playing: track 4 of 11"),
        ("E", "BudgetApp", "Sync failed: timeout after 10000 ms, will retry"),
        ("D", "SurfaceFlinger", "Frame presented in 7.8 ms"),
        ("V", "FieldNotes", "Autosaved draft"),
        ("W", "PackageManager", "Slow operation: 212 ms to resolve intent"),
        ("I", "BatteryService", "Level 82%, 31.4 C, charging over USB")] * 4 + [
        ("E", "AndroidRuntime", "FATAL EXCEPTION: main"),
        ("E", "AndroidRuntime", "Process: com.example.budget, PID: 4321"),
        ("E", "AndroidRuntime", "java.lang.IllegalStateException: No account selected"),
        ("E", "AndroidRuntime", "\tat com.example.budget.SyncActivity.onResume(SyncActivity.kt:48)")]
LOG_APPS = {"WeatherSync": "com.example.weather", "MusicPlayer": "com.example.music", "BudgetApp": "com.example.budget",
            "FieldNotes": "com.example.fieldnotes", "AndroidRuntime": "com.example.budget"}
README = "Field notes\n===========\n\n- Check the north trail markers\n- Replace the camera battery\n- Upload photos on Friday\n"


class DemoAdb(Adb):
    def __init__(self):
        super().__init__("adb")
        self.saved = {"test-tablet": "192.168.1.37:5555", "work-phone": "100.101.12.7:5555"}
        self.wireless = True
        self.disabled = {"com.example.chess"}
        self.apps = list(USER_APPS)
        self.toggles = {"wifi_on": "1", "bluetooth_on": "1", "airplane_mode_on": "0", "show_touches": "0",
                        "stay_on_while_plugged_in": "1", "accelerometer_rotation": "1", "night": "yes"}
        self.log_from = time.time() - 90
        now = int(time.time())
        self.files = {}  # path -> (is_dir, size, modified)
        for i, d in enumerate(("Alarms", "Android", "DCIM", "DCIM/Camera", "Documents", "Download", "Movies",
                               "Music", "Pictures", "Pictures/Screenshots", "Podcasts")):
            self.files["/sdcard/" + d] = (True, 0, now - 86400 * (i + 1))
        for i, name in enumerate(sorted(p.name for p in ART.glob("photo-*.jpg"))):
            self.files[f"/sdcard/DCIM/Camera/IMG_202612{20 - i:02d}_{name[6:]}"] = (
                False, (ART / name).stat().st_size, now - 86400 * (i + 2))
        for path, size, age in (("Documents/field-notes.txt", len(README), 2), ("Documents/budget-2026.csv", 18432, 5),
                                ("Documents/trail-map.pdf", 2411724, 9), ("Download/app-release.apk", 24117248, 1),
                                ("Download/release-notes.txt", len(README), 1), ("Music/morning-walk.mp3", 7340032, 40),
                                ("Movies/demo-reel.mp4", 187904819, 21)):
            self.files["/sdcard/" + path] = (False, size, now - 86400 * age)

    # -- adb ----------------------------------------------------------------- #
    def run(self, *args, timeout=30, binary=False):
        try:
            out, code = self._answer(list(args)), 0
        except LookupError as e:
            out, code = "", 1
            err = str(e.args[0])
        else:
            err = ""
        if binary:
            out = out if isinstance(out, bytes) else out.encode()
        return subprocess.CompletedProcess(args, code, out, err)

    def tcpip(self, serial, port=5555):
        return True

    def stream_file(self, serial, path):
        yield self._read(path)

    def _answer(self, args):
        if args[0] == "devices":
            rows = [f"{USB}\tdevice"] + ([f"{WIFI}\tdevice"] if self.wireless else [])
            return "List of devices attached\n" + "\n".join(rows) + "\n"
        if args[0] == "connect":
            self.wireless = self.wireless or args[1] == WIFI
            return f"connected to {args[1]}"
        if args[0] == "disconnect":
            self.wireless = False
            return "disconnected"
        if args[0] == "pair":
            return f"Successfully paired to {args[1]}"
        if args[0] == "-s":
            args = args[2:]
        if args[0] in ("shell", "exec-out"):
            return self._shell(args[1])
        if args[0] == "logcat":
            return self._logcat(args)
        if args[0] == "push":
            self.files[args[2]] = (False, Path(args[1]).stat().st_size, int(time.time()))
        if args[0] == "uninstall":
            if args[-1] not in self.apps:
                raise LookupError("Failure [DELETE_FAILED_INTERNAL_ERROR]")
            self.apps.remove(args[-1])
        return "Success"

    # -- device shell ---------------------------------------------------------- #
    def _shell(self, cmd):
        if "@@prop" in cmd or "@@stat" in cmd:
            return self._status("@@prop" in cmd)
        if cmd == "screencap -p":
            return (ART / "screen.png").read_bytes()
        if cmd.startswith("pm list packages -U"):
            return "".join(f"package:{n} uid:{10100 + i}\n" for i, n in enumerate(self.apps) if n == cmd.split()[-1])
        if cmd.startswith("dumpsys activity"):
            return "  topResumedActivity=ActivityRecord{1a2b3c u0 com.example.budget/.SyncActivity t42}\n"
        if cmd.startswith("pm list packages"):
            names = self.disabled if cmd.endswith("-d") else self.apps + ([] if "-3" in cmd else SYSTEM_APPS)
            return "".join(f"package:{n}\n" for n in sorted(names))
        if cmd.startswith("ps -A"):
            return "PID USER RSS %CPU NAME\n" + "".join(
                f"{900 + i * 317} {u} {mb * 1024} {cpu} {n}\n" for i, (u, mb, cpu, n) in enumerate(PROCESSES))
        if cmd.startswith("find ") and "-exec stat" in cmd:
            folder = self._norm(shlex.split(cmd)[1])
            return "".join(f"{'41ff' if d else '81b0'}|{size}|{when}|{folder}/{p.rsplit('/', 1)[1]}\n"
                           for p, (d, size, when) in self.files.items() if p.rsplit("/", 1)[0] == folder)
        if cmd.startswith("find "):
            return "\n".join(sorted((p for p in self.files if p.endswith(".jpg")), reverse=True))
        words = shlex.split(cmd)
        path = self._norm(words[-1])
        if words[0] == "ls":
            if path not in ("", "/sdcard") and not self.files.get(path, (False,))[0]:
                raise LookupError(f"ls: {words[-1]}: No such file or directory")
            if not path:
                return "sdcard/\n"
            return "".join(p.rsplit("/", 1)[1] + ("/" if v[0] else "") + "\n"
                           for p, v in self.files.items() if p.rsplit("/", 1)[0] == path)
        if words[0] == "test":
            if self.files.get(path, (True,))[0] and not path.startswith("/data/app/"):
                raise LookupError("")
            return ""
        if words[0] == "stat":
            return str(len(self._read(path)))
        if words[0] == "head":
            return self._read(path)
        if words[0] == "mkdir":
            self.files[path] = (True, 0, int(time.time()))
            return ""
        if words[0] == "rm":
            self.files = {p: v for p, v in self.files.items() if p != path and not p.startswith(path + "/")}
            return ""
        if words[0] == "if":
            src, dst = self._norm(words[-2]), path
            self.files = {dst + p[len(src):] if p == src or p.startswith(src + "/") else p: v
                          for p, v in self.files.items()}
            return ""
        if words[0] == "getprop":
            return PROPS.get(words[1], "") if len(words) > 1 else self._props()
        if words[:2] == ["dumpsys", "package"]:
            return self._package(words[2])
        if words[:2] == ["pm", "path"]:
            return f"package:/data/app/{words[2]}/base.apk\n"
        if words[:2] in (["pm", "enable"], ["pm", "disable-user"]):
            (self.disabled.discard if words[1] == "enable" else self.disabled.add)(words[-1])
            return "ok"
        if words[:2] == ["pm", "clear"]:
            return "Success"
        if self._toggle(cmd) or words[0] in ("input", "am", "monkey"):
            return ""
        return self._terminal(cmd)

    @staticmethod
    def _norm(path):
        return path.rstrip("/")

    def _read(self, path):
        m = re.search(r"IMG_\d+_(\d+)\.jpg$", path)
        if m:
            return (ART / f"photo-{m.group(1)}.jpg").read_bytes()
        return README.encode() if path.endswith(".txt") else b"This is demo content.\n"

    def _props(self):
        return "\n".join(f"[{k}]: [{v}]" for k, v in PROPS.items())

    def _toggle(self, cmd):
        for pattern, key in ((r"svc wifi (enable|disable)", "wifi_on"), (r"svc bluetooth (enable|disable)", "bluetooth_on"),
                             (r"airplane-mode (enable|disable)", "airplane_mode_on"), (r"uimode night (yes|no)", "night"),
                             (r"show_touches (1|0)", "show_touches"), (r"stayon (true|false)", "stay_on_while_plugged_in"),
                             (r"accelerometer_rotation (1|0)", "accelerometer_rotation")):
            m = re.search(pattern, cmd)
            if m:
                on = m.group(1) in ("enable", "yes", "1", "true")
                self.toggles[key] = ("yes" if on else "no") if key == "night" else str(int(on))
                return True
        return False

    def _status(self, details):
        if details:
            t = self.toggles
            parts = {"prop": self._props(), "size": "Physical size: 1080x2400", "density": "Physical density: 420",
                     "name": "Aurora X1 (demo)", "cores": "8", "kernel": "6.6.0-demo", "wifi": t["wifi_on"],
                     "bluetooth": t["bluetooth_on"], "airplane": t["airplane_mode_on"],
                     "dark_mode": f"Night mode: {t['night']}", "show_touches": t["show_touches"],
                     "stay_awake": t["stay_on_while_plugged_in"], "auto_rotate": t["accelerometer_rotation"]}
        else:
            now = time.time()
            # Running totals whose slope wobbles, so the live charts have something to show.
            busy = int(34 * now + 90 * math.sin(now / 5) + 25 * math.sin(now / 1.7)) % 10 ** 9
            total = int(100 * now) % 10 ** 9 + 10 ** 9
            rx = int(900000 * now + 3200000 * math.sin(now / 4)) % 10 ** 11
            tx = int(260000 * now + 700000 * math.sin(now / 3)) % 10 ** 11
            used = 5400000 + int(260000 * math.sin(now / 9))
            parts = {"stat": f"cpu {busy} 0 0 {total - busy} 0 0 0 0",
                     "mem": f"MemTotal: 11800000 kB\nMemFree: 900000 kB\nMemAvailable: {11800000 - used} kB",
                     "battery": "  status: 2\n  health: 2\n  level: 82\n  scale: 100\n  temperature: 314",
                     "df": "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/demo 243000000 96000000 147000000 40% /data",
                     "uptime": f"{284400 + now % 86400:.2f} 0", "net": f"wlan0: {rx} 0 0 0 0 0 0 0 {tx} 0 0 0 0 0 0 0"}
        return "".join(f"@@{k}\n{v}\n" for k, v in parts.items())

    @staticmethod
    def _package(name):
        return (f"Package [{name}]\n    versionCode=214 minSdk=26 targetSdk=36\n    versionName=2.1.4\n"
                "    firstInstallTime=2026-09-14 10:22:31\n    lastUpdateTime=2026-12-19 08:05:12\n"
                "    installerPackageName=com.android.vending\n    runtime permissions:\n"
                "      android.permission.ACCESS_FINE_LOCATION: granted=true\n"
                "      android.permission.CAMERA: granted=false\n"
                "      android.permission.INTERNET: granted=true\n"
                "      android.permission.POST_NOTIFICATIONS: granted=true\n")

    def _logcat(self, args):
        if "-c" in args:
            self.log_from = time.time()
            return ""
        order = "VDIWEF"
        uid = next((int(a[6:]) for a in args if a.startswith("--uid=")), None)
        only = self.apps[uid - 10100] if uid is not None else None
        rows, t = [], self.log_from
        while t < time.time():
            level, tag, text = LOGS[int(t / 0.9) % len(LOGS)]
            if (order.index(level) >= order.index(args[-1][-1]) and only in (None, LOG_APPS.get(tag))
                    and ("crash" not in args or tag == "AndroidRuntime")):
                rows.append(time.strftime("%m-%d %H:%M:%S", time.localtime(t))
                            + f".{int(t * 1000) % 1000:03d}  4{int(t) % 900:03d}  4120 {level} {tag}: {text}")
            t += 0.9
        return "\n".join(rows[-400:])

    @staticmethod
    def _terminal(cmd):
        known = {"uptime": " 10:24:07 up 3 days,  7:00,  0 users,  load average: 1.42, 1.18, 1.05\n",
                 "whoami": "shell\n", "pwd": "/\n", "date": time.strftime("%a %b %d %H:%M:%S %Y\n"),
                 "df -h /sdcard": "Filesystem      Size  Used Avail Use% Mounted on\n"
                                  "/dev/fuse       232G   92G  140G  40% /storage/emulated\n",
                 "wm size": "Physical size: 1080x2400\n",
                 "dumpsys battery": "Current Battery Service state:\n  AC powered: false\n  USB powered: true\n"
                                    "  status: 2\n  health: 2\n  present: true\n  level: 82\n  scale: 100\n"
                                    "  temperature: 314\n"}
        if cmd in known:
            return known[cmd]
        if cmd.startswith("echo "):
            return cmd[5:] + "\n"
        raise LookupError(f"/system/bin/sh: {cmd.split()[0]}: not available in demo mode")
