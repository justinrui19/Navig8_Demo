import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path
import pytest
from bridge.field import import_segments
from test_recordings import write_session

ROOT=Path(__file__).resolve().parents[1]


def script(name):
    spec=importlib.util.spec_from_file_location(name.replace('-','_')+'_motor_test',ROOT/'scripts'/f'{name}.py')
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result);return result


def test_configured_pins_match_the_documented_wiring():
    config=json.loads((ROOT/'config/haptics.json').read_text());wiring=(ROOT/'docs/HARDWARE.md').read_text()
    documented={(side.lower(),signal.lower()):gpio for gpio,side,signal in re.findall(r'\| Board pin \d+ \(`(GPIO\d_[A-D]\d)`\) \| (Left|Right) driver `(SCL|SDA)` \|',wiring)}
    assert documented=={(side,signal):config[side][signal] for side in ('left','right') for signal in ('scl','sda')}


def test_bundle_contains_verified_motor_settings(tmp_path,monkeypatch):
    m=script('package-board');vendor=tmp_path/'vendor'
    files={'model/model.rknn':b'weights','build/native/navig8':b'app','config/calibration.json':b'{}','config/field.json':b'{}',
        'config/haptics.json':b'{"enabled":true}','scripts/board-runner.sh':b'#!/bin/sh\n','external/rknn_model_zoo/examples/yolov5/model/bus.jpg':b'jpg',
        'vendor/lib/uclibc/librknnmrt.so':b'so','vendor/lib/uclibc/librga.so':b'so',
        'model/model.json':json.dumps({'sha256':hashlib.sha256(b'weights').hexdigest()}).encode()}
    for name,data in files.items():
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    monkeypatch.setattr(m,'ROOT',tmp_path);monkeypatch.setattr(m,'VENDOR',vendor)
    bundle=m.package()
    assert (bundle/'haptics.json').read_bytes()==files['config/haptics.json']
    assert hashlib.sha256(files['config/haptics.json']).hexdigest()+'  haptics.json' in (bundle/'SHA256SUMS').read_text()
    assert 'motor-output-v1' in json.loads((bundle/'bundle.json').read_text())['features']


@pytest.mark.parametrize('running,features,output,outcome',[
    (True,'motor-output-v1','','running'),
    (False,'field-recorder-v1','','Install this version'),
    (False,'motor-output-v1','left: FAILED. The driver did not answer',1),
    (False,'motor-output-v1','left: driver found\nright: driver found\nMOTORS_OK',None)])
def test_motor_test_never_reports_a_false_pass(monkeypatch,capsys,running,features,output,outcome):
    m=script('deploy-board');commands=[]
    def shell(command):
        commands.append(command)
        if 'model' in command:return 'Luckfox Pico Max'
        if 'pidof' in command:return 'RUNNING' if running else ''
        if 'bundle.json' in command:return features
        return output
    monkeypatch.setattr(m,'shell',shell);monkeypatch.setattr(sys,'argv',['deploy-board.py','--test-motors'])
    if outcome is None:m.main();assert 'Both motors passed' in capsys.readouterr().out
    elif outcome==1:
        with pytest.raises(SystemExit) as stopped:m.main()
        assert stopped.value.code==1 and 'did not answer' in capsys.readouterr().out
    else:
        with pytest.raises(RuntimeError,match=outcome):m.main()
        assert not any('--test-motors' in command for command in commands)


@pytest.mark.parametrize('flags,expected',[([None,None],True),([True,True],True),([True,False],False)])
def test_imported_walk_says_whether_the_motors_were_driven(tmp_path,flags,expected):
    session='field-1234abcd-1000';rows=[]
    for number,flag in enumerate(flags,1):
        source=tmp_path/f'{number}.n8';write_session(source,base=number*2000000,segment=number)
        manifest={'recording_session_id':session,'segment':number,'complete':True}
        if flag is not None:manifest['simulation_only']=flag
        rows.append({'directory':f'{session}-{number}','local_file':str(source),'manifest':manifest})
    assert import_segments(rows,tmp_path/'library')['simulation_only'] is expected
