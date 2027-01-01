"""Bounded recording inspection, power-loss recovery and indexed playback.

Device imports retain original bytes separately. Recovery copies a valid prefix;
it never changes a source file or manufactures missing detections/video frames.
"""
from __future__ import annotations
import asyncio
import bisect
import hashlib
import json
import math
import re
import struct
import time
import uuid
from pathlib import Path
from .protocol import decode, encode, MAX_HEADER, MAX_PAYLOAD

SAFE_ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,95}')


def recording_path(root:Path, identity:str)->Path:
    if not SAFE_ID.fullmatch(identity):
        raise ValueError('Invalid recording ID')
    path=root/identity/'session.n8'
    if path.parent.is_symlink() or not path.is_file():
        raise ValueError('Recording missing')
    return path


def packet_at(stream):
    offset=stream.tell();stamp=stream.read(8)
    if not stamp:return None
    if len(stamp)!=8:raise ValueError('Truncated recording timestamp')
    prefix=stream.read(8)
    if len(prefix)!=8:raise ValueError('Truncated recording envelope')
    nh,npayload=struct.unpack('!II',prefix)
    if not 0<nh<=MAX_HEADER or npayload>MAX_PAYLOAD:
        raise ValueError('Invalid recording packet length')
    raw=prefix+stream.read(nh+npayload)
    header,payload=decode(raw)
    return offset,struct.unpack('!Q',stamp)[0],header,payload


def inspect(path:Path, *, recover=False):
    first=None;last=None;valid=0;count=0;video=0;states=0;keyframes=[];hello=None;error=None
    sessions=set();models=set()
    with path.open('rb') as stream:
        while True:
            try:
                packet=packet_at(stream)
                if packet is None:break
                offset,stamp,header,payload=packet
                if last is not None and stamp<last:
                    raise ValueError('Recording arrival timestamps moved backwards')
                if first is None:first=stamp
                kind=header.get('kind')
                if kind=='hello':
                    hello=header
                    digest=header.get('model',{}).get('sha256') or header.get('model',{}).get('id')
                    if digest:models.add(digest)
                if header.get('session_id'):sessions.add(header['session_id'])
                if kind in ('video','image'):
                    if hello is None:raise ValueError('Media has no preceding model/session metadata')
                    if kind=='image' or header.get('keyframe'):
                        keyframes.append({'offset':offset,'stamp':stamp,'position_s':(stamp-first)/1e6,'hello':hello})
                    video+=1
                if kind=='state':states+=1
                last=stamp;valid=stream.tell();count+=1
            except (ValueError,json.JSONDecodeError,UnicodeError) as failure:
                if not recover:raise ValueError(f'Recording damaged at byte {stream.tell()}: {failure}') from failure
                error=str(failure);break
    if not keyframes or hello is None:
        raise ValueError('Recording contains no recoverable picture and metadata')
    return {'duration_s':max(0,((last or 0)-(first or 0))/1e6),
        'first_stamp':first,'last_stamp':last,'valid_bytes':valid,'file_bytes':path.stat().st_size,
        'packets':count,'video_frames':video,'decision_frames':states,'keyframes':keyframes,
        'sessions':sorted(sessions),'models':sorted(models),'tail_error':error,
        'recovered':error is not None,'metadata':hello}


def copy_prefix(source:Path,destination:Path,size:int):
    with source.open('rb') as reader,destination.open('xb') as writer:
        remaining=size
        while remaining:
            chunk=reader.read(min(1024*1024,remaining))
            if not chunk:raise ValueError('Source ended during import')
            writer.write(chunk);remaining-=len(chunk)


def sha256(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def thumbnail(path:Path)->Path:
    import subprocess
    import imageio_ffmpeg
    target=path.parent/'thumbnail.jpg'
    if target.exists():return target
    chunks=[];started=False;size=0
    with path.open('rb') as stream:
        for _ in range(200):
            packet=packet_at(stream)
            if packet is None:break
            _,_,header,payload=packet
            if header.get('kind')=='image':
                target.write_bytes(payload);return target
            if header.get('kind')!='video':continue
            if not started and not header.get('keyframe'):continue
            started=True;chunks.append(payload);size+=len(payload)
            if len(chunks)>=10 or size>2*1024*1024:break
    if not chunks:raise ValueError('No decodable recording preview')
    result=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-loglevel','error',
        '-f','h264','-i','pipe:0','-frames:v','1','-vf','scale=640:-2',
        '-f','image2pipe','-vcodec','mjpeg','pipe:1'],input=b''.join(chunks),capture_output=True,timeout=15)
    if result.returncode or not result.stdout:raise ValueError('Could not decode the session preview')
    target.write_bytes(result.stdout);return target


