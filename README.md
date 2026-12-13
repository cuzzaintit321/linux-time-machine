# Linux Time Machine

![Linux Time Machine](docs/project-banner.webp)

Save a working version of a Linux folder, compare it with a later version, and bring back one file or the entire folder. Linux Time Machine runs a local web dashboard and stores its history in SQLite.

The workflow takes inspiration from [Snapper](https://snapper.io/). You can pair snapshots before and after a change, capture hourly versions, and undo a rollback using an automatic safety snapshot.

**Scope** — Use a dedicated folder or Btrfs subvolume you own. Linux Time Machine does not manage boot entries, change the default root subvolume, or roll back a running operating system.

## Try a rollback with sample files

Use Linux with Python 3.11 or newer, Git and a browser. The app uses the Python standard library. No pip or npm installation is required. Run it as your regular user.

```bash
git clone https://github.com/cuzzaintit321/linux-time-machine.git
cd linux-time-machine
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

## Choose a storage mode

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

## Track a change

| Snapshot type | When to use it |
| --- | --- |
| Single | Save an independent checkpoint with a descriptive label. |
| Pre | Capture the folder before editing a configuration or updating a project. |
| Post | Select an unpaired Pre after the change. The Compare tab uses it as the baseline. |
| Timeline | Append `--hourly` to either rollback command to capture a version every hour while the server runs. Refresh the page to see new points. |
| Safety | Created automatically before a rollback exchanges the folders. Select this point to undo the rollback. |

**Compare** checks saved file contents between versions. **Preview rollback** checks the chosen version against the live folder, including ordinary permissions and empty directories. It counts all changes and lists the first 20 paths.

**Restore selected** verifies the archive and copies only the checked files into a new recovery folder. The source stays untouched. **Roll back folder** replaces the entire source, regardless of which files are checked.

## Before using real data

- Keep an independent backup on another device. Snapshots and archives on the same disk can be lost together.
- Use a private folder owned by your account. Keep history outside the source. Avoid system paths, your entire home directory, live databases and shared trees. Rollback mode rejects links, special files, special permission bits and files owned by other users.
- Stop writers and close applications before rollback. Reopen them afterward. The app checks for changes since preview, but open handles can still write to the displaced tree.
- Allow room for staging, a safety snapshot and the retained original. There is no automatic pruning. Check disk usage regularly, especially with hourly capture.
- Archive rollback preserves regular file contents, empty directories and ordinary mode bits. It does not preserve ownership, groups, timestamps, ACLs or extended attributes. Separate-file recovery uses private file and directory permissions.
- Run one server per workspace. Keep it on loopback. The dashboard checks the session token, Host and browser Origin for writes. There is no user login, TLS or archive encryption.

## What happens during rollback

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

Node.js is optional for the syntax check. The test suite exercises archive integrity, HTTP request checks, preview validation, rollback, undo and snapshot pairing. The native test is skipped unless you specify a writable Btrfs test directory.

```bash
LTM_BTRFS_TEST_DIR="$HOME" python3 -m unittest discover -s tests -p test_rollback.py -v
```

Use this command only when the selected test directory is on Btrfs. The test prints its temporary workspace and leaves the test subvolumes for inspection.

## Commercial Licensing

Original proprietary material is reserved to Jason Paul Edwards. Commercial use, redistribution, resale and white-label licensing require prior written authorization and agreed licensing fees, except where existing licenses, applicable law or GitHub terms permit otherwise. Third-party materials retain their respective licenses.

For pricing and licensing inquiries, visit [jasonpauledwards.com](https://jasonpauledwards.com/). See [LICENSE](LICENSE) for applicable terms.
