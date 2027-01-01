"""Render a saved session to MP4 from its recorded video, detections and haptic requests."""
import argparse
import bisect
import json
import struct
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
import cv2
import imageio_ffmpeg
import numpy as np
from PIL import Image,ImageDraw,ImageFont

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from bridge.protocol import decode

def packets(path):
    with path.open('rb') as f:
        while stamp:=f.read(8):
            if len(stamp)!=8:raise ValueError('Truncated recording timestamp')
            prefix=f.read(8)
            if len(prefix)!=8:raise ValueError('Truncated recording envelope')
            nh,npayload=struct.unpack('!II',prefix)
            if nh>65536 or npayload>4194304:raise ValueError('Invalid recording envelope')
            header,payload=decode(prefix+f.read(nh+npayload))
            yield struct.unpack('!Q',stamp)[0],header,payload

@lru_cache(maxsize=32)
def font(size,bold=False):
    candidates=[Path('C:/Windows/Fonts')/('segoeuib.ttf' if bold else 'segoeui.ttf'),Path('/System/Library/Fonts/Supplemental')/('Arial Bold.ttf' if bold else 'Arial.ttf'),Path('/usr/share/fonts/truetype/dejavu')/('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf')]
    return next((ImageFont.truetype(str(p),size) for p in candidates if p.exists()),ImageFont.load_default())

def render(frame,header,state,model,timeline_pts=None):
    image=Image.new('RGB',(1440,940),'#f5f5f7');d=ImageDraw.Draw(image)
    d.text((44,22),'navig8',fill='#1d1d1f',font=font(31,True));d.text((44,88),'Session recording',fill='#1d1d1f',font=font(34,True))
    source='SC3336 CAMERA · ON-DEVICE DETECTION' if header.get('source')=='live' else 'TEST IMAGE · ON-DEVICE DETECTION'
    d.text((45,138),source,fill='#5b6370',font=font(12))
    viewport=(228,192,1212,746);w,h=viewport[2]-viewport[0],viewport[3]-viewport[1]
    pic=Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB));scale=min(w/pic.width,h/pic.height)
    target=(round(pic.width*scale),round(pic.height*scale));x=viewport[0]+(w-target[0])//2;y=viewport[1]+(h-target[1])//2
    d.rounded_rectangle(viewport,18,fill='#121418');image.paste(pic.resize(target), (x,y));d=ImageDraw.Draw(image)
    timeline_pts=header['capture_pts_us'] if timeline_pts is None else timeline_pts
    picture_fresh=0<=timeline_pts-header['capture_pts_us']<=200000
    valid=picture_fresh and state is not None and 0<=header['capture_pts_us']-state['capture_pts_us']<=200000 and all(state.get(key)==header.get(key) for key in ['session_id','source_generation','source'])
    if not picture_fresh:
        shade=Image.new('RGBA',image.size);overlay=ImageDraw.Draw(shade);overlay.rectangle(viewport,fill=(15,18,25,145));image=Image.alpha_composite(image.convert('RGBA'),shade).convert('RGB');d=ImageDraw.Draw(image)
        d.text((x+24,y+25),'Recording gap · no fresh image',font=font(18,True),fill='white')
    if valid:
        for obj in state.get('detections',[]):
            box=obj['box'];coords=(x+box[0]*target[0],y+box[1]*target[1],x+box[2]*target[0],y+box[3]*target[1])
            color='#eea35b' if obj['band']=='near' else '#a7cbff' if obj['relevant'] else '#c7cbd0'
            d.rectangle(coords,outline=color,width=2)
            label=obj['class_name'].replace('_',' ').title();r=obj.get('range_m')
            label+=f' · ~{r:.1f} m' if r is not None else ' · range unavailable' if obj['relevant'] else ''
            tx=max(x,min(coords[0],viewport[2]-250));ty=max(y,coords[1]-30)
            d.rounded_rectangle((tx,ty,tx+d.textlength(label,font=font(14))+16,ty+27),5,fill='#1a2231');d.text((tx+8,ty+4),label,font=font(14),fill='white')
    for side,left in [('left',44),('right',1232)]:
        d.rounded_rectangle((left,192,left+164,746),18,fill='#ffffff',outline='#e3e3e9')
        d.text((left+18,214),side.upper()+' CHANNEL',fill='#666674',font=font(11,True))
        c=state.get('haptics',{}).get(side,{}) if valid else {};strength=c.get('strength',0);phase=(timeline_pts-c.get('anchor_pts_us',0))/1000
        if c.get('expires_pts_us',0)<timeline_pts:strength=0
        period=c.get('on_ms',0)+c.get('off_ms',0)
        on=strength>0 and (0<=phase<390 and (phase<120 or phase>=270) if c.get('pattern')=='double' else period>0 and phase%period<c.get('on_ms',0))
        color='#d97a31' if strength>=.85 else '#467bc4'
        for radius in (52,43,34):d.ellipse((left+82-radius,330-radius,left+82+radius,330+radius),outline=color if on else '#e9edf3',width=2)
        d.rounded_rectangle((left+60,294,left+104,366),18,fill='#eef3fa',outline='#dae2ee');d.text((left+75,314),side[0].upper(),font=font(20,True),fill=color)
        value=f'{strength*100:.0f}%';d.text((left+82-d.textlength(value,font=font(36))/2,411),value,font=font(36),fill='#1d1d1f')
        d.text((left+27,464),'Requested intensity',font=font(11),fill='#70707b')
        for i in range(48):
            t=i/24*1000;active=period>0 and (t<120 or 270<=t<390 if c.get('pattern')=='double' else t%period<c.get('on_ms',0));amplitude=18*strength if active else 1
            d.line((left+12+i*3,535-amplitude,left+12+i*3,535+amplitude),fill=color if strength else '#c7cbd1',width=2)
        reason=c.get('reason','').replace('_',' ').title() if strength else 'Quiet'
        d.text((left+18,605),reason,font=font(15,True),fill='#30303a')
        d.text((left+18,635),'Range unavailable' if c.get('band')=='unknown' else c.get('band','').title(),font=font(11),fill='#777783')
        if c.get('band')=='near' and c.get('range_available') is False:d.text((left+18,655),'Range unavailable',font=font(11),fill='#777783')
        d.text((left+18,702),'Motor driven' if valid and state.get('haptic_output',{}).get(side,{}).get('state') in ('ready','uncalibrated') else 'Simulation only',font=font(11),fill='#777783')
    d.text((228,770),'SC3336 → native C++ → INT8 RKNN → tracking → haptic policy',font=font(17),fill='#454551')
    timings=state.get('timings',{}) if valid else {};metric=f"{timings.get('inference_ms',0):.1f} ms inference  ·  {timings.get('capture_to_decision_ms',0):.1f} ms capture-to-decision" if valid else 'Perception unavailable'
    d.text((228,805),metric,font=font(15),fill='#6b6b78')
    d.text((44,887),model.get('id','unknown model')+'  ·  Detections and haptic requests recorded on the board',font=font(12),fill='#73737d')
    return np.asarray(image)

