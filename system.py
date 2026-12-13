#!/usr/bin/python3 -I
"""Linux Time Machine system snapshots and offline whole-disk images."""
import argparse
import csv
from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import uuid


def command(*args):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE,
                          env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'}).stdout


def stamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]


def mounts():
    return json.loads(command('findmnt', '--json', '--list', '--output',
                              'TARGET,SOURCE,FSTYPE'))['filesystems']


def configs():
    output = command('snapper', '--csvout', '--no-headers', '--separator', ',',
                     'list-configs', '--columns', 'config,subvolume')
    result = {}
    for name, path in csv.reader(io.StringIO(output)):
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', name) or not path.startswith('/'):
            raise ValueError('Unexpected Snapper configuration')
        result[name] = path
    if list(result.values()).count('/') != 1:
        raise ValueError('Configure exactly one Snapper profile for / first')
    return result


def plan(profiles, filesystems):
    root = next(name for name, path in profiles.items() if path == '/')
    print('Live snapshot set (sequential):')
    for name, path in profiles.items():
        print(f'  {name}: {path}')
    print('Other mounts outside these snapshot roots (including boot and data):')
    for fs in filesystems:
        target = Path(fs['target'])
        if str(target) in profiles.values() or any(
                target.is_relative_to(p) for p in ('/proc', '/sys', '/dev', '/run')):
            continue
        print(f"  {target} [{fs['fstype']}]")
    print('Nested subvolumes need their own profile even if they are not mount points.')
    return root


def check_boot(cmdline, fstab):
    options = [arg for arg in cmdline.split() if arg.startswith('rootflags=')]
    for line in fstab.splitlines():
        fields = line.split('#', 1)[0].split()
        if len(fields) >= 4 and fields[1] == '/':
            options.append(fields[3])
    if any(re.search(r'(?:^|,|=)subvol(?:id)?=', item) for item in options):
        raise ValueError('Explicit root subvolume detected. Use your boot manager recovery procedure')


def overview(profiles, filesystems):
    """Return only root snapshot IDs for the desktop rollback picker."""
    root = next(name for name, path in profiles.items() if path == '/')
    output = command('snapper', '-c', root, '--csvout', '--no-headers', '--separator', ',',
                     'list', '--columns', 'number,date,description')
    rows = []
    for raw, date, description in csv.reader(io.StringIO(output)):
        number = int(raw.strip(' *+-'))
        if number > 0:
            rows.append([number, date, description])
    excluded = [fs['target'] for fs in filesystems if fs['target'] not in profiles.values()
                and not any(Path(fs['target']).is_relative_to(p)
                            for p in ('/proc', '/sys', '/dev', '/run'))]
    root_type = next(fs['fstype'] for fs in filesystems if fs['target'] == '/')
    return dict(root=root, filesystem=root_type, profiles=profiles, other=excluded,
                snapshots=sorted(rows, reverse=True))


def live(action, number=None, confirm=None, expected=None):
    profiles = configs()
    filesystems = mounts()
    if action == 'overview':
        print(json.dumps(overview(profiles, filesystems)))
        return
    root = plan(profiles, filesystems)
    if action == 'plan':
        return
    if action == 'list':
        for name in profiles:
            print(f'\n{name}:')
            print(command('snapper', '-c', name, 'list'))
        return
    if action == 'rollback':
        if not any(fs['target'] == '/' and fs['fstype'] == 'btrfs' for fs in filesystems):
            raise ValueError('Root rollback requires a compatible Btrfs boot configuration')
        if number is None or number <= 0:
            raise ValueError('Select a positive root snapshot number')
        print(command('snapper', '-c', root, 'list'))
        print(f'Only / ({root}) will be rolled back to #{number}. Separate volumes remain unchanged.')
        if confirm != f'ROOT-{number}':
            raise ValueError(f'Check boot support and the list above, then pass --confirm ROOT-{number}')
        if expected is not None:
            current = overview(profiles, filesystems)
            if not any(json.dumps([root, *row]) == expected and row[0] == number
                       for row in current['snapshots']):
                raise ValueError('Snapshot selection changed. Refresh the list.')
        check_boot(Path('/proc/cmdline').read_text(), Path('/etc/fstab').read_text())
        print(command('snapper', '-c', root, 'rollback', str(number)))
        print('Snapper completed. Check boot configuration before rebooting manually.')
        return
    group = 'ltm-' + stamp()
    print('Snapshot set:', group, flush=True)
    for name in [root] + sorted(profiles.keys() - {root}):
        print('Capturing', name, flush=True)
        result = command('snapper', '-c', name, 'create', '--type', 'single',
                         '--read-only', '--print-number', '--description', group).strip()
        if not result.isdecimal() or int(result) < 1:
            raise ValueError(f'Check snapper -c {name} list for {group}')
        print(f'  {name} #{result}', flush=True)
    print('Completed all configured profiles:', group)


