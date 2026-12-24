import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import call, patch

import system


class SystemTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        output = io.StringIO()
        cm = redirect_stdout(output)
        cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)
        self.output = output
        self.mounts = [
            {'target': '/', 'fstype': 'btrfs'},
            {'target': '/boot/efi', 'fstype': 'vfat'},
        ]

    def test_command_allowlist_and_missing_binary(self):
        with self.assertRaises(ValueError):
            system.command('rm', '-rf', '/')
        with patch('system.shutil.which', return_value=None), self.assertRaises(FileNotFoundError):
            system.command('lsblk')

    def test_all_profiles_and_coverage(self):
        with patch(
            'system.command',
            side_effect=[
                'os,/\nusers,/home\n',
                json.dumps({'filesystems': self.mounts}),
                '41\n',
                '7\n',
            ],
        ) as run:
            system.live('snapshot')
        self.assertIn('/boot/efi', self.output.getvalue())
        root, home = [entry.args for entry in run.call_args_list[-2:]]
        self.assertEqual((root[2], home[2]), ('os', 'users'))
        self.assertIn('--read-only', root)
        self.assertEqual(root[-1], home[-1])

    def test_missing_root(self):
        with patch('system.command', return_value='home,/home\n'), self.assertRaises(ValueError):
            system.live('snapshot')

    def test_partial_set_fails(self):
        with (
            patch('system.configs', return_value={'root': '/', 'home': '/home'}),
            patch('system.mounts', return_value=self.mounts),
            patch(
                'system.command',
                side_effect=['21', subprocess.CalledProcessError(1, 'snapper')],
            ),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            system.live('snapshot')
        self.assertIn('root #21', self.output.getvalue())
        self.assertNotIn('Completed', self.output.getvalue())

    def test_rollback_requires_specific_confirmation(self):
        with (
            patch('system.configs', return_value={'os': '/'}),
            patch('system.mounts', return_value=self.mounts),
            patch('system.command', return_value='') as run,
            patch('system.Path.read_text', return_value=''),
        ):
            with self.assertRaises(ValueError):
                system.live('rollback', 42, 'ROOT-41')
            run.assert_called_once_with('snapper', '-c', 'os', 'list')
            system.live('rollback', 42, 'ROOT-42')
            self.assertEqual(run.call_args, call('snapper', '-c', 'os', 'rollback', '42'))

    def test_pinned_root(self):
        for args in [('rootflags=rw,subvol=@', ''), ('', 'UUID=x / btrfs subvolid=5 0 0')]:
            with self.assertRaises(ValueError):
                system.check_boot(*args)
        system.check_boot('quiet', 'UUID=x /home btrfs subvol=home 0 0')

    def test_refuse_active_or_partial_disk(self):
        device = self.folder / 'disk'
        device.touch()
        for kind, children in [
            ('part', []),
            ('disk', [{'path': 'p1', 'type': 'part', 'mountpoints': ['/']}]),
            ('disk', [{'path': 'dm', 'type': 'crypt', 'mountpoints': [None]}]),
        ]:
            info = {'blockdevices': [{'path': str(device), 'type': kind, 'children': children}]}
            with (
                patch('system.Path.is_block_device', return_value=True),
                patch('system.command', return_value=json.dumps(info)),
                self.assertRaises(ValueError),
            ):
                system.disk_info(device)

    def test_whole_disk_round_trip(self):
        data = [b'partition-table' + bytes(4096) + b'EFI', b'encrypted-volume']
        disks = [{'path': f'/dev/test{i}', 'size': len(d)} for i, d in enumerate(data)]
        with (
            patch('system.os.path.ismount', return_value=True),
            patch('system.disk_info', side_effect=disks),
            patch('system.open_disk', side_effect=[(io.BytesIO(d), len(d)) for d in data]),
        ):
            system.image(self.folder, ['a', 'b'])
        (folder,) = self.folder.iterdir()
        for i, original in enumerate(data):
            self.assertEqual((folder / f'disk-{i}.img').read_bytes(), original)
        (folder / 'disk-0.img').write_bytes(bytes(len(data[0])))
        with self.assertRaisesRegex(ValueError, 'Checksum'):
            system.verify(folder)

    def test_verify_rejects_symlinks_and_malformed_manifests(self):
        img_dir = self.folder / 'imgset'
        img_dir.mkdir()
        (img_dir / 'real.json').write_text('{"format": "ltm-raw-1", "disks": []}')
        (img_dir / 'manifest.json').symlink_to(img_dir / 'real.json')
        with self.assertRaises(OSError):
            system.verify(img_dir)

        (img_dir / 'manifest.json').unlink()
        (img_dir / 'manifest.json').write_text(
            '{"format": "ltm-raw-1", "disks": [{"path": "/dev/a", "size": NaN, "sha256": "'
            + '0' * 64
            + '"}]}'
        )
        with self.assertRaises(ValueError):
            system.verify(img_dir)

    def test_short_read_never_publishes(self):
        with (
            patch('system.os.path.ismount', return_value=True),
            patch('system.disk_info', return_value={'path': '/dev/a', 'size': 123}),
            patch('system.open_disk', return_value=(io.BytesIO(b'ab'), 123)),
            self.assertRaises(ValueError),
        ):
            system.image(self.folder, ['a'])
        self.assertEqual(next(self.folder.iterdir()).suffix, '.incomplete')
