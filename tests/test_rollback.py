import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import rollback
from core import TimeMachine
from rollback import inventory
from server import timeline


class RollbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / 'data'
        self.m = TimeMachine(self.data, rollback='archive')
        self.r = self.m.rollback
        self.src = self.m.source
        (self.src / 'empty').mkdir()
        (self.src / 'run').write_bytes(b'old')
        (self.src / 'run').chmod(0o750)
        self.old = inventory(self.src)
        self.id = self.m.create('Before', 'pre')['id']
        (self.src / 'empty').rmdir()
        (self.src / 'run').write_bytes(b'new')
        (self.src / 'extra').touch()
        self.live = inventory(self.src)
        self.body = dict(self.r.preview(self.id), confirm='ROLL BACK')

    def test_exchange_and_undo(self):
        self.assertEqual(self.body['changes'], {'add': 1, 'remove': 1, 'replace': 1})
        result = self.r.apply(self.id, self.body)
        self.assertEqual(inventory(self.src), self.old)
        self.assertEqual(inventory(Path(result['original'])), self.live)
        r = TimeMachine(self.data, rollback='archive').rollback
        undo = result['safety']
        r.apply(undo, dict(r.preview(undo), confirm='ROLL BACK'))
        self.assertEqual(inventory(self.src), self.live)

    def test_stale_and_missing_confirmation(self):
        with self.assertRaises(ValueError):
            self.r.apply(self.id, self.r.preview(self.id))
        (self.src / 'new').touch()
        with self.assertRaises(ValueError):
            self.r.apply(self.id, self.body)
        self.assertTrue((self.src / 'new').exists())

    def test_corrupt_archive(self):
        (self.m.backups / self.m.detail(self.id)['archive']).write_bytes(b'bad')
        with self.assertRaises(ValueError):
            self.r.apply(self.id, self.body)
        self.assertEqual(inventory(self.src), self.live)

    def test_failed_safety_or_exchange(self):
        for where in ('core.archive_tools.create', 'rollback.exchange'):
            with patch(where, side_effect=OSError), self.assertRaises(OSError):
                self.r.apply(self.id, self.body)
            self.assertEqual(inventory(self.src), self.live)

    def test_pairing_and_timeline(self):
        self.m.create('After', 'post', self.id)
        with self.assertRaises(ValueError):
            self.m.create('Duplicate', 'post', self.id)
        stop = Mock()
        stop.wait.side_effect = [False, True]
        timeline(self.m, stop)
        stop.wait.assert_called_with(3600)
        self.assertEqual(self.r.info()['points'][self.m.snapshots()[0]['id']]['kind'], 'timeline')

    def test_different_source_and_legacy_snapshot(self):
        other = self.data.parent / 'other'
        other.mkdir()
        with self.assertRaises(ValueError):
            TimeMachine(self.data, other, 'archive').rollback.preview(self.id)
        legacy = TimeMachine(self.data).create()['id']
        with self.assertRaises(ValueError):
            self.r.preview(legacy)

    def test_refuse_links_hardlinks_and_special_bits(self):
        (self.src / 'link').symlink_to('run')
        with self.assertRaises(ValueError):
            self.r.apply(self.id, self.body)
        (self.src / 'link').unlink()

        os.link(self.src / 'run', self.src / 'hardlink')
        with self.assertRaises(ValueError):
            inventory(self.src)
        (self.src / 'hardlink').unlink()

        (self.src / 'run').chmod(0o4750)
        with self.assertRaises(ValueError):
            inventory(self.src)

    def test_missing_btrfs_binary_raises_file_not_found(self):
        with patch('rollback.shutil.which', return_value=None), self.assertRaises(FileNotFoundError):
            rollback.snapshot(self.src, self.data / 'snap')

    @unittest.skipUnless(os.getenv('LTM_BTRFS_TEST_DIR'), 'requires writable Btrfs test directory')
    def test_native(self):
        # Leave subvolumes in a unique test directory for manual inspection.
        root = Path(tempfile.mkdtemp(dir=os.environ['LTM_BTRFS_TEST_DIR']))
        print('Btrfs test workspace:', root)
        src = root / 'work'
        subprocess.run(['btrfs', 'subvolume', 'create', src], check=True)
        m = TimeMachine(root / 'storage', src, 'btrfs')
        (src / 'file').write_text('one')
        point = m.create()['id']
        (src / 'file').write_text('two')
        result = m.rollback.apply(point, dict(m.rollback.preview(point), confirm='ROLL BACK'))
        self.assertEqual((src / 'file').read_text(), 'one')
        self.assertEqual((Path(result['original']) / 'file').read_text(), 'two')
