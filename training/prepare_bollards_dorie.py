"""Add explicit bollard context crops from DORIE's training split only.

Do not relabel Vistas void regions or change its validation/test definitions.
DORIE labels only selected road infrastructure, so full source images are not
added as fully annotated nine-class training negatives. Retain this limitation.
"""
import argparse
from collections import Counter
import hashlib
import io
import json
from pathlib import Path
import random
import zipfile
import numpy as np
from PIL import Image,ImageOps
from range_file import RangeFile
ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser();p.add_argument('--metadata',type=Path,default=ROOT/'data/bollards-dorie/zenodo.json');p.add_argument('--full-resolution',action='store_true');a=p.parse_args()
    metadata=json.loads(a.metadata.read_text());entry=metadata['files'][0];assert entry['key']=='DORIE.zip' and metadata['metadata']['license']['id']=='cc-by-4.0'
    remote=RangeFile(entry['links']['self'],entry['size'],budget=768*1024**2);source=ROOT/'data/bollards-dorie';dest=ROOT/'data'/('bollard-crops-hires' if a.full_resolution else 'bollard-crops');cache=source/('originals/train' if a.full_resolution else 'images/train');cache.mkdir(parents=True,exist_ok=True);(source/'labels/train').mkdir(parents=True,exist_ok=True);(dest/'images/train').mkdir(parents=True,exist_ok=True);(dest/'labels/train').mkdir(parents=True,exist_ok=True)
    records=[];counts=Counter()
    with zipfile.ZipFile(remote) as z:
        labels=[r for r in z.infolist() if '/labels/train/' in r.filename and r.filename.endswith('.txt')]
        for info in labels:
            raw=z.read(info).decode();original=[list(map(float,line.split())) for line in raw.splitlines() if line.strip()]
            posts=[r for r in original if int(r[0])==0]
            if not posts:continue
            key=Path(info.filename).stem;path=cache/(key+'.jpg')
            if not path.exists():
                name=info.filename.replace('/labels/','/images/').removesuffix('.txt')+'.JPG';raw_image=z.read(name)
                if a.full_resolution:path.write_bytes(raw_image)
                else:
                    image=Image.open(io.BytesIO(raw_image)).convert('RGB');image.thumbnail((1280,1280),Image.Resampling.LANCZOS);image.save(path,quality=93)
            image=Image.open(path).convert('RGB');width,height=image.size;reference_scale=max(width,height)/1280 if a.full_resolution else 1.;targets=[]
            for cls,x,y,w,h in original:
                if int(cls) not in (0,6,7):continue
                targets.append([3 if cls==0 else 1,x,y,w,h])
            (source/'labels/train'/(key+'.txt')).write_text('\n'.join(' '.join(map(str,r)) for r in targets)+'\n')
            for index,(_,x,y,w,h) in enumerate(posts):
                if w*width/reference_scale<3 or h*height/reference_scale<8:continue
                rng=random.Random(int(hashlib.sha256(f'dorie-crop-v1:{key}:{index}'.encode()).hexdigest()[:16],16))
                for variant in range(3):
                    ch=min(height,max(112*reference_scale,h*height*rng.uniform(2.2,4.8)));cw=min(width,max(w*width*3,ch*1.5));ch=min(height,max(ch,cw/1.7))
                    left=round(max(0,min(width-cw,x*width-cw*rng.uniform(.35,.65))));top=round(max(0,min(height-ch,y*height-ch*rng.uniform(.4,.6))));right=min(width,round(left+cw));bottom=min(height,round(top+ch));cw=right-left;ch=bottom-top
                    labels_crop=[]
                    for cls,tx,ty,tw,th in targets:
                        x1=(tx-tw/2)*width;y1=(ty-th/2)*height;x2=(tx+tw/2)*width;y2=(ty+th/2)*height
                        ix1=max(x1,left);iy1=max(y1,top);ix2=min(x2,right);iy2=min(y2,bottom);iw=max(0,ix2-ix1);ih=max(0,iy2-iy1)
                        if iw*ih/max(1,(x2-x1)*(y2-y1))<.65 or min(iw,ih)<2:continue
                        labels_crop.append([cls,((ix1+ix2)/2-left)/cw,((iy1+iy2)/2-top)/ch,iw/cw,ih/ch])
                    if not any(r[0]==3 for r in labels_crop):continue
                    name=f'dorie{"_hr" if a.full_resolution else ""}_{key}_{index:02d}_{variant}';crop=image.crop((left,top,right,bottom));crop.thumbnail((960,960),Image.Resampling.LANCZOS);output=dest/'images/train'/(name+'.jpg');crop.save(output,quality=93)
                    (dest/'labels/train'/(name+'.txt')).write_text('\n'.join(str(int(r[0]))+' '+' '.join(f'{v:.7f}' for v in r[1:]) for r in labels_crop)+'\n')
                    records.append({'image':output.relative_to(dest).as_posix(),'parent':key,'source_split':'DORIE official train','crop_source_pixels':[left,top,right,bottom],'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'labels':len(labels_crop)})
                    counts.update({'crops':1,'bollard_instances':sum(r[0]==3 for r in labels_crop)})
            counts['source_images']+=1;print(key,dict(counts),'network MB',round(remote.downloaded/1024**2,1),flush=True)
    manifest={'source':'DORIE: Dataset of Road Infrastructure Elements','doi':'10.5281/zenodo.17277466','url':'https://zenodo.org/records/17277466','license':'CC BY 4.0','archive_checksum':entry.get('checksum'),'source_split':'train only','mapping':{'0 Bollard':'3 pole_bollard','6 Car':'1 vehicle','7 Truck':'1 vehicle'},'label_coverage':'DORIE supplies selected infrastructure/vehicle labels; context crops reduce but do not eliminate unannotated-class risk. Source images are not added as complete nine-class negatives.','evaluation':'Supplemental training only. No independent bollard accuracy established by these crops. Neighboring video frames are not independent examples.','seed_rule':'SHA256 dorie-crop-v1 per source instance','counts':dict(counts),'network_bytes':remote.downloaded,'images':records}
    manifest['creators']=metadata['metadata']['creators'];manifest['schema']='dorie-v2-original-resolution-before-cropping' if a.full_resolution else 'dorie-v1-compact-source';manifest['source_image_resolution']='original JPEG, crop before resizing' if a.full_resolution else '1280-pixel compact source';manifest['crop_geometry_reference']='Minimum size rules normalized to a 1280-pixel longest source side; output at most 960 pixels'
    (dest/'manifest.json').write_text(json.dumps(manifest,indent=2));(source/'provenance.json').write_text(json.dumps({k:v for k,v in manifest.items() if k!='images'},indent=2));print('BOLLARD SUPPLEMENT COMPLETE',dict(counts),flush=True)
if __name__=='__main__':main()
