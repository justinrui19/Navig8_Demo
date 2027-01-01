"""Add train-only, class-balanced context crops; validation and test stay unchanged."""
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
def main():
    rng=random.Random(42);data=ROOT/'data/dataset';output=ROOT/'data/crops';(output/'images/train').mkdir(parents=True,exist_ok=True);(output/'labels/train').mkdir(parents=True,exist_ok=True)
    pool=defaultdict(list);all_labels={};dimensions={}
    for entry in (data/'train.txt').read_text().splitlines():
        path=data/entry.removeprefix('./');rows=[list(map(float,line.split())) for line in (data/'labels/train'/path.with_suffix('.txt').name).read_text().splitlines()]
        with Image.open(path) as im:w,h=im.size
        dimensions[path]=(w,h);all_labels[path]=rows
        for index,(c,x,y,bw,bh) in enumerate(rows):
            # Avoid trying to magnify information already lost at source resolution.
            if bw*w<4 or bh*h<8 or max(bw*w,bh*h)*480/max(w,h)>180:continue
            pool[int(c)].append((path,index))
    records=[];used=set()
    for cls in [8,3,2,0,4,5,6,7,1]:
        options=pool[cls];rng.shuffle(options);count=0
        for path,index in options:
            if count>=400:break
            w,h=dimensions[path];c,x,y,bw,bh=all_labels[path][index]
            cw=min(w,max(480,bw*w*1.7,bh*h*2.0*16/9));ch=min(h,cw*9/16);cw=min(w,max(cw,ch*16/9))
            if cw>=.95*w and ch>=.95*h:continue
            left=round(max(0,min(w-cw,x*w-cw/2)));top=round(max(0,min(h-ch,y*h-ch*.58)));right=min(w,round(left+cw));bottom=min(h,round(top+ch));cw=right-left;ch=bottom-top
            key=(path.name,left,top,right,bottom)
            if key in used:continue
            used.add(key);labels=[]
            for label,xx,yy,ww,hh in all_labels[path]:
                x1=max(left,(xx-ww/2)*w);x2=min(right,(xx+ww/2)*w);y1=max(top,(yy-hh/2)*h);y2=min(bottom,(yy+hh/2)*h)
                if x2-x1<2 or y2-y1<3 or (x2-x1)*(y2-y1)/(ww*w*hh*h)<.15:continue
                labels.append([int(label),((x1+x2)/2-left)/cw,((y1+y2)/2-top)/ch,(x2-x1)/cw,(y2-y1)/ch])
            name='crop_'+hashlib.sha256(repr(key).encode()).hexdigest()[:20]
            image=Image.open(path).convert('RGB').crop((left,top,right,bottom));image.thumbnail((960,960),Image.Resampling.LANCZOS);image.save(output/'images/train'/f'{name}.jpg',quality=93)
            (output/'labels/train'/f'{name}.txt').write_text('\n'.join(' '.join([str(row[0])]+[f'{v:.7f}' for v in row[1:]]) for row in labels)+'\n')
            records.append({'image':name+'.jpg','parent':path.name,'parent_split':'train','target_class':cls,'crop_pixels':[left,top,right,bottom],'labels':len(labels)});count+=1
        print('Crops for class',cls,':',count,flush=True)
    (output/'manifest.json').write_text(json.dumps({'seed':42,'source_split':'train only','count':len(records),'records':records},indent=2));print('Total context crops',len(records),flush=True)
if __name__=='__main__':main()
