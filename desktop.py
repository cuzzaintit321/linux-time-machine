#!/usr/bin/python3 -I
"""Native Linux Time Machine desktop client. No server or network listener."""
# subprocess invokes fixed /usr/bin/pkexec and lsblk binaries with shell=False.
import json
import os
import queue
import shutil
import subprocess  # nosec B404
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

HELPER = '/usr/local/lib/linux-time-machine/system.py'
SAFE_PATH = '/usr/sbin:/usr/bin:/sbin:/bin'
NAVY, INK, MUTED, GREEN, BG = '#102939', '#153449', '#476176', '#006e60', '#eff4f6'


def _reject_json_constant(value):
    raise ValueError(f'Invalid JSON constant: {value}')


def privileged(*args):
    """Build an argv list invoking the privileged helper through Polkit pkexec."""
    return ['/usr/bin/pkexec', HELPER, *args]


def rollback_args(profile, row, confirmation):
    """Validate typed rollback confirmation and construct helper arguments."""
    number = str(row[0])
    if not number.isdecimal() or int(number) < 1 or confirmation != 'ROOT-' + number:
        raise ValueError('Confirmation did not match. No changes made.')
    return privileged(
        'rollback',
        number,
        '--confirm',
        confirmation,
        '--expected',
        json.dumps([profile, *row], allow_nan=False),
    )


def disks():
    """Return whole-disk inventory and availability from lsblk without a shell."""
    lsblk = shutil.which('lsblk', path=SAFE_PATH)
    if not lsblk:
        raise FileNotFoundError('lsblk utility not found')
    # Fixed lsblk binary resolved from SAFE_PATH with static arguments.
    raw = subprocess.check_output(  # nosec B603
        [lsblk, '--json', '--bytes', '--tree', '--output', 'PATH,TYPE,SIZE,MODEL,MOUNTPOINTS'],
        text=True,
        shell=False,  # nosec B603
        stdin=subprocess.DEVNULL,
        timeout=15,
    )
    for disk in json.loads(raw, parse_constant=_reject_json_constant)['blockdevices']:
        if disk['type'] != 'disk':
            continue
        children = disk.get('children', [])
        active = any(
            node.get('mountpoints') and any(node['mountpoints']) for node in [disk, *children]
        )
        active |= any(n['type'] != 'part' or n.get('children') for n in children)
        yield (
            disk['path'],
            disk.get('model') or '—',
            f"{disk['size']/2**30:.1f} GiB",
            'In use' if active else 'Available',
        )


