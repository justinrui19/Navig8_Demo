"""Explicit USB field-session discovery/import. No cloud and no automatic deletion."""
from __future__ import annotations
import hashlib
import json
import re
import shutil
from pathlib import Path
from .device import adb
from .device_lock import DeviceLease
from .recordings import inspect, sha256, SAFE_ID

ROOT=Path(__file__).resolve().parents[1]
REMOTE='/mnt/sdcard/navig8/recordings'
DEVICE_ID=re.compile(r'field-[a-f0-9]{8}-[0-9]+-[0-9]+')


def discover():
    identity=adb('shell','cat /proc/device-tree/model')
    if 'Luckfox Pico Max' not in identity:raise ValueError('Unexpected device identity')
    script='''
for d in /mnt/sdcard/navig8/recordings/field-*; do
 [ -d "$d" ] || continue
 name=${d##*/}
 case "$name" in *[!a-zA-Z0-9_-]*) continue;; esac
 file=''
 if [ -f "$d/session.n8" ]; then file=session.n8; elif [ -f "$d/session.n8.partial" ]; then file=session.n8.partial; else continue; fi
 printf '%s %s %s\\n' "$name" "$file" "$(wc -c < "$d/$file")"
done'''
    listing=adb('shell',script).splitlines()
    if len(listing)>1000:raise ValueError('Unexpected number of device recording segments')
    result=[];unreadable=[]
    for line in listing:
        if not line.strip():continue
        name,file,size=line.split()
        if not DEVICE_ID.fullmatch(name) or file not in ('session.n8','session.n8.partial'):
            raise ValueError('Invalid device recording path')
        raw=adb('shell',f'if [ -f {REMOTE}/{name}/manifest.json ]; then cat {REMOTE}/{name}/manifest.json; fi')
        try:
            manifest=json.loads(raw);session=manifest.get('recording_session_id','')
            if not re.fullmatch(r'field-[a-f0-9]{8}-[0-9]+',session):raise ValueError('Invalid device session metadata')
            row={'directory':name,'file':file,'bytes':int(size),'manifest':manifest}
        except (ValueError,TypeError,AttributeError) as error:
            unreadable.append({'directory':name,'error':str(error)})
            # The boot/session/segment ID is independently encoded in the
            # dedicated directory name. Verify it against saved hello packets
            # during import before accepting recovered metadata.
            session,number=name.rsplit('-',1)
            manifest={'recording_session_id':session,'segment':int(number),
                'complete':False,'stop_reason':'manifest_recovered','metadata_reconstructed':True}
            row={'directory':name,'file':file,'bytes':int(size),'manifest':manifest}
        row['manifest_raw']=raw
        row['session_id']=session;result.append(row)
    free=adb('shell',"df -k /mnt/sdcard | tail -1 | awk '{print $4}'").strip()
    return {'segments':result,'unreadable_segments':unreadable,'free_bytes':int(free)*1024}


