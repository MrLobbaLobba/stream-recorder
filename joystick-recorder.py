import asyncio
from datetime import datetime
import json
import os
import re
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import config
from recorder_utils import (
    BoundedSeenSet,
    CAPTURES_DIR,
    ShutdownController,
    StreamerLock,
    check_disk_space,
    generate_contact_sheet,
    mux_tracks_to_mp4,
    send_discord_live,
    set_console_title,
    setup_logger,
    upload_recording,
)

try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession
    CURL_CFFI_AVAILABLE = True
except ImportError:
    CURL_CFFI_AVAILABLE = False

RCLONE_CONFIG = getattr(
    config,
    "rcloneConfig",
    """
[remote]
type = REPLACE
scope = ALL
token = THIS
""",
)
RCLONE_REMOTE_PATH = getattr(config, "rcloneRemotePath", "remote:JoystickVODS/")


async def sleep_interruptible(seconds, shutdown):
    """Sleep up to `seconds`, waking early if shutdown is requested."""
    remaining = seconds
    while remaining > 0 and not shutdown.requested:
        step = min(1.0, remaining)
        await asyncio.sleep(step)
        remaining -= step


def get_request_headers(include_auth=False):
    """Build request headers with User-Agent and Cookie from config."""
    config.reload_config()
    headers = dict(
        getattr(
            config,
            "joystick_headers",
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "es-ES,es;q=0.8,en-US;q=0.5,en;q=0.3",
                "Referer": "https://joystick.tv/",
            },
        )
    )
    headers.pop("origin", None)
    headers.pop("Origin", None)

    cookie_str = getattr(config, "joystick_cookie_str", "").strip()
    if cookie_str:
        headers["Cookie"] = cookie_str

    api_key = getattr(config, "joystick_api_key", "").strip()
    if api_key and include_auth:
        token = api_key if api_key.lower().startswith("bearer ") else f"Bearer {api_key}"
        headers["Authorization"] = token

    return headers


def parse_master_playlist(playlist_text):
    """
    Parse Joystick.tv HLS master playlist to select the highest-bandwidth video track
    and audio track folder dynamically.
    Returns (video_folder, video_label, audio_folder).
    """
    video_folder = "tracks-v1"
    video_label = "best"
    audio_folder = "tracks-a2"

    if not playlist_text:
        return video_folder, video_label, audio_folder

    # Discover audio track
    audio_match = re.search(r'#EXT-X-MEDIA:[^\n]*TYPE=AUDIO[^\n]*URI="([^"?]+)', playlist_text)
    if not audio_match:
        audio_match = re.search(r'URI="([^"?]+)', playlist_text)
    if audio_match:
        uri_parts = audio_match.group(1).strip().split("/")
        if len(uri_parts) >= 2 and uri_parts[0]:
            audio_folder = uri_parts[0]

    # Discover best video track by highest BANDWIDTH
    best_bw = -1
    lines = [ln.strip() for ln in playlist_text.splitlines()]
    for idx, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF:"):
            bw_match = re.search(r"BANDWIDTH=(\d+)", line)
            res_match = re.search(r"RESOLUTION=(\d+x\d+)", line)
            bw = int(bw_match.group(1)) if bw_match else 0
            # Next non-empty, non-comment line is the variant playlist URI
            uri_line = ""
            for j in range(idx + 1, len(lines)):
                if lines[j] and not lines[j].startswith("#"):
                    uri_line = lines[j]
                    break
            if uri_line and bw >= best_bw:
                clean_uri = uri_line.split("?")[0]
                parts = clean_uri.split("/")
                if len(parts) >= 2 and parts[0]:
                    best_bw = bw
                    video_folder = parts[0]
                    if res_match:
                        height = res_match.group(1).split("x")[-1]
                        video_label = f"{height}p"
                    else:
                        video_label = video_folder

    return video_folder, video_label, audio_folder


