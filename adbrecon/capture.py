"""Things the dashboard produces on this computer: recordings and bug reports.

They live in a temporary folder until the browser saves them, and are deleted
when the dashboard stops."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile

from . import __version__, device
from .core import Adb
from .device import DeviceError

QUALITIES = {"high": 12, "standard": 6, "small": 2}  # Mbit/s
LIMITS = (30, 60, 180)  # seconds; Android's recorder stops at 3 minutes


class Outbox:
    """Generated files waiting to be saved by the browser, found by a random id."""

    def __init__(self):
        self.dir = None
        self.items = {}  # id -> (path, download name, extra)

    def path(self) -> str:
        if self.dir is None:
            self.dir = tempfile.mkdtemp(prefix="adb-recon-out-")
        return os.path.join(self.dir, secrets.token_hex(8))

    def add(self, path: str, name: str, **extra) -> str:
        key = secrets.token_urlsafe(12)
        self.items[key] = (path, name, extra)
        return key

    def discard(self, key: str) -> None:
        item = self.items.pop(key, None)
        if item and os.path.exists(item[0]):
            os.unlink(item[0])

    def close(self) -> None:
        self.items.clear()
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir = None


class Recorder:
    """Screen recording with Android's screenrecord, one at a time per device."""

    def __init__(self, outbox: Outbox):
        self.outbox = outbox
        self.active = {}  # serial -> dict
        self.lock = threading.RLock()

    def start(self, adb: Adb, serial: str, quality: str, limit: int) -> None:
        if quality not in QUALITIES or limit not in LIMITS:
            raise DeviceError("unsupported recording option")
        with self.lock:
            if serial in self.active:
                raise DeviceError("this device is already being recorded")
            remote = f"/data/local/tmp/adb-recon-{secrets.token_hex(6)}.mp4"
            # exec keeps the shell's PID, so exactly this recorder can be stopped later.
            proc = adb.start_shell(serial, f"echo $$; exec screenrecord --bit-rate {QUALITIES[quality]}000000 "
                                           f"--time-limit {limit} {remote}")
            pid = proc.stdout.readline().strip()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            if not pid.isdigit() or proc.poll() is not None:
                proc.kill()
                message = " ".join((proc.stdout.read() or "").split())
                proc.stdout.close()
                adb.run("-s", serial, "shell", f"rm -f {remote}", timeout=15)
                raise DeviceError(message or "the device could not start recording")
            self.active[serial] = {"adb": adb, "proc": proc, "pid": pid, "remote": remote, "limit": limit,
                                   "since": time.monotonic(), "name": time.strftime("recording-%Y%m%d-%H%M%S.mp4")}

    def stop(self, serial: str) -> None:
        with self.lock:
            job = self.active.get(serial)
            if not job:
                return  # it reached its limit and has been collected already
            if job["proc"].poll() is None:
                job["adb"].run("-s", serial, "shell", f"kill -INT {job['pid']}", timeout=15)
                try:
                    job["proc"].wait(timeout=20)  # the video is only complete once the recorder exits
                except subprocess.TimeoutExpired:
                    raise DeviceError("the recorder is not responding; try again") from None
            self._collect(serial)

    def _collect(self, serial: str) -> None:
        """Move a finished video from the device to this computer."""
        job = self.active.pop(serial)
        job["proc"].stdout.close()
        local = self.outbox.path()
        r = job["adb"].run("-s", serial, "pull", job["remote"], local, timeout=600)
        if r.returncode != 0 or not os.path.exists(local) or not os.path.getsize(local):
            raise DeviceError("the recording could not be copied; it may still be on the device at "
                              + job["remote"])
        job["adb"].run("-s", serial, "shell", f"rm -f {job['remote']}", timeout=30)
        self.outbox.add(local, job["name"], recording=serial)

    def status(self, serial: str) -> dict:
        with self.lock:
            job = self.active.get(serial)
            if job and job["proc"].poll() is not None:
                self._collect(serial)
                job = None
            files = [{"id": k, "name": name, "size": os.path.getsize(path)}
                     for k, (path, name, extra) in list(self.outbox.items.items())
                     if extra.get("recording") == serial]
            return {"recording": bool(job), "limit": job["limit"] if job else None,
                    "elapsed": time.monotonic() - job["since"] if job else 0, "files": files}

    def close(self) -> None:
        for serial in list(self.active):
            try:
                self.stop(serial)
            except (DeviceError, OSError, subprocess.TimeoutExpired):
                pass


