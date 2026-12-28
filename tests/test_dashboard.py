"""The web dashboard: device operations and API, driven through the demo phone."""

import http.client
import io
import json
import sys
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adbrecon import demo, device, mirror, webui  # noqa: E402

S = demo.USB


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.adb = demo.DemoAdb()

    def fake(self, stdout="", stderr="", code=0):
        return mock.patch.object(self.adb, "run", return_value=SimpleNamespace(
            stdout=stdout, stderr=stderr, returncode=code))

    def test_status(self):
        o, m = device.overview(self.adb, S), device.metrics(self.adb, S)
        self.assertEqual((o["model"], o["toggles"]["wifi"], o["toggles"]["airplane"]), ("Aurora X1", True, False))
        self.assertEqual((m["battery"]["level"], m["battery"]["temperature"]), (82, 31.4))
        self.assertGreater(m["storage"]["total"], m["storage"]["used"])

    def test_status_survives_missing_data(self):
        with self.fake("@@stat\n@@mem\n@@battery\n@@df\n@@uptime\n@@net\n"):
            self.assertEqual(set(device.metrics(self.adb, S).values()), {None})
        with self.fake(stderr="device offline", code=1), self.assertRaisesRegex(device.DeviceError, "offline"):
            device.overview(self.adb, S)

    def test_toggle(self):
        device.toggle(self.adb, S, "wifi", False)
        self.assertFalse(device.overview(self.adb, S)["toggles"]["wifi"])
        with self.assertRaises(device.DeviceError):
            device.toggle(self.adb, S, "wifi; reboot", True)

    def test_delete_refuses_whole_storage(self):
        with self.fake() as run:
            for path in ("/", "/sdcard", "/sdcard/", "//sdcard/.", "/sdcard/x/../..", "/data/local/tmp/",
                         "/storage/emulated/0", "relative", ""):
                with self.subTest(path), self.assertRaises(device.DeviceError):
                    device.delete(self.adb, S, path)
            run.assert_not_called()
            device.delete(self.adb, S, "/sdcard/it's; reboot")
            self.assertEqual(run.call_args[0][-1], "rm -r '/sdcard/it'\"'\"'s; reboot'")

    def test_unsafe_input_is_refused(self):
        with self.fake() as run:
            for call in (lambda: device.app_action(self.adb, S, "a.b; reboot", "stop"),
                         lambda: device.app_action(self.adb, S, "a.b", "format"),
                         lambda: device.app_details(self.adb, S, "$(reboot)"),
                         lambda: device.press(self.adb, S, "26; reboot"),
                         lambda: device.reboot(self.adb, S, "sideload"),
                         lambda: device.type_text(self.adb, S, "caf\u00e9"),
                         lambda: device.logcat(self.adb, S, "I *:V")):
                with self.assertRaises(device.DeviceError):
                    call()
            run.assert_not_called()
            device.type_text(self.adb, S, "a b; reboot")
            self.assertEqual(run.call_args[0][-1], "input text 'a%sb;%sreboot'")

    def test_screenshot(self):
        with mock.patch.object(self.adb, "exec_out", return_value=b"[Warning] x\n\x89PNG\r\n\x1a\nrest"):
            self.assertTrue(device.screenshot(self.adb, S).startswith(b"\x89PNG"))
        with mock.patch.object(self.adb, "exec_out", return_value=b""), self.assertRaises(device.DeviceError):
            device.screenshot(self.adb, S)

    def test_logcat_parsing(self):
        with self.fake("--------- beginning of main\n12-28 10:00:00.123  1234  1240 W Tag : a: b\n"):
            self.assertEqual(device.logcat(self.adb, S), [
                {"time": "10:00:00.123", "pid": "1234", "level": "W", "tag": "Tag", "message": "a: b"}])

    def test_mirror_options(self):
        self.assertEqual(mirror.scrcpy_options({"max_size": "1080", "bit_rate": "8", "no_audio": True, "x": "--y"}),
                         ["--max-size=1080", "--video-bit-rate=8M", "--no-audio"])
        with self.assertRaises(ValueError):
            mirror.scrcpy_options({"max_size": "123"})


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.adb = demo.DemoAdb()
        self.ctx = webui.Context(self.adb, "", {}, demo=True)
        p = mock.patch.object(webui, "CTX", self.ctx, create=True)
        p.start()
        self.addCleanup(p.stop)
        self.httpd = webui.PanelServer(("127.0.0.1", 0), webui.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        self.addCleanup(c.close)
        c.request(method, path, json.dumps(body) if isinstance(body, dict) else body, headers or {})
        r = c.getresponse()
        return r.status, r.headers, r.read()

    def get(self, name, **params):
        query = "".join(f"&{k}={quote(str(v))}" for k, v in params.items())
        status, _, data = self.request("GET", f"/api/{name}?serial={S}{query}")
        return status, json.loads(data)

    def post(self, name, **body):
        status, _, data = self.request("POST", f"/api/{name}", {"serial": S, **body})
        return status, json.loads(data)

    def test_every_read_only_page_loads(self):
        for name in ("status", "devices", "saved", "overview", "metrics", "processes", "apps", "ls", "gallery", "logcat"):
            with self.subTest(name):
                self.assertEqual(self.get(name)[0], 200)
        self.assertEqual(self.get("app", package="com.example.mail")[1]["details"][0], ["Version", "2.1.4"])
        self.assertIn("Field notes", self.get("text", path="/sdcard/Documents/field-notes.txt")[1]["text"])

    def test_file_round_trip(self):
        def names(path):
            return [e["name"] for e in self.get("ls", path=path)[1]["entries"]]
        self.assertEqual(self.post("mkdir", path="/sdcard/New")[0], 200)
        self.assertEqual(self.request("POST", f"/api/upload?serial={S}&path=/sdcard/New&name=..%2F..%2Fa.txt", b"hi")[0], 200)
        self.assertEqual(names("/sdcard/New"), ["a.txt"])  # no path tricks in the name
        self.assertEqual(self.post("rename", path="/sdcard/New/a.txt", to="/sdcard/New/b.txt")[0], 200)
        self.assertEqual(names("/sdcard/New"), ["b.txt"])
        self.assertEqual(self.post("delete", path="/sdcard/New")[0], 200)
        self.assertNotIn("New", names("/sdcard"))
        self.assertEqual(self.post("delete", path="/sdcard")[0], 400)

    def test_apps(self):
        self.assertTrue(self.post("uninstall", package="com.example.chess")[1]["ok"])
        self.assertNotIn("com.example.chess", self.get("apps")[1]["packages"])
        self.assertEqual(self.request("POST", f"/api/install?serial={S}&name=a.apk", b"x")[0], 200)
        self.assertEqual(self.request("POST", f"/api/install?serial={S}&name=a.apk")[0], 400)

    def test_split_app_download_is_a_zip(self):
        with mock.patch.object(device, "apk_paths", return_value=["/data/app/x/base.apk", "/data/app/x/split.apk"]):
            status, headers, data = self.request("GET", f"/api/apk?serial={S}&package=a.b")
        self.assertIn("a.b.apks", headers["Content-Disposition"])
        self.assertEqual(zipfile.ZipFile(io.BytesIO(data)).namelist(), ["base.apk", "split.apk"])

    def test_only_images_open_in_the_page(self):
        for name, inline in (("a.jpg", True), ("a.html", False), ("a.svg", False), ("a", False)):
            with self.subTest(name), mock.patch.object(self.adb, "read_error", return_value=None):
                _, headers, _ = self.request("GET", f"/api/file?serial={S}&path=/sdcard/{name}")
                self.assertEqual("Content-Disposition" not in headers, inline)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

    def test_bad_requests_are_clean_errors(self):
        self.assertEqual(self.request("GET", "/api/overview")[0], 400)
        self.assertEqual(self.request("POST", "/api/shell", b"{oops")[0], 400)
        self.assertEqual(self.request("POST", "/api/shell", b"[]")[0], 400)
        self.assertEqual(self.post("input", kind="tap", x="a", y=1)[0], 400)
        self.assertEqual(self.post("pair", host="10.0.0.2", code="123456")[0], 400)
        self.assertEqual(self.request("GET", "/api/nope")[0], 404)
        self.assertEqual(self.request("GET", "/../cli.py")[0], 404)
        self.assertEqual(self.request("GET", "/api/shell")[0], 404)  # actions are POST only

    def test_other_websites_cannot_use_the_new_actions(self):
        for path in webui.POST_ROUTES:
            with self.subTest(path):
                self.assertEqual(self.request("POST", path, {"serial": S}, {"Origin": "https://evil.example"})[0], 403)

    def test_network_access_needs_the_token(self):
        self.ctx.token = "secret"
        for method, path in (("GET", "/"), ("GET", "/api/devices"), ("POST", "/api/shell"), ("GET", "/?token=wrong")):
            with self.subTest(path):
                self.assertEqual(self.request(method, path)[0], 401)
        status, headers, _ = self.request("GET", "/?token=secret")
        self.assertEqual((status, headers["Location"]), (303, "/"))
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertEqual(self.request("GET", "/api/devices", headers={"Cookie": cookie.split(";")[0]})[0], 200)

    def test_page_cannot_run_injected_script(self):
        _, headers, page = self.request("GET", "/")
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertNotRegex(page.decode(), r"\son\w+=|<script>|\sstyle=")
        script = (webui.STATIC / "app.js").read_text(encoding="utf-8")
        for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(unsafe, script)


if __name__ == "__main__":
    unittest.main()
