import os
from collections import namedtuple
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")

Webhooks = namedtuple("Webhooks", ["enabled", "live_webhook", "info_webhook", "webhook_mention"])

_last_env_mtime = None

# Module-level settings populated by reload_config()
mt = False
upload = False
ffmpeg_convert = True
min_free_disk_gb = 2.0
webhooks = Webhooks(False, "", "", "")

fansly_token = ""
fansly_check_timeout = 130
headers = {}

joystick_check_timeout = 120
joystick_api_key = ""
joystick_cookie_str = ""
joystick_impersonate = "chrome120"
joystick_headers = {}


def _env_bool(key, default=False):
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in ("true", "1", "yes")


def _env_int(key, default):
    try:
        return int(os.getenv(key, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(key, default):
    try:
        return float(os.getenv(key, str(default)))
    except (TypeError, ValueError):
        return default


def reload_config(force=False):
    """Load or hot-reload settings from .env if the file changed (or force=True)."""
    global _last_env_mtime
    global mt, upload, ffmpeg_convert, min_free_disk_gb, webhooks
    global fansly_token, fansly_check_timeout, headers
    global joystick_check_timeout, joystick_api_key, joystick_cookie_str
    global joystick_impersonate, joystick_headers

    current_mtime = None
    if os.path.exists(ENV_PATH):
        try:
            current_mtime = os.path.getmtime(ENV_PATH)
        except OSError:
            current_mtime = None

    if not force and _last_env_mtime is not None and current_mtime == _last_env_mtime:
        return False

    load_dotenv(ENV_PATH, override=True)
    _last_env_mtime = current_mtime

    mt = _env_bool("ENABLE_CONTACT_SHEET", False)
    upload = _env_bool("ENABLE_RCLONE_UPLOAD", False)
    ffmpeg_convert = _env_bool("FFMPEG_CONVERT", True)
    min_free_disk_gb = _env_float("MIN_FREE_DISK_GB", 2.0)

    webhooks = Webhooks(
        enabled=_env_bool("DISCORD_WEBHOOKS_ENABLED", False),
        live_webhook=os.getenv("DISCORD_LIVE_WEBHOOK", "").strip(),
        info_webhook=os.getenv("DISCORD_INFO_WEBHOOK", "").strip(),
        webhook_mention=os.getenv("DISCORD_WEBHOOK_MENTION", "").strip(),
    )

    # --- Fansly Settings ---
    fansly_token = os.getenv("FANSLY_TOKEN", "").strip()
    fansly_check_timeout = _env_int("FANSLY_CHECK_TIMEOUT", 130)

    new_headers = {
        "authority": "apiv3.fansly.com",
        "accept": "application/json, text/plain, */*",
        "accept-language": "en;q=0.8,en-US;q=0.7",
        "origin": "https://fansly.com",
        "referer": "https://fansly.com/",
        "sec-ch-ua": '"Not.A/Brand";v="8", "Chromium";v="114", "Google Chrome";v="114"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"
        ),
    }
    if fansly_token and fansly_token not in ("your_auth_token_here", "your_fansly_auth_token_here"):
        new_headers["authorization"] = fansly_token

    headers.clear()
    headers.update(new_headers)

    # --- Joystick.tv Settings ---
    joystick_check_timeout = _env_int("JOYSTICK_CHECK_TIMEOUT", 120)
    joystick_api_key = os.getenv("JOYSTICK_API_KEY", "").strip()
    joystick_cookie_str = os.getenv("JOYSTICK_COOKIE_STR", "").strip()
    joystick_impersonate = os.getenv("JOYSTICK_IMPERSONATE", "chrome120").strip() or "chrome120"

    new_joystick_headers = {
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "accept-language": "es-ES,es;q=0.8,en-US;q=0.5,en;q=0.3",
        "referer": "https://joystick.tv/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0",
    }
    joystick_headers.clear()
    joystick_headers.update(new_joystick_headers)

    return True


# Initial load at import time
reload_config(force=True)
