"""Opt-in whole-folder rollback for local, user-controlled Linux trees."""
# subprocess invokes btrfs subvolume CLI with shell=False and resolved paths.
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess  # nosec B404
import tempfile
from pathlib import Path

import archive_tools

SAFE_PATH = '/usr/sbin:/usr/bin:/sbin:/bin'


def inventory(root):
    """Include empty directories and permission bits. Never silently skip a path."""
    if root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError('Source moved or became a symlink')
    for line in Path('/proc/self/mountinfo').read_bytes().splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        mount = Path(
            os.fsdecode(re.sub(rb'\\([0-7]{3})', lambda m: bytes([int(m[1], 8)]), parts[4]))
        )
        if mount == root or root in mount.parents:
            raise ValueError('Mount points inside or at the source are unsupported')
    device = root.stat().st_dev
    euid = os.geteuid()
    entries = {}

    def visit(path):
        info = path.lstat()
        name = str(path.relative_to(root))
        if info.st_dev != device or info.st_uid != euid:
            raise ValueError('Use a single filesystem tree owned by your account')
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o7000:
            raise ValueError('Special permission bits are unsupported')
        if stat.S_ISDIR(info.st_mode):
            dir_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                finfo = os.fstat(dir_fd)
                if (
                    finfo.st_dev != device
                    or finfo.st_uid != euid
                    or (stat.S_IMODE(finfo.st_mode) & 0o7000)
                ):
                    raise ValueError('Directory permissions or filesystem changed during scan')
                entries[name] = [stat.S_IMODE(finfo.st_mode), None]
                children = sorted(os.listdir(dir_fd))
            finally:
                os.close(dir_fd)
            for child_name in children:
                visit(path / child_name)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                finfo = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(finfo.st_mode)
                    or finfo.st_dev != device
                    or finfo.st_uid != euid
                    or finfo.st_nlink != 1
                    or (stat.S_IMODE(finfo.st_mode) & 0o7000)
                ):
                    raise ValueError('Rollback requires regular files owned by your account')
                entries[name] = [stat.S_IMODE(finfo.st_mode), archive_tools.digest(stream)]
        else:
            raise ValueError('Rollback requires regular files and directories without links')

    visit(root)
    return entries


def exchange(left, right):
    """Atomically swap two directory trees using Linux renameat2(RENAME_EXCHANGE)."""
    # A two-step rename could leave the source missing after interruption.
    left_bytes = os.fsencode(left)
    right_bytes = os.fsencode(right)
    if b'\x00' in left_bytes or b'\x00' in right_bytes:
        raise ValueError('Invalid path for atomic directory exchange')
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, 'renameat2'):
        raise ValueError('Atomic directory exchange unavailable')
    renameat2 = libc.renameat2
    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int
    if renameat2(-100, left_bytes, -100, right_bytes, 2):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def snapshot(source, destination, readonly=True):
    """Create a Btrfs subvolume snapshot using an explicit binary path and options terminator."""
    btrfs = shutil.which('btrfs', path=SAFE_PATH)
    if not btrfs:
        raise FileNotFoundError('btrfs command not found')
    source_path = Path(source).resolve(strict=True)
    dest_path = Path(destination)
    args = [btrfs, 'subvolume', 'snapshot']
    if readonly:
        args.append('-r')
    # Fixed btrfs subcommand with resolved paths, -- terminator, and shell=False.
    subprocess.run(  # nosec B603
        [*args, '--', str(source_path), str(dest_path)],
        check=True,
        shell=False,  # nosec B603
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        timeout=300,
    )


def fingerprint(entries):
    """Return a deterministic SHA-256 fingerprint for a directory inventory."""
    return hashlib.sha256(
        json.dumps(entries, sort_keys=True, allow_nan=False).encode('utf-8')
    ).hexdigest()