def build_report(adb: Adb, serial: str, outbox: Outbox, note: str = "", package: str = "",
                 screenshot: bool = True, details: bool = True, logs: bool = True) -> dict:
    """Collect evidence of a problem into a zip and describe its contents for review."""
    if package:
        device.check_installed(adb, serial, package)
    if not (note or package or screenshot or details or logs):
        raise DeviceError("choose at least one thing to include")
    files = []  # (name, bytes)

    def text(name, make):
        try:
            body = make()
        except (DeviceError, subprocess.TimeoutExpired) as e:
            body = f"Could not be read: {e}"  # one failure should not lose the rest
        files.append((name, (body.rstrip() + "\n").encode("utf-8")))

    def rows(pairs):
        return "\n".join(f"{k}: {v}" for k, v in pairs if v)

    def device_text():
        o, m = device.overview(adb, serial), device.metrics(adb, serial)
        # The serial number and the owner's name for the device stay out of reports.
        pairs = [p for p in o["details"] if p[0] != "Serial"]
        for label in ("memory", "storage"):
            if m[label]:
                pairs.append([label.capitalize(), "{:.1f} of {:.1f} GB used".format(
                    m[label]["used"] / 1e9, m[label]["total"] / 1e9)])
        if m["battery"]:
            pairs.append(["Battery", f"{m['battery']['level']}%, {m['battery']['status'].lower()}"])
        return rows(pairs)

    def app_text():
        a = device.app_details(adb, serial, package)
        return rows([["Package", package], *a["details"]]) + "\n\nGranted permissions:\n" + "\n".join(a["permissions"])

    if note.strip():
        text("notes.txt", lambda: note)
    if screenshot:
        try:
            files.append(("screenshot.png", device.screenshot(adb, serial)))
        except (DeviceError, subprocess.TimeoutExpired) as e:
            files.append(("screenshot-failed.txt", f"{e}\n".encode("utf-8")))
    if details:
        text("device.txt", device_text)
    if package:
        text("app.txt", app_text)
    if logs:
        text("crashes.txt", lambda: device.log_text(adb, serial, "V", 1000, package, crashes=True)
             or "No crashes recorded.")
        text("log.txt", lambda: device.log_text(adb, serial, "V", 2000, package) or "No log lines.")

    created, listing = [], []
    path, name = outbox.path(), time.strftime("bug-report-%Y%m%d-%H%M%S.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.comment = f"adb-recon {__version__}".encode()
        for fname, data in files:
            z.writestr(fname, data)
            item = {"name": fname, "size": len(data)}
            if fname.endswith(".png"):
                shot = outbox.path()
                with open(shot, "wb") as f:
                    f.write(data)
                item["image"] = outbox.add(shot, fname)
                created.append(item["image"])
            else:
                item["text"] = data.decode("utf-8")
            listing.append(item)
    key = outbox.add(path, name, parts=created)
    return {"id": key, "name": name, "size": os.path.getsize(path), "files": listing}


FOREGROUND_RE = re.compile(r"ResumedActivity[:=].*?\s([A-Za-z][\w.]*)/")


def foreground_app(adb: Adb, serial: str) -> str:
    """Package of the app on screen, or ''."""
    out = adb.shell(serial, "dumpsys activity activities | grep ResumedActivity", timeout=15)
    m = FOREGROUND_RE.search(out)
    return m.group(1) if m else ""
