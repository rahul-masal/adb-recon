"""Recordings, bug reports and per-app logs. No device needed."""

import io
import os
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adbrecon import capture, demo, device  # noqa: E402

S = demo.USB


class FakeRecording:
    """Stands in for `adb shell screenrecord`."""

    def __init__(self, first="4242\n", code=None, rest=""):
        self.stdout = io.StringIO(first + rest)
        self.code = code

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        if self.code is None:
            raise subprocess.TimeoutExpired("adb", timeout)
        return self.code

    def kill(self):
        self.code = self.code or 1


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.outbox = capture.Outbox()
        self.addCleanup(self.outbox.close)
        self.rec = capture.Recorder(self.outbox)
        self.proc = FakeRecording()
        self.calls = []
        self.pull_ok = True
        self.adb = mock.Mock()
        self.adb.start_shell.side_effect = lambda *a: self.proc
        self.adb.run.side_effect = self.run_adb

    def run_adb(self, *args, **kw):
        self.calls.append(args[2:])
        if args[2:4] == ("shell", "kill -INT 4242"):
            self.proc.code = 0
        if args[2] == "pull" and self.pull_ok:
            Path(args[4]).write_bytes(b"video")
        return SimpleNamespace(returncode=0 if self.pull_ok else 1, stdout="", stderr="")

    def test_record_and_stop(self):
        self.rec.start(self.adb, S, "standard", 60)
        self.assertTrue(self.rec.status(S)["recording"])
        with self.assertRaisesRegex(device.DeviceError, "already"):
            self.rec.start(self.adb, S, "standard", 60)
        self.rec.stop(S)
        st = self.rec.status(S)
        self.assertEqual((st["recording"], len(st["files"]), st["files"][0]["size"]), (False, 1, 5))
        self.assertTrue(self.calls[-1][1].startswith("rm -f /data/local/tmp/adb-recon-"))
        self.assertEqual(self.rec.status("other")["files"], [])
        self.rec.stop(S)  # stopping twice is harmless

    def test_time_limit_is_collected(self):
        self.rec.start(self.adb, S, "small", 30)
        self.proc.code = 0
        self.assertEqual(len(self.rec.status(S)["files"]), 1)

    def test_failed_copy_keeps_the_video_on_the_device(self):
        self.rec.start(self.adb, S, "high", 30)
        self.pull_ok = False
        with self.assertRaisesRegex(device.DeviceError, "/data/local/tmp/adb-recon-"):
            self.rec.stop(S)
        self.assertFalse(any(c[0] == "shell" and c[1].startswith("rm") for c in self.calls))
        self.assertFalse(self.rec.status(S)["recording"])

    def test_start_errors(self):
        self.proc = FakeRecording(code=1, rest="Unable to get output buffers\n")
        with self.assertRaisesRegex(device.DeviceError, "output buffers"):
            self.rec.start(self.adb, S, "standard", 60)
        for quality, limit in (("4k; reboot", 60), ("high", 999), ("high", "60; reboot")):
            with self.assertRaises(device.DeviceError):
                self.rec.start(self.adb, S, quality, limit)
        self.assertEqual(self.rec.active, {})


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.adb = demo.DemoAdb()
        self.adb.log_from -= 60
        self.outbox = capture.Outbox()
        self.addCleanup(self.outbox.close)

    def build(self, **kw):
        r = capture.build_report(self.adb, S, self.outbox, **kw)
        with zipfile.ZipFile(self.outbox.items[r["id"]][0]) as z:
            return r, {n: z.read(n) for n in z.namelist()}

    def test_contents(self):
        r, files = self.build(note="It broke", package="com.example.budget")
        self.assertEqual(list(files), ["notes.txt", "screenshot.png", "device.txt", "app.txt", "crashes.txt", "log.txt"])
        self.assertIn(b"IllegalStateException", files["crashes.txt"])
        self.assertNotIn(b"WifiService", files["log.txt"])  # only the chosen app
        for f in r["files"]:  # what is shown is what is saved
            if "text" in f:
                self.assertEqual(f["text"].encode(), files[f["name"]])

    def test_leaves_out_what_identifies_the_phone(self):
        files = self.build(logs=False)[1]
        self.assertNotIn(S.encode(), files["device.txt"])
        self.assertNotIn(b"(demo)", files["device.txt"])  # the name its owner gave it

    def test_choices_and_errors(self):
        self.assertEqual(list(self.build(screenshot=False, logs=False)[1]), ["device.txt"])
        for kw in ({"package": "not.installed"}, {"package": "x; reboot"},
                   {"screenshot": False, "details": False, "logs": False}):
            with self.assertRaises(device.DeviceError):
                self.build(**kw)

    def test_one_failure_keeps_the_rest(self):
        with mock.patch.object(device, "screenshot", side_effect=device.DeviceError("secure screen")):
            files = self.build()[1]
        self.assertIn(b"secure screen", files["screenshot-failed.txt"])
        self.assertIn("log.txt", files)

    def test_outbox_cleans_up(self):
        r = self.build()[0]
        folder = self.outbox.dir
        self.outbox.discard(r["id"])
        self.assertNotIn(r["id"], self.outbox.items)
        self.outbox.close()
        self.assertFalse(os.path.exists(folder))


class LogTests(unittest.TestCase):
    def setUp(self):
        self.adb = demo.DemoAdb()

    def test_app_and_crash_filters(self):
        tags = {r["tag"] for r in device.logcat(self.adb, S, "V", package="com.example.budget")}
        self.assertEqual(tags, {"BudgetApp", "AndroidRuntime"})
        self.assertEqual({r["tag"] for r in device.logcat(self.adb, S, "V", crashes=True)}, {"AndroidRuntime"})
        with self.assertRaisesRegex(device.DeviceError, "not installed"):
            device.logcat(self.adb, S, package="no.such.app")

    def test_similar_package_names_are_not_confused(self):
        out = "package:com.a.b.extra uid:10001\npackage:com.a.b uid:10002,1010002\n"
        with mock.patch.object(self.adb, "shell", return_value=out):
            self.assertEqual(device.check_installed(self.adb, S, "com.a.b"), 10002)

    def test_foreground_app(self):
        self.assertEqual(capture.foreground_app(self.adb, S), "com.example.budget")
        with mock.patch.object(self.adb, "shell", return_value="    mResumedActivity: ActivityRecord{1 u0 a.b/.C t1}"):
            self.assertEqual(capture.foreground_app(self.adb, S), "a.b")
        with mock.patch.object(self.adb, "shell", return_value=""):
            self.assertEqual(capture.foreground_app(self.adb, S), "")


if __name__ == "__main__":
    unittest.main()
