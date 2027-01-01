"""Manage untethered recording: enable or disable it at power-on, list sessions, import them.

--arm checks the deployed bundle and the init system, then installs one service.
It does not reboot the board or erase recordings.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from bridge.field import adb,discover,download_session
from bridge.device_lock import DeviceLease


def prepare(action):
    identity=adb('shell','cat /proc/device-tree/model')
    if 'Luckfox Pico Max' not in identity:raise ValueError('Unexpected device identity')
    hook=ROOT/'scripts/S99navig8';digest=hashlib.sha256(hook.read_bytes()).hexdigest()
    existing=adb('shell','if [ -e /etc/init.d/S99navig8 ]; then sha256sum /etc/init.d/S99navig8; else echo ABSENT; fi')
    if 'ABSENT' not in existing and digest not in existing:
        raise ValueError('A different S99navig8 service already exists; it was not overwritten')
    config=json.loads((ROOT/'config/field.json').read_text())
    if action=='arm':
        bundle=json.loads(adb('shell','cat /mnt/sdcard/navig8/current/bundle.json'))
        if 'field-recorder-v1' not in bundle.get('features',[]):
            raise ValueError('Deploy the new field-recording bundle before arming')
        startup=adb('shell','cat /etc/init.d/rcS')
        if '/etc/init.d/S??*' not in startup:
            raise ValueError('This boot system has not been qualified for the dedicated S99 init hook')
        available=discover();reserve=int(config['reserve_mib'])*1048576
        if available['free_bytes']<reserve+24*1048576:
            raise ValueError('Keep the configured reserve plus at least 24 MiB available before a walk')
        config['enabled']=True
        (ROOT/'config/field.json').write_text(json.dumps(config,indent=2)+'\n')
        adb('push',str(ROOT/'config/field.json'),'/mnt/sdcard/navig8/current/field.json')
        adb('push',str(hook),'/mnt/sdcard/navig8/S99navig8.pending')
        result=adb('shell','cp /mnt/sdcard/navig8/S99navig8.pending /etc/init.d/S99navig8 && chmod 755 /etc/init.d/S99navig8 && sha256sum /etc/init.d/S99navig8')
        if digest not in result:raise ValueError('Boot hook copy verification failed; arming flag was not written')
        armed=adb('shell','printf navig8-field-v1 >/mnt/sdcard/navig8/field-armed && sync && test "$(cat /mnt/sdcard/navig8/field-armed)" = navig8-field-v1 && echo NAVIG8_FIELD_ARMED')
        if 'NAVIG8_FIELD_ARMED' not in armed:raise ValueError('Arming flag verification failed; power-on recording is not confirmed')
        usable=max(0,available['free_bytes']-reserve-4*1048576)
        rate=int(config['video_bitrate_kbps'])*1000/8+40000
        return {'armed':True,'boot_tested':False,'estimated_minutes':round(usable/rate/60,1),
            'free_bytes':available['free_bytes'],'message':'Recording starts at the next power-on.',
            'ranging_mode':config['ranging_mode'],'init_sha256':digest,'simulation_only':True}
    config['enabled']=False
    (ROOT/'config/field.json').write_text(json.dumps(config,indent=2)+'\n')
    adb('push',str(ROOT/'config/field.json'),'/mnt/sdcard/navig8/current/field.json')
    disabled=adb('shell','rm -f /mnt/sdcard/navig8/field-armed && sync && test ! -e /mnt/sdcard/navig8/field-armed && echo NAVIG8_FIELD_DISABLED')
    if 'NAVIG8_FIELD_DISABLED' not in disabled:raise ValueError('Could not verify that power-on recording is disabled')
    return {'armed':False,'message':'Power-on recording disabled. Existing recordings retained.'}


def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter);group=p.add_mutually_exclusive_group(required=True)
    group.add_argument('--arm',action='store_true');group.add_argument('--disarm',action='store_true');group.add_argument('--list',action='store_true');group.add_argument('--import-session')
    args=p.parse_args()
    if args.import_session:print(json.dumps(download_session(args.import_session,print),indent=2))
    else:
        with DeviceLease():
            result=discover() if args.list else prepare('arm' if args.arm else 'disarm')
        print(json.dumps(result,indent=2))


if __name__=='__main__':main()