async def fetch_page(url, cookie_mode="full", logger=None):
    """Fetch URL using curl_cffi or aiohttp with cookie modes: 'full', 'cf_only', 'none'."""
    headers = get_request_headers(include_auth=False)
    if "Cookie" in headers:
        if cookie_mode == "none":
            del headers["Cookie"]
        elif cookie_mode == "cf_only":
            cf_cookies = [
                c.strip()
                for c in headers["Cookie"].split(";")
                if any(k in c for k in ("cf_clearance", "__cf_bm"))
            ]
            if cf_cookies:
                headers["Cookie"] = "; ".join(cf_cookies)
            else:
                del headers["Cookie"]

    if CURL_CFFI_AVAILABLE:
        for imp in ["chrome120", "safari15_5", "firefox"]:
            try:
                async with CurlAsyncSession(impersonate=imp) as s:
                    r = await s.get(url, headers=headers, timeout=20)
                    if r.status_code != 403 or imp == "firefox":
                        return r.text, r.status_code
            except Exception:
                continue
        return None, 500

    import aiohttp

    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                if resp.status == 200:
                    return await resp.text(), resp.status
                return None, resp.status
    except Exception as e:
        if logger:
            logger.debug(f"aiohttp error for {url}: {e}")
        return None, 500


async def get_channel_data(username, logger):
    """Retrieve channel info and live status from Joystick.tv."""
    channel_urls = [
        f"https://joystick.tv/u/{username}",
        f"https://joystick.tv/{username}",
    ]

    html_text = None
    last_status = 404
    cookie_fallback = False

    for url in channel_urls:
        html_text, last_status = await fetch_page(url, cookie_mode="full", logger=logger)
        if html_text and last_status == 200:
            break
        if last_status in (403, 404):
            config.reload_config(force=True)
            cookie_fallback = True
            html_cf, status_cf = await fetch_page(url, cookie_mode="cf_only", logger=logger)
            if html_cf and status_cf == 200:
                html_text, last_status = html_cf, status_cf
                break
            html_none, status_none = await fetch_page(url, cookie_mode="none", logger=logger)
            if html_none and status_none == 200:
                html_text, last_status = html_none, status_none
                break
            last_status = status_cf if status_cf != 200 else status_none

    if last_status != 200 or not html_text:
        err_msg = f"Cloudflare HTTP {last_status}" if last_status in (403, 503) else f"HTTP {last_status}"
        return {"success": False, "is_live": False, "error": err_msg, "cookie_fallback": cookie_fallback}

    nuxt_match = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', html_text, re.DOTALL)
    if nuxt_match:
        try:
            data = json.loads(nuxt_match.group(1).strip())
            playback_url = None
            avatar_url = None
            stream_title = f"{username} Live Stream"
            is_live = False

            for item in data:
                if isinstance(item, dict) and "playback_url" in item and "live_at" in item:
                    live_at_ref = item.get("live_at")
                    live_at = data[live_at_ref] if isinstance(live_at_ref, int) and live_at_ref < len(data) else live_at_ref
                    pb_ref = item.get("playback_url")
                    playback_url = data[pb_ref] if isinstance(pb_ref, int) and pb_ref < len(data) else pb_ref

                    title_ref = item.get("stream_title")
                    if title_ref is not None:
                        t = data[title_ref] if isinstance(title_ref, int) and title_ref < len(data) else title_ref
                        if t:
                            stream_title = str(t)

                    thumb_ref = item.get("thumb_url") or item.get("online_photo_url") or item.get("offline_photo_url")
                    if thumb_ref is not None:
                        avatar_url = data[thumb_ref] if isinstance(thumb_ref, int) and thumb_ref < len(data) else thumb_ref

                    is_live = live_at is not None
                    break

            if playback_url is None:
                for item in data:
                    if isinstance(item, str):
                        if ("live.joystick.tv" in item or "playbackhost" in item) and not playback_url:
                            playback_url = item
                        elif "images.joystick.tv" in item and not avatar_url:
                            avatar_url = item

            if is_live and playback_url:
                jwt_token = getattr(config, "joystick_api_key", "").strip().replace("Bearer ", "")
                token_rejected = False

                if CURL_CFFI_AVAILABLE:
                    try:
                        probe_url = (
                            f"{playback_url}/index.m3u8?token={jwt_token}"
                            if jwt_token
                            else f"{playback_url}/index.m3u8"
                        )
                        impersonate = getattr(config, "joystick_impersonate", "chrome120")
                        async with CurlAsyncSession(impersonate=impersonate) as s:
                            probe = await s.get(probe_url, timeout=6)
                            if probe.status_code == 404:
                                is_live = False
                            elif probe.status_code == 403:
                                config.reload_config(force=True)
                                token_rejected = True
                    except Exception:
                        pass

                return {
                    "success": True,
                    "is_live": is_live,
                    "token_rejected": token_rejected,
                    "cookie_fallback": cookie_fallback,
                    "channel": {
                        "username": username,
                        "id": username,
                        "avatar_url": avatar_url or "https://joystick.tv/favicon.ico",
                    },
                    "stream": {
                        "id": str(int(datetime.now().timestamp())),
                        "title": stream_title,
                        "playback_url": playback_url,
                        "jwt_token": jwt_token,
                    },
                }
        except Exception as e:
            logger.debug(f"Error parsing __NUXT_DATA__: {e}")

    return {
        "success": True,
        "is_live": False,
        "cookie_fallback": cookie_fallback,
        "channel": {
            "username": username,
            "id": username,
            "avatar_url": "https://joystick.tv/favicon.ico",
        },
        "stream": None,
    }


