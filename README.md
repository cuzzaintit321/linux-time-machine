# Linux Time Machine

![Linux Time Machine](docs/project-banner.webp)

Take a snapshot of the running Linux root filesystem before an upgrade, or capture complete system disks from rescue media for bare-metal recovery. Linux Time Machine uses Snapper for live checkpoints and a separate raw imaging tool for offline backups.

| Goal | Command | Coverage |
| --- | --- | --- |
| Save the running OS | `system.py snapshot` | Root (`/`) and every other configured Snapper profile |
| Return to an earlier OS version | `system.py rollback NUMBER` | Root on compatible Btrfs boot layouts, with explicit confirmation |
| Capture the entire machine's on-disk state | `system.py image` | Every byte on each selected offline disk, including partition tables, boot sectors, EFI, OS and user data |
| Recover individual project files | `server.py` | Optional unprivileged folder dashboard, described below |

## Get started on Linux

Use Python 3.11 or newer and util-linux. Live snapshots also require [Snapper](https://snapper.io/) with CSV output and a supported root configuration. Disk imaging works independently of Snapper and the filesystem on the source disks.

```bash
git clone https://github.com/cuzzaintit321/linux-time-machine.git
cd linux-time-machine
python3 -I system.py --help
```

Run privileged operations only from a trusted checkout. The system commands run locally in a terminal. The web server cannot trigger them and should run as a regular user.

## Snapshot the running system

Check your storage layout and review existing profiles.

```bash
findmnt -no SOURCE,FSTYPE,OPTIONS /
sudo snapper list-configs
sudo python3 -I system.py plan
```

If your Btrfs root has no profile, check your distribution's Snapper setup first. On a compatible installation with no existing root profile or conflicting `/.snapshots` directory, the standard setup command is `sudo snapper -c root create-config /`. Creating a profile does not configure a boot loader.

The plan requires one profile targeting exactly `/`. It lists the configured paths and other mounts. Review separate `/home`, `/var`, `/boot` and EFI storage. Btrfs snapshots do not recurse into nested subvolumes. Check those separately with `sudo btrfs subvolume list /`. Configure additional profiles for the subvolumes you want captured. Use offline imaging for complete disk coverage.

```bash
sudo python3 -I system.py snapshot
sudo python3 -I system.py list
```

Each run creates a read-only root snapshot first, then one per remaining profile. The snapshots share an `ltm-` description. Each profile has its own snapshot numbers. Capture is sequential, so quiesce databases and other writers when consistency across volumes matters. If a profile fails, the command stops and keeps earlier snapshots. Review the printed set name before retrying. Monitor free space and manage retention through Snapper.

### Root rollback

Use only on installations already configured for [Snapper root rollback](https://manpages.opensuse.org/Tumbleweed/snapper/snapper.8.en.html). Confirm you have working rescue media and a separate backup. Replace 42 with a snapshot number from the root profile.

```bash
sudo python3 -I system.py rollback 42
```

This first command lists root snapshots and stops without changing the boot target. After checking the number, confirm with `sudo python3 -I system.py rollback 42 --confirm ROOT-42`. On a classic supported layout, Snapper saves the current state and prepares a writable root from the chosen snapshot for the next boot. The tool leaves rebooting to you.

The command rejects explicit root subvolume pins detected in the kernel command line or fstab. It cannot validate every boot loader. Separate volumes, including independently mounted kernels or EFI files, remain at their current versions. Check kernel and module compatibility before rebooting. Never assume that a successful snapshot means the system can boot from it.

## Capture all system disks offline

Boot a Linux rescue environment with Python and util-linux. Leave the installed system disks unmounted, with swap, encryption mappings, RAID and volume groups on those disks inactive. Mount a separate, trusted, access-controlled backup filesystem with room for the full capacity of every source disk. Use a filesystem that supports large files and Unix permissions.

```bash
lsblk -o PATH,TYPE,SIZE,MODEL,FSTYPE,MOUNTPOINTS
```

Identify the whole disks containing the OS, boot files and data. In this example the machine spans two disks and the external backup filesystem is mounted at `/mnt/backup`. Substitute your actual paths and omit the second device for a single-disk installation.

```bash
sudo python3 -I system.py image /mnt/backup /dev/nvme0n1 /dev/sda
```

The tool opens the source disks read-only with an exclusive claim, streams each to a raw image and verifies the saved bytes against SHA-256. It prints the completed directory only after all images verify. A failed copy can leave a directory ending in `.incomplete`. Never rely on that directory for recovery.

To verify again, substitute the directory printed by the command.

```bash
sudo python3 -I system.py verify /mnt/backup/ltm-SET-NAME
```

Each `disk-N.img` is a raw whole-disk image. The accompanying `manifest.json` maps image order to source devices, sizes, sector information and checksums. Store the manifest with the images. Unencrypted disk content, deleted data and secrets can all appear in these files. Protect the backup accordingly.

For bare-metal recovery, verify the set first and use a trusted rescue imaging utility to restore each image to its corresponding whole replacement disk with matching logical sector size and sufficient capacity. This overwrites the destination. The app does not write images back to disks. Firmware settings, UEFI NVRAM entries, TPM state and disks you omit are outside the images. Test recovery on spare hardware before relying on it.

## Optional folder dashboard

The dashboard has its own SQLite history and archive format. It operates independently of system snapshots. Run the following examples from the checkout as a regular user.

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

## Folder storage modes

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

## Track a folder change

| Snapshot type | When to use it |
| --- | --- |
| Single | Save an independent checkpoint with a descriptive label. |
| Pre | Capture the folder before editing a configuration or updating a project. |
| Post | Select an unpaired Pre after the change. The Compare tab uses it as the baseline. |
| Timeline | Append `--hourly` to either rollback command to capture a version every hour while the server runs. Refresh the page to see new points. |
| Safety | Created automatically before a rollback exchanges the folders. Select this point to undo the rollback. |

**Compare** checks saved file contents between versions. **Preview rollback** checks the chosen version against the live folder, including ordinary permissions and empty directories. It counts all changes and lists the first 20 paths.

**Restore selected** verifies the archive and copies only the checked files into a new recovery folder. The source stays untouched. **Roll back folder** replaces the entire source, regardless of which files are checked.

## Folder rollback precautions

- Keep an independent backup on another device. Snapshots and archives on the same disk can be lost together.
- Use a private folder owned by your account. Keep history outside the source. Avoid system paths, your entire home directory, live databases and shared trees. Rollback mode rejects links, special files, special permission bits and files owned by other users.
- Stop writers and close applications before rollback. Reopen them afterward. The app checks for changes since preview, but open handles can still write to the displaced tree.
- Allow room for staging, a safety snapshot and the retained original. There is no automatic pruning. Check disk usage regularly, especially with hourly capture.
- Archive rollback preserves regular file contents, empty directories and ordinary mode bits. It does not preserve ownership, groups, timestamps, ACLs or extended attributes. Separate-file recovery uses private file and directory permissions.
- Run one server per workspace. Keep it on loopback. The dashboard checks the session token, Host and browser Origin for writes. There is no user login, TLS or archive encryption.

## What happens during folder rollback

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

## Docker demo

```bash
docker compose up --build -d --wait
```

Open [the dashboard](http://127.0.0.1:8780) and click **Load demo history**. The supplied Compose setup uses a named volume and separate-file recovery. Run the host commands above for whole-folder rollback. Stop with `docker compose down` to retain the demo volume.

## Development and testing

```bash
python3 -m unittest discover -s tests -v
node --check web/app.js
```

Node.js is optional for the syntax check. The system tests simulate Snapper and disk access, exercise the image writer and verify corruption detection. They do not change the host boot target. The folder tests exercise archive integrity, HTTP request checks, preview validation, rollback, undo and snapshot pairing. The native test is skipped unless you specify a writable Btrfs test directory.

```bash
LTM_BTRFS_TEST_DIR="$HOME" python3 -m unittest discover -s tests -p test_rollback.py -v
```

Use this command only when the selected test directory is on Btrfs. The test prints its temporary workspace and leaves the test subvolumes for inspection.

## Commercial Licensing

Original proprietary material is reserved to Jason Paul Edwards. Commercial use, redistribution, resale and white-label licensing require prior written authorization and agreed licensing fees, except where existing licenses, applicable law or GitHub terms permit otherwise. Third-party materials retain their respective licenses.

For pricing and licensing inquiries, visit [jasonpauledwards.com](https://jasonpauledwards.com/). See [LICENSE](LICENSE) for applicable terms.