class Rollback:
    def __init__(self, machine, backend):
        self.machine = machine
        self.backend = backend
        self.source = machine.source
        if backend not in ('archive', 'btrfs'):
            raise ValueError('Unknown snapshot backend')
        if (
            self.source == Path.home()
            or self.source in Path.home().parents
            or self.source in (Path.cwd(), *Path.cwd().parents)
            or self.source in Path(__file__).resolve().parents
            or (machine.data in self.source.parents and not machine.demo_allowed)
        ):
            raise ValueError('Choose a dedicated source outside the app and its storage')
        self.check_paths()
        with machine.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS rollback_points (
                id TEXT PRIMARY KEY REFERENCES snapshots(id), source TEXT NOT NULL,
                backend TEXT NOT NULL, entries TEXT NOT NULL,
                kind TEXT NOT NULL, pre TEXT UNIQUE REFERENCES rollback_points(id))''')

    def check_paths(self):
        if (
            self.machine.backups.resolve() != self.machine.backups
            or self.source.resolve(strict=True) != self.source
        ):
            raise ValueError('Rollback paths must not be redirected')
        if self.backend == 'btrfs' and self.source.stat().st_ino != 256:
            raise ValueError('Btrfs mode requires a dedicated Btrfs subvolume')

    def capture(self, point):
        self.check_paths()
        root = self.source
        entries = inventory(root)
        if self.backend == 'btrfs':
            root = self.machine.backups / point
            snapshot(self.source, root)
            if inventory(root) != entries:
                raise ValueError('Source changed during snapshot')
        return root, entries

    def validate_pair(self, kind, pre):
        if kind not in ('single', 'pre', 'post', 'safety', 'timeline'):
            raise ValueError('Unknown snapshot type')
        if kind == 'post':
            if not isinstance(pre, str) or pre not in self.info()['open']:
                raise ValueError('Choose an unpaired pre snapshot from this source')
        elif pre is not None:
            raise ValueError('Only post snapshots can reference a pre snapshot')

    def record(self, db, point, entries, manifest, kind, pre):
        hashes = {k: v[1] for k, v in entries.items() if v[1] is not None}
        folders = {k for k, v in entries.items() if v[1] is None and k != '.'}
        if (
            hashes != {k: v['sha256'] for k, v in manifest['files'].items()}
            or folders != set(manifest['directories'])
            or inventory(self.source) != entries
        ):
            raise ValueError('Source changed during capture. Stop writers and retry.')
        db.execute(
            'INSERT INTO rollback_points VALUES (?,?,?,?,?,?)',
            (point, str(self.source), self.backend, json.dumps(entries, allow_nan=False), kind, pre),
        )

    def info(self):
        with self.machine.db() as db:
            points = {
                row['id']: dict(row)
                for row in db.execute(
                    'SELECT rowid AS number,id,kind,pre FROM rollback_points '
                    'WHERE source=? AND backend=?',
                    (str(self.source), self.backend),
                )
            }
        paired = {item['pre'] for item in points.values()}
        pending = [
            key for key, item in points.items() if item['kind'] == 'pre' and key not in paired
        ]
        return {
            'backend': self.backend,
            'source': str(self.source),
            'points': points,
            'open': pending,
        }

    def target(self, point):
        self.check_paths()
        with self.machine.db() as db:
            row = db.execute(
                'SELECT entries FROM rollback_points WHERE id=? AND source=? AND backend=?',
                (point, str(self.source), self.backend),
            ).fetchone()
        if not row:
            raise ValueError('Choose a rollback point for this folder and backend')
        return archive_tools.loads_strict(row[0])

    def preview(self, point):
        with self.machine.lock:
            target = self.target(point)
            live = inventory(self.source)
            changes = {'add': 0, 'replace': 0, 'remove': 0}
            paths = []
            for name in sorted(live.keys() | target.keys()):
                if live.get(name) == target.get(name):
                    continue
                kind = (
                    'add'
                    if name not in live
                    else 'remove'
                    if name not in target
                    else 'replace'
                )
                changes[kind] += 1
                if len(paths) < 20:
                    paths.append(f'{kind}  {name}')
            return {
                'changes': changes,
                'paths': paths,
                'source': str(self.source),
                'revision': fingerprint([point, str(self.source), live, target]),
            }

    def apply(self, point, body):
        with self.machine.lock:
            before = self.preview(point)
            if (
                not isinstance(body, dict)
                or body.get('confirm') != 'ROLL BACK'
                or body.get('revision') != before['revision']
            ):
                raise ValueError('Missing confirmation or changed folder. Preview again.')
            target = self.target(point)
            self.machine.verify(point)
            # Never recursively delete this location. After exchange it holds the original.
            holder = Path(tempfile.mkdtemp(prefix='.ltm-', dir=self.source.parent))
            stage = holder / 'tree'
            if self.backend == 'btrfs':
                frozen = self.machine.backups / point
                if inventory(frozen) != target:
                    raise ValueError('Btrfs snapshot differs from recorded version')
                snapshot(frozen, stage, readonly=False)
            else:
                archive_name = self.machine.detail(point)['archive']
                archive_path = self.machine.archive_path(archive_name)
                archive_tools.restore(archive_path, stage)
                for name, entry in target.items():
                    if name != '.':
                        archive_tools.safe_name(name)
                    if not isinstance(entry, list) or len(entry) != 2 or type(entry[0]) is not int:
                        raise ValueError('Invalid rollback entry metadata')
                    mode = entry[0]
                    if mode < 0 or mode > 0o777:
                        raise ValueError('Invalid permission bits in rollback metadata')
                    dest = stage / name
                    if dest.is_symlink():
                        raise ValueError('Refusing to change permissions on symlink')
                    dest.chmod(mode)
            if inventory(stage) != target:
                raise ValueError('Staged folder failed verification')
            safety = self.machine.create('Before rollback to ' + point[:12], kind='safety')
            if (
                fingerprint([point, str(self.source), self.target(safety['id']), target])
                != before['revision']
                or self.preview(point) != before
            ):
                raise ValueError('Source changed during rollback. Preview again.')
            exchange(self.source, stage)
            return {'safety': safety['id'], 'original': str(stage)}
