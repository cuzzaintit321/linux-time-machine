# Contributing

Thank you for your interest in Linux Time Machine. Please review the proprietary notice in [LICENSE](LICENSE) before submitting contributions or redistributing any material.

## Development Environment

- **Python**: 3.11 or newer (stdlib-only runtime; zero external runtime pip dependencies).
- **Node.js**: 22+ (optional, for `node --check web/app.js`).
- **Dev/CI tools** (optional, e.g., in an isolated virtualenv): `ruff`, `bandit`.
- **Linux system utilities**: `util-linux` (`lsblk`, `findmnt`), `snapper`, `btrfs-progs`, Polkit (`pkexec`), and Python Tkinter (`python3-tk`) for desktop/system features.

## Running Checks Locally

All pull requests and commits are expected to pass the following checks:

```bash
# Lint Python modules and tests
ruff check .

# Static security scan on runtime Python modules
bandit -c pyproject.toml -r archive_tools.py core.py desktop.py rollback.py server.py smoke_test.py system.py

# Unit and integration tests with ResourceWarning elevated to errors
python3 -W error::ResourceWarning -m unittest discover -s tests -v

# Frontend JavaScript syntax check
node --check web/app.js

# Shell script syntax checks
bash -n install.sh publish.sh

# Container configuration check
docker compose config --quiet
```

Optional environment variables for extended tests are documented in [.env.example](.env.example).

## Code & Security Standards

- Preserve zero external Python runtime dependencies unless strictly justified and approved.
- Keep all file, archive, and SQLite operations free of resource leaks (`-W error::ResourceWarning` must pass cleanly).
- Avoid `innerHTML`, `outerHTML`, `eval`, or inline scripts/styles in `web/`.
- Never commit secrets, `.env` files, test databases (`*.sqlite3*`), or generated archives.
- Add or update unit tests in `tests/` for all behavioral and security changes.