def main():
    p=argparse.ArgumentParser();p.add_argument('recording',type=Path);p.add_argument('--output',type=Path,required=True);p.add_argument('--fps',type=int,default=25);p.add_argument('--start',type=float,default=0);p.add_argument('--seconds',type=float);a=p.parse_args()
    if a.start<0 or a.seconds is not None and not 1<=a.seconds<=600:raise ValueError('Invalid clip interval')
    root=a.recording if a.recording.is_dir() else a.recording.parent;path=root/'session.n8';manifest=json.loads((root/'manifest.json').read_text())
    states=[];media=[]
    with tempfile.TemporaryDirectory(prefix='navig8-export-') as temp:
        stream=Path(temp)/'video.h264';original_stream=Path(temp)/'original.h264'
        with original_stream.open('wb') as f:
            started=False
            for arrival,h,b in packets(path):
                if h.get('kind')=='state':states.append(h)
                if h.get('kind')=='video':
                    if not started and not h.get('keyframe'):continue
                    started=True;h['_encoded_offset']=f.tell();h['_encoded_bytes']=len(b);f.write(b);media.append((h,None))
                if h.get('kind')=='image':media.append((h,b))
        if not media:raise ValueError('Recording contains no pictures')
        clip_start=media[0][0]['capture_pts_us']+a.start*1e6
        clip_end=min(media[-1][0]['capture_pts_us']+1e6/a.fps,clip_start+a.seconds*1e6 if a.seconds else float('inf'))
        if clip_start>=clip_end:raise ValueError('Clip starts beyond the recording')
        key_index=max((i for i,(h,b) in enumerate(media) if h['capture_pts_us']<=clip_start and (b is not None or h.get('keyframe'))),default=0)
        last_index=next((i+1 for i,(h,b) in enumerate(media) if h['capture_pts_us']>=clip_end),len(media))
        # Keep only a preceding real keyframe and the requested media interval.
        with stream.open('wb') as f,original_stream.open('rb') as raw:
            for i,(h,b) in enumerate(media):
                if b is None and key_index<=i<last_index:
                    raw.seek(h['_encoded_offset']);f.write(raw.read(h['_encoded_bytes']))
        media=media[key_index:last_index]
        states.sort(key=lambda s:s['capture_pts_us']);pts=[s['capture_pts_us'] for s in states];a.output.parent.mkdir(parents=True,exist_ok=True)
        command=[imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','1440x940','-r',str(a.fps),'-i','pipe:0','-an','-c:v','libx264','-crf','19','-preset','veryfast','-pix_fmt','yuv420p','-movflags','+faststart',str(a.output)]
        encoder=subprocess.Popen(command,stdin=subprocess.PIPE);cap=cv2.VideoCapture(str(stream)) if stream.stat().st_size else None
        first=media[0][0]['capture_pts_us'];next_frame=clip_start;count=0
        try:
            for i,(header,jpeg) in enumerate(media):
                if jpeg is not None:frame=cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR)
                else:
                    ok,frame=cap.read()
                    if not ok:raise ValueError(f'H.264 decode ended early at frame {i}')
                index=bisect.bisect_right(pts,header['capture_pts_us'])-1;state=states[index] if index>=0 else None
                until=min(clip_end,media[i+1][0]['capture_pts_us'] if i+1<len(media) else header['capture_pts_us']+1e6/a.fps)
                while next_frame<until:
                    image=render(frame,header,state,manifest.get('model',{}),timeline_pts=next_frame)
                    encoder.stdin.write(image.tobytes());count+=1;next_frame+=1e6/a.fps
                if i%100==0:print('Rendered source frames:',i,flush=True)
        finally:
            if cap:cap.release()
            encoder.stdin.close();rc=encoder.wait()
        if rc:raise RuntimeError('Video encoding failed')
        (a.output.with_suffix('.json')).write_text(json.dumps({'recording_id':manifest['id'],'model':manifest.get('model'),'source':manifest.get('source'),'source_start_s':a.start,'frames':count,'fps':a.fps,'duration_s':count/a.fps,'rendering':'Recorded video and board telemetry; no inference during export'},indent=2))
        print('Exported',a.output,flush=True)

if __name__=='__main__':main()
