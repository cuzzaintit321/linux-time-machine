# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in Linux Time Machine, please do not open a public GitHub issue with exploit details. Instead, report it privately via the contact channel at [jasonpauledwards.com](https://jasonpauledwards.com/) or via GitHub private vulnerability reporting if enabled on the repository.

Please include:

- The affected component (`system.py`, `desktop.py`, `server.py`, `core.py`, `archive_tools.py`, `rollback.py`, or `web/`).
- Steps or a minimal proof of concept to reproduce the issue.
- The local privilege or threat context required to trigger the issue.

## Supported Scope and Security Architecture

Linux Time Machine operates locally without cloud telemetry or remote authentication:

- **Privilege Separation (`desktop.py` + `system.py`)**: The Tkinter desktop UI runs strictly as an unprivileged user (`os.geteuid() != 0`) and invokes `/usr/local/lib/linux-time-machine/system.py` through `/usr/bin/pkexec` (Polkit) using `/usr/bin/python3 -I` (isolated mode).
- **Subprocess Safety**: System commands (`findmnt`, `snapper`, `lsblk`, `btrfs`) are allowlisted, resolved via `shutil.which` against a fixed `SAFE_PATH` (`/usr/sbin:/usr/bin:/sbin:/bin`), executed with `shell=False` and `stdin=subprocess.DEVNULL`, and guarded with `--` option terminators and timeouts where applicable.
- **Archive & Disk Integrity (`archive_tools.py`, `system.py`)**: Backups and whole-disk image sets verify SHA-256 checksums and exact byte counts before publishing and again before restoration. Archive extraction enforces strict relative POSIX path checks (`safe_name`), rejects symlinks/hardlinks/special device nodes, prevents path-prefix collisions, enforces entry/size caps, and rejects non-standard JSON constants (`NaN`/`Infinity`).
- **Folder Rollback Safety (`rollback.py`)**: Whole-folder rollback scans trees with `O_NOFOLLOW`/`O_DIRECTORY`, rejects mount points, symlinks, hardlinks, setuid/setgid/sticky bits, and foreign UIDs, and atomically swaps trees via `renameat2(RENAME_EXCHANGE)` after creating a verified safety snapshot.
- **Local Web Dashboard (`server.py` + `web/`)**:
  - Binds to `127.0.0.1` by default (loopback port mapping in `compose.yaml`).
  - Validates `Host`, `Origin`, `Sec-Fetch-Site`, and a per-session `X-Time-Machine-Token` via `hmac.compare_digest`.
  - Enforces bounded concurrency (`BoundedSemaphore`), bounded per-client rate limiting, strict JSON parsing (`NaN`/`Infinity` rejected), and a 256 KiB request body cap.
  - Emits strict HTTP security headers including `Content-Security-Policy` without `unsafe-inline`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Permissions-Policy`, `Cross-Origin-Resource-Policy: same-origin`, and `Cache-Control: no-store`.
  - Renders UI data exclusively via `textContent` and DOM nodes (zero `innerHTML` sinks).

## Operational Hardening Notes

- Run the folder dashboard only on trusted loopback hosts; it intentionally has no user login or TLS layer.
- Store whole-disk images on access-controlled filesystems, as raw images contain all disk sectors including deleted data.
- Keep independent off-device backups before performing root rollback or drive replacement.
