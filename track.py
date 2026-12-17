#!/usr/bin/env python3
"""
Multi-streamer launcher and manager for Fansly & Joystick.tv.
Reads streamers from captures/list and launches each tracker in an
independent background process/window that survives closing this terminal.
"""

import argparse
import asyncio
import os
import signal
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from recorder_utils import (
    CAPTURES_DIR,
    LOGS_DIR,
    StreamerLock,
    is_pid_running,
    load_streamers_list,
    parse_streamer_entry,
    recover_orphaned_recordings,
)

DEFAULT_LIST_PATH = os.path.join(CAPTURES_DIR, "list")


def _script_for_platform(platform):
    if platform == "joystick":
        return os.path.join(BASE_DIR, "joystick-recorder.py")
    return os.path.join(BASE_DIR, "fansly-recorder.py")


def _tail_last_log_line(username, platform):
    log_path = os.path.join(LOGS_DIR, f"{username}_{platform}.log")
    if not os.path.exists(log_path):
        return ""
    try:
        with open(log_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096), os.SEEK_SET)
            chunk = f.read().decode("utf-8", errors="ignore")
        lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
        return lines[-1] if lines else ""
    except OSError:
        return ""


def _launch_streamer(username, platform, hidden=False):
    """Launch a single streamer tracker in an independent detached process/window."""
    script = _script_for_platform(platform)
    cmd = [sys.executable, "-u", script, username]

    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        if hidden:
            creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            proc = subprocess.Popen(
                cmd,
                cwd=BASE_DIR,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
                startupinfo=startupinfo,
                close_fds=True,
            )
        else:
            # Independent minimized console window running in the background (SW_SHOWMINNOACTIVE = 7)
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 7
            creationflags = subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP
            proc = subprocess.Popen(
                cmd,
                cwd=BASE_DIR,
                creationflags=creationflags,
                startupinfo=startupinfo,
                close_fds=True,
            )
    else:
        proc = subprocess.Popen(
            cmd,
            cwd=BASE_DIR,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )

    return proc.pid


def cmd_start(list_path, hidden=False, stagger=1.5, watch=False):
    entries = load_streamers_list(list_path)
    if not entries:
        print(f"[warning] No streamers found in {list_path}.")
        print("Add streamers using: python track.py add <username_or_url> [fansly|joystick]")
        return

    os.makedirs(LOGS_DIR, exist_ok=True)
    started = 0
    skipped = 0

    mode_label = "hidden background processes" if hidden else (
        "independent minimized windows" if os.name == "nt" else "detached background processes"
    )
    print(f"[info] Launching trackers from {list_path} ({mode_label})...\n", flush=True)

    for idx, (username, platform) in enumerate(entries):
        active_pid = StreamerLock.get_active_pid(username, platform)
        if active_pid:
            print(f"  [skip]    {username:<18} ({platform:<8}) already running (PID {active_pid})", flush=True)
            skipped += 1
            continue

        # Clear any stale stop flag before launching
        stop_file = os.path.join(CAPTURES_DIR, username, f".{platform}.stop")
        if os.path.exists(stop_file):
            try:
                os.remove(stop_file)
            except OSError:
                pass

        pid = _launch_streamer(username, platform, hidden=hidden)
        print(f"  [started] {username:<18} ({platform:<8}) PID {pid}", flush=True)
        started += 1
        # Stagger launches slightly to avoid burst HTTP 429 rate limits on Fansly/Joystick
        if stagger > 0 and idx < len(entries) - 1:
            time.sleep(stagger)

    print(f"\n[info] Done: {started} started, {skipped} already running.", flush=True)
    print(f"[info] Logs saved in: {LOGS_DIR}", flush=True)
    print("[info] Run 'python track.py status' anytime to inspect all trackers.", flush=True)

    if watch:
        print("[info] Watch mode active (Ctrl+C to detach; use 'python track.py stop' to stop trackers).", flush=True)
        try:
            while True:
                alive = sum(1 for u, p in entries if StreamerLock.get_active_pid(u, p) is not None)
                if alive == 0:
                    print("[info] No active trackers remaining. Exiting watch mode.", flush=True)
                    break
                time.sleep(5)
        except KeyboardInterrupt:
            print("\n[info] Watch mode exited.", flush=True)


def cmd_status(list_path):
    entries = load_streamers_list(list_path)
    if not entries:
        print(f"[warning] No streamers configured in {list_path}.")
        return

    print(f"\n{'STREAMER':<18} {'PLATFORM':<10} {'STATE':<12} {'PID':<8} LAST ACTIVITY")
    print("-" * 92)
    for username, platform in entries:
        pid = StreamerLock.get_active_pid(username, platform)
        last_line = _tail_last_log_line(username, platform)
        if pid:
            lower = last_line.lower()
            if "capturing" in lower or "saving livestream" in lower or "progress:" in lower or "online!" in lower:
                state = "RECORDING"
            else:
                state = "TRACKING"
            pid_str = str(pid)
        else:
            state = "STOPPED"
            pid_str = "-"
        summary = last_line[:70] + ("..." if len(last_line) > 70 else "")
        print(f"{username:<18} {platform:<10} {state:<12} {pid_str:<8} {summary}")
    print()