def import_segments(segments:list[dict],destination:Path,progress=None):
    """Merge compatible local segments, preserving source bytes in originals/."""
    if not segments:raise ValueError('No recording segments selected')
    ordered=sorted(segments,key=lambda x:int(x['manifest']['segment']))
    source_ids={x['manifest']['recording_session_id'] for x in ordered}
    if len(source_ids)!=1:raise ValueError('Select one continuous device session')
    checked=[];model_ids=set();calibration_modes=set();identity=hashlib.sha256()
    for row in ordered:
        path=Path(row['local_file'])
        try:index=inspect(path,recover=True)
        except ValueError as error:
            if row['manifest'].get('complete',False):raise
            index=None;row['recovery_error']=str(error)
        if index is not None:
            if index['sessions']!=[row['manifest']['recording_session_id']]:
                raise ValueError('Segment metadata does not match its recorded device session')
            if len(index['models'])!=1:raise ValueError('A segment has incompatible models')
            model_ids.update(index['models']);calibration_modes.add(index['metadata'].get('ranging_mode','unknown'))
        digest=sha256(path);identity.update(digest.encode());checked.append((row,path,index,digest))
    if not any(index is not None for _,_,index,_ in checked):raise ValueError('No segment contains a recoverable picture. Original device files were preserved.')
    if len(model_ids)!=1 or len(calibration_modes)!=1:
        raise ValueError('A device session changed model or ranging configuration')
    rid='field-'+identity.hexdigest()[:20];folder=destination/rid
    if (folder/'manifest.json').exists():
        old=json.loads((folder/'manifest.json').read_text())
        if sha256(folder/'session.n8')!=old['session_sha256']:raise ValueError('Existing imported recording changed on disk')
        return old
    if folder.exists():
        if folder.is_symlink() or folder.parent.resolve()!=destination.resolve():
            raise ValueError('Unexpected import directory')
        if not (folder/'IMPORT-ERROR.txt').is_file():raise ValueError('An unfinished import already occupies this session ID')
        import time
        preserved=destination/(rid+'-failed-'+str(time.time_ns()))
        if preserved.parent.resolve()!=destination.resolve():raise ValueError('Unexpected recovery path')
        folder.rename(preserved)
    required=sum(path.stat().st_size+(index['valid_bytes'] if index else 0) for _,path,index,_ in checked)
    destination.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(destination).free<required+1024**3:raise ValueError('Keep at least 1 GiB free on the PC after import')
    folder.mkdir();originals=folder/'originals';originals.mkdir();receipts=[]
    try:
        previous_stamp=None
        with (folder/'session.n8.importing').open('xb') as writer:
            for number,(row,path,index,digest) in enumerate(checked):
                name=row['directory']
                if not SAFE_ID.fullmatch(name):raise ValueError('Invalid segment directory')
                original=originals/name;original.mkdir()
                shutil.copy2(path,original/path.name)
                (original/'manifest.json').write_text(json.dumps(row['manifest'],indent=2))
                if 'manifest_raw' in row:(original/'manifest-source.json').write_bytes(row['manifest_raw'].encode('utf-8'))
                if sha256(original/path.name)!=digest:raise ValueError('Original recording copy failed checksum verification')
                if index is None:
                    receipts.append({'directory':name,'source_sha256':digest,'source_bytes':path.stat().st_size,
                        'retained_bytes':0,'tail_error':row['recovery_error'],'device_complete':False,'skipped':True})
                    continue
                if previous_stamp is not None and index['first_stamp']<previous_stamp:
                    raise ValueError('Device segments overlap or have reversed clocks')
                previous_stamp=index['last_stamp']
                with path.open('rb') as reader:
                    remaining=index['valid_bytes']
                    while remaining:
                        block=reader.read(min(1024*1024,remaining))
                        if not block:raise ValueError('Segment changed during import')
                        writer.write(block);remaining-=len(block)
                receipts.append({'directory':name,'source_sha256':digest,
                    'source_bytes':path.stat().st_size,'retained_bytes':index['valid_bytes'],
                    'tail_error':index['tail_error'],'device_complete':row['manifest'].get('complete',False)})
                if progress:progress(f'Verified segment {number+1} of {len(checked)}')
        combined=folder/'session.n8.importing';index=inspect(combined)
        numbers={int(row['manifest']['segment']) for row in ordered}
        missing=sorted(set(range(1,max(numbers)+1))-numbers)
        skipped=[int(row['manifest']['segment']) for row,_,index,_ in checked if index is None]
        result={'id':rid,'origin':'device-field','source':'live',
            'recording_session_id':next(iter(source_ids)),'duration_s':round(index['duration_s'],3),
            'complete':not missing and not skipped and all(row['manifest'].get('complete',False) and not idx['recovered'] for row,_,idx,_ in checked),
            'playable':True,'recovered':bool(missing) or bool(skipped) or any(idx['recovered'] or not row['manifest'].get('complete',False) for row,_,idx,_ in checked),
            'missing_segments':missing,
            'skipped_segments':skipped,
            'stop_reasons':sorted({row['manifest'].get('stop_reason','unknown') for row,_,_,_ in checked}
                -{'segment_boundary','clean_shutdown','user_stopped'}),
            'model':index['metadata'].get('model'),'calibration':index['metadata'].get('calibration'),
            'ranging_mode':next(iter(calibration_modes)),'segments':receipts,
            'video_frames':index['video_frames'],'decision_frames':index['decision_frames'],
            'session_sha256':sha256(combined),'simulation_only':all(row['manifest'].get('simulation_only',True) for row in ordered),
            'provenance':'Actual on-device video and saved perception; no host obstacle inference. Original device files retained locally and on SD.'}
        combined.rename(folder/'session.n8')
        (folder/'manifest.json').write_text(json.dumps(result,indent=2))
        return result
    except Exception:
        # Preserve partial import and originals for inspection; never delete data.
        (folder/'IMPORT-ERROR.txt').write_text('Import did not finish. Source device files and local originals were not deleted.')
        raise


def download_session(session_id:str,progress=None):
    with DeviceLease():
        available=discover();rows=[r for r in available['segments'] if r['session_id']==session_id]
        if not rows:raise ValueError('No matching device recording')
        if shutil.disk_usage(ROOT).free<sum(r['bytes'] for r in rows)*3+1024**3:
            raise ValueError('Not enough PC space for verified originals and playback; keep 1 GiB free afterward')
        cache=ROOT/'data/field-imports'/session_id;cache.mkdir(parents=True,exist_ok=True)
        for n,row in enumerate(rows):
            remote=f"{REMOTE}/{row['directory']}/{row['file']}"
            digest=adb('shell','sha256sum '+remote).split()[0]
            if not re.fullmatch(r'[a-f0-9]{64}',digest):raise ValueError('Device checksum is unavailable')
            folder=cache/row['directory'];folder.mkdir(exist_ok=True);local=folder/row['file']
            if not local.exists() or sha256(local)!=digest:
                if progress:progress(f'Downloading segment {n+1} of {len(rows)}')
                adb('pull',remote,str(local),timeout=300)
            if sha256(local)!=digest:raise ValueError('USB copy checksum failed; source may still be recording. Finish recording before importing.')
            row['local_file']=str(local)
        return import_segments(rows,ROOT/'recordings',progress)
