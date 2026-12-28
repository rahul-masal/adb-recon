"""Web dashboard server: a JSON API over adb plus the static front end in static/.

Listens on this computer only by default. Requests made by other websites are
refused, and any wider --host needs the access token printed at start-up."""

from __future__ import annotations

import hmac
import ipaddress
import json
import mimetypes
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import webbrowser
import zipfile
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import __version__, apps as apps_mod, capture, device, remotes
from .core import ADB_PORT, Adb
from .mirror import launch_scrcpy, scrcpy_options, start_error
from .scan import default_subnet, parse_subnet, scan_subnet
from .util import die, is_windows, log

STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {"/": ("index.html", "text/html; charset=utf-8"),
                "/app.css": ("app.css", "text/css; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/icon.svg": ("icon.svg", "image/svg+xml")}
GALLERY_DIRS = ["/sdcard/DCIM", "/sdcard/Pictures", "/sdcard/Download", "/sdcard/Movies"]
IMAGE_EXTS = ["jpg", "jpeg", "png", "gif", "webp", "bmp", "heic"]
INLINE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp")
MAX_JSON = 1 << 20
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


@dataclass
class Context:
    adb: Adb
    scrcpy_path: str
    env: dict
    port: int = ADB_PORT
    bind_host: str = "127.0.0.1"
    token: str = ""  # required from every client when set
    demo: bool = False


CTX: Context  # set by serve()
OUTBOX = capture.Outbox()
RECORDER = capture.Recorder(OUTBOX)
STAGE = {}  # upload session id -> temp dir holding its parts


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _trusted_host(header: str) -> bool:
    """True if a Host header names this server by IP, localhost or --host."""
    try:
        name = urlparse(f"//{header}").hostname or ""
        if name in ("localhost", CTX.bind_host.lower()):
            return True
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


class PanelServer(ThreadingHTTPServer):
    """Refuses a port that is in use. On Windows SO_REUSEADDR, the http.server
    default, would let two servers share it silently."""
    allow_reuse_address = not is_windows()
    allow_reuse_port = False

    def server_bind(self):
        if is_windows():
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _attachment(filename: str) -> str:
    """Content-Disposition value; headers are Latin-1, so other names need RFC 6266."""
    plain = "".join(c if " " <= c <= "~" and c not in '"\\' else "_" for c in filename)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(filename, safe='')}"


