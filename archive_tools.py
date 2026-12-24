"""Create, verify, and restore file backups with SHA-256 manifests."""
import argparse
import errno
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import stat
import tarfile
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

LOG = logging.getLogger('backup')
MAX_MANIFEST = 16 * 1024 * 1024
MAX_ENTRIES = 100000
DEFAULT_MAX_BYTES = 10 * 1024**3
SHA256_RE = re.compile(r'^[a-f0-9]{64}$')


def reject_json_constant(value):
    """Reject non-standard JSON numeric constants such as NaN and Infinity."""
    raise ValueError(f'Invalid JSON constant: {value}')


def loads_strict(raw):
    """Decode UTF-8 JSON while rejecting NaN and Infinity constants."""
    text = raw.decode('utf-8') if isinstance(raw, (bytes, bytearray)) else raw
    return json.loads(text, parse_constant=reject_json_constant)


def safe_name(name):
    """Validate an archive-relative POSIX path without traversal or special characters."""
    if not isinstance(name, str) or not name or name == '.' or '\x00' in name or '\\' in name:
        raise ValueError(f'Unsafe archive path: {name!r}')
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or str(path) != name:
        raise ValueError(f'Unsafe archive path: {name!r}')
    return path


def digest_and_size(stream):
    """Return the SHA-256 hex digest and total byte count read from a binary stream."""
    h = hashlib.sha256()
    total = 0
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        h.update(block)
        total += len(block)
    return h.hexdigest(), total


def digest(stream):
    """Return the SHA-256 hex digest of a binary stream."""
    return digest_and_size(stream)[0]


