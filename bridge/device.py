"""ADB access to the board.

NAVIG8_ADB     path to adb, when it is not on PATH or in tools/platform-tools
NAVIG8_SERIAL  board serial, needed only when several ADB devices are attached
"""
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def adb_path() -> str:
    configured = os.environ.get('NAVIG8_ADB')
    if configured:
        return configured
    for name in ('adb.exe', 'adb'):
        bundled = ROOT / 'tools/platform-tools' / name
        if bundled.is_file():
            return str(bundled)
    found = shutil.which('adb')
    if not found:
        raise RuntimeError('adb was not found. Install Android Platform Tools or set NAVIG8_ADB.')
    return found


def adb(*args, timeout=30) -> str:
    serial = os.environ.get('NAVIG8_SERIAL')
    command = [adb_path(), *(['-s', serial] if serial else []), *args]
    result = subprocess.run(command, capture_output=True, timeout=timeout,
        env={**os.environ, 'ADB_USB_LEGACY': '1'}, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace').strip() or 'Board connection unavailable')
    # The board's adbd emits CR/CR/LF. Strip CR after decoding, otherwise
    # universal-newline mode turns each record into two lines.
    return result.stdout.decode('utf-8', errors='replace').replace('\r', '')