class Handler(BaseHTTPRequestHandler):
    server_version = "adb-recon"
    started = False  # a response has begun, so an error reply can't be sent any more

    # -- plumbing ----------------------------------------------------------- #
    def log_message(self, fmt, *args):  # quieter console
        pass

    def _start(self, status, content_type, length=None, **headers):
        self.started = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in {"Cache-Control": "no-store", **headers}.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()

    def _send_bytes(self, data: bytes, content_type: str, status=200, **headers):
        self._start(status, content_type, len(data), **headers)
        self.wfile.write(data)

    def _send_json(self, obj, status=200):
        self._send_bytes(json.dumps(obj).encode("utf-8"), "application/json", status)

    def _length(self) -> int:
        try:
            return max(int(self.headers.get("Content-Length") or 0), 0)
        except ValueError:
            raise ApiError("bad Content-Length") from None

    def _json_body(self) -> dict:
        length = self._length()
        if length > MAX_JSON:
            raise ApiError("request too large", 413)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except ValueError:
            raise ApiError("invalid JSON") from None
        if not isinstance(body, dict):
            raise ApiError("a JSON object is required")
        return body

    def _save_body(self, dest: str) -> None:
        """Stream an upload to disk."""
        left = self._length()
        if not left:
            raise ApiError("empty upload")
        with open(dest, "wb") as f:
            while left:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    raise ApiError("upload was cut off")
                f.write(chunk)
                left -= len(chunk)

    def _query(self):
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    @staticmethod
    def _need(src: dict, *names):
        """Required string parameters."""
        values = []
        for n in names:
            v = src.get(n)
            if not isinstance(v, str) or not v:
                raise ApiError(f"{n} required")
            values.append(v)
        return values if len(values) > 1 else values[0]

    # -- access control ------------------------------------------------------ #
    def _reject_foreign(self) -> bool:
        """Refuse requests that other websites make through the user's browser.

        Host must be an IP literal, localhost or --host, which defeats DNS
        rebinding (that needs a domain name). Browsers attach Origin to every
        cross-site POST, so when present it must be this panel's own. Clients
        that send no Origin, such as curl, are local programs, not websites."""
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if (_trusted_host(host) and origin in (None, f"http://{host}")
                and self.headers.get("Sec-Fetch-Site") != "cross-site"):
            return False
        self._refuse("request blocked: it did not come from this panel", 403)
        return True

    def _refuse(self, message, status):
        # Drain a small body so closing the socket doesn't discard the reply.
        self.rfile.read(min(self._length(), 65536))
        self._send_json({"error": message}, status)

    def _has_token(self) -> bool:
        if not CTX.token:
            return True
        cookies = dict(c.strip().partition("=")[::2] for c in self.headers.get("Cookie", "").split(";"))
        return hmac.compare_digest(cookies.get("adb_recon", "").encode(), CTX.token.encode())

    def _sign_in(self) -> bool:
        """Swap a ?token= link for a cookie. True if this request has been answered."""
        given = self._query().get("token", "")
        if CTX.token and given and hmac.compare_digest(given.encode(), CTX.token.encode()):
            self._start(303, "text/plain", 0, Location="/",
                        Set_Cookie=f"adb_recon={CTX.token}; HttpOnly; SameSite=Strict; Path=/")
            return True
        return False

    # -- dispatch ------------------------------------------------------------ #
    def do_GET(self):
        self._handle(GET_ROUTES, static=True)

    def do_POST(self):
        self._handle(POST_ROUTES)

    def _handle(self, routes, static=False):
        path = urlparse(self.path).path
        try:
            # The page itself stays reachable from links on other sites; it holds no data.
            if not (static and path in STATIC_FILES) and self._reject_foreign():
                return
            if static and path == "/" and self._sign_in():
                return
            if not self._has_token():
                return self._refuse("open the full link, with its token, printed where adb-recon was started", 401)
            if static and path in STATIC_FILES:
                name, ctype = STATIC_FILES[path]
                return self._send_bytes((STATIC / name).read_bytes(), ctype, Cache_Control="no-cache",
                                        Content_Security_Policy=CSP, X_Frame_Options="DENY")
            if path not in routes:
                raise ApiError("not found", 404)
            routes[path](self)
        except ConnectionError:
            self.close_connection = True  # the browser went away
        except Exception as e:  # noqa: BLE001
            if self.started:
                self.close_connection = True
                return
            status = (e.status if isinstance(e, ApiError)
                      else 400 if isinstance(e, (device.DeviceError, remotes.RemoteError))
                      else 504 if isinstance(e, subprocess.TimeoutExpired) else 500)
            message = "the device took too long to answer" if status == 504 else str(e)
            self._send_json({"error": message}, status)

    # -- devices and connections --------------------------------------------- #
    def _api_status(self):
        self._send_json({"version": __version__, "demo": CTX.demo, "adb_port": CTX.port,
                         "mirror": bool(CTX.scrcpy_path)})

    def _api_devices(self):
        out = []
        for d in CTX.adb.devices():
            info = {"serial": d.serial, "state": d.state, "wireless": d.is_wireless,
                    "model": "", "android": ""}
            if d.online:
                try:
                    info["model"] = CTX.adb.model(d.serial)
                    info["android"] = CTX.adb.android_version(d.serial)
                except Exception:  # noqa: BLE001
                    pass
            out.append(info)
        self._send_json({"devices": out})

    def _public_blocked(self, body, host, port) -> bool:
        """Public-IP guard: ask the browser to confirm; it retries with allow_public."""
        if body.get("allow_public") is True:
            return False
        warning = remotes.public_warning(host, port)
        if warning:
            self._send_json({"error": warning, "needs_confirm": True}, 409)
        return bool(warning)

    def _api_connect(self):
        b = self._json_body()
        host, port = remotes.resolve_target(self._need(b, "host"), b.get("port"), CTX.port)
        if self._public_blocked(b, host, port):
            return
        out = CTX.adb.connect(host, port)
        self._send_json({"ok": out.startswith(("connected", "already connected")), "output": out})

    def _api_disconnect(self):
        self._send_json({"output": CTX.adb.disconnect(self._json_body().get("serial", ""))})

    def _api_tcpip(self):
        b = self._json_body()
        serial, port = self._need(b, "serial"), remotes.check_port(b.get("port") or CTX.port)
        # Checked before tcpip: that is the step that opens the port.
        ip = CTX.adb.device_ip(serial)
        if ip and self._public_blocked(b, ip, port):
            return
        if not ip:
            raise ApiError("the device has no Wi-Fi or hotspot address; connect it to your network first")
        ok, connected = CTX.adb.tcpip(serial, port), ""
        if ok:
            time.sleep(2)
            connected = CTX.adb.connect(ip, port)
            CTX.adb.wait_online(serial)  # switching makes USB authorize again too
        self._send_json({"ok": ok, "ip": ip, "connected": connected})

    def _api_usb(self):
        r = CTX.adb.run("-s", self._need(self._json_body(), "serial"), "usb", timeout=20)
        if r.returncode != 0:
            raise ApiError((r.stderr or r.stdout).strip() or "could not switch to USB")
        self._send_json({"ok": True})

    def _api_pair(self):
        b = self._json_body()
        host, port = remotes.parse_target(self._need(b, "host"), default_port=0) \
            if ":" in str(b.get("host")) else (None, None)
        code = str(b.get("code", "")).strip()
        if not host:
            raise ApiError("enter the pairing address with its port, as shown on the phone")
        if not (code.isascii() and code.isdigit() and len(code) == 6):
            raise ApiError("the pairing code has 6 digits")
        if self._public_blocked(b, host, port):
            return
        r = CTX.adb.run("pair", remotes.format_target(host, port), code, timeout=30)
        out = (r.stdout + r.stderr).strip()
        if "Successfully paired" not in out:
            raise ApiError(out or "pairing failed")
        self._send_json({"ok": True, "output": out})

    def _api_scan(self):
        subnet = str(self._json_body().get("subnet") or "").strip()
        if CTX.demo:
            return self._send_json({"hosts": ["192.168.1.24", "192.168.1.37"]})
        try:
            net = parse_subnet(subnet) if subnet else default_subnet()
        except ValueError as e:
            raise ApiError(f"invalid subnet: {e}") from None
        if not net:
            raise ApiError("could not determine subnet")
        self._send_json({"hosts": scan_subnet(net, CTX.port, quiet=True)})

    def _api_saved(self):
        saved = CTX.adb.saved if CTX.demo else {
            n: remotes.format_target(*t) for n, t in remotes.load_remotes().items()}
        self._send_json({"saved": [{"name": n, "target": t} for n, t in sorted(saved.items())]})

    def _api_saved_add(self):
        b = self._json_body()
        name, target = self._need(b, "name", "target")
        if CTX.demo:
            CTX.adb.saved[name] = target
        else:
            remotes.add_remote(name, target, force=b.get("replace") is True)
        self._send_json({"ok": True})

    def _api_saved_remove(self):
        name = self._need(self._json_body(), "name")
        if CTX.demo:
            CTX.adb.saved.pop(name, None)
        else:
            remotes.remove_remote(name)
        self._send_json({"ok": True})

    # -- status, settings, power ----------------------------------------------- #
    def _api_overview(self):
        self._send_json(device.overview(CTX.adb, self._need(self._query(), "serial")))

    def _api_metrics(self):
        self._send_json(device.metrics(CTX.adb, self._need(self._query(), "serial")))

    def _api_processes(self):
        self._send_json({"processes": device.processes(CTX.adb, self._need(self._query(), "serial"))})

    def _api_toggle(self):
        b = self._json_body()
        serial, name = self._need(b, "serial", "name")
        device.toggle(CTX.adb, serial, name, b.get("on") is True)
        self._send_json({"ok": True})

    def _api_reboot(self):
        b = self._json_body()
        device.reboot(CTX.adb, self._need(b, "serial"), str(b.get("mode") or ""))
        self._send_json({"ok": True})

    # -- screen --------------------------------------------------------------- #
    def _api_screen(self):
        q = self._query()
        data = device.screenshot(CTX.adb, self._need(q, "serial"))
        extra = {}
        if q.get("download") == "1":
            extra["Content_Disposition"] = _attachment(time.strftime("screenshot-%Y%m%d-%H%M%S.png"))
        self._send_bytes(data, "image/png", **extra)

    def _api_input(self):
        b = self._json_body()
        serial, kind = self._need(b, "serial", "kind")
        try:
            if kind == "key":
                device.press(CTX.adb, serial, self._need(b, "key"))
            elif kind == "tap":
                device.tap(CTX.adb, serial, b["x"], b["y"])
            elif kind == "swipe":
                device.swipe(CTX.adb, serial, b["x"], b["y"], b["x2"], b["y2"], b.get("ms", 250))
            elif kind == "text":
                device.type_text(CTX.adb, serial, self._need(b, "text"))
            else:
                raise ApiError(f"unknown input: {kind!r}")
        except (KeyError, TypeError, ValueError):
            raise ApiError("bad coordinates") from None
        self._send_json({"ok": True})

    def _api_mirror(self):
        b = self._json_body()
        serial = self._need(b, "serial")
        if CTX.demo:
            raise ApiError("mirroring needs a real device; this is demo mode")
        try:
            args = scrcpy_options(b.get("options") or {})
        except (ValueError, TypeError, AttributeError) as e:
            raise ApiError(str(e)) from None
        err = start_error(launch_scrcpy(CTX.scrcpy_path, serial, CTX.env, args))
        if err:
            raise ApiError(err, 500)
        self._send_json({"ok": True})

    # -- apps ------------------------------------------------------------------ #
    def _api_apps(self):
        q = self._query()
        serial = self._need(q, "serial")
        self._send_json({"packages": apps_mod.list_packages(CTX.adb, serial, q.get("system") == "1"),
                         "disabled": device.disabled_packages(CTX.adb, serial)})

    def _api_app(self):
        self._send_json(device.app_details(CTX.adb, *self._need(self._query(), "serial", "package")))

    def _api_app_action(self):
        out = device.app_action(CTX.adb, *self._need(self._json_body(), "serial", "package", "action"))
        self._send_json({"ok": True, "output": out})

    def _api_apk(self):
        """Download an installed app: one .apk, or a .apks archive of its splits."""
        serial, package = self._need(self._query(), "serial", "package")
        paths = device.apk_paths(CTX.adb, serial, package)
        if not paths:
            raise ApiError("no APK found for this app", 404)
        if len(paths) == 1:
            return self._send_file(serial, paths[0], f"{package}.apk")
        with tempfile.TemporaryDirectory(prefix="adb-recon-apk-") as tmp:
            archive = os.path.join(tmp, "app.apks")
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as z:
                for p in paths:
                    with z.open(p.rsplit("/", 1)[-1], "w", force_zip64=True) as out:
                        for chunk in CTX.adb.stream_file(serial, p):
                            out.write(chunk)
            self._start(200, "application/octet-stream", os.path.getsize(archive),
                        Content_Disposition=_attachment(f"{package}.apks"))
            with open(archive, "rb") as f:
                shutil.copyfileobj(f, self.wfile)

    def _api_uninstall(self):
        ok, output = apps_mod.uninstall(CTX.adb, *self._need(self._json_body(), "serial", "package"))
        self._send_json({"ok": ok, "output": output})

    def _upload_name(self, q, default):
        name = q.get("name", "").replace("\\", "/").rsplit("/", 1)[-1]
        return default if name in ("", ".", "..") else name

    def _api_install(self):
        q = self._query()
        serial = self._need(q, "serial")
        with tempfile.TemporaryDirectory(prefix="adb-recon-apk-") as tmp:
            apk = os.path.join(tmp, self._upload_name(q, "upload.apk"))
            self._save_body(apk)
            # install_smart handles a single .apk and bundle files (.xapk/.apks/.apkm)
            ok, output = apps_mod.install_smart(CTX.adb, serial, [apk])
        self._send_json({"ok": ok, "output": output})

    def _api_stage(self):
        q = self._query()
        sid = self._need(q, "session")
        if sid not in STAGE:
            STAGE[sid] = tempfile.mkdtemp(prefix="adb-recon-stage-")
        self._save_body(os.path.join(STAGE[sid], self._upload_name(q, "part.apk")))
        self._send_json({"ok": True})

    def _api_install_staged(self):
        b = self._json_body()
        d = STAGE.pop(b.get("session", ""), None)
        if not d or not os.path.isdir(d):
            raise ApiError("no staged upload for this session")
        try:
            paths = [os.path.join(d, n) for n in sorted(os.listdir(d))]
            ok, output = apps_mod.install_smart(CTX.adb, self._need(b, "serial"), paths)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        self._send_json({"ok": ok, "output": output})

    # -- files ------------------------------------------------------------------ #
    def _api_ls(self):
        q = self._query()
        path = q.get("path", "/sdcard")
        self._send_json({"path": path, "entries": device.list_files(CTX.adb, self._need(q, "serial"), path)})

    def _api_gallery(self):
        images = CTX.adb.find_images(self._need(self._query(), "serial"), GALLERY_DIRS, IMAGE_EXTS)
        self._send_json({"images": images})

    def _api_text(self):
        self._send_json(device.read_text(CTX.adb, *self._need(self._query(), "serial", "path")))

    def _api_file(self):
        q = self._query()
        serial, path = self._need(q, "serial", "path")
        self._send_file(serial, path, None if q.get("download") != "1" else os.path.basename(path))

    def _send_file(self, serial, path, filename):
        err = CTX.adb.read_error(serial, path)
        if err:
            raise ApiError(err, 404)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        # Only plain images open in the page; anything else could be active content.
        if filename is None and ctype not in INLINE_TYPES:
            filename = os.path.basename(path)
        extra = {"Content_Disposition": _attachment(filename)} if filename else {
            "Cache_Control": "private, max-age=300"}
        self._start(200, ctype, CTX.adb.file_size(serial, path) or None, **extra)
        for chunk in CTX.adb.stream_file(serial, path):
            self.wfile.write(chunk)

    def _api_upload(self):
        q = self._query()
        serial, folder = self._need(q, "serial", "path")
        name = self._upload_name(q, "")
        if not name:
            raise ApiError("name required")
        with tempfile.TemporaryDirectory(prefix="adb-recon-up-") as tmp:
            local = os.path.join(tmp, "upload")
            self._save_body(local)
            device.upload(CTX.adb, serial, local, folder.rstrip("/") + "/" + name)
        self._send_json({"ok": True})

    def _api_mkdir(self):
        device.make_dir(CTX.adb, *self._need(self._json_body(), "serial", "path"))
        self._send_json({"ok": True})

    def _api_rename(self):
        device.rename(CTX.adb, *self._need(self._json_body(), "serial", "path", "to"))
        self._send_json({"ok": True})

    def _api_delete(self):
        device.delete(CTX.adb, *self._need(self._json_body(), "serial", "path"))
        self._send_json({"ok": True})

    # -- logs and terminal --------------------------------------------------------- #
    def _api_logcat(self):
        q = self._query()
        try:
            lines = int(q.get("lines", 400))
        except ValueError:
            raise ApiError("lines must be a number") from None
        self._send_json({"entries": device.logcat(CTX.adb, self._need(q, "serial"), q.get("level", "I"), lines,
                                                   q.get("package", ""), q.get("crashes") == "1")})

    def _api_foreground(self):
        self._send_json({"package": capture.foreground_app(CTX.adb, self._need(self._query(), "serial"))})

    # -- recordings and bug reports --------------------------------------------- #
    def _api_record(self):
        self._send_json(RECORDER.status(self._need(self._query(), "serial")))

    def _api_record_start(self):
        b = self._json_body()
        serial = self._need(b, "serial")
        if CTX.demo:
            raise ApiError("recording needs a real device; this is demo mode")
        RECORDER.start(CTX.adb, serial, b.get("quality", "standard"), b.get("limit", 60))
        self._send_json({"ok": True})

    def _api_record_stop(self):
        RECORDER.stop(self._need(self._json_body(), "serial"))
        self._send_json({"ok": True})

    def _api_report(self):
        b = self._json_body()
        serial, note, package = self._need(b, "serial"), b.get("note") or "", b.get("package") or ""
        if not isinstance(note, str) or not isinstance(package, str):
            raise ApiError("note and package must be text")
        self._send_json(capture.build_report(
            CTX.adb, serial, OUTBOX, note, package, screenshot=b.get("screenshot") is True,
            details=b.get("details") is True, logs=b.get("logs") is True))

    def _api_generated(self):
        q = self._query()
        item = OUTBOX.items.get(self._need(q, "id"))
        if not item or not os.path.exists(item[0]):
            raise ApiError("this file is no longer available", 404)
        path, name, _ = item
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        extra = {} if ctype in INLINE_TYPES else {"Content_Disposition": _attachment(name)}
        with open(path, "rb") as f:
            self._start(200, ctype, os.path.getsize(path), **extra)
            shutil.copyfileobj(f, self.wfile)

    def _api_generated_discard(self):
        key = self._need(self._json_body(), "id")
        for part in OUTBOX.items.get(key, ("", "", {}))[2].get("parts", ()):
            OUTBOX.discard(part)
        OUTBOX.discard(key)
        self._send_json({"ok": True})

    def _api_logcat_clear(self):
        device.clear_logcat(CTX.adb, self._need(self._json_body(), "serial"))
        self._send_json({"ok": True})

    def _api_shell(self):
        serial, command = self._need(self._json_body(), "serial", "command")
        r = CTX.adb.run("-s", serial, "shell", command, timeout=60)
        self._send_json({"stdout": r.stdout[-MAX_JSON:], "stderr": r.stderr[-MAX_JSON:], "code": r.returncode})