def write_verified_file(path, source_stream, expected_sha256):
    """Write a regular file exclusively without following symlinks and verify its SHA-256."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    h = hashlib.sha256()
    try:
        with os.fdopen(fd, 'wb') as dst:
            for block in iter(lambda: source_stream.read(1024 * 1024), b''):
                h.update(block)
                dst.write(block)
    except BaseException:
        Path(path).unlink(missing_ok=True)
        raise
    if h.hexdigest() != expected_sha256:
        Path(path).unlink(missing_ok=True)
        raise ValueError(f'Checksum mismatch while restoring {path.name}')


def create(source, destination):
    """Create a verified tar.gz backup archive with a SHA-256 manifest."""
    source = Path(source).resolve(strict=True)
    destination = Path(destination).resolve()
    if not source.is_dir():
        raise ValueError('Source must be a directory')
    if destination == source or source in destination.parents:
        raise ValueError('Backup destination must be outside the source tree')
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination_resolved = destination.resolve(strict=True)
    if destination_resolved == source or source in destination_resolved.parents:
        raise ValueError('Backup destination must be outside the source tree')
    stamp = datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')
    name = f'backup-{stamp}-{uuid.uuid4().hex[:8]}.tar.gz'
    final = destination_resolved / name
    fd, temporary = tempfile.mkstemp(prefix='.backup-', dir=destination_resolved)
    os.close(fd)
    manifest = {
        'version': 1,
        'created_at': datetime.now(UTC).isoformat(),
        'files': {},
        'directories': [],
    }
    entry_count = 1  # manifest.json
    try:
        with tarfile.open(temporary, 'w:gz') as archive:
            for parent, dirs, files in os.walk(source, followlinks=False):
                dirs.sort()
                files.sort()
                for directory in list(dirs):
                    path = Path(parent) / directory
                    if path.is_symlink():
                        LOG.warning('Skipped symlink: %s', path.relative_to(source))
                        dirs.remove(directory)
                        continue
                    lstat_info = path.lstat()
                    if not stat.S_ISDIR(lstat_info.st_mode):
                        raise ValueError('Only regular files and directories are supported')
                    rel = path.relative_to(source).as_posix()
                    safe_name(rel)
                    entry_count += 1
                    if entry_count > MAX_ENTRIES:
                        raise ValueError('Archive exceeds configured entry limit')
                    manifest['directories'].append(rel)
                    info = tarfile.TarInfo('data/' + rel)
                    info.type, info.mode = tarfile.DIRTYPE, 0o700
                    archive.addfile(info)
                for filename in files:
                    path = Path(parent) / filename
                    # O_NOFOLLOW also rejects a file changed to a symlink between walk/open.
                    try:
                        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    except OSError as err:
                        if err.errno == errno.ELOOP or path.is_symlink():
                            LOG.warning('Skipped symlink: %s', path.relative_to(source))
                            continue
                        raise
                    with os.fdopen(handle, 'rb') as stream:
                        before = os.fstat(stream.fileno())
                        if not stat.S_ISREG(before.st_mode):
                            raise ValueError('Only regular files and directories are supported')
                        rel = path.relative_to(source).as_posix()
                        safe_name(rel)
                        entry_count += 1
                        if entry_count > MAX_ENTRIES:
                            raise ValueError('Archive exceeds configured entry limit')
                        checksum = digest(stream)
                        stream.seek(0)
                        info = tarfile.TarInfo('data/' + rel)
                        info.size, info.mode = before.st_size, 0o600
                        archive.addfile(info, stream)
                        after = os.fstat(stream.fileno())
                        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                            after.st_size,
                            after.st_mtime_ns,
                            after.st_ctime_ns,
                        ):
                            raise ValueError(f'Source changed during backup: {rel}')
                        manifest['files'][rel] = {'sha256': checksum, 'size': before.st_size}
            data = json.dumps(manifest, indent=2, allow_nan=False).encode('utf-8')
            if len(data) > MAX_MANIFEST:
                raise ValueError('Manifest exceeds maximum allowed size')
            info = tarfile.TarInfo('manifest.json')
            info.size, info.mode = len(data), 0o600
            archive.addfile(info, io.BytesIO(data))
        # Verify the written bytes before making the archive visible as complete.
        verify(temporary)
        os.replace(temporary, final)
        LOG.info('Backup created: %s (%d files)', final, len(manifest['files']))
        return final
    finally:
        Path(temporary).unlink(missing_ok=True)


def inspect_archive(archive, max_bytes):
    """Validate archive structure, limits, manifest schema, and SHA-256 digests."""
    if not isinstance(max_bytes, (int, float)) or not math.isfinite(max_bytes) or max_bytes <= 0:
        raise ValueError('Invalid archive size limit')
    members = {}
    total = 0
    for member in archive:
        safe_name(member.name)
        if (
            member.name in members
            or member.issym()
            or member.islnk()
            or not (member.isfile() or member.isdir())
            or member.size < 0
        ):
            raise ValueError('Duplicate path or unsupported archive entry')
        members[member.name] = member
        total += member.size
        if total > max_bytes or len(members) > MAX_ENTRIES:
            raise ValueError('Archive exceeds configured size or entry limit')
    member = members.get('manifest.json')
    if member is None or not member.isfile() or member.size > MAX_MANIFEST:
        raise ValueError('Missing or oversized manifest')
    with archive.extractfile(member) as stream:
        if stream is None:
            raise ValueError('Unable to read manifest stream')
        raw_manifest = stream.read(MAX_MANIFEST + 1)
    if len(raw_manifest) > MAX_MANIFEST:
        raise ValueError('Manifest exceeds maximum size')
    manifest = loads_strict(raw_manifest)
    if (
        not isinstance(manifest, dict)
        or type(manifest.get('version')) is not int
        or manifest['version'] != 1
        or not isinstance(manifest.get('files'), dict)
        or not isinstance(manifest.get('directories'), list)
    ):
        raise ValueError('Unsupported manifest')
    expected = {'manifest.json'}
    for directory in manifest['directories']:
        if not isinstance(directory, str):
            raise TypeError('Invalid directory manifest entry')
        safe_name(directory)
        name = 'data/' + directory
        if name in expected or name not in members or not members[name].isdir():
            raise ValueError('Directory manifest mismatch')
        expected.add(name)
    for name, record in manifest['files'].items():
        if not isinstance(name, str) or not isinstance(record, dict):
            raise TypeError('Invalid file manifest entry')
        safe_name(name)
        file_size = record.get('size')
        file_hash = record.get('sha256')
        if type(file_size) is not int or file_size < 0:
            raise ValueError('Invalid file size in manifest')
        if not isinstance(file_hash, str) or not SHA256_RE.fullmatch(file_hash):
            raise ValueError('Invalid SHA-256 digest in manifest')
        key = 'data/' + name
        member = members.get(key)
        if key in expected or member is None or not member.isfile() or member.size != file_size:
            raise ValueError('File manifest mismatch')
        with archive.extractfile(member) as stream:
            if stream is None:
                raise ValueError(f'Missing file stream: {name}')
            actual_hash, actual_size = digest_and_size(stream)
            if actual_size != file_size or actual_hash != file_hash:
                raise ValueError(f'Checksum mismatch: {name}')
        expected.add(key)
    file_set = set(manifest['files'])
    for rel in file_set | set(manifest['directories']):
        parent = PurePosixPath(rel).parent
        while str(parent) != '.':
            if str(parent) in file_set:
                raise ValueError('Archive file path collides with directory prefix')
            parent = parent.parent
    if set(members) != expected:
        raise ValueError('Archive contains unlisted entries')
    return manifest, members


def verify(path, max_bytes=DEFAULT_MAX_BYTES):
    """Verify an archive's manifest and member checksums."""
    with tarfile.open(path, 'r:gz') as archive:
        manifest, _ = inspect_archive(archive, max_bytes)
    LOG.info('Verified: %s (%d files)', path, len(manifest['files']))
    return manifest


