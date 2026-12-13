#!/usr/bin/env python3
"""Launch and manage the Android AVD with xwayland-satellite and clean Ctrl+C shutdown."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE_DIR = Path("/run/media/tdynamos/Primary/Android")
ANDROID_HOME = BASE_DIR / "sdk"
ANDROID_USER_HOME = BASE_DIR / ".android"
ANDROID_AVD_HOME = BASE_DIR / "avd"
TMPDIR = BASE_DIR / "tmp"
LOG_FILE = TMPDIR / "emulator.log"
SAT_LOG_FILE = TMPDIR / "xwayland-satellite.log"
WATCHER_SCRIPT = BASE_DIR / "watch_sway_windows.py"


def build_env() -> dict[str, str]:
    """Return environment with all Android paths scoped to BASE_DIR."""
    env = os.environ.copy()
    env["ANDROID_HOME"] = str(ANDROID_HOME)
    env["ANDROID_SDK_ROOT"] = str(ANDROID_HOME)
    env["ANDROID_USER_HOME"] = str(ANDROID_USER_HOME)
    env["ANDROID_AVD_HOME"] = str(ANDROID_AVD_HOME)
    env["TMPDIR"] = str(TMPDIR)
    extra_path = os.pathsep.join([
        str(ANDROID_HOME / "cmdline-tools" / "latest" / "bin"),
        str(ANDROID_HOME / "emulator"),
        str(ANDROID_HOME / "platform-tools"),
    ])
    env["PATH"] = f"{extra_path}{os.pathsep}{env.get('PATH', '')}"
    return env


def get_sway_scale() -> float | None:
    """Return the active Sway output scale if running under Sway."""
    if not shutil.which("swaymsg"):
        return None
    try:
        res = subprocess.run(["swaymsg", "-t", "get_outputs"], capture_output=True, text=True, timeout=2)
        if res.returncode != 0:
            return None
        outputs = json.loads(res.stdout)
        for out in outputs:
            if out.get("active") and out.get("focused"):
                return float(out.get("scale", 1.0))
        for out in outputs:
            if out.get("active"):
                return float(out.get("scale", 1.0))
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        pass
    return None


def find_free_display() -> int:
    """Find an unused X11 display number >= 1."""
    for num in range(1, 50):
        sock = Path(f"/tmp/.X11-unix/X{num}")
        lock = Path(f"/tmp/.X{num}-lock")
        if not sock.exists() and not lock.exists():
            return num
    raise RuntimeError("No free X11 display number found.")


def start_xwayland_satellite(env: dict[str, str]) -> tuple[subprocess.Popen[bytes], int]:
    """Start xwayland-satellite on a free display and wait for its X11 socket."""
    disp_num = find_free_display()
    disp = f":{disp_num}"
    log_fh = SAT_LOG_FILE.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        ["xwayland-satellite", disp],
        env=env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    log_fh.close()

    sock = Path(f"/tmp/.X11-unix/X{disp_num}")
    for _ in range(50):
        if proc.poll() is not None:
            raise RuntimeError(f"xwayland-satellite exited early (code {proc.returncode}). Check {SAT_LOG_FILE}")
        if sock.exists():
            return proc, disp_num
        time.sleep(0.1)

    _kill_process_group(proc.pid, signal.SIGKILL)
    raise RuntimeError(f"Timed out waiting for xwayland-satellite socket {sock}")


def run_adb(args: list[str], env: dict[str, str], timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """Run an adb command using the scoped environment."""
    return subprocess.run(
        [str(ANDROID_HOME / "platform-tools" / "adb"), *args],
        env=env,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def wait_for_boot(emu_proc: subprocess.Popen[bytes], env: dict[str, str]) -> None:
    """Wait until ADB connects and Android finishes booting, aborting if emulator exits."""
    adb_bin = str(ANDROID_HOME / "platform-tools" / "adb")
    print("Waiting for ADB device...")
    wait_proc = subprocess.Popen([adb_bin, "wait-for-device"], env=env)
    while wait_proc.poll() is None:
        if emu_proc.poll() is not None:
            wait_proc.terminate()
            raise RuntimeError(f"Emulator exited early (code {emu_proc.returncode}). Check {LOG_FILE}")
        time.sleep(0.5)

    print("Waiting for Android boot to complete...")
    while True:
        if emu_proc.poll() is not None:
            raise RuntimeError(f"Emulator exited during boot (code {emu_proc.returncode}). Check {LOG_FILE}")
        res = run_adb(["-e", "shell", "getprop", "sys.boot_completed"], env, timeout=5)
        if res.returncode == 0 and res.stdout.strip() == "1":
            return
        time.sleep(1)


def stream_logs(emu_proc: subprocess.Popen[bytes], log_file: Path) -> threading.Thread:
    """Tee emulator stdout/stderr to both the terminal and log_file."""
    def _worker() -> None:
        assert emu_proc.stdout is not None
        with log_file.open("w", encoding="utf-8") as fh:
            for raw in emu_proc.stdout:
                line = raw.decode("utf-8", errors="replace")
                fh.write(line)
                fh.flush()
                sys.stdout.write(f"[emu] {line}")
                sys.stdout.flush()

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread


def _kill_process_group(pgid: int, sig: int) -> bool:
    """Send signal to process group; return True if any process remained."""
    try:
        os.killpg(pgid, sig)
        return True
    except ProcessLookupError:
        return False


def stop_process_group(pgid: int, timeout_s: float = 5.0) -> None:
    """Terminate a process group cleanly, escalating to SIGKILL if needed."""
    if _kill_process_group(pgid, signal.SIGTERM):
        steps = int(timeout_s / 0.2)
        for _ in range(max(1, steps)):
            if not _kill_process_group(pgid, 0):
                return
            time.sleep(0.2)
        _kill_process_group(pgid, signal.SIGKILL)


def stop_emulator(
    emu_proc: subprocess.Popen[bytes] | None,
    sat_proc: subprocess.Popen[bytes] | None,
    watcher_proc: subprocess.Popen[bytes] | None,
    env: dict[str, str],
) -> None:
    """Shut down the emulator, all child processes (qemu, etc.), watcher, and xwayland-satellite."""
    prev_handler = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        if watcher_proc is not None:
            stop_process_group(watcher_proc.pid, timeout_s=2.0)
            try:
                watcher_proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass

        if emu_proc is not None:
            print("\nStopping emulator...")
            if emu_proc.poll() is None:
                try:
                    run_adb(["-e", "emu", "kill"], env, timeout=5)
                    emu_proc.wait(timeout=8)
                except (subprocess.TimeoutExpired, OSError):
                    pass
            stop_process_group(emu_proc.pid, timeout_s=5.0)
            try:
                emu_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            print("Emulator stopped.")

        if sat_proc is not None:
            stop_process_group(sat_proc.pid, timeout_s=3.0)
            try:
                sat_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
    finally:
        signal.signal(signal.SIGINT, prev_handler)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Start the Android AVD and stop it cleanly on Ctrl+C.")
    parser.add_argument("--avd", default="Android", help="AVD name (default: Android)")
    parser.add_argument("--gpu", default="host", help="Emulator GPU mode (default: host)")
    parser.add_argument("--headless", action="store_true", help="Run without a GUI window (-no-window)")
    parser.add_argument("--no-satellite", action="store_true", help="Do not wrap GUI in xwayland-satellite")
    parser.add_argument("extra", nargs="*", help="Extra arguments passed to emulator (after --)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    env = build_env()
    TMPDIR.mkdir(parents=True, exist_ok=True)

    devices = run_adb(["devices"], env)
    if any(line.startswith("emulator-") and "\tdevice" in line for line in devices.stdout.splitlines()):
        print("An emulator is already running:")
        print(devices.stdout.strip())
        return 0

    sat_proc: subprocess.Popen[bytes] | None = None
    emu_proc: subprocess.Popen[bytes] | None = None
    watcher_proc: subprocess.Popen[bytes] | None = None

    def handle_sigterm(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, handle_sigterm)

    try:
        if not args.headless and not args.no_satellite and shutil.which("xwayland-satellite"):
            sat_proc, disp_num = start_xwayland_satellite(env)
            env["DISPLAY"] = f":{disp_num}"
            scale = get_sway_scale()
            if scale and scale != 1.0:
                env["QT_AUTO_SCREEN_SCALE_FACTOR"] = "0"
                env["QT_SCALE_FACTOR"] = f"{scale:g}"
            print(f"Started xwayland-satellite on DISPLAY=:{disp_num} (scale={scale or 1.0:g})")

        if not args.headless and shutil.which("swaymsg") and WATCHER_SCRIPT.exists():
            watcher_proc = subprocess.Popen(
                [sys.executable, str(WATCHER_SCRIPT)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

        emu_cmd = [
            str(ANDROID_HOME / "emulator" / "emulator"),
            "-avd", args.avd,
            "-gpu", args.gpu,
            "-no-snapshot",
            "-use-keycode-forwarding",
        ]
        if args.headless:
            emu_cmd.append("-no-window")
        emu_cmd.extend(args.extra)

        print(f"Starting AVD '{args.avd}' ({'headless' if args.headless else 'windowed'}, gpu={args.gpu})...")
        emu_proc = subprocess.Popen(
            emu_cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        stream_logs(emu_proc, LOG_FILE)

        wait_for_boot(emu_proc, env)
        print("Android AVD is ready:")
        print(run_adb(["devices"], env).stdout.strip())
        print("\nPress Ctrl+C here to stop the emulator cleanly.")
        emu_proc.wait()
    except KeyboardInterrupt:
        pass
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        stop_emulator(emu_proc, sat_proc, watcher_proc, env)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