async def fetch_bytes_with_retry(session, url, headers=None, retries=5, timeout=12, is_curl=True):
    """Fetch binary/text payload with retries and exponential backoff (supports curl_cffi and aiohttp)."""
    headers = headers or get_request_headers()
    for i in range(retries):
        try:
            if is_curl:
                resp = await session.get(url, headers=headers, timeout=timeout)
                if resp.status_code == 200 and len(resp.content) > 0:
                    return resp.content
            else:
                import aiohttp

                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                    if resp.status == 200:
                        body = await resp.read()
                        if len(body) > 0:
                            return body
        except Exception:
            pass
        await asyncio.sleep(0.4 * (i + 1))
    return None


def _write_to_pipe(proc, payload):
    """Write bytes to an FFmpeg stdin pipe; return False if the pipe/process died."""
    if not proc or proc.poll() is not None or not proc.stdin:
        return False
    try:
        proc.stdin.write(payload)
        proc.stdin.flush()
        return True
    except (BrokenPipeError, OSError):
        return False


def _close_ffmpeg_pipe(proc, label, logger):
    """Close FFmpeg stdin gracefully and wait for flush."""
    if not proc:
        return
    try:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        proc.wait(timeout=15)
    except Exception as e:
        logger.warning(f"{label} FFmpeg close error: {e}")
        try:
            proc.terminate()
        except Exception:
            pass


