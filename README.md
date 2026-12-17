# Stream Recorder (Fansly & Joystick.tv)

An automated live stream monitoring and recording suite for **Fansly** and **Joystick.tv**. Whenever a tracked streamer goes live, the recorder automatically captures the broadcast at maximum available quality, packages it into a clean `.mp4` video file with `+faststart` (`moov` atom at the beginning for instant playback), and optionally generates thumbnail contact sheets (`mt`), uploads VODs to cloud storage (`rclone`), and posts Discord webhook alerts.

Fully compatible with both **Windows** and **Linux/macOS**.

---

## Table of Contents

1. [Project Structure](#1-project-structure)
2. [Requirements & Installation](#2-requirements--installation)
   - [System Prerequisites](#system-prerequisites)
   - [Python Dependencies (`requirements.txt`)](#python-dependencies-requirementstxt)
   - [Windows Installation](#windows-installation)
   - [Linux Installation](#linux-installation)
   - [macOS Installation](#macos-installation)
   - [Verify Your Installation](#verify-your-installation)
3. [Configuring Authentication Tokens (Required)](#3-configuring-authentication-tokens-required)
   - [Step 1: Create Your `.env` File](#step-1-create-your-env-file)
   - [Step 2: Get Your Fansly Token (`FANSLY_TOKEN`)](#step-2-get-your-fansly-token-fansly_token)
   - [Step 3: Get Your Joystick.tv Credentials (`JOYSTICK_API_KEY` & `JOYSTICK_COOKIE_STR`)](#step-3-get-your-joysticktv-credentials-joystick_api_key--joystick_cookie_str)
   - [Step 4: Verify or Renew Credentials (`check-tokens.py`)](#step-4-verify-or-renew-credentials-check-tokenspy)
   - [Optional `.env` Settings & Hot-Reload](#optional-env-settings--hot-reload)
4. [Using the Multi-Streamer Launcher (`track.py` / `track.cmd`)](#4-using-the-multi-streamer-launcher-trackpy--trackcmd)
   - [Managing Your Streamer List (`captures/list`)](#managing-your-streamer-list-captureslist)
   - [Complete `track.py` Command Reference](#complete-trackpy-command-reference)
   - [How Independent Background Windows Work](#how-independent-background-windows-work)
   - [Recovering Interrupted Recordings](#recovering-interrupted-recordings)
   - [Running a Single Streamer Directly](#running-a-single-streamer-directly)
5. [Built-In Reliability Features & Logs](#5-built-in-reliability-features--logs)
6. [Compressing Recorded Videos with FFmpeg](#6-compressing-recorded-videos-with-ffmpeg)
7. [Disclaimer](#7-disclaimer)

---

## 1. Project Structure

| File | Purpose |
| :--- | :--- |
| `track.py` | Unified cross-platform CLI manager to start, inspect (`status`), stop, add streamers, and recover recordings for all streamers in `captures/list`. |
| `track.cmd` | Windows shortcut for `python track.py` (double-click or run `track` in CMD/PowerShell). |
| `fansly-recorder.py` | Fansly stream monitor & HLS recorder (with input-side FFmpeg reconnect flags and automatic `.ts` -> `.mp4` finalization). |
| `joystick-recorder.py` | Joystick.tv stream monitor & concurrent fMP4 video+audio recorder (with dynamic highest-quality track selection from `index.m3u8`). |
| `recorder_utils.py` | Shared core module: timestamped rotating logs, per-streamer PID locks, graceful `.stop` shutdown, async FFmpeg remux/mux, orphan recovery, disk space warnings, Discord webhooks, `mt`, and `rclone`. |
| `config.py` | Loads and hot-reloads `.env` settings automatically when `.env` changes. |
| `check-tokens.py` | Browser-independent token/cookie validator and CLI renewal tool. |
| `fansly.cmd` / `joystick.cmd` | Windows shortcuts for tracking a single streamer directly. |
| `start.sh` | Linux/macOS single-streamer launcher using `tmux` (or `nohup` fallback). |
| `captures/list` | Your private list of tracked streamers (create from `captures/list.example`; ignored by Git). |

---

## 2. Requirements & Installation

### System Prerequisites

Before running the recorder, install the following system tools and ensure they are on your system `PATH`:

1. **Python 3.10 or higher** — required to run all scripts ([python.org](https://www.python.org/downloads/)).
2. **FFmpeg** — required for live stream capture, reconnection, remuxing `.ts` -> `.mp4`, and muxing Joystick.tv video+audio tracks with `+faststart` ([ffmpeg.org](https://ffmpeg.org/download.html)).
3. **Git** *(optional)* — to clone and pull updates ([git-scm.com](https://git-scm.com/downloads)).
4. **rclone** *(optional)* — only required if you set `ENABLE_RCLONE_UPLOAD=true` in `.env` ([rclone.org](https://rclone.org/downloads/)).
5. **mt** *(optional)* — Thumbnail Contact Sheet Generator, only required if you set `ENABLE_CONTACT_SHEET=true` in `.env` ([github.com/mutschler/mt](https://github.com/mutschler/mt)).
6. **tmux** *(optional, Linux/macOS)* — only required if you want to use `./start.sh` with `tmux` sessions.

### Python Dependencies (`requirements.txt`)

Running `pip install -r requirements.txt` installs:

| Package | Used For |
| :--- | :--- |
| `aiohttp` | Persistent async HTTP client for Fansly API polling (and Joystick.tv fallback). |
| `curl-cffi` | Browser TLS/HTTP impersonation (`chrome120`, `safari15_5`, `firefox`) to bypass Cloudflare on Joystick.tv. |
| `requests` | Fast credential checks in `check-tokens.py`. |
| `python-dotenv` | Reading, hot-reloading, and updating `.env` credentials safely. |
| `discord-webhook` | Optional Discord live/upload notifications. |
| `python-rclone` | Optional automatic VOD uploads via `rclone`. |

---

### Windows Installation

1. **Install Python 3.12 and FFmpeg** via `winget` in PowerShell:
   ```powershell
   winget install Python.Python.3.12
   winget install Gyan.FFmpeg
   ```
   *(If installing Python manually from [python.org](https://www.python.org/downloads/), make sure to check **"Add python.exe to PATH"**.)*

2. **Restart PowerShell** so the updated `PATH` takes effect, then clone the repository:
   ```powershell
   git clone https://github.com/MrLobbaLobba/stream-recorder.git
   cd stream-recorder
   ```

3. *(Recommended)* **Create and activate a virtual environment** (or install directly with system Python):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   *(If PowerShell blocks script execution, run once: `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`)*

4. **Install Python dependencies:**
   ```powershell
   python -m pip install -r requirements.txt
   ```

---

### Linux Installation

1. **Install system packages:**
   - **Debian / Ubuntu / Mint / Pop!_OS:**
     ```bash
     sudo apt update && sudo apt install python3 python3-venv python3-pip ffmpeg git tmux -y
     ```
   - **Arch Linux:**
     ```bash
     sudo pacman -S python ffmpeg git tmux
     ```
   - **Fedora:**
     ```bash
     sudo dnf install python3 ffmpeg git tmux
     ```

2. **Clone the repository and set up the virtual environment:**
   ```bash
   git clone https://github.com/MrLobbaLobba/stream-recorder.git
   cd stream-recorder
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

---

### macOS Installation

```bash
# Install prerequisites via Homebrew (https://brew.sh)
brew install python ffmpeg git

# Clone and install Python dependencies
git clone https://github.com/MrLobbaLobba/stream-recorder.git
cd stream-recorder
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

### Verify Your Installation

Run these three commands to confirm Python, FFmpeg, and the Python packages are ready:

```bash
python --version
ffmpeg -version
python -c "import aiohttp, curl_cffi, dotenv, requests, discord_webhook; print('All dependencies OK')"
```

---

## 3. Configuring Authentication Tokens (Required)

Before you can monitor or record streams, you must configure your own **Fansly** and/or **Joystick.tv** credentials in a local `.env` file. This file is listed in `.gitignore` so your tokens are never committed to Git.

### Step 1: Create Your `.env` File

Copy the provided template in the project root:

- **Windows (PowerShell):**
  ```powershell
  Copy-Item .env.example .env
  ```
- **Linux / macOS:**
  ```bash
  cp .env.example .env
  ```

Open `.env` in any text editor. You only need to fill in credentials for the platform(s) you plan to record:

```dotenv
# Fansly Authentication
FANSLY_TOKEN="paste_your_fansly_token_here"

# Joystick.tv Authentication
JOYSTICK_API_KEY="paste_your_joystick_jwt_here"
JOYSTICK_COOKIE_STR="paste_your_joystick_cookie_header_here"
```

---

### Step 2: Get Your Fansly Token (`FANSLY_TOKEN`)

*(Works identically in Chrome, Edge, Brave, and Firefox on Windows, Linux, and macOS.)*

1. Open [https://fansly.com](https://fansly.com) in your browser and **log into your account**.
2. Open **Developer Tools** by pressing `F12` (or `Ctrl + Shift + I` / `Cmd + Option + I` on macOS).
3. Switch to the **Network** tab.
4. In the filter input, type `method:GET api` (or simply `api`).
5. Refresh the page (`F5`) and click on any request to `apiv3.fansly.com` (such as `me?ngsw-bypass=true` or `account?usernames=...`):

   ![Fansly Network Tab](assets/token-step-1.png)

6. In the right-hand pane, open the **Headers** tab, scroll to **Request Headers**, and locate `Authorization:` (or `authorization:`):

   ![Fansly Authorization Header](assets/token-step-2.png)

7. Copy the **entire token string** and paste it into `.env` as `FANSLY_TOKEN="..."`.

> **Alternative method (Local Storage):**
> In DevTools, go to **Application** (Chrome/Edge) or **Storage** (Firefox) -> **Local Storage** -> `https://fansly.com` -> click `session_active_session` and copy the `token` value.

---

### Step 3: Get Your Joystick.tv Credentials (`JOYSTICK_API_KEY` & `JOYSTICK_COOKIE_STR`)

Joystick.tv uses two values from your logged-in browser session:
- `JOYSTICK_API_KEY`: your JWT token used to authorize video/audio stream playback.
- `JOYSTICK_COOKIE_STR`: your browser cookie string (including `cf_clearance` and `user`) used to pass Cloudflare checks.

1. Open [https://joystick.tv](https://joystick.tv) in your browser and **log into your account**.
2. Open **Developer Tools** (`F12`).

#### A. Extracting `JOYSTICK_API_KEY` (JWT Token)
1. Go to the **Application** tab (Chrome/Edge/Brave) or **Storage** tab (Firefox).
2. Expand **Cookies** -> `https://joystick.tv`.
3. Click the cookie named **`user`**.
4. Its value is a URL-encoded JSON object. Inside it, locate `"token":"eyJ..."` (or `%22token%22%3A%22eyJ...%22`).
5. Copy the entire JWT string starting with `eyJ...` (up to, but not including, the closing quote) and paste it into `.env` as `JOYSTICK_API_KEY="..."`.

#### B. Extracting `JOYSTICK_COOKIE_STR` (Browser Cookie Header)
1. Switch to the **Network** tab in Developer Tools and refresh the page (`F5`).
2. Click the first document request (`joystick.tv` or any `joystick.tv/u/...` request).
3. Under **Request Headers**, find the header named **`cookie:`** (or **`Cookie:`**).
4. Right-click its value, choose **Copy value**, and paste the entire string (containing `cf_clearance=...; user=...`, etc.) into `.env` as `JOYSTICK_COOKIE_STR="..."`.

> **Public fallback:** If `JOYSTICK_COOKIE_STR` expires, the Joystick recorder automatically falls back to unauthenticated page fetching so online detection keeps working, logging `(cookie expired, public fallback active)` until you renew it.

---

### Step 4: Verify or Renew Credentials (`check-tokens.py`)

Verify all configured credentials without launching a browser (~1 second):

```bash
python check-tokens.py
```

Example healthy output:
```text
=================================================================
       CREDENTIAL DIAGNOSTICS (BROWSER-INDEPENDENT)
=================================================================
[✓] Fansly Token: Valid (Connected as @your_username, ID: ...)
[✓] Joystick Cookie (cf_clearance): Valid (HTTP 200 - Cloudflare clearance & site active)
[✓] Joystick Streaming Key: Valid JWT token (User: your_username, ID: ...), Issued: ...
=================================================================
```

Renew expired tokens directly into `.env` from the terminal:

```bash
# Interactive renewal menu (writes to .env and immediately re-validates):
python check-tokens.py --renew

# Or set individual credentials in one command:
python check-tokens.py --set-fansly "YOUR_NEW_FANSLY_TOKEN"
python check-tokens.py --set-joystick-key "eyJ..."
python check-tokens.py --set-joystick-cookie "cf_clearance=...; user=..."
```

---

### Optional `.env` Settings & Hot-Reload

You can customize these optional variables in `.env`:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `FANSLY_CHECK_TIMEOUT` | `130` | Seconds between Fansly online checks (plus 0–5s random jitter to prevent HTTP 429 rate limits). |
| `JOYSTICK_CHECK_TIMEOUT` | `120` | Seconds between Joystick.tv online checks. |
| `MIN_FREE_DISK_GB` | `2.0` | Logs a warning before recording if free disk space falls below this threshold (in GB). |
| `FFMPEG_CONVERT` | `true` | Delete raw `.ts` file after successful `.mp4` conversion (`true`/`false`). |
| `ENABLE_CONTACT_SHEET` | `false` | Generate a `.jpg` thumbnail contact sheet with `mt` after recording. |
| `ENABLE_RCLONE_UPLOAD` | `false` | Automatically move finished recordings to cloud storage via `rclone`. |
| `DISCORD_WEBHOOKS_ENABLED` | `false` | Send Discord notifications when streamers go live or uploads finish. |
| `DISCORD_LIVE_WEBHOOK` | *(empty)* | Discord webhook URL for live announcements. |
| `DISCORD_INFO_WEBHOOK` | *(empty)* | Discord webhook URL for conversion/upload notices. |
| `DISCORD_WEBHOOK_MENTION` | *(empty)* | Optional role/user mention (e.g. `<@!123456789>`). |

> **Automatic Hot-Reload:** Running trackers watch `.env` modification times and force-reload on HTTP `401`/`403` errors. If you renew a token via `check-tokens.py` or edit `.env`, active trackers pick up the new credentials automatically without restarting.

---

## 4. Using the Multi-Streamer Launcher (`track.py` / `track.cmd`)

The unified manager [`track.py`](track.py) reads all streamers from `captures/list` and launches each one in its **own independent background process/window**.

### Managing Your Streamer List (`captures/list`)

1. Create `captures/list` from the example template (or let `track.py add` create it for you):
   ```powershell
   # Windows
   Copy-Item captures\list.example captures\list
   ```
   ```bash
   # Linux / macOS
   cp captures/list.example captures/list
   ```

2. Add streamers via CLI (by full profile URL or by `username platform`):
   ```bash
   python track.py add https://joystick.tv/u/streamer_one
   python track.py add https://fansly.com/streamer_two/
   python track.py add streamer_three fansly
   ```

3. Or edit `captures/list` manually — blank lines and `#` comments are ignored, and all of these formats work:
   ```text
   # Joystick.tv streamers
   streamer_one joystick
   https://joystick.tv/u/streamer_two

   # Fansly streamers
   streamer_three fansly
   https://fansly.com/streamer_four/
   sh start.sh streamer_five fansly
   ```

---

### Complete `track.py` Command Reference

*(On Windows, you can replace `python track.py` with `track` using the included `track.cmd` shortcut.)*

| Command | Description |
| :--- | :--- |
| `python track.py start` *(or just `python track.py` / `track`)* | Starts all streamers from `captures/list` in **independent minimized console windows** (Windows) or detached background processes (Linux/macOS). Staggers startup by 1.5s to prevent HTTP 429 rate limits and skips any streamer already running. |
| `python track.py start --hidden` | *(Windows)* Launches all trackers completely **headless** (zero taskbar console windows). View live output in `logs/<username>_<platform>.log` or via `track.py status`. |
| `python track.py start --watch` | Launches all trackers and keeps the launcher process attached until `Ctrl+C` or all trackers stop (useful inside supervisors/IDEs). |
| `python track.py status` | Prints a live table showing every streamer, platform, state (`TRACKING`, `RECORDING`, or `STOPPED`), active PID, and latest timestamped log entry. |
| `python track.py stop` | **Gracefully stops all active trackers** using per-streamer `.stop` flags so FFmpeg cleanly flushes and writes the MP4 `moov` atom (`+faststart`) before exiting. |
| `python track.py stop <username>` | Gracefully stops only the specified streamer without affecting others. |
| `python track.py stop --force` | Waits 15s for graceful shutdown, then force-kills any remaining tracker processes. |
| `python track.py add <url_or_user> [fansly\|joystick]` | Appends a new streamer to `captures/list` (prevents duplicates). |
| `python track.py recover` | Scans `captures/` for unfinished `.ts` or `._vtmp.mp4` / `._atmp.mp4` files from interrupted runs and remuxes them into playable `.mp4` files. |
| `python track.py --list <path> <command>` | Use an alternate streamer list file instead of `captures/list`. |

Example `python track.py status` output:
```text
STREAMER           PLATFORM   STATE        PID      LAST ACTIVITY
--------------------------------------------------------------------------------------------
streamer_one       joystick   RECORDING    3716     [2026-12-16 21:55:12] [INFO] [recorder] Progress: 412 video, 412 audio...
streamer_two       fansly     TRACKING     26480    [2026-12-16 21:54:37] [INFO] streamer_two is offline, checking again in 130s
```

---

### How Independent Background Windows Work

- **Windows (default `track` / `python track.py start`):** Each streamer opens in its own **minimized independent console window** (`SW_SHOWMINNOACTIVE`, titled `Fansly Tracker - <username>` or `Joystick.tv Tracker - <username>`). They do **not** steal focus, survive closing your PowerShell/CMD window or IDE, and can be clicked in the taskbar at any time to view live progress.
- **Windows (`--hidden`):** Runs completely invisibly (`CREATE_NO_WINDOW`) in the background with all output saved to `logs/`.
- **Linux / macOS:** Launches each tracker in a new detached session (`start_new_session=True`) with logs written to `logs/`.
- **Duplicate protection:** Each running tracker acquires a PID lockfile (`captures/<username>/.<platform>.lock`). Running `track.py start` again safely skips already-running streamers and only launches new ones.

---

### Recovering Interrupted Recordings

If your computer reboots or loses power mid-recording, temporary `.ts` files (Fansly) or fragmented `._vtmp.mp4` / `._atmp.mp4` tracks (Joystick.tv) remain safely on disk. Run:

```bash
python track.py recover
```

It skips any streamer currently being tracked and converts every orphaned capture into a clean, playable `.mp4` with `+faststart`.

---

### Running a Single Streamer Directly

If you prefer running a single tracker in the foreground:

```bash
# Direct Python execution
python joystick-recorder.py <username>
python fansly-recorder.py <username>

# Windows shortcuts
joystick <username>
fansly <username>

# Linux tmux / nohup launcher
./start.sh <username> joystick
./start.sh <username> fansly
```

---

## 5. Built-In Reliability Features & Logs

- **Timestamped rotating logs (`logs/`):** Every tracker writes timestamped logs (`[YYYY-MM-DD HH:MM:SS] [INFO] ...`) to `logs/<username>_<platform>.log` (auto-rotated at 5 MB, keeping 2 backups).
- **Fansly stream resilience:**
  - FFmpeg input reconnection flags (`-reconnect 1 -reconnect_streamed 1 -reconnect_on_network_error 1 -reconnect_delay_max 30`) are placed before `-i` so temporary network drops reconnect automatically.
  - Uses a single persistent `aiohttp.ClientSession` per tracker with randomized polling jitter to prevent DNS leaks and HTTP 429 bursts.
  - Validates `playbackUrl` and active stream status before launching FFmpeg so pre-live/lobby metadata updates never crash the monitor.
- **Joystick.tv stream resilience:**
  - Dynamically parses the master HLS playlist (`index.m3u8`) to capture the highest-bandwidth video track and matching audio track.
  - Downloads video and audio fMP4 segments concurrently (`asyncio.gather`) using fragmented MP4 (`frag_keyframe+empty_moov+default_base_moof`) and bounded segment tracking (`BoundedSeenSet`) for flat memory usage during multi-hour streams.
  - Detects broken FFmpeg pipes immediately and always finalizes captured data into a synchronized `+faststart` `.mp4`.
- **Recordings location:**
  ```text
  captures/
  ├── list                                              # Your private streamer list (gitignored)
  └── <username>/
      └── <username>_YYYYMMDD_HHMMSS_v<stream_id>.mp4   # Finalized MP4 (+faststart)
  ```

---

## 6. Compressing Recorded Videos with FFmpeg

Live streams recorded at source quality (1080p60) can take **1.5 GB to 4.0 GB per hour**. You can compress finished recordings afterwards using FFmpeg:

#### High-Efficiency H.264 (Universal Compatibility)
```bash
ffmpeg -i input.mp4 -c:v libx264 -crf 23 -preset medium -c:a aac -b:a 128k -movflags +faststart output_compressed.mp4
```

#### Maximum Space Saving with H.265 / HEVC (~40–50% Smaller)
```bash
ffmpeg -i input.mp4 -c:v libx265 -crf 26 -preset medium -c:a aac -b:a 128k -tag:v hvc1 -movflags +faststart output_hevc.mp4
```

#### NVIDIA GPU Hardware Acceleration (NVENC)
```bash
ffmpeg -i input.mp4 -c:v h264_nvenc -cq 24 -preset p4 -c:a aac -b:a 128k -movflags +faststart output_nvenc.mp4
```

---

## 7. Disclaimer

- Fansly is operated by Select Media LLC.
- This repository is an independent open-source utility and is not affiliated with, sponsored by, or endorsed by Select Media LLC, Fansly, or Joystick.tv.
- Users are solely responsible for adhering to each platform's Terms of Service and respecting creators' rights.
