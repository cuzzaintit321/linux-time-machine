# Linux Time Machine

[![checks](https://github.com/cuzzaintit321/linux-time-machine/actions/workflows/checks.yml/badge.svg)](https://github.com/cuzzaintit321/linux-time-machine/actions/workflows/checks.yml)

![Linux Time Machine](docs/project-banner.webp)

Linux Time Machine is a **native Linux desktop app** for taking system snapshots before an upgrade, preparing a root rollback, and creating verified images of whole disks. It opens from your applications menu and runs locally without a browser, web server, or network connection.

| If you want to… | Open | What it covers |
| --- | --- | --- |
| Save the running system before a change | **System snapshots → Take snapshot** | The Linux root filesystem and every configured Snapper profile |
| Return to a previous root filesystem | **System snapshots → Roll back root** | Root only, on compatible Btrfs boot layouts |
| Back up a machine before replacing its drives | **Disk images → Create image set** | Every byte on each selected offline disk, including partitions, boot sectors and EFI data |
| Check an existing backup | **Disk images → Verify image set** | The size and SHA-256 checksum of each image in the manifest |

**For complete system coverage, image every disk that holds boot files, the OS or user data.** A live root snapshot can omit separate volumes. A snapshot kept on the original disk can also be lost with that disk.

## Install the desktop app

Use your distribution's package manager to install the following components.

- Python 3.11 or newer at `/usr/bin/python3`, with Tkinter and Tk 8.6
- Polkit with `/usr/bin/pkexec` and a desktop authentication agent
- util-linux with `lsblk` and `findmnt`
- [Snapper](https://snapper.io/) with CSV output for live snapshots, plus `btrfs-progs` for Btrfs administration

Tk uses X11 or XWayland. Disk imaging works independently of Snapper. There are no Python packages to install with pip.

To check which Tk version the installer’s Python interpreter can use, run this as your regular user.

```bash
/usr/bin/python3 -I -c 'import tkinter; print(tkinter.TkVersion)'
```

If you see `No module named 'tkinter'` or `No module named '_tkinter'`, install your distribution’s Tkinter package for `/usr/bin/python3` and repeat the check. The installer uses this interpreter even when a virtual environment is active.

[Download the source ZIP](https://github.com/cuzzaintit321/linux-time-machine/archive/refs/heads/main.zip), extract it and run `sudo sh install.sh` inside the extracted directory. Alternatively, use Git.

```bash
git clone https://github.com/cuzzaintit321/linux-time-machine.git
cd linux-time-machine
sudo sh install.sh
```

Open **Linux Time Machine** from your applications menu or run `linux-time-machine` as your regular user. The window starts without taking a snapshot. Polkit requests administrator approval when the app runs a system operation. Never run the desktop window with sudo.

The installer copies the launcher, system helper and desktop entry to `/usr/local`. It leaves your disk layout, boot loader and Snapper configuration unchanged. To update, rerun the installer from an updated, trusted checkout.

## Take a system snapshot

1. Open **System snapshots** and choose **Load snapshots**. Approve the system prompt. The table lists snapshots of the root profile.
2. Choose **View coverage** and read the Activity panel. Check which profiles cover `/`, `/home`, `/var` and any separate boot volumes.
3. Pause applications that write across volumes. Choose **Take snapshot** and review the paths.
4. Wait for completion, then choose **Load snapshots** again. Record the new root number and the shared `ltm-` description.

Snapper captures root first, then each additional profile in sequence. Each profile has its own numbering. If a capture fails, earlier snapshots remain. Use the shared description to identify a partial set before retrying. Manage retention and free space through Snapper.

### If no root profile is configured

Linux Time Machine requires exactly one Snapper profile for `/`. Inspect the existing layout first.

```bash
findmnt -no SOURCE,FSTYPE,OPTIONS /
sudo snapper list-configs
```

On Btrfs, inspect nested subvolumes with `sudo btrfs subvolume list /`. They need their own profiles even when they do not appear in the mount list. Follow your distribution's Snapper guidance. On a compatible installation without a root profile or a conflicting `/.snapshots` directory, the usual setup command is `sudo snapper -c root create-config /`.

## Roll back after a system change

Use this only on a machine already configured for [Snapper root rollback](https://manpages.opensuse.org/Tumbleweed/snapper/snapper.8.en.html). Check that your rescue media works and you have an independent backup.

Select a root snapshot, choose **Roll back root**, and check the number and date. For snapshot 42 the confirmation is `ROOT-42`. The helper checks the selection again before asking Snapper to prepare the rollback. On a classic supported layout, Snapper preserves the current root and prepares a writable copy of the chosen snapshot. The app leaves rebooting to you.

**Separate volumes remain at their current versions.** Check that the kernel, boot files and restored modules are compatible before rebooting. The helper blocks explicit root subvolume pins it detects in the current kernel arguments or fstab. It cannot validate every boot loader.

## Create a complete disk image

To capture the installed OS, start from a Linux rescue environment. Use the desktop app in a graphical rescue session with Polkit, or use the command line below. Leave all source disks unmounted, with swap, encryption mappings, RAID and volume groups on those disks inactive.

1. Mount a separate, access-controlled backup filesystem. Allow space for the full capacity of every selected disk. Images are uncompressed and can contain deleted files and secrets.
2. Open **Disk images → Scan disks**. Select each offline source disk by device, model and capacity. Hold Ctrl to select multiple disks.
3. Choose **Create image set** and select the backup filesystem's mount point. Review the source devices and destination before approving.
4. Wait for **Verified image set** in Activity. Keep the entire directory, including `manifest.json` and all `disk-N.img` files. A directory ending in `.incomplete` is an unfinished backup.
5. Choose **Verify image set** to check the saved images again. Enter the full directory path or leave it empty to browse.

The app opens sources read-only and requests exclusive access. It checks image sizes and SHA-256 checksums before publishing the completed set. Checksums detect changes to the saved bytes. They cannot establish that the machine will boot.

**Bare-metal recovery requires a separate disk imaging utility.** Verify the set and match each image to a replacement disk using the manifest, logical sector size and capacity. Writing an image overwrites its destination. Test recovery on spare hardware. Firmware settings, UEFI NVRAM entries and TPM state are outside the images.

## Command line and rescue media

The same helper runs without a graphical session. From a trusted checkout, inspect coverage and history with the following commands.

```bash
python3 -I system.py --help
sudo python3 -I system.py plan
sudo python3 -I system.py list
```

Run `sudo python3 -I system.py snapshot` to capture configured profiles. To review root rollback, replace 42 with your root snapshot number and run `sudo python3 -I system.py rollback 42`. It stops before making changes unless you also supply the matching `--confirm ROOT-42` argument.

For offline imaging, substitute the actual backup mount and source disks. For verification, use the completed directory printed by the image command.

```bash
lsblk -o PATH,TYPE,SIZE,MODEL,FSTYPE,MOUNTPOINTS
sudo python3 -I system.py image /mnt/backup /dev/nvme0n1 /dev/sda
sudo python3 -I system.py verify /mnt/backup/ltm-SET-NAME
```

## Existing folder backups

The original folder dashboard remains available for existing SQLite workspaces. The desktop installer does not start or install that server. Its folder archives and timeline are separate from system snapshots.

<details>
<summary>Folder recovery, demo and Docker instructions</summary>

### Try a folder rollback with sample files

Use Linux with Python 3.11 or newer, Git and a browser. The app uses the Python standard library. No pip or npm installation is required. Run it as your regular user.

```bash
demo_dir=$(mktemp -d)
echo "$demo_dir"
python3 server.py --data "$demo_dir" --rollback archive --demo
```

Open [the dashboard](http://127.0.0.1:8780). The demo creates two versions of a fictional project inside the temporary directory.

1. Select **Demo · first working version** and click **Preview rollback**.
2. Review the folder path and proposed changes. The first version restores `retired.txt`, removes `release-notes.txt` from the active folder and changes the port in `config/app.conf` from 8088 to 8080.
3. Type `ROLL BACK` and click **Roll back folder**. The dashboard reports the safety snapshot number and the location of the original folder.
4. To undo, select that **safety** snapshot and repeat the preview and confirmation.

Press Ctrl+C to stop the server. To reopen this demo in the same shell, run `python3 server.py --data "$demo_dir" --rollback archive`. Leave off `--demo` when reopening an existing workspace.

### Folder storage modes

| Startup option | What gets saved | Available recovery |
| --- | --- | --- |
| Default | Verified compressed archive | Selected files in a new recovery folder |
| `--rollback archive` | Archive plus a record of paths, file hashes and permission bits | Selected files or the whole folder |
| `--rollback btrfs` | Read-only native subvolume snapshot plus a verified archive and index | Selected files or a writable clone of the saved subvolume |

Both rollback modes require Linux support for atomic directory exchange through `renameat2(RENAME_EXCHANGE)`. If the exchange fails, the active folder stays in place. Archive mode reads files over time, so pause writers before capture. Btrfs captures the subvolume using copy-on-write, then builds a full archive. Allow time and disk space for both steps.

### Regular Linux folder

Start with a small folder of test files. Use the same source, data path and mode each time you reopen it.

```bash
mkdir -p "$HOME/ltm-work"
python3 server.py --source "$HOME/ltm-work" \
  --data "$HOME/.local/share/ltm-history" --rollback archive
```

Omit `--rollback archive` if you only want separate-file recovery. Existing snapshots remain browsable. Whole-folder rollback is available only for points created with the matching source path and rollback mode.

### Native Btrfs snapshots

Use this option when your chosen parent directory is on Btrfs. Check the filesystem first. The example assumes both new paths will be under your home directory.

```bash
findmnt -n -o FSTYPE -T "$HOME"
btrfs version
```

If the filesystem is Btrfs and the `btrfs` command is missing, install **btrfs-progs** using your distribution's package manager. Choose an unused subvolume name and a history directory on the same Btrfs filesystem. Your account needs permission to create snapshots and write to the source parent.

```bash
btrfs subvolume create "$HOME/ltm-project"
python3 server.py --source "$HOME/ltm-project" \
  --data "$HOME/ltm-project-history" --rollback btrfs
```

Create the subvolume once. On later starts, run only the server command. Use a dedicated subvolume accessible through its parent directory. An independently mounted source, nested subvolumes and mount points inside the tree are unsupported.

### Track a folder change

| Snapshot type | When to use it |
| --- | --- |
| Single | Save an independent checkpoint with a descriptive label. |
| Pre | Capture the folder before editing a configuration or updating a project. |
| Post | Select an unpaired Pre after the change. The Compare tab uses it as the baseline. |
| Timeline | Append `--hourly` to either rollback command to capture a version every hour while the server runs. Refresh the page to see new points. |
| Safety | Created automatically before a rollback exchanges the folders. Select this point to undo the rollback. |

**Compare** checks saved file contents between versions. **Preview rollback** checks the chosen version against the live folder, including ordinary permissions and empty directories. It counts all changes and lists the first 20 paths.

**Restore selected** verifies the archive and copies only the checked files into a new recovery folder. The source stays untouched. **Roll back folder** replaces the entire source, regardless of which files are checked.

### Folder rollback precautions

- Keep an independent backup on another device. Snapshots and archives on the same disk can be lost together.
- Use a private folder owned by your account. Keep history outside the source. Avoid system paths, your entire home directory, live databases and shared trees. Rollback mode rejects links, special files, special permission bits and files owned by other users.
- Stop writers and close applications before rollback. Reopen them afterward. The app checks for changes since preview, but open handles can still write to the displaced tree.
- Allow room for staging, a safety snapshot and the retained original. There is no automatic pruning. Check disk usage regularly, especially with hourly capture.
- Archive rollback preserves regular file contents, empty directories and ordinary mode bits. It does not preserve ownership, groups, timestamps, ACLs or extended attributes. Separate-file recovery uses private file and directory permissions.
- Run one server per workspace. Keep it on loopback. The dashboard checks the session token, Host and browser Origin for writes. There is no user login, TLS or archive encryption.

### What happens during folder rollback

The server verifies the saved archive against the database, prepares a replacement in a private sibling directory, and checks its contents and modes. It then saves the current folder, checks the preview again and exchanges the two directories in one filesystem operation. The old tree remains available after the swap.

| Location | Contents |
| --- | --- |
| `<data>/source/` | Default source when `--source` is omitted |
| `<data>/backups/` | SHA-256 verified archives and any native snapshots |
| `<data>/history.sqlite3` | Snapshot metadata, pairings and recovery history |
| `<data>/recovery/restore-*/` | Separate-file recoveries |
| `<source-parent>/.ltm-*/tree` | Retained original after a successful swap, or staging data after an interruption |

Inspect hidden folders and unindexed snapshots before removing anything. A failed operation may leave staged data. The app does not automatically reconcile interrupted operations.

Archive limits apply in every mode. Each archive allows 10 GiB of uncompressed members, 100,000 entries and a 16 MiB manifest. The dashboard lists up to 1,000 files per version and 1,000 changes per saved comparison. Whole-folder rollback uses the complete version.

### Docker demo

```bash
docker compose up --build -d --wait
```

Open [the dashboard](http://127.0.0.1:8780) and click **Load demo history**. The supplied Compose setup runs as an unprivileged UID (`10001`), mounts `/data` as a persistent volume, enforces a read-only root filesystem with dropped capabilities, exposes a `/health` readiness check, and limits binding to `127.0.0.1:8780`. Run the host commands above for whole-folder rollback. Stop with `docker compose down` to retain the demo volume.

### Server configuration options

`server.py` accepts `--data` (workspace path, default `data`), `--source` (existing directory to snapshot), `--rollback` (`archive` or `btrfs`), `--hourly` (automatic hourly snapshots while running), `--host` (default `127.0.0.1`), `--port` (default `8780`), and `--demo`. No `.env` file or external secrets are required; optional environment variables for staging and Btrfs integration tests are documented in [.env.example](.env.example).

</details>

## Architecture and Documentation

- [Architecture Overview](docs/ARCHITECTURE.md) — Subsystems, data flows, privilege boundaries, and storage layout
- [Security Policy](SECURITY.md) — Threat model, controls, and vulnerability reporting
- [Contributing](CONTRIBUTING.md) — Local checks and code/security standards
- [Changelog](CHANGELOG.md) — Release history and hardening summary

## Development and testing

```bash
ruff check .
bandit -c pyproject.toml -r archive_tools.py core.py desktop.py rollback.py server.py smoke_test.py system.py
python3 -W error::ResourceWarning -m unittest discover -s tests -v
node --check web/app.js
bash -n install.sh publish.sh
docker compose config --quiet
```

Optional desktop entry validation when `desktop-file-utils` is installed:

```bash
desktop-file-validate linux-time-machine.desktop
```

The tests use simulated Snapper responses and disk devices. The window smoke test needs Tk and a display or Xvfb. The optional native folder test uses a writable Btrfs directory specified by `LTM_BTRFS_TEST_DIR` and leaves its test subvolumes for inspection. Test real boot recovery and disk imaging on disposable hardware before relying on them.

## Commercial Licensing

Original proprietary material is reserved to Jason Paul Edwards. Commercial use, redistribution, resale and white-label licensing require prior written authorization and agreed licensing fees, except where existing licenses, applicable law or GitHub terms permit otherwise. Third-party materials retain their respective licenses.

For pricing and licensing inquiries, visit [jasonpauledwards.com](https://jasonpauledwards.com/). See [LICENSE](LICENSE) for applicable terms.
