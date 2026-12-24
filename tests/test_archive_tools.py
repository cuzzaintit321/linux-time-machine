import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path

import archive_tools


def _write_raw_tar(path, entries):
    with tarfile.open(path, 'w:gz') as archive:
        for name, kind, payload in entries:
            info = tarfile.TarInfo(name)
            info.type = kind
            if kind == tarfile.DIRTYPE:
                info.mode = 0o700
                archive.addfile(info)
            elif kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                info.linkname = payload
                archive.addfile(info)
            else:
                info.mode = 0o600
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))


class ArchiveToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_safe_name_rejects_traversal_and_special_paths(self):
        bad = [
            '',
            '.',
            '..',
            '../outside',
            'a/../b',
            '/etc/passwd',
            'a\\b',
            'a\x00b',
            './a',
            'a/',
            'a//b',
            123,
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                archive_tools.safe_name(value)
        self.assertEqual(str(archive_tools.safe_name('dir/file.txt')), 'dir/file.txt')

    def test_create_skips_symlinks_and_rejects_fifo(self):
        src = self.root / 'src'
        dst = self.root / 'dst'
        src.mkdir()
        (src / 'ok.txt').write_text('hello')
        (src / 'sym').symlink_to('ok.txt')
        symdir = src / 'symdir'
        symdir.symlink_to(self.root)
        archive = archive_tools.create(src, dst)
        manifest = archive_tools.verify(archive)
        self.assertEqual(list(manifest['files']), ['ok.txt'])
        self.assertEqual(manifest['directories'], [])

        os.mkfifo(src / 'pipe')
        with self.assertRaises(ValueError):
            archive_tools.create(src, dst)

    def test_inspect_rejects_tar_slip_links_and_bad_manifests(self):
        content = b'hello'
        digest = hashlib.sha256(content).hexdigest()
        valid_manifest = {
            'version': 1,
            'created_at': '2026-01-01T00:00:00+00:00',
            'files': {'ok.txt': {'sha256': digest, 'size': len(content)}},
            'directories': [],
        }

        cases = [
            [
                ('../escape.txt', tarfile.REGTYPE, b'x'),
                ('manifest.json', tarfile.REGTYPE, json.dumps(valid_manifest).encode()),
            ],
            [
                ('data/ok.txt', tarfile.REGTYPE, content),
                ('data/link', tarfile.SYMTYPE, '/etc/passwd'),
                ('manifest.json', tarfile.REGTYPE, json.dumps(valid_manifest).encode()),
            ],
            [
                ('data/ok.txt', tarfile.REGTYPE, content),
                ('data/hard', tarfile.LNKTYPE, 'data/ok.txt'),
                ('manifest.json', tarfile.REGTYPE, json.dumps(valid_manifest).encode()),
            ],
            [
                ('data/ok.txt', tarfile.REGTYPE, content),
                (
                    'manifest.json',
                    tarfile.REGTYPE,
                    b'{"version":1,"files":{"ok.txt":{"size":NaN}},"directories":[]}',
                ),
            ],
            [
                ('data/ok.txt', tarfile.REGTYPE, content),
                (
                    'manifest.json',
                    tarfile.REGTYPE,
                    json.dumps(
                        {
                            'version': True,
                            'files': {'ok.txt': {'sha256': digest, 'size': len(content)}},
                            'directories': [],
                        }
                    ).encode(),
                ),
            ],
            [
                ('data/foo', tarfile.REGTYPE, b'a'),
                ('data/foo/bar', tarfile.REGTYPE, b'b'),
                (
                    'manifest.json',
                    tarfile.REGTYPE,
                    json.dumps(
                        {
                            'version': 1,
                            'files': {
                                'foo': {'sha256': hashlib.sha256(b'a').hexdigest(), 'size': 1},
                                'foo/bar': {'sha256': hashlib.sha256(b'b').hexdigest(), 'size': 1},
                            },
                            'directories': [],
                        }
                    ).encode(),
                ),
            ],
        ]
        for idx, entries in enumerate(cases):
            archive_path = self.root / f'bad-{idx}.tar.gz'
            _write_raw_tar(archive_path, entries)
            with self.subTest(case=idx), self.assertRaises(ValueError):
                archive_tools.verify(archive_path)

    def test_inspect_enforces_max_bytes(self):
        src = self.root / 'src'
        dst = self.root / 'dst'
        src.mkdir()
        (src / 'big.bin').write_bytes(b'x' * 4096)
        archive = archive_tools.create(src, dst)
        with self.assertRaises(ValueError):
            archive_tools.verify(archive, max_bytes=1024)

    def test_restore_refuses_dangling_symlink_target(self):
        src = self.root / 'src'
        dst = self.root / 'dst'
        src.mkdir()
        (src / 'file.txt').write_text('safe')
        archive = archive_tools.create(src, dst)
        dangling = self.root / 'dangling'
        dangling.symlink_to(self.root / 'nonexistent')
        with self.assertRaises(ValueError):
            archive_tools.restore(archive, dangling)

        restored = self.root / 'restored'
        archive_tools.restore(archive, restored)
        self.assertEqual((restored / 'file.txt').read_text(), 'safe')

    def test_cli_rejects_bad_max_gib_and_symlink_log(self):
        log_link = self.root / 'log-link'
        log_link.symlink_to(self.root / 'real-log')
        with self.assertRaises(SystemExit):
            archive_tools.os.sys.argv = ['archive_tools.py', '--log-file', str(log_link), 'verify', 'x']
            archive_tools.main()

        archive_tools.os.sys.argv = ['archive_tools.py', 'verify', 'x', '--max-gib', 'NaN']
        self.assertEqual(archive_tools.main(), 1)