def disk_info(device):
    device = Path(device).resolve(strict=True)
    if not device.is_block_device():
        raise ValueError(f'{device} is not a block device')
    rows = json.loads(command('lsblk', '--json', '--bytes', '--tree', '--output',
                              'PATH,TYPE,SIZE,LOG-SEC,MOUNTPOINTS', str(device)))['blockdevices']
    if len(rows) != 1 or rows[0]['type'] != 'disk' or rows[0]['path'] != str(device):
        raise ValueError('Select a whole disk, not a partition or mapped device')
    disk = rows[0]
    for node in [disk, *disk.get('children', [])]:
        if (any(node.get('mountpoints') or []) or
                (node is not disk and (node['type'] != 'part' or node.get('children')))):
            raise ValueError(f"{node['path']} is mounted, active or mapped. Use offline rescue media.")
    return disk


def open_disk(device):
    # The kernel refuses an exclusive claim on a device held by a mounted filesystem.
    fd = os.open(device, os.O_RDONLY | os.O_EXCL | os.O_NOFOLLOW)
    try:
        if not stat.S_ISBLK(os.fstat(fd).st_mode):
            raise ValueError('Disk changed during preflight')
        size = struct.unpack('=Q', fcntl.ioctl(fd, 0x80081272, bytes(8)))[0]  # BLKGETSIZE64
        return os.fdopen(fd, 'rb', buffering=0), size
    except BaseException:
        os.close(fd)
        raise


def copy_disk(source, path, size):
    digest = hashlib.sha256()
    remaining = size
    with path.open('xb') as output:
        while remaining:
            data = source.read(min(8 * 1024**2, remaining))
            if not data:
                raise ValueError('Disk read ended early')
            output.write(data)
            digest.update(data)
            remaining -= len(data)
        output.flush()
        os.fsync(output.fileno())
    return digest.hexdigest()


def verify(folder):
    manifest = json.loads((folder / 'manifest.json').read_text())
    if manifest['format'] != 'ltm-raw-1' or not manifest['disks']:
        raise ValueError('Unknown or empty image set')
    for index, record in enumerate(manifest['disks']):
        path = folder / f'disk-{index}.img'
        if path.is_symlink() or not path.is_file() or path.stat().st_size != record['size']:
            raise ValueError(f'Invalid image or size: {path}')
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != record['sha256']:
                raise ValueError(f'Checksum mismatch: {path}')
        print('Verified', path.name, record['path'], record['size'], 'bytes')


def image(destination, devices):
    destination = destination.resolve(strict=True)
    if not os.path.ismount(destination) or destination == Path('/'):
        raise ValueError('Specify the mount point of a separate backup filesystem')
    disks = [disk_info(d) for d in devices]
    if len({d['path'] for d in disks}) != len(disks):
        raise ValueError('Duplicate source disk')
    if shutil.disk_usage(destination).free < sum(d['size'] for d in disks) + 1024**2:
        raise ValueError('Insufficient space for uncompressed disk images')
    final = destination / ('ltm-' + stamp())
    stage = final.with_suffix('.incomplete')
    with ExitStack() as stack:
        sources = []
        for disk in disks:
            stream, size = open_disk(disk['path'])
            sources.append(stack.enter_context(stream))
            if size != disk['size'] or size <= 0:
                raise ValueError('Disk size changed during preflight')
        stage.mkdir(mode=0o700)
        print('Writing', stage, flush=True)
        for index, (disk, source) in enumerate(zip(disks, sources)):
            print('Imaging', disk['path'], flush=True)
            disk['sha256'] = copy_disk(source, stage / f'disk-{index}.img', disk['size'])
        with (stage / 'manifest.json').open('x') as meta:
            json.dump({'format': 'ltm-raw-1', 'disks': disks}, meta, indent=2)
            meta.flush()
            os.fsync(meta.fileno())
        verify(stage)
        stage.rename(final)
    print('Verified image set:', final)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for name in ('plan', 'snapshot', 'list'):
        commands.add_parser(name, help={'plan': 'Show configured volumes and other mounts',
            'snapshot': 'Snapshot / and all other Snapper profiles',
            'list': 'List snapshots by profile'}[name])
    commands.add_parser('overview', help='Print system coverage and root snapshots as JSON')
    roll = commands.add_parser('rollback', help='Preview or request Snapper root rollback')
    roll.add_argument('number', type=int)
    roll.add_argument('--confirm')
    roll.add_argument('--expected', help=argparse.SUPPRESS)
    capture = commands.add_parser('image', help='Image offline disks to a separate mounted filesystem')
    capture.add_argument('destination', type=Path)
    capture.add_argument('disks', nargs='+')
    commands.add_parser('verify', help='Recheck a whole-disk set').add_argument('folder', type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == 'verify':
        verify(args.folder)
    elif os.geteuid() != 0:
        parser.error('Run system operations as root from a trusted checkout with python3 -I')
    elif args.action == 'image':
        image(args.destination, args.disks)
    else:
        live(args.action, getattr(args, 'number', None), getattr(args, 'confirm', None),
             getattr(args, 'expected', None))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        sys.exit(f'Stopped: {error}. Check for partial snapshots or incomplete images before retrying.')