class App:
    def __init__(self, win):
        self.win = win
        win.title('Linux Time Machine')
        win.geometry('950x720')
        win.minsize(780, 620)
        win.configure(bg=BG)
        win.protocol('WM_DELETE_WINDOW', self.close)
        self.busy = False
        self.events = queue.Queue()
        self.buttons = []
        self.info = None
        self.rows = {}
        self.last_image = None
        style = ttk.Style(win)
        style.theme_use('clam')
        style.configure('.', font=('Sans', 10), background=BG, foreground=INK)
        style.configure('TButton', padding=(12, 8))
        style.configure('Primary.TButton', background=GREEN, foreground='white')
        style.map('Primary.TButton', background=[('disabled', '#67857e'), ('active', '#005349')])
        style.configure('TNotebook.Tab', padding=(16, 9))
        style.configure('Treeview', rowheight=29, background='white', fieldbackground='white')
        style.map('Treeview', background=[('selected', GREEN)], foreground=[('selected', 'white')])
        style.configure('Treeview.Heading', font=('Sans', 10, 'bold'))
        head = tk.Frame(win, bg=NAVY, padx=24, pady=15)
        head.pack(fill='x')
        tk.Label(
            head, text='Linux Time Machine', bg=NAVY, fg='white', font=('Sans', 19, 'bold')
        ).pack(side='left')
        self.status = tk.Label(head, text='Ready', bg=NAVY, fg='#99ead7', font=('Sans', 11))
        self.status.pack(side='right')
        self.progress = ttk.Progressbar(win, mode='indeterminate', maximum=100)
        self.progress.pack(fill='x')
        self.log = ScrolledText(
            win,
            height=6,
            state='disabled',
            bg=NAVY,
            fg='#d5ecef',
            wrap='word',
            padx=10,
            pady=8,
            font=('Monospace', 10),
        )
        self.log.pack(side='bottom', fill='x', padx=20, pady=(4, 16))
        ttk.Label(win, text='Activity').pack(side='bottom', anchor='w', padx=20)
        tabs = ttk.Notebook(win)
        tabs.pack(fill='both', expand=True, padx=20, pady=12)
        system = ttk.Frame(tabs, padding=14)
        offline = ttk.Frame(tabs, padding=14)
        tabs.add(system, text='System snapshots')
        tabs.add(offline, text='Disk images')
        self.scope = ttk.Label(
            system,
            text='Load the Snapper profiles and root snapshot history to begin.',
            wraplength=690,
            justify='left',
        )
        self.scope.pack(anchor='w', pady=(0, 10))
        bar = self.bar(system)
        self.button(bar, 'Load snapshots', self.refresh)
        self.button(bar, 'View coverage', self.coverage)
        self.create_btn = self.button(bar, 'Take snapshot', self.capture, True)
        self.rollback_btn = self.button(bar, 'Roll back root…', self.rollback)
        self.history = self.table(
            system, [('Root #', 90), ('Created', 230), ('Description', 350)]
        )
        self.history.bind('<<TreeviewSelect>>', lambda _: self.controls())
        ttk.Label(
            offline,
            text='Use rescue media for the installed OS. Select one or more offline disks. '
            'The destination must be a separate mounted filesystem.',
            wraplength=690,
        ).pack(anchor='w')
        bar = self.bar(offline)
        self.button(bar, 'Scan disks', self.scan)
        self.button(bar, 'Create image set…', self.image, True)
        self.button(bar, 'Verify image set…', self.verify)
        self.devices = self.table(
            offline,
            [('Device', 180), ('Model', 230), ('Capacity', 130), ('Status', 140)],
            multiple=True,
        )
        self.write(
            'System operations request administrator approval through your desktop. '
            'No snapshots are taken on startup.'
        )
        self.controls()

    def bar(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=8)
        return bar

    def button(self, bar, label, callback, primary=False):
        btn = ttk.Button(
            bar,
            text=label,
            command=callback,
            style='Primary.TButton' if primary else 'TButton',
        )
        btn.pack(side='left', padx=(0, 8))
        self.buttons.append(btn)
        return btn

    def table(self, parent, columns, multiple=False):
        fields = [name for name, _ in columns]
        tree = ttk.Treeview(
            parent,
            columns=fields,
            show='headings',
            selectmode='extended' if multiple else 'browse',
            height=6,
        )
        scroll = ttk.Scrollbar(parent, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        tree.pack(fill='both', expand=True)
        for name, width in columns:
            tree.heading(name, text=name, anchor='w')
            tree.column(name, width=width, minwidth=65)
        return tree

    def write(self, message):
        self.log.configure(state='normal')
        self.log.insert('end', message.rstrip() + '\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def controls(self):
        for button in self.buttons:
            button.configure(state='disabled' if self.busy else 'normal')
        if self.busy or not self.info:
            self.create_btn.configure(state='disabled')
        if (
            self.busy
            or not self.info
            or self.info['filesystem'] != 'btrfs'
            or not self.history.selection()
        ):
            self.rollback_btn.configure(state='disabled')

    def close(self):
        if self.busy:
            messagebox.showinfo('Operation running', 'Wait for the active operation to finish.')
        else:
            self.win.destroy()

    def run(self, label, args, callback=None, timeout=300):
        if self.busy:
            return
        self.busy = True
        self.controls()
        self.progress.start(12)
        self.status.configure(text=label)
        self.write(label + '…')

        def worker():
            try:
                # Runs /usr/bin/pkexec with fixed HELPER path and validated arguments.
                proc = subprocess.run(  # nosec B603
                    args,
                    check=False,
                    shell=False,  # nosec B603
                    text=True,
                    errors='replace',
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    timeout=timeout,
                )
                self.events.put((proc.returncode, proc.stdout, proc.stderr))
            except (OSError, subprocess.SubprocessError) as error:
                self.events.put((1, '', str(error)))

        def finish():
            try:
                code, output, error = self.events.get_nowait()
            except queue.Empty:
                self.win.after(100, finish)
                return
            self.progress.stop()
            self.busy = False
            try:
                if error:
                    self.write(error)
                if code or not callback:
                    self.write(output)
                if code:
                    self.status.configure(text='Stopped')
                    self.write(
                        'Check Polkit authorization, installed tools and Snapper profiles. '
                        'Review any partial results before retrying.'
                    )
                else:
                    self.status.configure(text='Complete')
                    if callback:
                        callback(output)
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                self.status.configure(text='Read failed')
                self.write(str(exc))
            finally:
                self.controls()

        threading.Thread(target=worker, daemon=True).start()
        self.win.after(100, finish)

    def refresh(self):
        self.info = None
        self.history.delete(*self.history.get_children())
        self.scope.configure(text='Choose Load snapshots to read the current system profiles.')
        self.run('Loading snapshots', privileged('overview'), self.show_history)

    def show_history(self, output):
        info = json.loads(output, parse_constant=_reject_json_constant)
        self.rows = {str(row[0]): row for row in info['snapshots']}
        for key, row in self.rows.items():
            self.history.insert('', 'end', iid=key, values=row)
        self.info = info
        self.scope.configure(
            text=f"Root profile  {info['root']}   ·   {info['filesystem']}   ·   "
            f"{len(self.rows)} root snapshots   ·   {len(info['profiles'])} profiles\n"
            'Snapshots include all configured profiles. Rollback changes only /.'
        )
        self.coverage()

    def coverage(self):
        if not self.info:
            self.run('Checking coverage', privileged('plan'))
            return
        self.write(
            'Included profiles: '
            + ', '.join(f'{name} ({path})' for name, path in self.info['profiles'].items())
        )
        self.write('Other mounts: ' + (', '.join(self.info['other']) or 'None listed'))
        self.write(
            'Nested subvolumes require their own profiles. Check separate boot and data volumes.'
        )

    def capture(self):
        paths = ', '.join(self.info['profiles'].values())
        if messagebox.askokcancel(
            'Take snapshot',
            f'Snapshot configured profiles in sequence?\n{paths}\n\n'
            'Pause applications that write across volumes first.',
        ):
            self.run('Taking snapshot', privileged('snapshot'), self.changed, timeout=600)

    def changed(self, output):
        self.write(output)
        self.info = None
        self.history.delete(*self.history.get_children())
        self.scope.configure(text='Operation completed. Choose Load snapshots to refresh history.')

    def rollback(self):
        key = self.history.selection()[0]
        row = self.rows[key]
        value = simpledialog.askstring(
            'Confirm root rollback',
            f'Prepare / from snapshot #{key} ({row[1]})?\n{row[2]}\n\n'
            'Separate boot, home and data volumes stay unchanged.\n'
            'Check recovery media and boot compatibility first.\n'
            f'Type ROOT-{key} to proceed. No automatic reboot.',
        )
        if value is None:
            return
        try:
            args = rollback_args(self.info['root'], row, value)
        except ValueError as exc:
            messagebox.showerror('Rollback canceled', str(exc))
            return
        self.run('Preparing root rollback', args, self.changed, timeout=600)

    def scan(self):
        self.devices.delete(*self.devices.get_children())
        try:
            for row in disks():
                self.devices.insert('', 'end', values=row)
            self.write('Disk list refreshed. Availability is rechecked before copying.')
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.write(f'Disk scan failed: {exc}')

    def image(self):
        rows = [self.devices.item(key, 'values') for key in self.devices.selection()]
        if not rows or any(row[-1] != 'Available' for row in rows):
            messagebox.showerror('Disk selection', 'Select only available offline disks.')
            return
        dest = filedialog.askdirectory(
            title='Select the backup filesystem mount point', mustexist=True
        )
        if not dest:
            return
        sources = [row[0] for row in rows]
        if messagebox.askokcancel(
            'Create verified images',
            f"Copy {', '.join(sources)} to {dest}?\nImages include all data, even unused space.",
        ):
            self.run(
                'Imaging and verifying',
                privileged('image', '--', dest, *sources),
                self.imaged,
                timeout=None,
            )

    def imaged(self, output):
        self.write(output)
        lines = output.strip().splitlines()
        if lines:
            self.last_image = lines[-1].removeprefix('Verified image set: ')

    def verify(self):
        folder = simpledialog.askstring(
            'Verify image set',
            'Enter the full directory path printed after imaging.\n'
            'Leave empty to choose a directory.',
            initialvalue=self.last_image or '',
        )
        if folder == '':
            folder = filedialog.askdirectory(
                title='Select the directory containing manifest.json', mustexist=True
            )
        if folder and os.path.isabs(folder):
            self.run('Verifying images', privileged('verify', '--', folder), timeout=None)
        elif folder:
            messagebox.showerror('Invalid directory', 'Enter an absolute path.')


if __name__ == '__main__':
    if os.geteuid() == 0:
        raise SystemExit('Start the desktop application as a regular user.')
    window = tk.Tk()
    App(window)
    window.mainloop()
