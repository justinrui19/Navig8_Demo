"""Validate labels and remove cross-split near duplicates before training."""
import concurrent.futures
import hashlib
import json
from collections import Counter,defaultdict
from pathlib import Path
from PIL import Image
from prepare_vistas import ROOT,CLASSES

def fingerprint(path):
    with Image.open(path) as im:
        im.draft('L',(64,64));im=im.convert('L').resize((9,8));pixels=list(im.getdata())
    value=0
    for y in range(8):
        for x in range(8):value=(value<<1)|int(pixels[y*9+x]>pixels[y*9+x+1])
    return value

def main():
    root=ROOT/'data/dataset';items=[];counts={};invalid=[]
    for split in ['test','val','train']:
        count=Counter()
        for image in sorted((root/'images'/split).glob('*.jpg')):
            label=root/'labels'/split/image.with_suffix('.txt').name
            if not label.exists():invalid.append(f'Missing label: {image.name}');continue
            for line in label.read_text().splitlines():
                if not line.strip():continue
                values=list(map(float,line.split()))
                if len(values)!=5:invalid.append(f'Invalid row: {label.name}');continue
                cls,x,y,w,h=values
                if cls!=int(cls) or not 0<=cls<len(CLASSES) or not (0<w<=1 and 0<h<=1 and -.00001<=x-w/2 and x+w/2<=1.00001 and -.00001<=y-h/2 and y+h/2<=1.00001):invalid.append(f'Invalid box: {label.name}');continue
                count[CLASSES[int(cls)]]+=1
            items.append((split,image));count['images']+=1
        counts[split]=dict(count)
    if invalid:raise ValueError('\n'.join(invalid[:20]))
    print('Labels valid; computing scene fingerprints',flush=True)
    kept=defaultdict(list);index=defaultdict(list);excluded=[];records=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for (split,path),value in zip(items,pool.map(fingerprint,[p for _,p in items])):
            duplicate=None
            for band in range(5):
                key=(band,(value>>(13*band))&8191)
                for old_split,old_hash,old_name in index[key]:
                    if old_split!=split and (value^old_hash).bit_count()<=4:duplicate=old_name;break
                if duplicate:break
            if duplicate:excluded.append({'image':path.name,'split':split,'near_duplicate_of':duplicate})
            else:
                kept[split].append('./images/'+split+'/'+path.name)
                for band in range(5):index[(band,(value>>(13*band))&8191)].append((split,value,path.name))
            records.append({'image':path.name,'split':split,'dhash':f'{value:016x}'})
    for split,paths in kept.items():(root/f'{split}.txt').write_text('\n'.join(paths)+'\n')
    (root/'dataset.yaml').write_text('path: .\ntrain: train.txt\nval: val.txt\ntest: test.txt\nnames:\n'+''.join(f'  {i}: {name}\n' for i,name in enumerate(CLASSES)))
    schema=json.loads((root/'provenance.json').read_text()).get('schema','unknown')
    report={'classes':CLASSES,'raw_counts':counts,'kept_images':{k:len(v) for k,v in kept.items()},'excluded_cross_split_near_duplicates':excluded,'fingerprint_rule':'64-bit dHash Hamming <=4; test takes priority over val, val over train','schema':schema}
    (root/'audit.json').write_text(json.dumps(report,indent=2));(root/'fingerprints.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in records))
    print(json.dumps(report,indent=2),flush=True)
if __name__=='__main__':main()