def cmd_stop(list_path, target=None, force=False):
    entries = load_streamers_list(list_path)
    if target:
        entries = [e for e in entries if e[0].lower() == target.lower()]
        if not entries:
            print(f"[warning] Streamer '{target}' not found in {list_path}.")
            return

    stopping = []
    for username, platform in entries:
        pid = StreamerLock.get_active_pid(username, platform)
        if not pid:
            print(f"  [idle]     {username:<18} ({platform:<8}) not running")
            continue

        os.makedirs(os.path.join(CAPTURES_DIR, username), exist_ok=True)
        stop_file = os.path.join(CAPTURES_DIR, username, f".{platform}.stop")
        with open(stop_file, "w", encoding="utf-8") as f:
            f.write("stop\n")

        if os.name != "nt":
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

        print(f"  [stopping] {username:<18} ({platform:<8}) PID {pid} (graceful shutdown requested)")
        stopping.append((username, platform, pid, stop_file))

    if not stopping:
        return

    # Wait up to 15s for graceful exit (allows FFmpeg to flush and write moov atom)
    deadline = time.time() + 15.0
    while time.time() < deadline:
        remaining = [item for item in stopping if is_pid_running(item[2])]
        if not remaining:
            break
        time.sleep(0.5)

    still_alive = [item for item in stopping if is_pid_running(item[2])]
    if still_alive:
        if force:
            for username, platform, pid, stop_file in still_alive:
                try:
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/PID", str(pid), "/T", "/F"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    else:
                        os.kill(pid, signal.SIGKILL)
                    print(f"  [killed]   {username:<18} ({platform:<8}) PID {pid}")
                except Exception as e:
                    print(f"  [error]    Could not force-stop {username} (PID {pid}): {e}")
        else:
            print(
                "\n[info] Some trackers are still finalizing recordings. "
                "Wait a few seconds or re-run with --force to terminate immediately."
            )
    else:
        print("\n[info] All requested trackers stopped cleanly.")


def cmd_add(list_path, value, platform=None):
    line_to_parse = f"{value} {platform}" if platform else value
    parsed = parse_streamer_entry(line_to_parse)
    if not parsed:
        print("[error] Could not parse streamer. Provide a Fansly/Joystick URL or: <username> <fansly|joystick>")
        sys.exit(1)

    username, resolved_platform = parsed
    existing = load_streamers_list(list_path)
    if any(u.lower() == username.lower() and p == resolved_platform for u, p in existing):
        print(f"[info] {username} ({resolved_platform}) is already in {list_path}.")
        return

    os.makedirs(os.path.dirname(list_path), exist_ok=True)
    needs_newline = False
    if os.path.exists(list_path) and os.path.getsize(list_path) > 0:
        with open(list_path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            needs_newline = f.read(1) != b"\n"

    with open(list_path, "a", encoding="utf-8") as f:
        if needs_newline:
            f.write("\n")
        f.write(f"sh start.sh {username} {resolved_platform}\n")

    print(f"[info] Added {username} ({resolved_platform}) to {list_path}.")


def cmd_recover():
    print("[info] Scanning captures/ for unfinished .ts or fragmented MP4 tracks...")
    count = asyncio.run(recover_orphaned_recordings(CAPTURES_DIR))
    print(f"[info] Recovery complete: {count} recording(s) finalized into MP4.")


def main():
    parser = argparse.ArgumentParser(
        description="Launch and manage Fansly & Joystick.tv stream trackers in independent background windows."
    )
    parser.add_argument(
        "--list",
        dest="list_path",
        default=DEFAULT_LIST_PATH,
        help="Path to streamer list file (default: captures/list)",
    )

    subparsers = parser.add_subparsers(dest="command")

    p_start = subparsers.add_parser("start", help="Start all trackers in independent background windows/processes")
    p_start.add_argument(
        "--hidden",
        action="store_true",
        help="Run completely headless with no console windows (Windows only)",
    )
    p_start.add_argument(
        "--watch",
        action="store_true",
        help="Keep launcher process alive while trackers run (useful inside supervisors)",
    )

    subparsers.add_parser("status", help="Show live status of all configured trackers")

    p_stop = subparsers.add_parser("stop", help="Gracefully stop all trackers (or a specific streamer)")
    p_stop.add_argument("username", nargs="?", help="Optional streamer username to stop")
    p_stop.add_argument("--force", action="store_true", help="Force-kill if still running after graceful timeout")

    p_add = subparsers.add_parser("add", help="Add a streamer (URL or username + platform) to captures/list")
    p_add.add_argument("target", help="Streamer URL or username")
    p_add.add_argument("platform", nargs="?", choices=["fansly", "joystick"], help="Platform (optional if URL provided)")

    subparsers.add_parser("recover", help="Convert any orphaned .ts or ._vtmp/_atmp.mp4 files into MP4")

    args = parser.parse_args()
    command = args.command or "start"

    if command == "start":
        cmd_start(args.list_path, hidden=getattr(args, "hidden", False), watch=getattr(args, "watch", False))
    elif command == "status":
        cmd_status(args.list_path)
    elif command == "stop":
        cmd_stop(args.list_path, target=args.username, force=args.force)
    elif command == "add":
        cmd_add(args.list_path, args.target, args.platform)
    elif command == "recover":
        cmd_recover()


if __name__ == "__main__":
    main()