def restore(path, target, max_bytes=DEFAULT_MAX_BYTES):
    """Restore a verified archive into a new target directory atomically."""
    # Do not resolve the final path: a dangling symlink must count as existing.
    target = Path(os.path.abspath(target))
    if target.exists() or target.is_symlink():
        raise ValueError('Restore target must not already exist')
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    stage = Path(tempfile.mkdtemp(prefix='.restore-', dir=target.parent))
    try:
        with tarfile.open(path, 'r:gz') as archive:
            manifest, members = inspect_archive(archive, max_bytes)
            for directory in manifest['directories']:
                (stage / directory).mkdir(parents=True, exist_ok=True, mode=0o700)
            for name, record in manifest['files'].items():
                output = stage / name
                output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with archive.extractfile(members['data/' + name]) as src:
                    if src is None:
                        raise ValueError(f'Missing archive stream: {name}')
                    write_verified_file(output, src, record['sha256'])
        # This tool is intended for directories controlled by the current user.
        if target.exists() or target.is_symlink():
            raise ValueError('Restore target appeared while restoring')
        stage.rename(target)
        LOG.info('Restore complete: %s', target)
        return target
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log-file', help='Append logs to a private local file')
    commands = parser.add_subparsers(dest='action', required=True)
    p = commands.add_parser('create')
    p.add_argument('source')
    p.add_argument('destination')
    for action in ('verify', 'restore'):
        p = commands.add_parser(action)
        p.add_argument('archive')
        if action == 'restore':
            p.add_argument('target')
        p.add_argument('--max-gib', type=float, default=10)
    args = parser.parse_args()
    os.umask(0o077)
    handlers = [logging.StreamHandler()]
    if args.log_file:
        if Path(args.log_file).is_symlink():
            raise SystemExit('Refusing to write log output to a symlink')
        handlers.append(logging.FileHandler(args.log_file))
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s',
        handlers=handlers,
    )
    try:
        if args.action == 'create':
            print(create(args.source, args.destination))
        elif args.action == 'verify':
            if not math.isfinite(args.max_gib) or args.max_gib <= 0:
                raise ValueError('--max-gib must be a positive finite number')
            verify(args.archive, args.max_gib * 1024**3)
        else:
            if not math.isfinite(args.max_gib) or args.max_gib <= 0:
                raise ValueError('--max-gib must be a positive finite number')
            restore(args.archive, args.target, args.max_gib * 1024**3)
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError) as error:
        LOG.error('%s failed: %s', args.action, error)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