H = Handler
GET_ROUTES = {
    "/api/status": H._api_status, "/api/devices": H._api_devices, "/api/saved": H._api_saved,
    "/api/overview": H._api_overview, "/api/metrics": H._api_metrics, "/api/processes": H._api_processes,
    "/api/screen": H._api_screen, "/api/apps": H._api_apps, "/api/app": H._api_app, "/api/apk": H._api_apk,
    "/api/ls": H._api_ls, "/api/gallery": H._api_gallery, "/api/file": H._api_file, "/api/text": H._api_text,
    "/api/logcat": H._api_logcat, "/api/foreground": H._api_foreground, "/api/record": H._api_record,
    "/api/generated": H._api_generated,
}
POST_ROUTES = {
    "/api/connect": H._api_connect, "/api/disconnect": H._api_disconnect, "/api/tcpip": H._api_tcpip,
    "/api/usb": H._api_usb, "/api/pair": H._api_pair, "/api/scan": H._api_scan,
    "/api/saved/add": H._api_saved_add, "/api/saved/remove": H._api_saved_remove,
    "/api/toggle": H._api_toggle, "/api/reboot": H._api_reboot, "/api/input": H._api_input,
    "/api/mirror": H._api_mirror, "/api/app/action": H._api_app_action, "/api/uninstall": H._api_uninstall,
    "/api/install": H._api_install, "/api/stage": H._api_stage, "/api/install-staged": H._api_install_staged,
    "/api/upload": H._api_upload, "/api/mkdir": H._api_mkdir, "/api/rename": H._api_rename,
    "/api/delete": H._api_delete, "/api/logcat/clear": H._api_logcat_clear, "/api/shell": H._api_shell,
    "/api/record/start": H._api_record_start, "/api/record/stop": H._api_record_stop,
    "/api/report": H._api_report, "/api/generated/discard": H._api_generated_discard,
}


def _is_loopback(host: str) -> bool:
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def serve(adb: Adb, scrcpy_path: str, env: dict, host: str = "127.0.0.1",
          port: int = 8765, adb_port: int = ADB_PORT, open_browser: bool = True, demo: bool = False):
    global CTX
    token = "" if _is_loopback(host) else secrets.token_urlsafe(18)
    CTX = Context(adb=adb, scrcpy_path=scrcpy_path, env=env, port=adb_port, bind_host=host,
                  token=token, demo=demo)
    try:
        httpd = PanelServer((host, port), Handler)
    except OSError as e:
        die(f"cannot listen on {host}:{port} ({e}); is a panel already running? "
            "Try another --port")
    shown = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{shown}:{port}/" + (f"?token={token}" if token else "")
    log(f"dashboard running at {url}  (Ctrl+C to stop)")
    if token:
        log("reachable from other computers; anyone with this link controls your devices. "
            "The connection is not encrypted, so use it only on a network you trust.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("stopping web UI")
    finally:
        httpd.server_close()
        RECORDER.close()
        OUTBOX.close()
