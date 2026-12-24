# Architecture

Linux Time Machine consists of two complementary local workflows built exclusively on the Python 3.11+ standard library and native Linux utilities:

1. **Native Desktop & System Helper** (`desktop.py` + `system.py`) for OS-level Snapper snapshots, root rollback preparation, and offline raw disk imaging.
2. **Folder Backup & Recovery Dashboard** (`server.py` + `core.py` + `archive_tools.py` + `rollback.py` + `web/`) for directory-level version history, manifest comparison, isolated file recovery, and optional atomic folder rollback.

## Component Overview

```
┌──────────────────────────────────┐       Polkit pkexec        ┌──────────────────────────────────┐
│  desktop.py (Tkinter, user UID)  │ ─────────────────────────► │  system.py (python3 -I, root)    │
│  - System snapshots & coverage   │                            │  - findmnt / snapper / lsblk     │
│  - Offline disk selection UI     │ ◄───────────────────────── │  - Exclusive O_EXCL raw disk I/O │
└──────────────────────────────────┘    JSON / stdout / exit    └──────────────────────────────────┘

┌──────────────────────────────────┐     HTTP (127.0.0.1)       ┌──────────────────────────────────┐
│  web/ (HTML5, CSS, vanilla JS)   │ ◄────────────────────────► │  server.py (LocalHTTPServer)     │
│  - Zero innerHTML DOM updates    │   CSRF token + Origin +    │  - BoundedSemaphore & RateLimiter│
│  - Tabs, diff view, recovery log │   Sec-Fetch-Site checks    │  - Strict CSP & security headers │
└──────────────────────────────────┘                            └────────────────┬─────────────────┘
                                                                                 │
                                                                                 ▼
┌──────────────────────────────────┐                            ┌──────────────────────────────────┐
│  rollback.py (optional)          │ ◄────────────────────────► │  core.py (TimeMachine)           │
│  - O_NOFOLLOW tree inventory     │                            │  - SQLite WAL + foreign_keys     │
│  - renameat2(RENAME_EXCHANGE)    │                            │  - archive_tools.py (.tar.gz +   │
│  - Archive or Btrfs subvolumes   │                            │    SHA-256 manifest.json)        │
└──────────────────────────────────┘                            └──────────────────────────────────┘
```

## Subsystems

### 1. System Snapshots & Whole-Disk Imaging (`desktop.py`, `system.py`)

- **`desktop.py`**: Runs unprivileged (`os.geteuid() != 0`), reads non-sensitive disk topology via `lsblk --json`, and delegates privileged actions to `/usr/local/lib/linux-time-machine/system.py` through `/usr/bin/pkexec`.
- **`system.py`**: Executed under `python3 -I` (isolated mode). Validates Snapper profile coverage (`/` required), checks `/proc/cmdline` and `/etc/fstab` before root rollback to avoid breaking pinned subvolumes, and images offline disks using `O_RDONLY | O_EXCL | O_NOFOLLOW` into `.incomplete` staging directories before verifying sizes/SHA-256 digests and atomically renaming.

### 2. Folder History & Verified Recovery (`core.py`, `archive_tools.py`)

- **`archive_tools.py`**: Walks regular files and directories (`followlinks=False`, `O_NOFOLLOW | O_NONBLOCK`), detects mid-read file modifications via `fstat` tuple comparisons, writes `data/...` entries plus `manifest.json` into a `.tar.gz` temp file, verifies the entire archive before `os.replace`, and restores into private temporary staging trees before atomic rename.
- **`core.py`**: Manages `<data>/history.sqlite3` using SQLite WAL mode (`PRAGMA journal_mode=WAL`), `PRAGMA synchronous=FULL`, `PRAGMA foreign_keys=ON`, and `PRAGMA busy_timeout=10000`. Serializes write operations under a reentrant lock (`threading.RLock`).

### 3. Whole-Folder Rollback (`rollback.py`)

- Opt-in via `--rollback archive` or `--rollback btrfs` on `server.py`.
- Verifies single-filesystem, user-owned trees without symlinks, hardlinks, mount points, or special permission bits.
- Previews differences against a live inventory, locks a SHA-256 revision fingerprint, creates a verified safety snapshot of the live folder, verifies preview invariance, and swaps trees atomically with Linux `renameat2(RENAME_EXCHANGE)`.

### 4. Local Dashboard Server & UI (`server.py`, `web/`)

- **`server.py`**: Uses `LocalHTTPServer` (`ThreadingHTTPServer` with bounded backlog), `BoundedSemaphore` concurrency bounds for total and write requests, a bounded per-client `RateLimiter`, strict JSON validation (`NaN`/`Infinity` rejected), `/health` readiness endpoint, and async-signal-safe `SIGTERM`/`SIGINT` shutdown.
- **`web/`**: Static HTML5/CSS/JS served directly from disk with strict `Content-Security-Policy`, skip link, keyboard-navigable ARIA tabs, live status announcements, SVG favicon, and `noindex, nofollow`.

## Storage Layout

```
<data>/
├── history.sqlite3        # Snapshot metadata, rollback points, recovery journal (WAL mode)
├── source/                # Default monitored folder (when --source is omitted)
├── backups/               # Verified backup-*.tar.gz archives (and read-only Btrfs subvolumes)
└── recovery/
    └── restore-<hex>/     # Isolated, checksum-verified partial file recoveries
```