async def _fetch_track_segments(session, playlist_url, base_url, seen, proc, headers, is_curl):
    """
    Fetch playlist and download any newly appeared segments in order for a single track.
    Returns (new_segments_count, bytes_written, pipe_ok).
    """
    playlist_bytes = await fetch_bytes_with_retry(
        session, playlist_url, headers=headers, retries=2, is_curl=is_curl
    )
    if not playlist_bytes:
        return 0, 0, True

    new_count = 0
    written_bytes = 0
    for line in playlist_bytes.decode("utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line in seen:
            continue
        seen.add(line)
        seg_bytes = await fetch_bytes_with_retry(
            session, f"{base_url}{line}", headers=headers, retries=3, is_curl=is_curl
        )
        if seg_bytes:
            if not _write_to_pipe(proc, seg_bytes):
                return new_count, written_bytes, False
            new_count += 1
            written_bytes += len(seg_bytes)

    return new_count, written_bytes, True


async def record_live_stream(filename, data, shutdown, logger):
    """Download video and audio fMP4 segments concurrently and mux into a faststart MP4."""
    username = data["channel"]["username"]
    directory = os.path.join(CAPTURES_DIR, username)
    os.makedirs(directory, exist_ok=True)
    check_disk_space(directory, logger=logger)

    temp_v = os.path.join(directory, f".{filename}_vtmp.mp4")
    temp_a = os.path.join(directory, f".{filename}_atmp.mp4")
    final_mp4 = os.path.join(directory, f"{filename}.mp4")

    base_playback = data["stream"]["playback_url"]
    jwt_token = data["stream"].get("jwt_token", "")
    headers = get_request_headers()
    impersonate = getattr(config, "joystick_impersonate", "chrome120")

    if CURL_CFFI_AVAILABLE:
        session_cm = CurlAsyncSession(impersonate=impersonate)
        is_curl = True
    else:
        import aiohttp

        logger.warning("curl_cffi not installed; falling back to aiohttp for Joystick capture.")
        session_cm = aiohttp.ClientSession()
        is_curl = False

    seen_video = BoundedSeenSet(maxlen=2000)
    seen_audio = BoundedSeenSet(maxlen=2000)
    consecutive_empty = 0
    total_v_bytes = 0
    total_a_bytes = 0
    proc_v = None
    proc_a = None

    async with session_cm as s:
        # 1. Discover best video & audio tracks from master playlist
        master_url = f"{base_playback}/index.m3u8?token={jwt_token}" if jwt_token else f"{base_playback}/index.m3u8"
        master_bytes = await fetch_bytes_with_retry(s, master_url, headers=headers, retries=3, is_curl=is_curl)
        master_text = master_bytes.decode("utf-8", errors="ignore") if master_bytes else ""
        video_folder, video_label, audio_folder = parse_master_playlist(master_text)

        v_base = f"{base_playback}/{video_folder}/"
        v_playlist_url = f"{v_base}index.fmp4.m3u8?token={jwt_token}" if jwt_token else f"{v_base}index.fmp4.m3u8"
        v_init_url = f"{v_base}init.hls.fmp4?token={jwt_token}" if jwt_token else f"{v_base}init.hls.fmp4"

        a_base = f"{base_playback}/{audio_folder}/"
        a_playlist_url = f"{a_base}index.fmp4.m3u8?token={jwt_token}" if jwt_token else f"{a_base}index.fmp4.m3u8"
        a_init_url = f"{a_base}init.hls.fmp4?token={jwt_token}" if jwt_token else f"{a_base}init.hls.fmp4"

        logger.info(
            f"[recorder] Capturing Video ({video_folder}/{video_label}) + Audio ({audio_folder}) to {final_mp4}"
        )

        # 2. Fetch initialization segments concurrently before launching FFmpeg
        v_init, a_init = await asyncio.gather(
            fetch_bytes_with_retry(s, v_init_url, headers=headers, retries=5, is_curl=is_curl),
            fetch_bytes_with_retry(s, a_init_url, headers=headers, retries=5, is_curl=is_curl),
        )

        if not v_init:
            logger.warning(
                "Could not fetch video initialization segment (token may be expired). Aborting stream."
            )
            return None

        ffmpeg_v_cmd = [
            "ffmpeg",
            "-hide_banner",
            "-i", "pipe:0",
            "-c", "copy",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof",
            "-loglevel", "warning",
            "-y",
            temp_v,
        ]
        ffmpeg_a_cmd = [
            "ffmpeg",
            "-hide_banner",
            "-i", "pipe:0",
            "-c", "copy",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof",
            "-loglevel", "warning",
            "-y",
            temp_a,
        ]

        proc_v = subprocess.Popen(ffmpeg_v_cmd, stdin=subprocess.PIPE)
        proc_a = subprocess.Popen(ffmpeg_a_cmd, stdin=subprocess.PIPE) if a_init else None

        if not _write_to_pipe(proc_v, v_init):
            logger.error("Video FFmpeg pipe failed immediately after startup.")
            _close_ffmpeg_pipe(proc_v, "Video", logger)
            _close_ffmpeg_pipe(proc_a, "Audio", logger)
            return None
        total_v_bytes += len(v_init)

        if proc_a and a_init:
            if _write_to_pipe(proc_a, a_init):
                total_a_bytes += len(a_init)
            else:
                logger.warning("Audio FFmpeg pipe failed on init; continuing with video only.")
                _close_ffmpeg_pipe(proc_a, "Audio", logger)
                proc_a = None

        # 3. Concurrent video + audio segment capture loop
        last_progress_log = 0.0
        try:
            while not shutdown.requested:
                if proc_v.poll() is not None:
                    logger.warning(f"Video FFmpeg exited unexpectedly (code {proc_v.returncode}). Finalizing captured data.")
                    break

                try:
                    tasks = [
                        _fetch_track_segments(s, v_playlist_url, v_base, seen_video, proc_v, headers, is_curl)
                    ]
                    if proc_a and proc_a.poll() is None:
                        tasks.append(
                            _fetch_track_segments(s, a_playlist_url, a_base, seen_audio, proc_a, headers, is_curl)
                        )

                    results = await asyncio.gather(*tasks)
                    v_new, v_bytes, v_ok = results[0]
                    total_v_bytes += v_bytes

                    a_new = 0
                    if len(results) > 1:
                        a_new, a_bytes, a_ok = results[1]
                        total_a_bytes += a_bytes
                        if not a_ok:
                            logger.warning("Audio FFmpeg pipe closed unexpectedly; continuing with video track.")
                            _close_ffmpeg_pipe(proc_a, "Audio", logger)
                            proc_a = None

                    if not v_ok:
                        logger.warning("Video FFmpeg pipe broken; stopping capture and finalizing MP4.")
                        break

                    if v_new > 0 or a_new > 0:
                        consecutive_empty = 0
                        mb_total = (total_v_bytes + total_a_bytes) / (1024 * 1024)
                        print(
                            f"\r[recorder] Segments: {len(seen_video)} video, {len(seen_audio)} audio | Total: {mb_total:.1f} MB captured",
                            end="",
                            flush=True,
                        )
                        now = asyncio.get_running_loop().time()
                        if now - last_progress_log >= 60.0:
                            last_progress_log = now
                            logger.info(
                                f"[recorder] Progress: {len(seen_video)} video, {len(seen_audio)} audio segments | {mb_total:.1f} MB captured"
                            )
                    else:
                        consecutive_empty += 1
                        if consecutive_empty >= 15:
                            print("", flush=True)
                            logger.info("Stream ended (no new segments for 30s).")
                            break

                except (KeyboardInterrupt, asyncio.CancelledError):
                    print("", flush=True)
                    logger.info("Recording interrupted by user.")
                    shutdown.requested = True
                    break
                except Exception as e:
                    print("", flush=True)
                    logger.warning(f"Segment download error: {e}")
                    consecutive_empty += 1
                    if consecutive_empty >= 10:
                        break

                await sleep_interruptible(2.0, shutdown)
        finally:
            print("", flush=True)
            logger.info("[recorder] Flushing FFmpeg streams...")
            _close_ffmpeg_pipe(proc_v, "Video", logger)
            _close_ffmpeg_pipe(proc_a, "Audio", logger)

    # 4. Mux Video + Audio into final MP4 with +faststart
    result_mp4 = await mux_tracks_to_mp4(temp_v, temp_a, final_mp4, logger=logger)
    if not result_mp4 and os.path.exists(temp_v) and os.path.getsize(temp_v) > 0:
        logger.warning(f"Mux failed; preserving raw video track at {temp_v}")
    return result_mp4


async def start_recording(data, shutdown, logger):
    """Orchestrate recording, contact sheet, and cloud upload for a live session."""
    username = data["channel"]["username"]
    current_datetime = datetime.now().strftime("%Y%m%d_%H%M%S")
    stream_id = data["stream"]["id"]
    filename = f"{username}_{current_datetime}_v{stream_id}"

    mp4_filename = await record_live_stream(filename, data, shutdown, logger)
    if not mp4_filename or not os.path.exists(mp4_filename):
        logger.info(f"No recording file generated for {username}")
        await sleep_interruptible(getattr(config, "joystick_check_timeout", 120), shutdown)
        return

    contact_sheet_filename = None
    if getattr(config, "mt", False):
        contact_sheet_filename = await generate_contact_sheet(mp4_filename, "Joystick.tv", logger=logger)

    if getattr(config, "upload", False):
        upload_recording(
            mp4_filename,
            contact_sheet_filename,
            RCLONE_CONFIG,
            RCLONE_REMOTE_PATH,
            "Joystick.tv",
            logger=logger,
        )

    if shutdown.requested:
        logger.info(f"Stopping recording cycle as requested for {username}.")
        return

    logger.info(f"Stream complete. Resuming online check for {username}")
    await sleep_interruptible(getattr(config, "joystick_check_timeout", 120), shutdown)


async def run_monitor(username):
    """Main Joystick.tv monitor loop for a single streamer."""
    set_console_title(f"Joystick.tv Tracker - {username}")
    logger = setup_logger(username, "joystick")
    shutdown = ShutdownController(logger=logger, username=username, platform="joystick")
    shutdown.install()

    lock = StreamerLock(username, "joystick")
    acquired, active_pid = lock.acquire()
    if not acquired:
        logger.warning(
            f"Another Joystick.tv tracker for '{username}' is already running (PID {active_pid}). Exiting."
        )
        return

    logger.info(f"Starting Joystick.tv monitor for '{username}'")
    try:
        while not shutdown.requested:
            check_timeout = getattr(config, "joystick_check_timeout", 120)
            try:
                data = await get_channel_data(username, logger)

                if data.get("success") and data.get("is_live") and data.get("stream"):
                    if data.get("token_rejected"):
                        logger.warning(
                            f"{username} is ONLINE, but stream was rejected (HTTP 403 Forbidden). "
                            f"Renew JOYSTICK_API_KEY in .env. Checking again in {check_timeout}s"
                        )
                        await sleep_interruptible(check_timeout, shutdown)
                        continue

                    logger.info(f"{username} is ONLINE! Starting capture...")
                    send_discord_live(
                        username,
                        "Joystick.tv",
                        f"https://joystick.tv/u/{username}",
                        data["stream"].get("title", f"{username} is Live!"),
                        avatar_url=data["channel"].get("avatar_url"),
                        logger=logger,
                    )
                    await start_recording(data, shutdown, logger)
                    if shutdown.requested:
                        logger.info(f"Stop requested during recording. Exiting monitor for '{username}'.")
                        break
                else:
                    status_msg = data.get("error", "offline")
                    cookie_note = " (cookie expired, public fallback active)" if data.get("cookie_fallback") else ""
                    logger.info(
                        f"{username} is {status_msg}{cookie_note}, checking again in {check_timeout}s"
                    )
                    await sleep_interruptible(check_timeout, shutdown)

            except Exception as e:
                logger.error(f"Unexpected error in monitor loop: {e}")
                await sleep_interruptible(check_timeout, shutdown)

        logger.info(f"Monitor stopped cleanly for '{username}'.")
    finally:
        lock.release()


def main():
    if len(sys.argv) < 2:
        print("[Error] Usage: python joystick-recorder.py <username>")
        sys.exit(1)
    try:
        asyncio.run(run_monitor(sys.argv[1]))
    except (KeyboardInterrupt, SystemExit):
        print("\n[info] Exiting monitor cleanly.")


if __name__ == "__main__":
    main()
