import asyncio
import json
import struct
from pathlib import Path
import pytest
from bridge.protocol import encode,decode
from bridge.recordings import inspect,Playback,recording_path,packet_at
from bridge.field import import_segments


def test_session_library_orders_returned_walks_by_saved_time_not_hash(tmp_path,monkeypatch):
    import importlib
    import os
    app=importlib.import_module('bridge.app');monkeypatch.setattr(app,'RECORDINGS',tmp_path)
    for identity,stamp in [('field-zz-old',1000),('field-aa-new',2000)]:
        folder=tmp_path/identity;folder.mkdir();manifest=folder/'manifest.json'
        manifest.write_text(json.dumps({'id':identity}));os.utime(manifest,(stamp,stamp))
    result=asyncio.run(app.recordings())
    assert [row['id'] for row in result]==['field-aa-new','field-zz-old']
    assert result[0]['saved_at']=='1970-01-01T00:33:20+00:00'
    assert 'saved_at' not in json.loads((tmp_path/'field-aa-new/manifest.json').read_text())


def write_session(path,session='field-1234abcd-1000',base=1000000,segment=1,tail=b''):
    hello={'kind':'hello','protocol_version':1,'session_id':session,
           'model':{'id':'framing-fixture','sha256':'abc'},'ranging_mode':'advisory'}
    rows=[(base,hello,b''),
        (base,{'kind':'video','session_id':session,'source':'live','source_generation':0,
            'keyframe':True,'capture_pts_us':base,'frame_id':segment*100},b'not-a-real-video-test-fixture'),
        (base+50000,{'kind':'state','session_id':session,'source':'live','source_generation':0,
            'capture_pts_us':base,'detections':[],'haptics':{}},b''),
        (base+1000000,{'kind':'video','session_id':session,'source':'live','source_generation':0,
            'keyframe':True,'capture_pts_us':base+1000000,'frame_id':segment*100+25},b'fixture')]
    path.write_bytes(b''.join(struct.pack('!Q',stamp)+encode(header,payload) for stamp,header,payload in rows)+tail)
    return rows


def test_truncated_power_loss_tail_is_recoverable_without_editing_original(tmp_path):
    source=tmp_path/'session.n8.partial';write_session(source,tail=struct.pack('!Q',3000000)+b'\0\0')
    original=source.read_bytes()
    with pytest.raises(ValueError,match='damaged'):inspect(source)
    result=inspect(source,recover=True)
    assert result['recovered'] and result['valid_bytes']==len(original)-10
    assert result['video_frames']==2 and result['decision_frames']==1
    assert source.read_bytes()==original


def test_import_merges_one_walk_preserves_originals_and_marks_recovery(tmp_path):
    session='field-1234abcd-1000';segments=[]
    for number,base in [(1,1000000),(2,3000000)]:
        source=tmp_path/f'segment-{number}.partial';write_session(source,base=base,segment=number,tail=b'\0' if number==2 else b'')
        segments.append({'directory':f'{session}-{number}','local_file':str(source),
            'manifest':{'recording_session_id':session,'segment':number,'complete':number==1}})
    result=import_segments(segments,tmp_path/'library')
    assert result['recovered'] and not result['complete'] and result['playable']
    assert result['video_frames']==4 and result['decision_frames']==2
    merged=tmp_path/'library'/result['id']/'session.n8'
    assert inspect(merged)['duration_s']==3
    original=merged.parent/'originals'/segments[1]['directory']/'segment-2.partial'
    assert original.read_bytes()==Path(segments[1]['local_file']).read_bytes()
    assert import_segments(segments,tmp_path/'library')['id']==result['id']


def test_mixed_models_and_path_traversal_are_rejected(tmp_path):
    with pytest.raises(ValueError):recording_path(tmp_path,'../../private')
    with pytest.raises(ValueError):recording_path(tmp_path,'valid-but-missing')
    path=tmp_path/'mixed.n8';write_session(path)
    with path.open('ab') as stream:
        stream.write(struct.pack('!Q',3000000)+encode({'kind':'hello','model':{'sha256':'different'}}))
    row={'directory':'field-1234abcd-1000-1','local_file':str(path),
         'manifest':{'recording_session_id':'field-1234abcd-1000','segment':1}}
    with pytest.raises(ValueError,match='incompatible models'):import_segments([row],tmp_path/'library')


def test_empty_unflushed_final_segment_keeps_the_previous_video_playable(tmp_path):
    session='field-1234abcd-1000';first=tmp_path/'first.n8';write_session(first)
    tail=tmp_path/'session.n8.partial';tail.write_bytes(b'')
    rows=[{'directory':session+'-1','local_file':str(first),'manifest':{'recording_session_id':session,'segment':1,'complete':True}},
          {'directory':session+'-2','local_file':str(tail),'manifest':{'recording_session_id':session,'segment':2,'complete':False}}]
    result=import_segments(rows,tmp_path/'library')
    assert result['playable'] and result['recovered'] and not result['complete']
    assert result['skipped_segments']==[2] and result['video_frames']==2
    original=tmp_path/'library'/result['id']/'originals'/(session+'-2')/'session.n8.partial'
    assert original.exists() and original.stat().st_size==0


def test_playback_pause_seek_and_resume_reprime_at_real_keyframe(tmp_path):
    path=tmp_path/'session.n8';write_session(path);received=[]
    async def broadcast(raw):received.append(decode(raw)[0])
    async def exercise():
        player=Playback(path,'fixture',inspect(path),broadcast)
        player.paused=True;task=asyncio.create_task(player.run())
        await asyncio.sleep(.08)
        assert any(h.get('kind')=='video' and h['frame_id']==100 for h in received)
        assert player.paused
        received.clear();player.control('seek',position=1.)
        await asyncio.sleep(.08)
        assert any(h.get('kind')=='video' and h['frame_id']==125 for h in received)
        assert received[0]['kind']=='decoder_reset'
        assert not any(h.get('kind')=='video' and h['frame_id']==100 for h in received)
        player.control('speed',speed=.5);assert player.rate==.5
        with pytest.raises(ValueError):player.control('speed',speed=10)
        player.control('play');task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(exercise())


def test_offline_bridge_never_queries_device(monkeypatch):
    import bridge.app as app
    instance=app.Bridge();instance.device_enabled=False
    def prohibited(*args):raise AssertionError('Offline mode contacted hardware')
    monkeypatch.setattr(app,'adb',prohibited)
    async def exercise():
        task=asyncio.create_task(instance.run());await asyncio.sleep(.03);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(exercise())
    assert instance.status()['device_connection_paused']


def test_playback_position_advances_through_gap_and_pauses_without_rewinding(tmp_path):
    path=tmp_path/'session.n8';write_session(path)
    async def broadcast(_):pass
    async def exercise():
        player=Playback(path,'fixture',inspect(path),broadcast);task=asyncio.create_task(player.run())
        await asyncio.sleep(.18)
        assert .10<player.position<.3
        player.control('pause');await asyncio.sleep(.06);paused=player.position
        await asyncio.sleep(.06);assert player.position==paused
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(exercise())


def test_repeated_playback_of_same_board_session_has_distinct_transport_identity(tmp_path):
    path=tmp_path/'session.n8';write_session(path)
    async def broadcast(_):pass
    first=Playback(path,'fixture',inspect(path),broadcast)
    second=Playback(path,'fixture',inspect(path),broadcast)
    assert first.status()['playback_id']!=second.status()['playback_id']
    assert first.index['sessions']==second.index['sessions']
