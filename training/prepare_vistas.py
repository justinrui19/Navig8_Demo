"""Stream a licensed Vistas v2 archive into a compact, reproducible YOLO dataset.

Can read a growing Chrome download. Never changes or deletes the source archive.
Image selection is deterministic; official training/validation boundaries are kept.
"""
from __future__ import annotations
import argparse
import hashlib
import io
import json
import time
from pathlib import Path, PurePosixPath
from collections import Counter
import cv2
import numpy as np
from scipy import ndimage
from PIL import Image
from stream_unzip import stream_unzip

ROOT=Path(__file__).resolve().parents[1]
CLASSES=['person','vehicle','cycle','pole_bollard','barrier','bin','bench','chair','crosswalk']
MAPPING={
 'human--person--individual':'person','human--rider--bicyclist':'person','human--rider--motorcyclist':'person','human--rider--other-rider':'person',
 'object--vehicle--car':'vehicle','object--vehicle--bus':'vehicle','object--vehicle--truck':'vehicle','object--vehicle--caravan':'vehicle',
 'object--vehicle--bicycle':'cycle','object--vehicle--motorcycle':'cycle',
 'object--support--pole':'pole_bollard','object--support--utility-pole':'pole_bollard',
 'construction--barrier--temporary':'barrier','object--traffic-cone':'barrier',
 'object--trash-can':'bin','object--bench':'bench','marking--discrete--crosswalk-zebra':'crosswalk',
 'marking-only--discrete--crosswalk-zebra':'crosswalk',
}
def partition(key,official):
    value=int(hashlib.sha256(('navig8-v1:'+key).encode()).hexdigest()[:8],16)/2**32
    if official=='training':return 'train' if value<.40 else None
    if official=='validation':return 'val' if value<.5 else 'test'
    return 'calibration' if value<.03 else None

def chunks(path,growing):
    offset=0;last_data=time.monotonic();signature=path.open('rb').read(64)
    while True:
        actual=path if path.exists() else path.with_suffix('')
        if not actual.exists():
            matches=[]
            for candidate in path.parent.glob('*.zip'):
                if candidate.stat().st_size<offset:continue
                with candidate.open('rb') as check:
                    if check.read(64)==signature:matches.append(candidate)
            if len(matches)==1:actual=matches[0]
        with actual.open('rb') as f:
            f.seek(offset);data=f.read(1024*1024)
        if data:
            offset+=len(data);last_data=time.monotonic();yield data
        elif not growing or time.monotonic()-last_data>900:break
        else:time.sleep(.5)

