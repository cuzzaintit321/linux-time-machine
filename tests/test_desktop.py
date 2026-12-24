import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import system

try:
    import desktop
except ImportError:
    desktop = None


class DesktopTests(unittest.TestCase):
    def test_overview(self):
        with patch('system.command', return_value='0,,current\n8*,today,"before, patch"\n'):
            info = system.overview(
                {'root': '/', 'data': '/data'},
                [{'target': '/', 'fstype': 'btrfs'}, {'target': '/boot'}, {'target': '/data'}],
            )
        self.assertEqual(info['other'], ['/boot'])
        self.assertEqual(info['snapshots'], [[8, 'today', 'before, patch']])

    def test_stale_selection(self):
        with (
            patch('system.configs', return_value={'root': '/'}),
            patch('system.mounts', return_value=[{'target': '/', 'fstype': 'btrfs'}]),
            patch('system.command', return_value='7,today,new') as run,
        ):
            with self.assertRaisesRegex(ValueError, 'selection changed'):
                system.live('rollback', 7, 'ROOT-7', json.dumps(['root', 7, 'today', 'old']))
            self.assertFalse(any('rollback' in args.args for args in run.call_args_list))

    def test_install_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(['sh', 'install.sh'], check=True, env=dict(os.environ, DESTDIR=tmp))
            base = Path(tmp) / 'usr/local'
            for src, dest in [
                ('desktop.py', 'bin/linux-time-machine'),
                ('system.py', 'lib/linux-time-machine/system.py'),
            ]:
                self.assertEqual((base / dest).read_bytes(), Path(src).read_bytes())
                self.assertTrue(os.access(base / dest, os.X_OK))
            self.assertTrue((base / 'share/applications/linux-time-machine.desktop').is_file())

    @unittest.skipUnless(desktop, 'Python Tk required')
    def test_confirmation(self):
        row = [8, 'today', 'before, patch']
        with self.assertRaises(ValueError):
            desktop.rollback_args('root', row, 'ROOT-7')
        args = desktop.rollback_args('root', row, 'ROOT-8')
        self.assertEqual(args[:4], ['/usr/bin/pkexec', desktop.HELPER, 'rollback', '8'])
        self.assertEqual(json.loads(args[-1]), ['root', *row])

    @unittest.skipUnless(desktop, 'Python Tk required')
    def test_disk_selection(self):
        data = {
            'blockdevices': [
                {
                    'type': 'disk',
                    'path': '/dev/test',
                    'size': 1024,
                    'children': [{'type': 'part', 'mountpoints': ['/']}],
                },
                {'type': 'disk', 'path': '/dev/other', 'size': 1024},
            ]
        }
        with patch('desktop.subprocess.check_output', return_value=json.dumps(data)):
            self.assertEqual([row[-1] for row in desktop.disks()], ['In use', 'Available'])
        with patch('desktop.shutil.which', return_value=None), self.assertRaises(FileNotFoundError):
            list(desktop.disks())

    @unittest.skipUnless(desktop, 'Python Tk required')
    def test_native_window(self):
        if not os.environ.get('DISPLAY'):
            if not shutil.which('Xvfb'):
                self.skipTest('Requires Xvfb or a display')
            with tempfile.TemporaryFile() as log:
                x = subprocess.Popen(
                    ['Xvfb', '-displayfd', '1', '-nolisten', 'tcp'],
                    stdout=subprocess.PIPE,
                    stderr=log,
                    text=True,
                )
                self.addCleanup(x.stdout.close)
                self.addCleanup(x.wait, timeout=5)
                self.addCleanup(x.terminate)
                display = x.stdout.readline().strip()
                self.assertTrue(display.isdigit())
                self.enterContext(patch.dict(os.environ, DISPLAY=':' + display))
        win = desktop.tk.Tk()
        self.addCleanup(win.destroy)
        app = desktop.App(win)
        info = {
            'root': 'root',
            'filesystem': 'btrfs',
            'profiles': {'root': '/'},
            'other': ['/boot'],
            'snapshots': [[9, 'today', 'checkpoint']],
        }
        with patch(
            'desktop.subprocess.run',
            return_value=subprocess.CompletedProcess([], 0, json.dumps(info), ''),
        ) as run:
            app.refresh()
            deadline = time.monotonic() + 4
            while app.busy and time.monotonic() < deadline:
                win.update()
                time.sleep(0.02)
            self.assertFalse(app.busy)
            self.assertEqual(app.history.get_children(), ('9',))
            app.history.selection_set('9')
            win.update()
            self.assertFalse(app.rollback_btn.instate(['disabled']))
            with patch('desktop.simpledialog.askstring', return_value=None):
                app.rollback_btn.invoke()
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-1], 'overview')
