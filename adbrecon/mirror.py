"""Launch scrcpy screen mirroring."""

from __future__ import annotations

import os
import subprocess
import tempfile

from .util import is_windows, log


def start_error(proc, seconds: float = 4):
    """Watch a new scrcpy briefly: an error message if it failed to start, else None."""
    try:
        code = proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return None  # still running, so mirroring
    if not code:
        return None
    reason = ""
    path = getattr(proc, "log_path", None)
    if path:
        with open(path, encoding="utf-8", errors="replace") as f:
            errors = [ln[6:].strip() for ln in f if ln.startswith("ERROR:")]
        reason = f": {errors[0]}" if errors else ""
    return f"scrcpy stopped right away (exit code {code}){reason}"


def launch_scrcpy(scrcpy_path: str, serial: str, env: dict, extra_args=None):
    """Start scrcpy on its own, with no console window: closing one would end the mirror."""
    log(f"launching scrcpy for {serial}")
    cmd = [scrcpy_path, "-s", serial, "--window-title", f"scrcpy {serial}", *(extra_args or [])]
    path = os.path.join(tempfile.gettempdir(), f"adb-recon-scrcpy-{os.getpid()}-{os.urandom(3).hex()}.log")
    detach = {"creationflags": subprocess.CREATE_NO_WINDOW} if is_windows() else {"start_new_session": True}
    with open(path, "wb") as out:
        proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, **detach)
    proc.log_path = path
    return proc


def _choice(value, allowed, name):
    if value not in allowed:
        raise ValueError(f"unsupported {name}: {value!r}")
    return value


def scrcpy_options(opts: dict):
    """Translate the dashboard's mirror options into scrcpy arguments (fixed choices only)."""
    args = []
    if opts.get("max_size"):
        args.append(f"--max-size={_choice(int(opts['max_size']), (720, 1080, 1440, 1920), 'size')}")
    if opts.get("bit_rate"):
        args.append(f"--video-bit-rate={_choice(int(opts['bit_rate']), (2, 4, 8, 16), 'bit rate')}M")
    if opts.get("max_fps"):
        args.append(f"--max-fps={_choice(int(opts['max_fps']), (15, 30, 60), 'frame rate')}")
    for key, flag in (("no_audio", "--no-audio"), ("stay_awake", "--stay-awake"),
                      ("screen_off", "--turn-screen-off"), ("on_top", "--always-on-top"),
                      ("fullscreen", "--fullscreen"), ("view_only", "--no-control")):
        if opts.get(key) is True:
            args.append(flag)
    return args
