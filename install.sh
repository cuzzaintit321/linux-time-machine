#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"
destdir="${DESTDIR:-}"
prefix="${destdir%/}/usr/local"
if [ -z "$destdir" ]; then
    if [ "$(id -u)" != 0 ]; then
        echo 'Run sudo sh install.sh from a trusted checkout.' >&2
        exit 1
    fi
    test -x /usr/bin/python3 || { echo 'Python 3.11+ at /usr/bin/python3 is required.' >&2; exit 1; }
    /usr/bin/python3 -I -c 'import tkinter, sys; sys.exit(0 if sys.version_info >= (3,11) else "Python 3.11+ required")'
    test -x /usr/bin/pkexec || { echo 'Install Polkit with pkexec first.' >&2; exit 1; }
    for utility in lsblk findmnt; do
        command -v "$utility" >/dev/null || { echo "Missing $utility (util-linux)." >&2; exit 1; }
    done
    command -v snapper >/dev/null || echo 'Install Snapper to enable live system snapshots.'
fi
install -d -m 0755 -- "$prefix/lib/linux-time-machine" "$prefix/bin" "$prefix/share/applications"
install -m 0755 -- system.py "$prefix/lib/linux-time-machine/system.py"
install -m 0755 -- desktop.py "$prefix/bin/linux-time-machine"
install -m 0644 -- linux-time-machine.desktop "$prefix/share/applications/linux-time-machine.desktop"
echo 'Installed Linux Time Machine. Launch it from the applications menu as a regular user.'
