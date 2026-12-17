import asyncio
from datetime import datetime
import os
import random
import subprocess
import sys

import aiohttp

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import config
from recorder_utils import (
    CAPTURES_DIR,
    ShutdownController,
    StreamerLock,
    check_disk_space,
    convert_ts_to_mp4,
    generate_contact_sheet,
    send_discord_info,
    send_discord_live,
    set_console_title,
    setup_logger,
    upload_recording,
)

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
RCLONE_REMOTE_PATH = getattr(config, "rcloneRemotePath", "remote:FanslyVODS/")


async def sleep_interruptible(seconds, shutdown):
    """Sleep up to `seconds`, waking early if shutdown is requested."""
    remaining = seconds
    while remaining > 0 and not shutdown.requested:
        step = min(1.0, remaining)
        await asyncio.sleep(step)
        remaining -= step


async def get_account_data(session, account_url, logger):
    """Fetch Fansly account metadata using a shared aiohttp session."""
    config.reload_config()
    try:
        async with session.get(
            account_url,
            headers=config.headers,
            timeout=aiohttp.ClientTimeout(total=20),
        ) as response:
            if response.status == 401:
                config.reload_config(force=True)
                logger.warning(
                    "Fansly token is expired or unauthorized (HTTP 401). Update FANSLY_TOKEN in .env"
                )
                return None
            if response.status != 200:
                logger.warning(f"Unexpected HTTP {response.status} retrieving account data.")
                return None

            json_data = await response.json()
            if not json_data.get("success") or not json_data.get("response"):
                logger.warning(f"Could not retrieve account data: {json_data}")
                return None

            account = json_data["response"][0]
            avatar_obj = account.get("avatar") or {}
            variants = avatar_obj.get("variants") or []
            locations = (variants[0].get("locations") or [{}]) if variants else [{}]

            return {
                "success": True,
                "response": [
                    {
                        "id": account["id"],
                        "username": account["username"],
                        "avatar_url": locations[0].get("location", ""),
                    }
                ],
            }
    except Exception as e:
        logger.warning(f"Network/DNS error retrieving account data: {e}")
        return None


async def get_stream_data(session, stream_url, logger):
    """Check whether the Fansly channel is live and return stream info."""
    config.reload_config()
    try:
        async with session.get(
            stream_url,
            headers=config.headers,
            timeout=aiohttp.ClientTimeout(total=20),
        ) as response:
            if response.status == 401:
                # Reload .env in case user renewed token while tracker was running
                config.reload_config(force=True)
                return {"success": False, "response": None, "token_expired": True}
            if response.status != 200:
                return {"success": False, "response": None}
            data = await response.json()

        if not data or not data.get("success") or not data.get("response"):
            return {"success": False, "response": None}

        stream_info = data["response"].get("stream")
        if not stream_info:
            return {"success": False, "response": None}

        last_fetched = stream_info.get("lastFetchedAt", 0) or 0
        current_time = int(datetime.now().timestamp() * 1000)
        access = stream_info.get("access")
        playback_url = stream_info.get("playbackUrl")
        stream_status = stream_info.get("status")

        # Require fresh heartbeat, access permission, valid playbackUrl, and active stream status (status != 1)
        if (
            current_time - last_fetched > 2 * 60 * 1000
            or not access
            or not playback_url
            or stream_status == 1
        ):
            return {"success": False, "response": None}

        return {
            "success": True,
            "response": {
                "id": data["response"]["id"],
                "accountId": data["response"]["accountId"],
                "playbackUrl": data["response"].get("playbackUrl"),
                "createdAt": data["response"].get("createdAt"),
                "stream": {
                    "id": stream_info.get("id"),
                    "title": stream_info.get("title"),
                    "status": stream_status,
                    "viewerCount": stream_info.get("viewerCount"),
                    "version": stream_info.get("version"),
                    "createdAt": stream_info.get("createdAt"),
                    "lastFetchedAt": last_fetched,
                    "startedAt": stream_info.get("startedAt"),
                    "access": access,
                    "playbackUrl": playback_url,
                },
            },
        }
    except Exception as e:
        logger.warning(f"Network/DNS error fetching stream data: {e}")
        return {"success": False, "response": None}


async def ffmpeg_sync(filename, data, user_data, shutdown, logger):
    """Capture live Fansly HLS stream to a .ts file with input-side reconnect flags."""
    username = user_data["response"][0]["username"]
    directory = os.path.join(CAPTURES_DIR, username)
    os.makedirs(directory, exist_ok=True)
    check_disk_space(directory, logger=logger)

    ts_filename = os.path.join(directory, f"{filename}.ts")
    stream_url = data["response"]["stream"].get("playbackUrl")
    if not stream_url:
        logger.warning(f"Missing playbackUrl for {username}; skipping capture cycle.")
        return None

    logger.info(f"[ffmpeg] Saving livestream to {ts_filename}")

    # Input reconnect options MUST appear BEFORE '-i' so FFmpeg applies them to the HTTP/HLS input.
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel", "warning",
        "-stats",
        "-reconnect", "1",
        "-reconnect_streamed", "1",
        "-reconnect_on_network_error", "1",
        "-reconnect_delay_max", "30",
        "-i", stream_url,
        "-c", "copy",
        "-movflags", "use_metadata_tags",
        "-map_metadata", "0",
        "-y",
        ts_filename,
    ]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        while proc.poll() is None:
            if shutdown.requested:
                logger.info("[ffmpeg] Stop requested. Flushing livestream cleanly...")
                try:
                    if proc.stdin:
                        proc.stdin.write(b"q\n")
                        proc.stdin.flush()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                break
            await asyncio.sleep(1.0)
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("[ffmpeg] Recording interrupted. Stopping capture...")
        shutdown.requested = True
        try:
            if proc.stdin:
                proc.stdin.write(b"q\n")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.terminate()

    logger.info(f"[ffmpeg] Done saving livestream to {os.path.basename(ts_filename)}")
    return ts_filename