class Playback:
    def __init__(self,path:Path,identity:str,index:dict,broadcast):
        self.path=path;self.identity=identity;self.index=index;self.broadcast=broadcast
        self.instance_id=uuid.uuid4().hex
        self.position=0.;self.rate=1.;self.paused=False;self.ended=False
        self.pending_seek=0.;self.revision=0;self.task=None

    def status(self):
        return {'id':self.identity,'playback_id':self.instance_id,'position_s':round(self.position,3),
            'duration_s':self.index['duration_s'],'paused':self.paused,
            'ended':self.ended,'speed':self.rate}

    def control(self,action,position=None,speed=None):
        if action=='pause':self.paused=True
        elif action=='play':
            if self.ended:self.pending_seek=0.
            self.paused=False;self.ended=False
        elif action=='seek':
            if position is None or not math.isfinite(position):raise ValueError('Invalid playback position')
            self.pending_seek=max(0,min(float(position),self.index['duration_s']));self.ended=False
        elif action=='speed':
            if speed not in (.5,1.,2.):raise ValueError('Playback speed must be 0.5, 1 or 2')
            self.rate=float(speed)
        else:raise ValueError('Unknown playback action')
        self.revision+=1
        return self.status()

    async def publish(self):
        await self.broadcast(encode({'kind':'playback_status',**self.status()}))

    async def run(self):
        keys=self.index['keyframes'];positions=[entry['position_s'] for entry in keys]
        anchor_host=time.monotonic();anchor_stamp=self.index['first_stamp'];revision=-1
        last_publish=0.;seek_target=0.;priming=False
        try:
            with self.path.open('rb') as stream:
                pending=None
                while True:
                    if self.pending_seek is not None:
                        seek_target=self.pending_seek;self.pending_seek=None
                        key=keys[max(0,bisect.bisect_right(positions,seek_target)-1)]
                        stream.seek(key['offset']);pending=None
                        self.position=key['position_s'];anchor_stamp=key['stamp'];anchor_host=time.monotonic()
                        # Seek snaps to an actual keyframe. No invented frames or inference.
                        await self.broadcast(encode({'kind':'decoder_reset','playback_id':self.instance_id}))
                        await self.broadcast(encode({**key['hello'],'source':'recording','playback_id':self.instance_id}))
                        priming=True
                    if self.revision!=revision:
                        revision=self.revision;anchor_host=time.monotonic()
                        anchor_stamp=self.index['first_stamp']+int(self.position*1e6)
                        await self.publish()
                    if self.paused and not priming:
                        if time.monotonic()-last_publish>.5:
                            await self.publish();last_publish=time.monotonic()
                        await asyncio.sleep(.03);continue
                    if pending is None:pending=packet_at(stream)
                    if pending is None:
                        if not self.ended:
                            self.ended=True;self.paused=True;self.position=self.index['duration_s'];await self.publish()
                        await asyncio.sleep(.03);continue
                    _,stamp,header,payload=pending
                    target=anchor_host+(stamp-anchor_stamp)/1e6/self.rate
                    if not priming and target>time.monotonic():
                        self.position=min(self.index['duration_s'],max(0,
                            (anchor_stamp-self.index['first_stamp'])/1e6+(time.monotonic()-anchor_host)*self.rate))
                        if time.monotonic()-last_publish>.2:
                            await self.publish();last_publish=time.monotonic()
                        await asyncio.sleep(min(.03,target-time.monotonic()));continue
                    self.position=(stamp-self.index['first_stamp'])/1e6
                    header['source']='recording'
                    header['playback_id']=self.instance_id
                    await self.broadcast(encode(header,payload));pending=None
                    # A paused seek emits one GOP plus a matching perception state,
                    # then freezes the actual saved snapshot.
                    if priming and (not self.paused or header.get('kind')=='state'):
                        priming=False;await self.publish()
                    if time.monotonic()-last_publish>.2:
                        await self.publish();last_publish=time.monotonic()
        except asyncio.CancelledError:raise
        except Exception as error:
            self.paused=True;self.ended=True
            await self.broadcast(encode({'kind':'error','message':f'Playback stopped: {error}'}))
            await self.publish()
