import hashlib
import importlib.util
import json
from pathlib import Path
import pytest


def module():
    path=Path(__file__).resolve().parents[1]/'scripts/field-device.py'
    spec=importlib.util.spec_from_file_location('field_setup_test',path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result);return result


def test_old_adbd_cr_cr_lf_is_normalized_before_text_newline_translation(monkeypatch):
    import bridge.device as device
    from types import SimpleNamespace
    monkeypatch.setenv('NAVIG8_ADB','adb')
    monkeypatch.setattr(device.subprocess,'run',lambda *a,**k:SimpleNamespace(
        returncode=0,stdout=b'one\r\r\ntwo\r\r\n',stderr=b''))
    assert device.adb('shell','test')=='one\ntwo\n'


def fixture_root(tmp_path):
    (tmp_path/'scripts').mkdir();(tmp_path/'config').mkdir()
    (tmp_path/'scripts/S99navig8').write_text('#!/bin/sh\n# owned test service\n')
    (tmp_path/'config/field.json').write_text(json.dumps({'enabled':False,'reserve_mib':100,'video_bitrate_kbps':1024,'ranging_mode':'advisory'}))
    return hashlib.sha256((tmp_path/'scripts/S99navig8').read_bytes()).hexdigest()


def test_foreign_init_service_is_never_overwritten(tmp_path,monkeypatch):
    m=module();fixture_root(tmp_path);monkeypatch.setattr(m,'ROOT',tmp_path);calls=[]
    def fake(*args):
        calls.append(args)
        return 'Luckfox Pico Max' if args[-1]=='cat /proc/device-tree/model' else 'different-sha /etc/init.d/S99navig8'
    monkeypatch.setattr(m,'adb',fake)
    with pytest.raises(ValueError,match='different S99'):m.prepare('arm')
    assert not any(c[0]=='push' for c in calls)
    assert not json.loads((tmp_path/'config/field.json').read_text())['enabled']


def test_unqualified_boot_system_does_not_arm_or_modify_configuration(tmp_path,monkeypatch):
    m=module();fixture_root(tmp_path);monkeypatch.setattr(m,'ROOT',tmp_path);calls=[]
    def fake(*args):
        calls.append(args)
        return {'cat /proc/device-tree/model':'Luckfox Pico Max',
            'cat /mnt/sdcard/navig8/current/bundle.json':'{"features":["field-recorder-v1"]}',
            'cat /etc/init.d/rcS':'unexpected boot manager'}.get(args[-1],'ABSENT')
    monkeypatch.setattr(m,'adb',fake)
    with pytest.raises(ValueError,match='boot system'):m.prepare('arm')
    assert not any(c[0]=='push' for c in calls)
    assert not json.loads((tmp_path/'config/field.json').read_text())['enabled']


def test_arm_checks_hook_copy_before_writing_flag_and_does_not_reboot(tmp_path,monkeypatch):
    m=module();digest=fixture_root(tmp_path);monkeypatch.setattr(m,'ROOT',tmp_path);calls=[]
    def fake(*args):
        calls.append(args)
        if args[0]=='push':return ''
        command=args[-1]
        if command=='cat /proc/device-tree/model':return 'Luckfox Pico Max'
        if command=='cat /mnt/sdcard/navig8/current/bundle.json':return '{"features":["field-recorder-v1"]}'
        if command=='cat /etc/init.d/rcS':return 'for i in /etc/init.d/S??*; do :; done'
        if command.startswith('cp '):return digest+' /etc/init.d/S99navig8'
        if command.startswith('printf navig8-field-v1'):return 'NAVIG8_FIELD_ARMED'
        return 'ABSENT'
    monkeypatch.setattr(m,'adb',fake);monkeypatch.setattr(m,'discover',lambda:{'free_bytes':220*1048576,'segments':[]})
    result=m.prepare('arm')
    assert result['armed'] and not result['boot_tested'] and result['estimated_minutes']>0
    assert 'echo NAVIG8_FIELD_ARMED' in calls[-1][-1]
    assert not any('reboot' in c[-1] for c in calls)


def test_bad_manifest_does_not_hide_other_recoverable_segments(monkeypatch):
    import bridge.field as field
    def fake(*args):
        command=args[-1]
        if command=='cat /proc/device-tree/model':return 'Luckfox Pico Max'
        if command.startswith('if [ -f ') and '-1/manifest.json' in command:
            return '{"recording_session_id":"field-1234abcd-1000","segment":1}'
        if command.startswith('if [ -f '):return '{interrupted json'
        if command.startswith('df '):return '200000'
        return '\nfield-1234abcd-1000-1 session.n8 1234\n\nfield-1234abcd-1000-2 session.n8.partial 2000\n\n'
    monkeypatch.setattr(field,'adb',fake)
    result=field.discover()
    assert len(result['segments'])==2 and len(result['unreadable_segments'])==1
    assert result['segments'][1]['manifest']['metadata_reconstructed']
    assert result['free_bytes']==200000*1024

