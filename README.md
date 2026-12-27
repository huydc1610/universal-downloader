# Universal Downloader

Universal Downloader is a Windows-first (core-portable) media and file downloader built around an explicit **probe, preview, select, confirm, download** workflow. It inspects links before downloading media, presents metadata, formats, and capability-driven options, and executes downloads through a persistent local queue.

## Key Features

- **Probe Before Download**: Classifies links (`single_song`, `single_video`, `playlist`, `album`, `livestream`, `direct_file`) and displays metadata, formats, and estimated size before queueing.
- **Media & Direct Files**: Supports YouTube, YouTube Music, and other `yt-dlp` sites alongside direct HTTP/HTTPS downloads (`httpx`) with redirect tracking, `Content-Disposition` sanitization, and HTTP `Range` byte-offset resume.
- **Audio & Video Post-Processing**: Extracts/converts audio (`MP3`, `M4A`, `Opus`, `FLAC`, `WAV`), merges video+audio streams (`MP4`, `MKV`, `WebM`) via FFmpeg, embeds artwork and metadata tags via `mutagen`, and saves subtitles/thumbnails.
- **Playlists & Failure Isolation**: Disambiguates links containing both `v=` and `list=`, supports `all` / range / individual selection, detects composite duplicates `(source_id, output_kind, format)`, isolates unavailable/failed entries, and retries only failed items.
- **Persistent Queue & Presets**: Built-in (`Music`, `Video`, `Archive`, `Ask Every Time`) and custom presets, configurable concurrency (default `2`), SQLite lifecycle-only persistence, and `.part` atomic recovery across restarts.
- **Extensible Architecture & Desktop UI**: Four-port core design (`Provider`, `Transport`, `Processor`, `Interface`) exposing a versioned `1.0` JSON-RPC contract shared by the CLI and the React + TypeScript + Tauri 2 desktop UI (`apps/desktop`).
- **Local Privacy & Windows Safety**: Sanitizes Windows-invalid characters, reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`), and path-traversal segments; keeps cookies strictly local and redacted from logs, history, and errors.

## Project Structure

```text
universal-downloader/
├── apps/
│   └── desktop/                  # React + TypeScript + Vite + Tauri 2 desktop UI
│       ├── src/                  # Design system, API client, store, 4-area workspace
│       └── src-tauri/            # Tauri 2 Rust wrapper and sidecar RPC bridge
├── src/
│   └── universal_downloader/
│       ├── bootstrap.py          # Composition root
│       ├── core/                 # Pure-stdlib models, capabilities, ports, registry, events, errors
│       ├── application/          # Probe, planning, preset, history, download, queue, JSON-RPC contract
│       ├── providers/            # yt-dlp profiles (YouTube, YouTube Music, generic) & direct_http
│       ├── transports/           # yt-dlp and resumable HTTP transports
│       ├── processors/           # FFmpeg merge/convert, mutagen tags/artwork, subtitles, thumbnails, checksum
│       ├── infrastructure/       # Filesystem sanitization, secret redaction, config, SQLite persistence
│       ├── interfaces/cli/       # Interactive & command-line interface + local RPC server
│       └── shared/               # Formatting and selection-range utilities
├── tests/
│   ├── unit/
│   ├── contract/
│   └── integration/
├── docs/
│   ├── AGENTS.md                 # Project-specific agent conventions
│   └── USAGE.md                  # Full CLI & Desktop UI usage guide
└── agentlog/                     # Major update logs
```

## Prerequisites

- **Python**: `>= 3.14` managed with `uv`
- **External Media Tools (optional, required for stream merging/conversion)**: `ffmpeg` and `ffprobe` on `PATH`
- **Desktop UI (optional)**: Node.js + `pnpm`
- **Native Tauri 2 Packaging on Windows (optional)**: Rust (`rustup`) + Visual Studio Build Tools with *Desktop development with C++*

## Quick Start

### 1. Install Python Environment & Check Status

```powershell
uv sync
uv run universal-downloader status
```

### 2. Run via CLI

```powershell
uv run universal-downloader probe "https://www.youtube.com/watch?v=VIDEO_ID"
uv run universal-downloader download "https://music.youtube.com/watch?v=SONG_ID"
uv run universal-downloader presets list
uv run universal-downloader queue list
```

See [docs/USAGE.md](docs/USAGE.md) for the complete command reference, configuration flags, and environment overrides.

### 3. Run Desktop UI (Local Browser Mode)

Start the Python JSON-RPC bridge in one terminal:

```powershell
uv run universal-downloader serve
```

Start the frontend in a second terminal:

```powershell
pnpm --dir apps/desktop install
pnpm --dir apps/desktop dev
```

### 4. Run or Build Native Desktop App (Tauri 2)

```powershell
pnpm --dir apps/desktop tauri dev
pnpm --dir apps/desktop tauri build
```

## Development & Verification

```powershell
uv run pytest -v
uv run ruff check .
pnpm --dir apps/desktop run typecheck
pnpm --dir apps/desktop run build
```