def boxes(instance,config):
    h,w=instance.shape
    if max(h,w)>1280:
        ratio=1280/max(h,w);instance=cv2.resize(instance,(round(w*ratio),round(h*ratio)),interpolation=cv2.INTER_NEAREST)
    h,w=instance.shape;result=[];cross=[]
    bounds=ndimage.find_objects(instance)
    areas=np.bincount(instance.ravel())
    for value in np.unique(instance):
        category=int(value)//256
        if category>=len(config['labels']):continue
        name=config['labels'][category]['name'];mapped=MAPPING.get(name)
        if mapped is None:continue
        if mapped=='crosswalk':
            if config['labels'][category]['instances']:
                # Vistas supplies crossing encounter IDs across disconnected paint.
                # Preserve that annotation instead of rediscovering its components.
                if bounds[int(value)-1] is not None:
                    ys,xs=bounds[int(value)-1];x,y=xs.start,ys.start;bw,bh=xs.stop-x,ys.stop-y
                    if areas[value]>=100 and bw>=2 and bh>=5:
                        result.append([8,(x+bw/2)/w,(y+bh/2)/h,bw/w,bh/h])
            else:cross.append((instance==value).astype(np.uint8))
            continue
        # Keep an instance intact through occlusion. Only semantic fallbacks
        # need connected-component separation.
        if config['labels'][category]['instances']:
            if value==0 or bounds[int(value)-1] is None:continue
            ys,xs=bounds[int(value)-1];x,y=xs.start,ys.start;bw,bh=xs.stop-x,ys.stop-y;regions=[(x,y,bw,bh,int(areas[value]))]
        else:
            mask=(instance==value).astype(np.uint8)
            _,_,stats,_=cv2.connectedComponentsWithStats(mask,8);regions=stats[1:]
        for x,y,bw,bh,area in regions:
            if area<20 or bw<2 or bh<5:continue
            result.append([CLASSES.index(mapped),(x+bw/2)/w,(y+bh/2)/h,bw/w,bh/h])
    if cross:
        combined=np.maximum.reduce(cross)
        # Join nearby stripes; separate disconnected crossings before forming boxes.
        kernel=cv2.getStructuringElement(cv2.MORPH_RECT,(max(3,w//32)|1,max(3,h//32)|1))
        joined=cv2.morphologyEx(combined,cv2.MORPH_CLOSE,kernel)
        _,components,stats,_=cv2.connectedComponentsWithStats(joined,8)
        regions=[]
        for x,y,bw,bh,area in stats[1:]:
            if area<100 or bw<w*.025 or bh<h*.01:continue
            regions.append([int(x),int(y),int(x+bw),int(y+bh)])
        # One crossing can be interrupted by a car or lane divider. Join
        # horizontally aligned fragments, keeping distinct near/far crossings.
        changed=True
        while changed:
            changed=False
            for i in range(len(regions)):
                for j in range(i+1,len(regions)):
                    a,b=regions[i],regions[j]
                    overlap=max(0,min(a[3],b[3])-max(a[1],b[1]))
                    gap=max(0,max(a[0],b[0])-min(a[2],b[2]))
                    if overlap>=.25*min(a[3]-a[1],b[3]-b[1]) and gap<.25*w:
                        regions[i]=[min(a[0],b[0]),min(a[1],b[1]),max(a[2],b[2]),max(a[3],b[3])]
                        regions.pop(j);changed=True;break
                if changed:break
        for x1,y1,x2,y2 in regions:result.append([8,(x1+x2)/2/w,(y1+y2)/2/h,(x2-x1)/w,(y2-y1)/h])
    return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument('archive',type=Path);parser.add_argument('--growing',action='store_true');parser.add_argument('--limit',type=int,default=0);args=parser.parse_args()
    dst=ROOT/'data/dataset';dst.mkdir(parents=True,exist_ok=True)
    config=None;counts=Counter();entries=0;selected={};status=ROOT/'data/vistas/preparation-status.json';status.parent.mkdir(exist_ok=True)
    old_manifest=dst/'vistas-manifest.jsonl'
    if old_manifest.exists():
        for line in old_manifest.read_text().splitlines():
            try:
                record=json.loads(line);selected[record['key']]=record
            except ValueError:pass
    manifest=old_manifest.open('a',encoding='utf-8')
    try:
        for raw_name,size,parts in stream_unzip(chunks(args.archive,args.growing)):
            name=raw_name.decode();path=PurePosixPath(name);pieces=path.parts;entries+=1
            if name=='config_v2.0.json':
                config=json.loads(b''.join(parts));(ROOT/'data/vistas/config_v2.0.json').write_text(json.dumps(config,indent=2));continue
            image=len(pieces)==3 and pieces[1]=='images' and path.suffix.lower() in ('.jpg','.jpeg')
            label=len(pieces)==4 and pieces[1]=='v2.0' and pieces[2]=='instances' and path.suffix=='.png'
            key=path.stem;split=partition(key,pieces[0]) if pieces else None
            if not split or not(image or label):
                for _ in parts:pass
                continue
            raw=b''.join(parts)
            if image:
                target=dst/'images'/split/f'map_{key}.jpg';target.parent.mkdir(parents=True,exist_ok=True)
                if key not in selected or not target.exists():
                    im=Image.open(io.BytesIO(raw)).convert('RGB');original=im.size;im.thumbnail((1280,1280),Image.Resampling.LANCZOS);im.save(target,quality=92)
                    record={'key':key,'source':'mapillary-vistas-v2','official_split':pieces[0],'split':split,'original_size':original,'size':im.size,'image_sha256':hashlib.sha256(raw).hexdigest()}
                    selected[key]=record;manifest.write(json.dumps(record)+'\n');manifest.flush()
                counts[f'{split}_images']+=1
            elif label:
                if config is None:raise RuntimeError('v2 config missing before instances')
                instance=np.array(Image.open(io.BytesIO(raw)),dtype=np.uint16)
                if instance.ndim!=2:raise ValueError('Expected uint16 instance map')
                labels=boxes(instance,config);target=dst/'labels'/split/f'map_{key}.txt';target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text('\n'.join(' '.join([str(int(row[0]))]+[f'{v:.7f}' for v in row[1:]]) for row in labels))
                counts[f'{split}_labels']+=1
                for row in labels:counts[CLASSES[int(row[0])]]+=1
            if sum(v for k,v in counts.items() if k.endswith('_images'))%50==0 or label and counts[f'{split}_labels']%50==0:
                progress={'entries':entries,'counts':dict(counts),'complete':False,'archive':args.archive.name}
                status.write_text(json.dumps(progress,indent=2));print(json.dumps(progress),flush=True)
            if args.limit and counts.total()>=args.limit:break
    finally:manifest.close()
    yaml='path: .\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n'+''.join(f'  {i}: {name}\n' for i,name in enumerate(CLASSES))
    (dst/'dataset.yaml').write_text(yaml)
    status.write_text(json.dumps({'entries':entries,'counts':dict(counts),'complete':True},indent=2))
    print('Vistas preparation finished',dict(counts),flush=True)
if __name__=='__main__':main()
