"""Parallel preparation from a completed Vistas v2 archive; resumes existing images."""
import argparse
import concurrent.futures
import hashlib
import io
import json
import time
import zipfile
from pathlib import Path
from collections import Counter
import cv2
import numpy as np
from PIL import Image
from prepare_vistas import ROOT,CLASSES,partition,boxes

def main():
    p=argparse.ArgumentParser();p.add_argument('archive',type=Path);p.add_argument('--workers',type=int,default=4);a=p.parse_args()
    cv2.setNumThreads(1)
    dst=ROOT/'data/dataset';dst.mkdir(parents=True,exist_ok=True)
    status=ROOT/'data/vistas/preparation-status.json';status.parent.mkdir(parents=True,exist_ok=True);start=time.monotonic();counts=Counter();records=[]
    with zipfile.ZipFile(a.archive) as archive:
        config=json.loads(archive.read('config_v2.0.json'));names=set(archive.namelist())
        tasks=[]
        for name in sorted(names):
            parts=name.split('/')
            if len(parts)!=3 or parts[1]!='images' or not name.endswith('.jpg'):continue
            key=Path(name).stem;split=partition(key,parts[0]);label=f'{parts[0]}/v2.0/instances/{key}.png'
            if split and (split=='calibration' or label in names):tasks.append((name,label,key,split,parts[0]))
        print(f'Preparing {len(tasks)} selected images from licensed Vistas v2',flush=True)
        def process(task):
            name,label,key,split,official=task;image_path=dst/'images'/split/f'map_{key}.jpg';image_path.parent.mkdir(parents=True,exist_ok=True)
            if not image_path.exists():
                raw=archive.read(name);image=Image.open(io.BytesIO(raw)).convert('RGB');image.thumbnail((1280,1280),Image.Resampling.LANCZOS);image.save(image_path,quality=92)
            labels=[]
            if split!='calibration':
                instance=np.array(Image.open(io.BytesIO(archive.read(label))),dtype=np.uint16)
                labels=boxes(instance,config);target=dst/'labels'/split/f'map_{key}.txt';target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text('\n'.join(' '.join([str(int(row[0]))]+[f'{v:.7f}' for v in row[1:]]) for row in labels))
            return {'key':key,'split':split,'source':'mapillary-vistas-v2','official_split':official,'labels':len(labels)},Counter(CLASSES[int(row[0])] for row in labels)
        with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
            for index,(record,label_counts) in enumerate(pool.map(process,tasks)):
                records.append(record);counts[f'{record["split"]}_images']+=1;counts.update(label_counts)
                if record['split']!='calibration':counts[f'{record["split"]}_labels']+=1
                if index%25==0:
                    progress={'processed':index+1,'total':len(tasks),'counts':dict(counts),'elapsed_s':round(time.monotonic()-start),'complete':False}
                    status.write_text(json.dumps(progress,indent=2));print(json.dumps(progress),flush=True)
    (dst/'dataset.yaml').write_text('path: .\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n'+''.join(f'  {i}: {name}\n' for i,name in enumerate(CLASSES)))
    (dst/'prepared-manifest.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in records))
    report={'processed':len(records),'counts':dict(counts),'elapsed_s':round(time.monotonic()-start),'complete':True,'source':'Mapillary Vistas v2','license':'CC BY-NC-SA 4.0','source_url':'https://www.mapillary.com/dataset/vistas','schema':'instance-bounds-v4-crosswalk-human-instances'}
    status.write_text(json.dumps(report,indent=2));(dst/'provenance.json').write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)
if __name__=='__main__':main()
