"""Shared utilities for Fansly and Joystick.tv stream recorders."""

import asyncio
from collections import deque
import ctypes
from datetime import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import shutil
import signal
import sys

from discord_webhook import DiscordWebhook, DiscordEmbed
import config

try:
    import rclone
except ImportError:
    rclone = None

BASE_DIR = config.BASE_DIR
CAPTURES_DIR = os.path.join(BASE_DIR, "captures")
LOGS_DIR = os.path.join(BASE_DIR, "logs")


class BoundedSeenSet:
    """Fixed-capacity set that remembers recent items without unbounded memory growth."""

    def __init__(self, maxlen=2000):
        self._queue = deque()
        self._set = set()
        self._maxlen = maxlen
        self.total_added = 0

    def __contains__(self, item):
        return item in self._set

    def add(self, item):
        if item in self._set:
            return False
        if len(self._queue) >= self._maxlen:
            oldest = self._queue.popleft()
            self._set.discard(oldest)
        self._queue.append(item)
        self._set.add(item)
        self.total_added += 1
        return True

    def __len__(self):
        return self.total_added


def set_console_title(title):
    """Set the console window title and disable QuickEdit Mode on Windows so clicking the window never freezes output."""
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.SetConsoleTitleW(title)
            # Disable QuickEdit Mode (0x0040) so clicking inside the console window never pauses stdout ("Select" mode)
            STD_INPUT_HANDLE = -10
            ENABLE_QUICK_EDIT_MODE = 0x0040
            ENABLE_EXTENDED_FLAGS = 0x0080
            handle = kernel32.GetStdHandle(STD_INPUT_HANDLE)
            mode = ctypes.c_uint32()
            if handle and kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                new_mode = (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
                kernel32.SetConsoleMode(handle, new_mode)
        except Exception:
            pass


def setup_logger(username, platform):
    """Configure a timestamped logger writing to stdout and logs/<username>_<platform>.log."""
    os.makedirs(LOGS_DIR, exist_ok=True)
    log_path = os.path.join(LOGS_DIR, f"{username}_{platform}.log")

    logger = logging.getLogger(f"recorder.{platform}.{username}")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False

    formatter = logging.Formatter(
        fmt="[%(asctime)s] [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=2,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return logger


def is_pid_running(pid):
    """Check whether a process with the given PID is currently alive."""
    if not isinstance(pid, int) or pid <= 0:
        return False

    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False


class StreamerLock:
    """File-based PID lock preventing duplicate tracker instances for the same streamer."""

    def __init__(self, username, platform):
        self.username = username
        self.platform = platform
        self.lock_dir = os.path.join(CAPTURES_DIR, username)
        self.lock_path = os.path.join(self.lock_dir, f".{platform}.lock")
        self._acquired = False

    @classmethod
    def get_active_pid(cls, username, platform):
        """Return active PID holding the lock, or None if unlocked/stale."""
        lock_path = os.path.join(CAPTURES_DIR, username, f".{platform}.lock")
        if not os.path.exists(lock_path):
            return None
        try:
            with open(lock_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            pid = int(data.get("pid", 0))
            if is_pid_running(pid):
                return pid
        except Exception:
            pass
        return None

    def acquire(self):
        os.makedirs(self.lock_dir, exist_ok=True)
        existing_pid = self.get_active_pid(self.username, self.platform)
        if existing_pid and existing_pid != os.getpid():
            return False, existing_pid

        payload = {
            "pid": os.getpid(),
            "username": self.username,
            "platform": self.platform,
            "started_at": datetime.now().isoformat(timespec="seconds"),
        }
        try:
            with open(self.lock_path, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            self._acquired = True
            return True, os.getpid()
        except OSError:
            return True, os.getpid()

    def release(self):
        if not self._acquired:
            return
        try:
            if os.path.exists(self.lock_path):
                with open(self.lock_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("pid") == os.getpid():
                    os.remove(self.lock_path)
        except Exception:
            pass
        self._acquired = False


class ShutdownController:
    """Tracks graceful shutdown requests triggered by OS signals or a per-streamer .stop file."""

    def __init__(self, logger=None, username=None, platform=None):
        self._requested = False
        self.logger = logger
        self.stop_file = (
            os.path.join(CAPTURES_DIR, username, f".{platform}.stop")
            if username and platform
            else None
        )
        # Remove any stale .stop file from a previous run
        self.clear_stop_file()

    def clear_stop_file(self):
        if self.stop_file and os.path.exists(self.stop_file):
            try:
                os.remove(self.stop_file)
            except OSError:
                pass

    @property
    def requested(self):
        if not self._requested and self.stop_file and os.path.exists(self.stop_file):
            self._requested = True
            self.clear_stop_file()
            if self.logger:
                self.logger.info("Graceful stop requested via stop command. Finalizing any active recording...")
        return self._requested

    @requested.setter
    def requested(self, value):
        self._requested = bool(value)

    def request(self, signum=None, _frame=None):
        if not self._requested:
            msg = (
                f"Stop signal received ({signum}). Finishing recording and finalizing MP4 with moov atom..."
                if signum is not None
                else "Shutdown requested. Finishing recording cleanly..."
            )
            if self.logger:
                self.logger.info(msg)
            else:
                print(f"\n[info] {msg}", flush=True)
        self._requested = True

    def install(self):
        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    signal.signal(sig, self.request)
                except Exception:
                    pass


def check_disk_space(path=CAPTURES_DIR, logger=None):
    """Warn if free disk space is below config.min_free_disk_gb. Returns free GB."""
    try:
        os.makedirs(path, exist_ok=True)
        usage = shutil.disk_usage(path)
        free_gb = usage.free / (1024 ** 3)
        threshold = getattr(config, "min_free_disk_gb", 2.0)
        if free_gb < threshold and logger:
            logger.warning(
                f"Low disk space on {path}: {free_gb:.2f} GB free (recommended >= {threshold:.1f} GB)."
            )
        return free_gb
    except Exception:
        return None


async def convert_ts_to_mp4(ts_filename, logger=None, remove_source=None):
    """Remux a recorded .ts file into a faststart .mp4 asynchronously."""
    if not ts_filename or not os.path.exists(ts_filename) or os.path.getsize(ts_filename) == 0:
        if logger:
            logger.warning(f"Source TS file {ts_filename} is empty or does not exist.")
        return None

    mp4_filename = ts_filename.rsplit(".", 1)[0] + ".mp4"
    if logger:
        logger.info(f"Finalizing: Converting {os.path.basename(ts_filename)} to {os.path.basename(mp4_filename)} (+faststart)...")

    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel", "warning",
        "-i", ts_filename,
        "-c:v", "copy",
        "-c:a", "copy",
        "-movflags", "+faststart",
        "-y",
        mp4_filename,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(*command)
        rc = await proc.wait()
        if rc == 0 and os.path.exists(mp4_filename) and os.path.getsize(mp4_filename) > 0:
            size_mb = os.path.getsize(mp4_filename) / (1024 * 1024)
            if logger:
                logger.info(f"Successfully generated MP4 ({size_mb:.1f} MB): {mp4_filename}")
            should_remove = getattr(config, "ffmpeg_convert", True) if remove_source is None else remove_source
            if should_remove:
                try:
                    os.remove(ts_filename)
                except OSError:
                    pass
            return mp4_filename
        if logger:
            logger.error(f"FFmpeg conversion failed with exit code {rc} for {ts_filename}")
        return None
    except Exception as e:
        if logger:
            logger.error(f"FFmpeg conversion error: {e}")
        return None


async def mux_tracks_to_mp4(temp_v, temp_a, final_mp4, logger=None):
    """Mux separate fragmented MP4 video and audio tracks into a single faststart MP4."""
    has_v = temp_v and os.path.exists(temp_v) and os.path.getsize(temp_v) > 0
    has_a = temp_a and os.path.exists(temp_a) and os.path.getsize(temp_a) > 0

    if not has_v:
        return None

    if has_a:
        if logger:
            logger.info(f"Finalizing: Muxing video + audio into {os.path.basename(final_mp4)} (+faststart)...")
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "warning",
            "-i", temp_v,
            "-i", temp_a,
            "-c:v", "copy",
            "-c:a", "copy",
            "-movflags", "+faststart",
            "-y",
            final_mp4,
        ]
    else:
        if logger:
            logger.info(f"Finalizing: Remuxing video-only track into {os.path.basename(final_mp4)} (+faststart)...")
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "warning",
            "-i", temp_v,
            "-c", "copy",
            "-movflags", "+faststart",
            "-y",
            final_mp4,
        ]

    try:
        proc = await asyncio.create_subprocess_exec(*cmd)
        rc = await proc.wait()
        if rc == 0 and os.path.exists(final_mp4) and os.path.getsize(final_mp4) > 0:
            size_mb = os.path.getsize(final_mp4) / (1024 * 1024)
            if logger:
                logger.info(f"Final MP4 generated successfully ({size_mb:.1f} MB): {final_mp4}")
            for tmp in (temp_v, temp_a):
                if tmp and os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
            return final_mp4
        if logger:
            logger.warning(f"FFmpeg mux exited with code {rc}. Raw tracks preserved: {temp_v}, {temp_a}")
        return None
    except Exception as e:
        if logger:
            logger.warning(f"FFmpeg mux error: {e}. Raw tracks preserved: {temp_v}, {temp_a}")
        return None


async def generate_contact_sheet(mp4_filename, platform_label, logger=None):
    """Generate thumbnail contact sheet using mt tool."""
    contact_sheet_filename = f"{os.path.splitext(mp4_filename)[0]}.jpg"
    mt_candidates = [
        os.path.join(BASE_DIR, "mt.exe"),
        os.path.join(BASE_DIR, "mt"),
        "mt.exe",
        "mt",
    ]
    mt_exec = next((c for c in mt_candidates if os.path.exists(c)), "mt")

    try:
        command = [
            mt_exec,
            "--columns=4",
            "--numcaps=24",
            "--header-meta",
            "--fast",
            f"--comment=Archive - {platform_label} VODs",
            f"--output={contact_sheet_filename}",
            mp4_filename,
        ]
        process = await asyncio.create_subprocess_exec(*command)
        await process.wait()
    except Exception as e:
        if logger:
            logger.warning(f"Contact sheet generation failed: {e}")

    return contact_sheet_filename


def send_discord_live(username, platform_label, live_url, title, avatar_url=None, logger=None):
    """Send live stream announcement to Discord."""
    if not getattr(config.webhooks, "enabled", False):
        return
    webhook_url = getattr(config.webhooks, "live_webhook", "")
    if not webhook_url:
        return

    mention = getattr(config.webhooks, "webhook_mention", "")
    content = f"{mention} **{username}** is now live on {platform_label}!".strip()

    embed = DiscordEmbed(
        title=title or f"{username} is Live!",
        color="03b2f8",
        url=live_url,
    )
    if avatar_url:
        embed.set_author(name=username, icon_url=avatar_url)
        embed.set_thumbnail(url=avatar_url)
    embed.set_timestamp()

    webhook = DiscordWebhook(url=webhook_url)
    webhook.content = content
    webhook.add_embed(embed)
    try:
        response = webhook.execute()
        if response.status_code == 200 and logger:
            logger.info(f"Sent Discord live notification for {username}")
        elif logger:
            logger.warning(f"Live webhook failed: HTTP {response.status_code}")
    except Exception as e:
        if logger:
            logger.warning(f"Live webhook error: {e}")


def send_discord_info(message, logger=None):
    """Send informational message to Discord info webhook."""
    if not getattr(config.webhooks, "enabled", False):
        return
    webhook_url = getattr(config.webhooks, "info_webhook", "")
    if not webhook_url:
        return

    webhook = DiscordWebhook(url=webhook_url)
    webhook.content = message
    try:
        response = webhook.execute()
        if response.status_code != 200 and logger:
            logger.warning(f"Info webhook failed: HTTP {response.status_code}")
    except Exception as e:
        if logger:
            logger.warning(f"Info webhook error: {e}")


def upload_recording(mp4_filename, contact_sheet_filename, rclone_config, rclone_remote_path, platform_label, logger=None):
    """Upload MP4 and optional contact sheet to cloud storage via rclone."""
    if not rclone:
        if logger:
            logger.warning("python-rclone module not available, skipping upload.")
        return

    if getattr(config.webhooks, "enabled", False):
        webhook_url = getattr(config.webhooks, "info_webhook", "")
        if webhook_url:
            webhook = DiscordWebhook(url=webhook_url)
            mp4_name = os.path.basename(mp4_filename)
            mention = getattr(config.webhooks, "webhook_mention", "")
            embed = DiscordEmbed(
                title=f"{platform_label} Stream Recording Uploaded",
                description=f"Uploaded {mp4_name}",
                color="03b2f8",
            )
            embed.set_timestamp()
            file_handle = None
            try:
                if contact_sheet_filename and os.path.exists(contact_sheet_filename):
                    sheet_name = os.path.basename(contact_sheet_filename)
                    embed.description += f" with contact sheet {sheet_name}"
                    embed.set_image(url=f"attachment://{sheet_name}")
                    file_handle = open(contact_sheet_filename, "rb")
                    webhook.add_file(file=file_handle, filename=sheet_name)
                webhook.content = f"{mention} {platform_label} VOD Uploaded".strip()
                webhook.add_embed(embed)
                webhook.execute()
            except Exception as e:
                if logger:
                    logger.warning(f"Upload webhook notification failed: {e}")
            finally:
                if file_handle:
                    file_handle.close()

    try:
        if contact_sheet_filename and os.path.exists(contact_sheet_filename) and getattr(config, "mt", False):
            rclone.with_config(rclone_config).run_cmd(command="move", extra_args=[contact_sheet_filename, rclone_remote_path])
        if os.path.exists(mp4_filename):
            rclone.with_config(rclone_config).run_cmd(command="move", extra_args=[mp4_filename, rclone_remote_path])
    except Exception as e:
        if logger:
            logger.error(f"rclone upload error: {e}")


def parse_streamer_entry(line):
    """
    Parse a single line from captures/list into (username, platform) or None.
    Supported formats:
      - sh start.sh <username> <platform>
      - <username> <platform>
      - https://joystick.tv/u/<username>
      - https://fansly.com/<username>/
    """
    raw = line.strip()
    if not raw or raw.startswith("#"):
        return None

    # URL formats
    joy_match = re.match(r"https?://(?:www\.)?joystick\.tv/(?:u/)?([^/?#\s]+)", raw, re.IGNORECASE)
    if joy_match:
        return joy_match.group(1), "joystick"

    fansly_match = re.match(r"https?://(?:www\.)?fansly\.com/([^/?#\s]+)", raw, re.IGNORECASE)
    if fansly_match:
        return fansly_match.group(1), "fansly"

    parts = raw.split()
    # Legacy format: sh start.sh <username> <platform>
    if len(parts) >= 3 and parts[0] in ("sh", "bash") and parts[1].endswith("start.sh"):
        username = parts[2]
        platform = parts[3].lower() if len(parts) >= 4 else "fansly"
    elif len(parts) >= 2 and parts[0].endswith("start.sh"):
        username = parts[1]
        platform = parts[2].lower() if len(parts) >= 3 else "fansly"
    elif len(parts) >= 2:
        username = parts[0]
        platform = parts[1].lower()
    else:
        return None

    if platform not in ("fansly", "joystick"):
        return None
    return username, platform


def load_streamers_list(list_path=None):
    """Load deduplicated list of (username, platform) entries from captures/list."""
    path = list_path or os.path.join(CAPTURES_DIR, "list")
    if not os.path.exists(path):
        return []

    entries = []
    seen = set()
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            parsed = parse_streamer_entry(line)
            if not parsed:
                continue
            key = (parsed[0].lower(), parsed[1])
            if key not in seen:
                seen.add(key)
                entries.append(parsed)
    return entries


async def recover_orphaned_recordings(captures_dir=CAPTURES_DIR, logger=None):
    """Convert any unfinalized .ts or ._vtmp/_atmp.mp4 files for non-active streamers."""
    if not os.path.isdir(captures_dir):
        return 0

    recovered = 0
    for streamer_name in sorted(os.listdir(captures_dir)):
        streamer_dir = os.path.join(captures_dir, streamer_name)
        if not os.path.isdir(streamer_dir):
            continue

        # Skip if either platform tracker is currently active for this streamer
        fansly_active = StreamerLock.get_active_pid(streamer_name, "fansly") is not None
        joystick_active = StreamerLock.get_active_pid(streamer_name, "joystick") is not None

        for fname in sorted(os.listdir(streamer_dir)):
            full_path = os.path.join(streamer_dir, fname)
            if not os.path.isfile(full_path):
                continue

            if fname.endswith(".ts") and not fansly_active:
                mp4 = await convert_ts_to_mp4(full_path, logger=logger, remove_source=True)
                if mp4:
                    recovered += 1
            elif fname.endswith("_vtmp.mp4") and fname.startswith(".") and not joystick_active:
                base_name = fname[1 : -len("_vtmp.mp4")]
                temp_a = os.path.join(streamer_dir, f".{base_name}_atmp.mp4")
                final_mp4 = os.path.join(streamer_dir, f"{base_name}.mp4")
                mp4 = await mux_tracks_to_mp4(full_path, temp_a, final_mp4, logger=logger)
                if mp4:
                    recovered += 1

    return recovered
