"""Build the bundle and install it on the board's SD card. Firmware and system files are not touched."""
import argparse
import urllib.request
import sys
from pathlib import Path
from importlib.util import spec_from_file_location, module_from_spec

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from bridge import device
from bridge.device_lock import DeviceLease
def adb(*args):return device.adb(*args,timeout=120)
def shell(command):return adb('shell',command)

def bridge_action(action):
    try:
        request=urllib.request.Request('http://127.0.0.1:8765/api/device/'+action,data=b'',method='POST')
        with urllib.request.urlopen(request,timeout=3) as response:return response.status==200
    except OSError:return False
def main():
    p=argparse.ArgumentParser();p.add_argument('--stop',action='store_true');p.add_argument('--test-motors',action='store_true',help='vibrate the left motor, then the right');p.add_argument('--no-start',action='store_true');a=p.parse_args()
    identity=shell('cat /proc/device-tree/model')
    if 'Luckfox Pico Max' not in identity:raise RuntimeError(f'Unexpected board identity: {identity!r}')
    if a.stop:
        print(shell('if [ -s /tmp/navig8/runner.pid ]; then kill "$(cat /tmp/navig8/runner.pid)"; fi'));return
    if a.test_motors:
        if 'RUNNING' in shell('if pidof navig8 >/dev/null; then echo RUNNING; fi'):raise RuntimeError('Navig8 is running. Stop it first: python scripts/deploy-board.py --stop')
        if 'motor-output-v1' not in shell('cat /mnt/sdcard/navig8/current/bundle.json'):raise RuntimeError('Install this version first: python scripts/deploy-board.py --no-start')
        result=shell('if sh /mnt/sdcard/navig8/current/runner.sh --test-motors; then echo MOTORS_OK; fi')
        print(result.replace('MOTORS_OK','Both motors passed.'))
        if 'MOTORS_OK' not in result:sys.exit(1)
        return
    spec=spec_from_file_location('package_board',ROOT/'scripts/package-board.py');module=module_from_spec(spec);spec.loader.exec_module(module);bundle=module.package()
    # A fixed, dedicated application directory; all unrelated SD files are preserved.
    check=shell("test $(df -k /mnt/sdcard | tail -1 | awk '{print $4}') -gt 135168 && echo SPACE_OK")
    if 'SPACE_OK' not in check:raise RuntimeError('At least 132 MiB free is required before staging')
    print(shell('mkdir -p /mnt/sdcard/navig8/staging'))
    print(adb('push',str(bundle)+ '/.','/mnt/sdcard/navig8/staging/'))
    if 'BUNDLE_OK' not in shell('cd /mnt/sdcard/navig8/staging && sha256sum -c SHA256SUMS && echo BUNDLE_OK'):
        raise RuntimeError('Staged bundle integrity check failed; current release preserved')
    bridge_was_running=bridge_action('stop')
    print(shell('if [ -s /tmp/navig8/runner.pid ]; then kill "$(cat /tmp/navig8/runner.pid)" 2>/dev/null || true; fi; for n in $(seq 1 15); do if ! pidof navig8 >/dev/null && [ ! -s /tmp/navig8/runner.pid ]; then echo STOPPED; break; fi; sleep 1; done'))
    command='''set -e
cd /mnt/sdcard/navig8
test "$(pwd -P)" = /mnt/sdcard/navig8
if [ -d previous ]; then
 test "$(readlink -f previous)" = /mnt/sdcard/navig8/previous
 test -f previous/bundle.json
 grep -q '"field-recorder-v1"' previous/bundle.json || grep -q '"simulation_only": true' previous/bundle.json
 rm -r /mnt/sdcard/navig8/previous
fi
if [ -d current ]; then mv current previous; fi
mv staging current
echo DEPLOY_OK'''
    if 'DEPLOY_OK' not in shell(command):raise RuntimeError('Deployment did not finish')
    if not a.no_start:
        print(shell('nohup sh /mnt/sdcard/navig8/current/runner.sh >/tmp/navig8-launch.log 2>&1 </dev/null & sleep 3; cat /tmp/navig8-launch.log; tail -15 /tmp/navig8/app.log'))
        print(adb('forward','tcp:19000','tcp:9000'))
        if bridge_was_running:bridge_action('start')
if __name__=='__main__':
    with DeviceLease():main()
