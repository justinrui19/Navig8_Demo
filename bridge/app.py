from __future__ import annotations
import asyncio
import contextlib
import json
import os
import re
import shutil
import struct
import sys
import time
import math
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from . import device
from .protocol import encode, read_packet
from .device_lock import DeviceLease
from .recordings import Playback, inspect as inspect_recording, recording_path

ROOT = Path(__file__).resolve().parents[1]
RECORDINGS = ROOT / 'recordings'
PORT = 19000

def adb(*args):
    return device.adb(*args, timeout=5)

class Bridge:
    def __init__(self):
        self.connected = False
        self.message = 'Waiting for the Luckfox'
        self.hello = None
        self.state = None
        self.stats = {}
        self.writer = None
        self.clients: dict[WebSocket, asyncio.Queue] = {}
        self.record = None
        self.record_id = None
        self.record_started = 0
        self.source = 'live'
        self.replay_task = None
        self.playback = None
        self.task = None
        self.last_packet = 0
        self.bytes_received = 0
        self.starting = False
        self.device_enabled = os.environ.get('NAVIG8_DEVICE_ENABLED', '1') != '0'
        self.auto_start = os.environ.get('NAVIG8_AUTO_START', '1') != '0'
        self.launches = []

    async def ensure_board(self):
        if not self.auto_start:return
        with DeviceLease():
            identity=await asyncio.to_thread(adb,'shell','cat /proc/device-tree/model')
            if not self.auto_start:return
            if 'Luckfox Pico Max' not in identity:raise RuntimeError('Connected board identity does not match Navig8')
            if (await asyncio.to_thread(adb,'shell','pidof navig8')).strip():return
            self.launches=[stamp for stamp in self.launches if time.monotonic()-stamp<60]
            if len(self.launches)>=3:
                self.auto_start=False
                raise RuntimeError('Navig8 could not stay running after three starts. Review the device log, then connect again.')
            self.launches.append(time.monotonic())
            command='if ! pidof navig8 >/dev/null && [ -f /mnt/sdcard/navig8/current/runner.sh ]; then nohup sh /mnt/sdcard/navig8/current/runner.sh >/tmp/navig8-launch.log 2>&1 </dev/null & sleep 1; fi'
            await asyncio.to_thread(adb,'shell',command)

    async def broadcast(self, packet):
        for ws, queue in list(self.clients.items()):
            if queue.full():
                # An incomplete H.264 stream must restart at a keyframe.
                while not queue.empty(): queue.get_nowait()
                queue.put_nowait(encode({'kind':'decoder_reset'}))
                await self.command({'op':'keyframe'})
            else: queue.put_nowait(packet)

    def status(self):
        return dict(connected=self.connected, message=self.message, board=self.hello,
            state=self.state, stats=self.stats, recording=self.record_id, source=self.source,
            starting=self.starting, packet_age_ms=round((time.monotonic()-self.last_packet)*1000) if self.last_packet else None,
            device_connection_paused=not self.device_enabled,
            playback=self.playback.status() if self.playback else None,
            simulation_only=(self.state or {}).get('simulation_only',True), inference_location='Luckfox RV1106', calibration_ready=(ROOT/'config/calibration.json').exists())

    async def command(self, message):
        if self.writer:
            try:
                self.writer.write(encode({'kind':'control', **message}));await self.writer.drain()
            except (OSError, ConnectionError): pass

    async def run(self):
        while True:
            if not self.device_enabled:
                self.connected=False;self.message='Device connection paused. Saved sessions are available offline.'
                await asyncio.sleep(1)
                continue
            try:
                await self.ensure_board()
                await asyncio.to_thread(adb, 'forward', f'tcp:{PORT}', 'tcp:9000')
                reader, self.writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', PORT), 3)
                await self.command({'op':'hello'})
                while True:
                    header, payload, packet = await asyncio.wait_for(read_packet(reader), 4)
                    self.last_packet = time.monotonic();self.bytes_received += len(packet)
                    kind = header.get('kind')
                    if kind == 'hello':
                        if self.record and self.hello and header.get('session_id')!=self.hello.get('session_id'):
                            self.stop_recording(reason='device-session-changed')
                        self.hello=header;self.connected=True;self.message='Connected to Luckfox';self.state=None;self.stats={}
                    elif kind == 'state': self.state=header
                    elif kind == 'stats': self.stats=header
                    elif kind == 'error': self.message=header.get('message','Board error')
                    elif kind == 'source_changed': self.source=header.get('mode','live');self.state=None;self.stats={}
                    if self.record:
                        if shutil.disk_usage(ROOT).free < 1024**3 or self.record.tell()>1024**3:
                            self.stop_recording()
                        else:
                            self.record.write(struct.pack('!Q', time.monotonic_ns()//1000));self.record.write(packet)
                    if not self.replay_task: await self.broadcast(packet)
            except asyncio.CancelledError: raise
            except Exception as e:
                self.connected=False;self.state=None;self.stats={};self.message=str(e)[:180]
                if not self.replay_task: await self.broadcast(encode({'kind':'bridge','connected':False,'message':self.message}))
            finally:
                if self.writer:
                    self.writer.close()
                    with contextlib.suppress(Exception): await self.writer.wait_closed()
                self.writer=None
            await asyncio.sleep(2)

    def start_recording(self):
        if self.replay_task:raise ValueError('Return to live input before recording a new session')
        if not self.connected or not self.hello: raise ValueError('Connect to the board first')
        if self.record: return self.record_id
        RECORDINGS.mkdir(exist_ok=True)
        self.record_id=time.strftime('%Y%m%d-%H%M%S')
        path=RECORDINGS/self.record_id;path.mkdir()
        self.record=(path/'session.n8').open('wb');self.record_started=time.monotonic()
        self.record.write(struct.pack('!Q',time.monotonic_ns()//1000));self.record.write(encode(self.hello))
        (path/'manifest.json').write_text(json.dumps({'id':self.record_id,'source':self.source,'model':self.hello.get('model'), 'calibration':self.hello.get('calibration'),'complete':False},indent=2))
        return self.record_id

    def stop_recording(self,reason='user-stopped'):
        if not self.record: return None
        rid=self.record_id;self.record.close();path=RECORDINGS/rid/'manifest.json';manifest=json.loads(path.read_text());manifest.update(duration_s=round(time.monotonic()-self.record_started,2),complete=True,stop_reason=reason);path.write_text(json.dumps(manifest,indent=2));self.record=None;self.record_id=None
        return rid

    async def replay(self, rid):
        path=recording_path(RECORDINGS,rid)
        index=await asyncio.to_thread(inspect_recording,path)
        self.stop_recording();self.source='recording';self.state=None
        self.playback=Playback(path,rid,index,self.broadcast)
        self.replay_task=asyncio.create_task(self.playback.run())

    async def end_replay(self):
        if self.replay_task:
            self.replay_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):await self.replay_task
            self.replay_task=None
        self.playback=None

bridge=Bridge()
@asynccontextmanager
async def lifespan(app):
    bridge.task=asyncio.create_task(bridge.run())
    yield
    bridge.stop_recording();await bridge.end_replay();bridge.task.cancel()
    with contextlib.suppress(asyncio.CancelledError): await bridge.task

app=FastAPI(title='Navig8 local bridge',lifespan=lifespan)

class SourceRequest(BaseModel):
    mode:str
    asset_id:str=''
class RecordRequest(BaseModel):
    action:str

@app.get('/api/status')
async def status():return bridge.status()

@app.post('/api/source')
async def source(request:SourceRequest):
    if request.mode not in ('live','board-image','recording'):raise HTTPException(400,'Unsupported source')
    if request.mode=='recording':
        await bridge.end_replay()
        try:await bridge.replay(request.asset_id)
        except ValueError as e:raise HTTPException(400,str(e))
    else:
        if not bridge.connected:raise HTTPException(409,'Board not connected')
        assets=bridge.hello.get('assets',[]) if bridge.hello else []
        if request.mode=='board-image' and not any(a['id']==request.asset_id for a in assets):raise HTTPException(400,'Unknown asset')
        await bridge.end_replay();await bridge.broadcast(encode({'kind':'decoder_reset'}))
        # Replay can carry a different model/session. Refresh live metadata
        # before any new camera frames reach existing browser clients.
        if bridge.hello:await bridge.broadcast(encode(bridge.hello))
        await bridge.command({'op':'source','mode':request.mode,'asset_id':request.asset_id})
    result={'requested':request.mode}
    if request.mode=='recording' and bridge.playback:result['playback_id']=bridge.playback.instance_id
    return result

@app.post('/api/device/start')
async def start_device():
    bridge.device_enabled=True
    bridge.auto_start=True
    bridge.launches=[]
    if bridge.starting:return {'starting':True}
    bridge.starting=True
    async def deploy():
        try:
            await bridge.ensure_board()
        except Exception as e:bridge.message=str(e)
        finally:bridge.starting=False
    asyncio.create_task(deploy());return {'starting':True}

@app.post('/api/device/pause')
async def pause_device():
    # Host-only pause: do not stop an untethered recorder on the board.
    bridge.device_enabled=False;bridge.auto_start=False
    if bridge.writer:bridge.writer.close()
    bridge.connected=False;bridge.state=None;bridge.stats={}
    return {'paused':True}

@app.post('/api/device/observe')
async def observe_device():
    # USB retrieval and preview may connect; boot owns application startup.
    bridge.device_enabled=True;bridge.auto_start=False
    return {'observing':True,'host_startup_disabled':True}

@app.post('/api/device/stop')
async def stop_device():
    bridge.auto_start=False
    await bridge.command({'op':'stop'});return {'stopping':True}

@app.post('/api/recording')
async def recording(request:RecordRequest):
    try:
        if request.action=='start':
            rid=bridge.start_recording();await bridge.command({'op':'keyframe'});return {'id':rid}
        if request.action=='stop':return {'id':bridge.stop_recording()}
        raise ValueError('Unknown recording action')
    except ValueError as e:raise HTTPException(400,str(e))

@app.get('/api/recordings')
async def recordings():
    result=[]
    if RECORDINGS.exists():
        # Imported IDs are content hashes, so alphabetical order is unrelated
        # to when a returned walk was saved. Keep the latest saved walk first.
        for p in sorted(RECORDINGS.glob('*/manifest.json'),key=lambda p:p.stat().st_mtime,reverse=True):
            with contextlib.suppress(ValueError,OSError):
                entry=json.loads(p.read_text())
                if not entry.get('bundled'):entry['saved_at']=datetime.fromtimestamp(p.stat().st_mtime,timezone.utc).isoformat()
                result.append(entry)
    return result

class PlaybackRequest(BaseModel):
    action:str
    position_s:float|None=None
    speed:float|None=None

@app.post('/api/playback')
async def playback_control(request:PlaybackRequest):
    if not bridge.playback:raise HTTPException(409,'Select a saved session first')
    if request.action=='close':
        await bridge.end_replay();bridge.source='live'
        await bridge.broadcast(encode({'kind':'decoder_reset'}))
        await bridge.broadcast(encode({'kind':'source_changed','mode':'live'}))
        if bridge.connected and bridge.hello:
            await bridge.broadcast(encode(bridge.hello));await bridge.command({'op':'source','mode':'live'})
        return {'closed':True}
    try:return bridge.playback.control(request.action,request.position_s,request.speed)
    except ValueError as e:raise HTTPException(400,str(e))

@app.get('/api/playback')
async def playback_status():
    return bridge.playback.status() if bridge.playback else None

@app.get('/api/recordings/{rid}/thumbnail')
async def recording_thumbnail(rid:str):
    from .recordings import thumbnail
    try:return FileResponse(await asyncio.to_thread(thumbnail,recording_path(RECORDINGS,rid)),media_type='image/jpeg')
    except (ValueError,OSError,RuntimeError) as e:raise HTTPException(404,str(e))

field_job={'state':'idle','message':'Connect the board to import a walk.'}
export_job={'state':'idle'}

class ExportRequest(BaseModel):
    start_s:float=0
    duration_s:float=30

@app.post('/api/recordings/{rid}/export')
async def export_recording(rid:str,request:ExportRequest):
    if export_job['state']=='running':raise HTTPException(409,'A clip is already being exported')
    try:path=recording_path(RECORDINGS,rid)
    except ValueError as e:raise HTTPException(404,str(e))
    if not math.isfinite(request.start_s) or request.start_s<0 or not math.isfinite(request.duration_s) or not 1<=request.duration_s<=600:
        raise HTTPException(400,'Invalid clip interval')
    if shutil.disk_usage(ROOT).free<1024**3+path.stat().st_size*2:
        raise HTTPException(409,'Keep 1 GiB free after temporary export files')
    folder=ROOT/'exports'/rid;folder.mkdir(parents=True,exist_ok=True)
    name=f'clip-{round(request.start_s*1000)}-{round(request.duration_s*1000)}.mp4'
    target=folder/name
    export_job.clear();export_job.update(state='running',message='Rendering saved video and haptic requests…')
    async def render_clip():
        try:
            process=await asyncio.create_subprocess_exec(sys.executable,str(ROOT/'scripts/export-session.py'),str(path.parent),
                '--output',str(target),'--start',str(request.start_s),'--seconds',str(request.duration_s),
                cwd=str(ROOT),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
            output,_=await process.communicate();(folder/(name+'.log')).write_bytes(output)
            if process.returncode:raise RuntimeError('Clip export failed. '+output.decode(errors='replace')[-350:])
            export_job.update(state='complete',message='Clip ready.',url=f'/api/exports/{rid}/{name}')
        except Exception as e:export_job.update(state='error',message=str(e))
    asyncio.create_task(render_clip());return export_job

@app.get('/api/export/job')
async def export_status():return export_job

@app.get('/api/exports/{rid}/{name}')
async def export_file(rid:str,name:str):
    from .recordings import SAFE_ID
    if not SAFE_ID.fullmatch(rid) or not re.fullmatch(r'clip-[0-9]+-[0-9]+\.mp4',name):raise HTTPException(400,'Invalid export path')
    path=ROOT/'exports'/rid/name
    if not path.is_file():raise HTTPException(404,'Export missing')
    return FileResponse(path,media_type='video/mp4',filename=f'navig8-{rid}-{name}')

@app.get('/api/field/job')
async def field_job_status():return field_job

@app.post('/api/field/finish')
async def finish_field_recording():
    if not bridge.connected:raise HTTPException(409,'Reconnect the board before finishing its SD recording')
    await bridge.command({'op':'field_finish'});return {'finishing':True}

class FieldPrepareRequest(BaseModel):
    action:str

@app.post('/api/field/prepare')
async def field_prepare(request:FieldPrepareRequest):
    if not bridge.device_enabled or not bridge.connected:raise HTTPException(409,'Reconnect the device before preparing a walk')
    if request.action not in ('arm','disarm'):raise HTTPException(400,'Unsupported field setup action')
    from importlib.util import spec_from_file_location,module_from_spec
    spec=spec_from_file_location('field_device',ROOT/'scripts/field-device.py');module=module_from_spec(spec);spec.loader.exec_module(module)
    def prepare():
        with DeviceLease():return module.prepare(request.action)
    try:return await asyncio.to_thread(prepare)
    except (ValueError,RuntimeError,OSError) as e:raise HTTPException(503,str(e))

@app.get('/api/field/sessions')
async def field_sessions():
    if not bridge.device_enabled:raise HTTPException(409,'Device connection is paused. Connect when ready to import.')
    from .field import discover
    try:
        result=await asyncio.to_thread(discover)
        result['active_session_id']=bridge.hello.get('session_id') if bridge.connected and bridge.hello and bridge.hello.get('field_mode') else None
        return result
    except (ValueError,RuntimeError,OSError) as e:raise HTTPException(503,str(e))

class FieldImportRequest(BaseModel):
    session_id:str

@app.post('/api/field/import')
async def field_import(request:FieldImportRequest):
    if not bridge.device_enabled:raise HTTPException(409,'Connect the device before importing')
    if field_job['state']=='running':raise HTTPException(409,'An import is already running')
    from .field import download_session
    # Finish only the SD recording; inference and USB preview can keep running.
    await bridge.command({'op':'field_finish'})
    field_job.clear();field_job.update(state='running',message='Finishing the current segment…')
    def progress(message):field_job.update(message=message)
    async def run_import():
        try:
            deadline=time.monotonic()+8
            while bridge.connected and time.monotonic()<deadline:
                health=(bridge.state or {}).get('field_recording',{})
                if health.get('state') in ('stopped','stopped_with_error','incomplete') or not health:break
                await asyncio.sleep(.2)
            else:
                if bridge.connected:raise RuntimeError('The active segment has not finished flushing. Import was not started.')
            result=await asyncio.to_thread(download_session,request.session_id,progress)
            field_job.update(state='complete',message='Imported and checksum-verified. Device originals retained.',recording=result)
        except Exception as e:field_job.update(state='error',message=str(e))
    asyncio.create_task(run_import());return field_job

@app.websocket('/ws/session')
async def session(ws:WebSocket):
    await ws.accept();queue=asyncio.Queue(maxsize=48);bridge.clients[ws]=queue
    if bridge.hello:queue.put_nowait(encode(bridge.hello))
    if bridge.playback:
        queue.put_nowait(encode({'kind':'playback_status',**bridge.playback.status()}))
        # Re-prime the shared replay at its current keyframe for a reloaded tab.
        bridge.playback.pending_seek=bridge.playback.position
    queue.put_nowait(encode({'kind':'bridge','connected':bridge.connected,'message':bridge.message}))
    await bridge.command({'op':'keyframe'})
    async def sender():
        while True:await ws.send_bytes(await queue.get())
    task=asyncio.create_task(sender())
    try:
        while True:
            message=await ws.receive_json()
            if message.get('op')=='keyframe':await bridge.command({'op':'keyframe'})
            elif message.get('op')=='ping':await ws.send_bytes(encode({'kind':'pong','host_ms':time.perf_counter()*1000}))
    except (WebSocketDisconnect,RuntimeError):pass
    finally:
        bridge.clients.pop(ws,None);task.cancel()
        with contextlib.suppress(asyncio.CancelledError,RuntimeError):await task

@app.get('/api/calibration')
async def calibration():
    path=ROOT/'config/calibration.json'
    return json.loads(path.read_text()) if path.exists() else {'validated':False}

@app.post('/api/calibration/frame')
async def calibration_frame(request:Request,kind:str='ground'):
    from .calibration import capture
    raw=await request.body()
    if len(raw)>8*1024*1024:raise HTTPException(413,'Image too large')
    try:return await asyncio.to_thread(capture,raw,kind)
    except ValueError as e:raise HTTPException(400,str(e))

@app.post('/api/calibration/intrinsics')
async def calibration_intrinsics(request:Request):
    from .calibration import intrinsics
    payload=await request.json()
    try:return await asyncio.to_thread(intrinsics,float(payload.get('square_mm',0)))
    except (ValueError,TypeError) as e:raise HTTPException(400,str(e))

@app.post('/api/calibration/fit')
async def calibration_fit(request:Request):
    from .calibration import fit
    try:return await asyncio.to_thread(fit,await request.json())
    except (ValueError,KeyError,TypeError) as e:raise HTTPException(400,str(e))

@app.post('/api/calibration/apply')
async def calibration_apply():
    path=ROOT/'config/calibration.json'
    if not path.exists():raise HTTPException(409,'No validated calibration exists')
    profile=json.loads(path.read_text())
    if not profile.get('validated'):raise HTTPException(409,'Calibration is not validated')
    try:
        await asyncio.to_thread(adb,'push',str(path),'/mnt/sdcard/navig8/current/calibration.json')
        await bridge.command({'op':'stop'})
        await asyncio.sleep(3)
        await asyncio.to_thread(adb,'shell','nohup sh /mnt/sdcard/navig8/current/runner.sh >/tmp/navig8-launch.log 2>&1 </dev/null & sleep 1')
        return {'applied':profile['id']}
    except Exception as e:raise HTTPException(503,str(e))

@app.get('/api/frame')
async def frame():
    path=ROOT/'data/current-frame.jpg'
    if not path.exists():raise HTTPException(404,'Capture a calibration frame in the UI first')
    return FileResponse(path)

dist=ROOT/'ui/dist'
if dist.exists():
    app.mount('/assets',StaticFiles(directory=dist/'assets'),name='assets')
    @app.get('/')
    async def index():return FileResponse(dist/'index.html')
