# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]

### Security & Reliability Hardening
- **Archive & Disk Verification (`archive_tools.py`, `system.py`)**: Enforced strict UTF-8 JSON parsing (`NaN`/`Infinity` rejected), type and SHA-256 hex format validation, tar symlink/hardlink rejection, path-prefix collision checks, `O_NOFOLLOW` descriptor checks during restore/verify, and `--max-gib` validation.
- **SQLite & Storage (`core.py`)**: Enabled SQLite WAL journal mode (`PRAGMA journal_mode=WAL`), `PRAGMA synchronous=FULL`, `PRAGMA busy_timeout=10000`, `PRAGMA foreign_keys=ON`, `health_check()`, snapshot ID regex validation, control-character filtering on labels, and strict archive path containment.
- **Rollback & Subprocess Safety (`rollback.py`, `system.py`, `desktop.py`)**: Added allowlisted command resolution via `shutil.which` against a fixed `SAFE_PATH`, explicit `shell=False`, `--` option terminators, timeouts, `O_DIRECTORY | O_NOFOLLOW` tree traversal in `inventory()`, and `renameat2` `ctypes` signature typing.
- **HTTP Dashboard Server (`server.py`)**: Added `Sec-Fetch-Site` CSRF validation, bounded `RateLimiter`, `BoundedSemaphore` request/write concurrency limits, strict JSON framing checks (`Transfer-Encoding` rejection, `NaN`/`Infinity` rejection, `allow_nan=False`), expanded security headers (`Permissions-Policy`, `Cross-Origin-Resource-Policy`, `Cross-Origin-Opener-Policy`, `X-Robots-Tag`, tightened `Content-Security-Policy`), `/favicon.svg` serving, and async-signal-safe `SIGTERM`/`SIGINT` graceful shutdown.
- **Frontend Accessibility (`web/`)**: Added skip link, `noindex, nofollow`, `/favicon.svg`, `:focus-visible` outlines across interactive controls, ARIA live announcement region, and keyboard arrow navigation on tabs while preserving zero `innerHTML` usage.
- **Containers, Installer & CI**: Hardened `Dockerfile` (non-root UID 10001, read-only `/app`, `PYTHONSAFEPATH=1`, `HEALTHCHECK`), `compose.yaml` (`tmpfs`, `pids_limit`, `mem_limit`, `cpus`, `read_only`, `cap_drop: [ALL]`), `install.sh` quoting, `.github/workflows/checks.yml` (`ruff`, `bandit`, `unittest -W error::ResourceWarning`, `node --check`, `bash -n`, `docker-smoke`), and added `pyproject.toml`, `.env.example`, `SECURITY.md`, `CONTRIBUTING.md`, `docs/ARCHITECTURE.md`, and expanded tests.

## [0.1.0] - 2026-12-14

### Added
- Native Tkinter desktop client (`desktop.py`), Polkit helper (`system.py`), desktop entry, and `install.sh` for Snapper live system snapshots, guarded root rollback, and offline whole-disk SHA-256 imaging.
- Local folder backup dashboard (`server.py`, `core.py`, `archive_tools.py`, `web/`) with SQLite history, SHA-256 verified recovery into isolated folders, and Docker Compose demo support.
- Opt-in whole-folder rollback (`rollback.py`) with `archive` and native `btrfs` backends, pre/post pairing, hourly timeline mode, and atomic `renameat2(RENAME_EXCHANGE)` directory exchange.
- Connection wait bounds and browser security headers on the local dashboard server.