async def start_recording(user_data, data, shutdown, logger):
    """Record a live session, convert to faststart MP4, and run optional post-processing."""
    username = user_data["response"][0]["username"]
    current_datetime = datetime.now().strftime("%Y%m%d_%H%M%S")
    stream_id = data["response"]["stream"].get("id") or int(datetime.now().timestamp())
    filename = f"{username}_{current_datetime}_v{stream_id}"

    ts_filename = None
    mp4_filename = None
    try:
        ts_filename = await ffmpeg_sync(filename, data, user_data, shutdown, logger)
    finally:
        if ts_filename and os.path.exists(ts_filename) and os.path.getsize(ts_filename) > 0:
            mp4_filename = await convert_ts_to_mp4(ts_filename, logger=logger)
            if mp4_filename:
                send_discord_info(
                    f"Converted {os.path.basename(ts_filename)} to {os.path.basename(mp4_filename)}",
                    logger=logger,
                )

    if not mp4_filename or not os.path.exists(mp4_filename):
        return

    contact_sheet_filename = None
    if getattr(config, "mt", False):
        contact_sheet_filename = await generate_contact_sheet(mp4_filename, "Fansly", logger=logger)

    if getattr(config, "upload", False):
        upload_recording(
            mp4_filename,
            contact_sheet_filename if getattr(config, "mt", False) else None,
            RCLONE_CONFIG,
            RCLONE_REMOTE_PATH,
            "Fansly",
            logger=logger,
        )

    if shutdown.requested:
        logger.info("Stopping recording cycle as requested.")
        return

    logger.info(f"Stream complete for {username}. Resuming online check.")
    await sleep_interruptible(getattr(config, "fansly_check_timeout", 130), shutdown)


async def run_monitor(username):
    """Main Fansly monitoring loop for a single streamer."""
    set_console_title(f"Fansly Tracker - {username}")
    logger = setup_logger(username, "fansly")
    shutdown = ShutdownController(logger=logger, username=username, platform="fansly")
    shutdown.install()

    lock = StreamerLock(username, "fansly")
    acquired, active_pid = lock.acquire()
    if not acquired:
        logger.warning(
            f"Another Fansly tracker for '{username}' is already running (PID {active_pid}). Exiting."
        )
        return

    account_url = f"https://apiv3.fansly.com/api/v1/account?usernames={username}&ngsw-bypass=true"

    try:
        connector = aiohttp.TCPConnector(limit=10, ttl_dns_cache=300)
        async with aiohttp.ClientSession(connector=connector) as session:
            user_data = None
            retry_delay = 5
            while user_data is None and not shutdown.requested:
                user_data = await get_account_data(session, account_url, logger)
                if not user_data:
                    logger.warning(
                        f"Could not retrieve account data for {username}, retrying in {retry_delay}s..."
                    )
                    await sleep_interruptible(retry_delay, shutdown)
                    retry_delay = min(retry_delay * 2, getattr(config, "fansly_check_timeout", 130))

            if not user_data or shutdown.requested:
                return

            resolved_name = user_data["response"][0]["username"]
            account_id = user_data["response"][0]["id"]
            avatar_url = user_data["response"][0].get("avatar_url", "")
            stream_url = f"https://apiv3.fansly.com/api/v1/streaming/channel/{account_id}?ngsw-bypass=true"
            logger.info(f"Starting online check for {resolved_name}")

            while not shutdown.requested:
                data = await get_stream_data(session, stream_url, logger)
                check_timeout = getattr(config, "fansly_check_timeout", 130)

                if (
                    data is not None
                    and data.get("success")
                    and data.get("response")
                    and data["response"].get("stream")
                    and data["response"]["stream"].get("access")
                    and data["response"]["stream"].get("playbackUrl")
                ):
                    stream_title = data["response"]["stream"].get("title") or f"{resolved_name} is Live!"
                    send_discord_live(
                        resolved_name,
                        "Fansly",
                        f"https://fansly.com/live/{resolved_name}",
                        stream_title,
                        avatar_url=avatar_url,
                        logger=logger,
                    )
                    logger.info(f"{resolved_name} Stream is ONLINE! Starting archiver...")
                    await start_recording(user_data, data, shutdown, logger)
                    if shutdown.requested:
                        logger.info(f"Stop requested during recording. Exiting monitor for {resolved_name}.")
                        break
                else:
                    token_note = " (token expired: HTTP 401)" if data and data.get("token_expired") else ""
                    logger.info(
                        f"{resolved_name} is offline{token_note}, checking again in {check_timeout}s"
                    )
                    await sleep_interruptible(check_timeout + random.uniform(0, 5), shutdown)

            logger.info(f"Monitor stopped cleanly for {resolved_name}.")
    finally:
        lock.release()


def main():
    if len(sys.argv) < 2:
        print("[Error] Usage: python fansly-recorder.py <username>")
        sys.exit(1)
    try:
        asyncio.run(run_monitor(sys.argv[1]))
    except (KeyboardInterrupt, SystemExit):
        print("\n[info] Exiting Fansly monitor cleanly.")


if __name__ == "__main__":
    main()
