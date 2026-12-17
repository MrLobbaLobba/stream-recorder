# Stream Recorder (Fansly & Joystick.tv)

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue?logo=python&logoColor=white)
![FFmpeg Required](https://img.shields.io/badge/FFmpeg-Required-green?logo=ffmpeg&logoColor=white)
![Platforms](https://img.shields.io/badge/OS-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)
![Sites](https://img.shields.io/badge/Sites-Fansly%20%7C%20Joystick.tv-purple)

An automated live stream monitoring and recording suite for **Fansly** and **Joystick.tv**. Whenever a tracked streamer goes live, the recorder captures the broadcast at maximum available quality, finalizes it into a playable `.mp4` with `+faststart` (`moov` atom at the beginning), and optionally generates thumbnail contact sheets (`mt`), uploads VODs (`rclone`), and sends Discord alerts.

---

## Quick Start (60 Seconds)

```bash
# 1. Clone and install Python dependencies (requires Python 3.10+ and FFmpeg in PATH)
git clone https://github.com/MrLobbaLobba/stream-recorder.git
cd stream-recorder
python -m pip install -r requirements.txt

# 2. Create .env from template and paste your Fansly / Joystick.tv tokens
cp .env.example .env          # Windows PowerShell: Copy-Item .env.example .env

# 3. Verify your tokens before recording
python check-tokens.py

# 4. Add streamers to captures/list
python track.py add https://joystick.tv/u/streamer_one
python track.py add https://fansly.com/streamer_two/

# 5. Launch all trackers in independent background windows/processes
python track.py start         # Windows shortcut: track
python track.py status        # Inspect live tracking & recording status
```

> [!NOTE]
> **Python command convention:** Throughout this guide, `python` is used (standard on Windows and inside any activated `.venv`). On Linux or macOS without an active virtual environment, replace `python` with `python3`.

---

## Table of Contents

1. [How It Works & Project Structure](#1-how-it-works--project-structure)
2. [Requirements & Installation](#2-requirements--installation)
3. [Configuring Authentication Tokens (Required)](#3-configuring-authentication-tokens-required)
   - [Step 1: Create Your `.env` File](#step-1-create-your-env-file)
   - [Step 2: Fansly Token (`FANSLY_TOKEN`)](#step-2-fansly-token-fansly_token)
   - [Step 3: Joystick.tv Credentials (`JOYSTICK_API_KEY` & `JOYSTICK_COOKIE_STR`)](#step-3-joysticktv-credentials-joystick_api_key--joystick_cookie_str)
   - [Step 4: Verify or Renew Tokens (`check-tokens.py`)](#step-4-verify-or-renew-tokens-check-tokenspy)
   - [Optional `.env` Settings, Discord Webhooks & Hot-Reload](#optional-env-settings-discord-webhooks--hot-reload)
4. [Using the Multi-Streamer Launcher (`track.py` / `track.cmd`)](#4-using-the-multi-streamer-launcher-trackpy--trackcmd)
5. [Reliability Features, Storage & Logs](#5-reliability-features-storage--logs)
6. [Running 24/7 (Auto-Start on Boot)](#6-running-247-auto-start-on-boot)
7. [Compressing Recorded Videos with FFmpeg](#7-compressing-recorded-videos-with-ffmpeg)
8. [Troubleshooting & FAQ](#8-troubleshooting--faq)
9. [Disclaimer](#9-disclaimer)

---

## 1. How It Works & Project Structure

```mermaid
flowchart LR
    List["captures/list"] --> Track["track.py / track.cmd"]
    Env[".env (hot-reloaded)"] --> Fan["fansly-recorder.py"]
    Env --> Joy["joystick-recorder.py"]
    Track -->|"Independent window / detached process"| Fan
    Track -->|"Independent window / detached process"| Joy
    Fan -->|"FFmpeg HLS -> +faststart MP4"| Out["captures/&lt;user&gt;/*.mp4"]
    Joy -->|"Concurrent fMP4 -> +faststart MP4"| Out
    Fan --> Logs["logs/&lt;user&gt;_fansly.log"]
    Joy --> Logs2["logs/&lt;user&gt;_joystick.log"]
```

| File | Role |
| :--- | :--- |
| `track.py` | Unified cross-platform CLI manager (`start`, `status`, `stop`, `add`, `recover`) for all streamers in `captures/list`. |
| `track.cmd` | Windows shortcut for `python track.py` (double-click or run `track` in CMD/PowerShell). |
| `fansly-recorder.py` | Fansly monitor & HLS recorder with input-side FFmpeg reconnect flags and automatic `.ts` -> `.mp4` conversion. |
| `joystick-recorder.py` | Joystick.tv monitor & concurrent video+audio fMP4 recorder with dynamic best-quality selection from `index.m3u8`. |
| `recorder_utils.py` | Shared module: rotating timestamped logs, PID lockfiles, graceful `.stop` shutdown, async FFmpeg muxing, orphan recovery, disk-space warnings, webhooks, `mt`, and `rclone`. |
| `config.py` | Loads and automatically hot-reloads `.env` whenever the file changes. |
| `check-tokens.py` | Browser-independent credential validator and interactive CLI renewal utility. |
| `fansly.cmd` / `joystick.cmd` | Windows shortcuts for running a single streamer directly in the foreground. |
| `start.sh` | Linux/macOS single-streamer launcher using `tmux` (or `nohup` fallback). |
| `captures/list` | Your private streamer list (create from `captures/list.example`; ignored by Git). |

---

## 2. Requirements & Installation

### System Prerequisites

| Dependency | Required? | Purpose |
| :--- | :---: | :--- |
| **Python 3.10+** | Required | Runs all scripts (must be on system `PATH`). |
| **FFmpeg** | Required | Live capture, reconnection, `.ts` -> `.mp4` remux, and Joystick.tv video+audio muxing. |
| **Git** | Optional | Cloning and updating the repository. |
| **tmux** *(Linux/macOS)* | Optional | Only needed if using `./start.sh` with `tmux` sessions. |
| **rclone** | Optional | Only needed when `ENABLE_RCLONE_UPLOAD=true`. |
| **mt** | Optional | Only needed when `ENABLE_CONTACT_SHEET=true` ([github.com/mutschler/mt](https://github.com/mutschler/mt)). |

### Python Packages (`requirements.txt`)

| Package | Purpose |
| :--- | :--- |
| `aiohttp` | Persistent async HTTP client for Fansly API polling (and Joystick.tv fallback). |
| `curl-cffi` | Browser TLS/HTTP impersonation (`chrome120`, `safari15_5`, `firefox`) for Joystick.tv Cloudflare handling. |
| `requests` | Fast token validation in `check-tokens.py`. |
| `python-dotenv` | Safe reading, hot-reloading, and updating of `.env`. |
| `discord-webhook` | Optional Discord live and upload notifications. |
| `python-rclone` | Optional cloud uploads via `rclone`. |

### Platform Setup Guides

<details open>
<summary><strong>Windows (PowerShell)</strong></summary>

1. Install Python 3.12 and FFmpeg:
   ```powershell
   winget install Python.Python.3.12
   winget install Gyan.FFmpeg
   ```
   *(If installing Python manually from [python.org](https://www.python.org/downloads/), check **"Add python.exe to PATH"**.)*

2. Open a **new** PowerShell window (to refresh `PATH`), clone the repo, and install Python packages:
   ```powershell
   git clone https://github.com/MrLobbaLobba/stream-recorder.git
   cd stream-recorder

   # Optional: create & activate a virtual environment
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1

   python -m pip install -r requirements.txt
   ```
   *(If PowerShell blocks `.ps1` activation, run once: `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`.)*

</details>

<details>
<summary><strong>Linux (Debian / Ubuntu / Arch / Fedora)</strong></summary>

1. Install system packages:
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

2. Clone the repo, create a virtual environment, and install dependencies:
   ```bash
   git clone https://github.com/MrLobbaLobba/stream-recorder.git
   cd stream-recorder
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

</details>

<details>
<summary><strong>macOS (Homebrew)</strong></summary>

```bash
brew install python ffmpeg git
git clone https://github.com/MrLobbaLobba/stream-recorder.git
cd stream-recorder
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

</details>

### Verify Your Installation

```bash
python --version
ffmpeg -version
python -c "import aiohttp, curl_cffi, dotenv, requests, discord_webhook; print('All dependencies OK')"
```

---

## 3. Configuring Authentication Tokens (Required)

> [!CAUTION]
> **Keep your tokens private.** Your `.env` file contains active session credentials. Never share it or commit it to Git (`.env` is already listed in `.gitignore`).

### Step 1: Create Your `.env` File

```powershell
# Windows (PowerShell)
Copy-Item .env.example .env
```
```bash
# Linux / macOS
cp .env.example .env
```

Open `.env` and fill in the credentials for the platform(s) you plan to monitor:

```dotenv
# Fansly Authentication
FANSLY_TOKEN="paste_your_fansly_token_here"

# Joystick.tv Authentication
JOYSTICK_API_KEY="paste_your_joystick_jwt_here"
JOYSTICK_COOKIE_STR="paste_your_joystick_cookie_header_here"
```

---

### Step 2: Fansly Token (`FANSLY_TOKEN`)

*(Works identically in Chrome, Edge, Brave, and Firefox on any OS.)*

1. Open [https://fansly.com](https://fansly.com) and **log into your account**.
2. Open **Developer Tools** (`F12`, or `Ctrl + Shift + I` / `Cmd + Option + I`).
3. Open the **Network** tab, filter by `method:GET api` (or `api`), and refresh the page (`F5`).
4. Click any request to `apiv3.fansly.com` (for example `me?ngsw-bypass=true`):

   ![Fansly Network Tab](assets/token-step-1.png)

5. In the right-hand pane, open **Headers** -> **Request Headers** -> locate `Authorization:`:

   ![Fansly Authorization Header](assets/token-step-2.png)

6. Copy the **entire token string** and paste it into `.env` as `FANSLY_TOKEN="..."`.

> [!TIP]
> **Alternative (Local Storage):** In DevTools, go to **Application** (Chrome/Edge) or **Storage** (Firefox) -> **Local Storage** -> `https://fansly.com` -> `session_active_session` and copy the `token` field.

---

### Step 3: Joystick.tv Credentials (`JOYSTICK_API_KEY` & `JOYSTICK_COOKIE_STR`)

Joystick.tv requires two values from your logged-in browser session:
- **`JOYSTICK_API_KEY`**: Your JWT token (starts with `eyJ...`), used to authorize video/audio stream playback.
- **`JOYSTICK_COOKIE_STR`**: Your full browser `Cookie` header (including `cf_clearance` and `user`), used to pass Cloudflare checks.

1. Open [https://joystick.tv](https://joystick.tv) and **log into your account**.
2. Open **Developer Tools** (`F12`).

#### A. Extracting `JOYSTICK_API_KEY`
1. Go to **Application** (Chrome/Edge/Brave) or **Storage** (Firefox) -> **Cookies** -> `https://joystick.tv`.
2. Click the cookie named **`user`**.
3. Its value is URL-encoded JSON that looks like this:
   ```text
   %7B%22token%22%3A%22eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJuYmYiOi...signature...%22%2C%22tokenCount%22%3A0...
                       ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
                       Copy ONLY this JWT part (from eyJ up to, NOT including, %22)
   ```
4. Paste that JWT string into `.env` as `JOYSTICK_API_KEY="eyJ..."`.

#### B. Extracting `JOYSTICK_COOKIE_STR`
1. Open the **Network** tab in DevTools and refresh the page (`F5`).
2. Click the first document request (`joystick.tv` or `joystick.tv/u/...`).
3. Under **Request Headers**, locate **`cookie:`** (or **`Cookie:`**).
4. Right-click its value -> **Copy value**, and paste the full string into `.env` as `JOYSTICK_COOKIE_STR="..."`.

> [!NOTE]
> If `JOYSTICK_COOKIE_STR` expires, the Joystick recorder automatically falls back to public page fetching so online detection keeps working, logging `(cookie expired, public fallback active)` until you renew the cookie.

---

### Step 4: Verify or Renew Tokens (`check-tokens.py`)

Test all configured credentials in ~1 second (no browser required):

```bash
python check-tokens.py
```

Expected output when valid:
```text
=================================================================
       CREDENTIAL DIAGNOSTICS (BROWSER-INDEPENDENT)
=================================================================
[✓] Fansly Token: Valid (Connected as @your_username, ID: ...)
[✓] Joystick Cookie (cf_clearance): Valid (HTTP 200 - Cloudflare clearance & site active)
[✓] Joystick Streaming Key: Valid JWT token (User: your_username, ID: ...), Issued: ...
=================================================================
```

Update expired credentials directly into `.env` without editing files manually:

```bash
# Interactive renewal menu (writes .env and re-validates immediately):
python check-tokens.py --renew

# Or update a single credential in one command:
python check-tokens.py --set-fansly "YOUR_NEW_FANSLY_TOKEN"
python check-tokens.py --set-joystick-key "eyJ..."
python check-tokens.py --set-joystick-cookie "cf_clearance=...; user=..."
```

---

### Optional `.env` Settings, Discord Webhooks & Hot-Reload

| Variable | Default | Description |
| :--- | :---: | :--- |
| `FANSLY_CHECK_TIMEOUT` | `130` | Seconds between Fansly online checks (plus 0–5s random jitter to avoid HTTP 429 bursts). |
| `JOYSTICK_CHECK_TIMEOUT` | `120` | Seconds between Joystick.tv online checks. |
| `MIN_FREE_DISK_GB` | `2.0` | Logs a warning before recording if free disk space is below this threshold (GB). |
| `FFMPEG_CONVERT` | `true` | Remove source `.ts` file after successful `.mp4` conversion (`true`/`false`). |
| `ENABLE_CONTACT_SHEET` | `false` | Generate a `.jpg` thumbnail contact sheet with `mt` after recording. |
| `ENABLE_RCLONE_UPLOAD` | `false` | Upload finished recordings via `rclone` (configure `rcloneConfig` and `rcloneRemotePath` in `config.py`). |
| `DISCORD_WEBHOOKS_ENABLED` | `false` | Enable Discord notifications (`true`/`false`). |
| `DISCORD_LIVE_WEBHOOK` | *(empty)* | Discord webhook URL for live stream alerts. |
| `DISCORD_INFO_WEBHOOK` | *(empty)* | Discord webhook URL for conversion/upload notices. |
| `DISCORD_WEBHOOK_MENTION` | *(empty)* | Optional user/role mention (e.g. `<@!123456789>`). |

**Enabling Discord alerts (3 steps):**
1. In Discord, open **Channel Settings -> Integrations -> Webhooks -> New Webhook** and copy the Webhook URL.
2. Add `DISCORD_WEBHOOKS_ENABLED=true` and `DISCORD_LIVE_WEBHOOK="https://discord.com/api/webhooks/..."` to `.env`.
3. *(Optional)* Set `DISCORD_INFO_WEBHOOK` and `DISCORD_WEBHOOK_MENTION`.

> [!TIP]
> **Automatic Hot-Reload:** Running trackers automatically detect `.env` changes (and force-reload on HTTP `401`/`403`). You can renew tokens with `python check-tokens.py --renew` without stopping active trackers.

---

## 4. Using the Multi-Streamer Launcher (`track.py` / `track.cmd`)

[`track.py`](track.py) reads every streamer from `captures/list` and launches each one in its **own independent background window/process**, completely decoupled from your terminal or IDE.

### Managing `captures/list`

Add streamers via CLI (by profile URL or `username platform`):

```bash
python track.py add https://joystick.tv/u/streamer_one
python track.py add https://fansly.com/streamer_two/
python track.py add streamer_three fansly
```

Or edit `captures/list` directly (blank lines and `#` comments are ignored):

```text
# Joystick.tv streamers
streamer_one joystick
https://joystick.tv/u/streamer_two

# Fansly streamers
streamer_three fansly
https://fansly.com/streamer_four/
sh start.sh streamer_five fansly
```

### Command Reference

*(On Windows, you can use `track` instead of `python track.py` via `track.cmd`.)*

| Command | Behavior |
| :--- | :--- |
| `python track.py start` *(or `python track.py` / `track`)* | Starts all streamers in **independent minimized console windows** (Windows, `SW_SHOWMINNOACTIVE`, without stealing focus) or detached background processes (Linux/macOS). Staggers launches by 1.5s to avoid HTTP 429 rate limits and skips already-running streamers. |
| `python track.py start --hidden` | *(Windows)* Launches all trackers completely **headless** (no taskbar windows). Inspect via `python track.py status` or `logs/`. |
| `python track.py start --watch` | Launches all trackers and keeps the launcher process attached until `Ctrl+C` or all trackers stop (useful inside supervisors/IDEs). |
| `python track.py status` | Displays a live status table: streamer, platform, state (`TRACKING`, `RECORDING`, `STOPPED`), PID, and latest timestamped log entry. |
| `python track.py stop` | **Gracefully stops all active trackers** via `.stop` flags so FFmpeg flushes cleanly and writes the `.mp4` `moov` atom (`+faststart`) before exiting. |
| `python track.py stop <username>` | Gracefully stops only `<username>`. |
| `python track.py stop --force` | Waits 15s for graceful shutdown, then force-kills any remaining tracker processes. |
| `python track.py add <url_or_user> [fansly\|joystick]` | Appends a streamer to `captures/list` (prevents duplicates). |
| `python track.py recover` | Converts orphaned `.ts` or `._vtmp.mp4` / `._atmp.mp4` files from interrupted runs into playable `.mp4` files (skips active streamers). |
| `python track.py --list <path> <command>` | Use a custom streamer list file instead of `captures/list`. |

Example `python track.py status` output:
```text
STREAMER           PLATFORM   STATE        PID      LAST ACTIVITY
--------------------------------------------------------------------------------------------
streamer_one       joystick   RECORDING    3716     [2026-12-16 21:55:12] [INFO] [recorder] Progress: 412 video, 412 audio...
streamer_two       fansly     TRACKING     26480    [2026-12-16 21:54:37] [INFO] streamer_two is offline, checking again in 130s
```

### Single-Streamer Execution (Optional)

```bash
# Direct foreground execution
python joystick-recorder.py <username>
python fansly-recorder.py <username>

# Windows shortcuts
joystick <username>
fansly <username>

# Linux / macOS tmux (or nohup fallback)
./start.sh <username> joystick
./start.sh <username> fansly
```

---

## 5. Reliability Features, Storage & Logs

- **Duplicate protection:** Each running tracker holds a PID lockfile (`captures/<username>/.<platform>.lock`) so running `track.py start` again never starts duplicate recorders for the same streamer.
- **Timestamped rotating logs:** Every tracker writes to `logs/<username>_<platform>.log` (rotated at 5 MB, 2 backups kept).
- **Fansly resilience:** Places FFmpeg reconnect options (`-reconnect 1 -reconnect_streamed 1 -reconnect_on_network_error 1 -reconnect_delay_max 30`) before `-i`, reuses a single `aiohttp.ClientSession`, adds randomized polling jitter, and validates `playbackUrl` + active stream status before recording.
- **Joystick.tv resilience:** Dynamically selects the highest-bandwidth video track and matching audio track from `index.m3u8`, downloads video and audio segments concurrently into fragmented MP4 pipes (`frag_keyframe+empty_moov+default_base_moof`), bounds segment history in memory (`BoundedSeenSet`), detects broken pipes immediately, and always finalizes into a synchronized `+faststart` `.mp4`.
- **Storage layout:**
  ```text
  captures/
  ├── list                                              # Private streamer list (gitignored)
  └── <username>/
      └── <username>_YYYYMMDD_HHMMSS_v<stream_id>.mp4   # Finalized MP4 (+faststart)
  logs/
  └── <username>_<platform>.log                         # Timestamped rotating logs
  ```

---

## 6. Running 24/7 (Auto-Start on Boot)

<details>
<summary><strong>Windows Task Scheduler (Auto-Start Headless on Login)</strong></summary>

1. Open **Task Scheduler** -> **Create Basic Task** -> name it `Stream Recorder`.
2. Trigger: **When I log on**.
3. Action: **Start a program**:
   - **Program/script:** `python` (or full path to `.venv\Scripts\python.exe`)
   - **Add arguments:** `track.py start --hidden`
   - **Start in:** `C:\path\to\stream-recorder`
4. Finish — all streamers in `captures/list` will start silently whenever Windows boots.

</details>

<details>
<summary><strong>Linux Server (cron @reboot)</strong></summary>

Run `crontab -e` and add:
```cron
@reboot cd /path/to/stream-recorder && /path/to/stream-recorder/.venv/bin/python track.py start
```

</details>

---

## 7. Compressing Recorded Videos with FFmpeg

Live streams recorded at source quality (1080p60) take roughly **1.5 GB to 4.0 GB per hour**. You can compress finished `.mp4` files afterwards:

- **H.264 (Best Compatibility):**
  ```bash
  ffmpeg -i input.mp4 -c:v libx264 -crf 23 -preset medium -c:a aac -b:a 128k -movflags +faststart output_compressed.mp4
  ```
- **H.265 / HEVC (~40–50% Smaller):**
  ```bash
  ffmpeg -i input.mp4 -c:v libx265 -crf 26 -preset medium -c:a aac -b:a 128k -tag:v hvc1 -movflags +faststart output_hevc.mp4
  ```
- **NVIDIA GPU (NVENC Fast Encoding):**
  ```bash
  ffmpeg -i input.mp4 -c:v h264_nvenc -cq 24 -preset p4 -c:a aac -b:a 128k -movflags +faststart output_nvenc.mp4
  ```

<details>
<summary><strong>Batch Compression Scripts (Windows PowerShell & Linux Bash)</strong></summary>

**Windows PowerShell:**
```powershell
Get-ChildItem -Path "captures\*\*.mp4" -Exclude "*tmp.mp4","*_compressed.mp4" | ForEach-Object {
    $output = $_.FullName.Replace(".mp4", "_compressed.mp4")
    ffmpeg -i $_.FullName -c:v libx264 -crf 23 -preset fast -c:a aac -b:a 128k -movflags +faststart $output
    if ($LASTEXITCODE -eq 0) { Remove-Item $_.FullName }
}
```

**Linux / macOS Bash:**
```bash
for file in captures/*/*.mp4; do
  case "$file" in *tmp.mp4|*_compressed.mp4) continue ;; esac
  output="${file%.mp4}_compressed.mp4"
  ffmpeg -i "$file" -c:v libx264 -crf 23 -preset fast -c:a aac -b:a 128k -movflags +faststart "$output" && rm "$file"
done
```

</details>

---

## 8. Troubleshooting & FAQ

| Symptom / Log Message | Cause & Fix |
| :--- | :--- |
| **`token expired: HTTP 401`** *(Fansly)* | Your `FANSLY_TOKEN` expired or was invalidated. Run `python check-tokens.py --renew` (active trackers will hot-reload automatically). |
| **`HTTP 429` retrieving account data** *(Fansly)* | Too many requests fired simultaneously. Use `python track.py start` (staggers startup automatically) or increase `FANSLY_CHECK_TIMEOUT` in `.env`. |
| **`cookie expired, public fallback active`** *(Joystick.tv)* | `JOYSTICK_COOKIE_STR` (`cf_clearance`) expired. Online checks continue via public fallback; renew the cookie with `python check-tokens.py --renew` when convenient. |
| **`HTTP 403 Forbidden` when live** *(Joystick.tv)* | `JOYSTICK_API_KEY` expired or lacks stream permission (e.g. subscriber-only stream). Renew the JWT token in `.env` via `python check-tokens.py --renew`. |
| **`'python'` or `'ffmpeg'` is not recognized** *(Windows)* | Install via `winget` and open a **new** PowerShell window so the updated `PATH` loads. |
| **Unfinished `.ts` or `._vtmp.mp4` files left behind** | A reboot or crash interrupted FFmpeg mid-stream. Run `python track.py recover` to finalize them into playable `.mp4` files. |
| **A streamer is live, but Fansly stays offline** | Ensure your logged-in Fansly account has access/subscription permissions to view that creator's stream (`access: true`). |

---

## 9. Disclaimer

- Fansly is operated by Select Media LLC.
- This repository is an independent open-source utility and is not affiliated with, sponsored by, or endorsed by Select Media LLC, Fansly, or Joystick.tv.
- Users are solely responsible for adhering to each platform's Terms of Service and respecting creators' rights.
