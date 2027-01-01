"""Add annotated indoor COCO chairs without treating outdoor poles as negatives."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import urllib.request
import zipfile
import io
from collections import defaultdict,Counter
from PIL import Image
from prepare_vistas import ROOT,CLASSES

URL='https://s3.amazonaws.com/images.cocodataset.org/annotations/annotations_trainval2017.zip'
MAPPING={'person':'person','car':'vehicle','bus':'vehicle','truck':'vehicle','bicycle':'cycle','motorcycle':'cycle','bench':'bench','chair':'chair'}
INDOOR={'dining table','couch','bed','tv','oven','refrigerator'}
def download(url,path):
    for attempt in range(3):
        try:
            partial=path.with_suffix(path.suffix+'.partial')
            with urllib.request.urlopen(url,timeout=60) as source,partial.open('wb') as out:
                while block:=source.read(1024*1024):out.write(block)
            partial.replace(path)
            return
        except Exception:
            if attempt==2:raise
def main():
    p=argparse.ArgumentParser();p.add_argument('--train',type=int,default=1500);a=p.parse_args()
    cache=ROOT/'data/coco';cache.mkdir(parents=True,exist_ok=True);archive=cache/'annotations_trainval2017.zip'
    if not archive.exists():print('Downloading official COCO annotation archive',flush=True);download(URL,archive)
    dst=ROOT/'data/dataset';records=[];counts=Counter()
    with zipfile.ZipFile(archive) as z:
        for official in ['val2017','train2017']:
            print('Reading annotations',official,flush=True)
            data=json.loads(z.read(f'annotations/instances_{official}.json'))
            cats={c['id']:c['name'] for c in data['categories']};annotations=defaultdict(list);present=defaultdict(set)
            for ann in data['annotations']:
                annotations[ann['image_id']].append(ann);present[ann['image_id']].add(cats[ann['category_id']])
            selected=[im for im in data['images'] if 'chair' in present[im['id']] and present[im['id']]&INDOOR and not present[im['id']]&{'car','bus','truck','bicycle','motorcycle'}]
            selected.sort(key=lambda im:hashlib.sha256(f'navig8-coco:{im["id"]}'.encode()).hexdigest())
            if official=='train2017':selected=selected[:a.train]
            print('Selected annotated indoor chair scenes',official,len(selected),flush=True)
            def process(im):
                number=im['id'];name=f'coco_{number:012d}';split='train' if official=='train2017' else 'val' if number%2==0 else 'test'
                path=dst/'images'/split/(name+'.jpg');path.parent.mkdir(parents=True,exist_ok=True)
                if not path.exists():
                    source_url=im['coco_url'].replace('http://images.cocodataset.org/','https://s3.amazonaws.com/images.cocodataset.org/').replace('https://images.cocodataset.org/','https://s3.amazonaws.com/images.cocodataset.org/')
                    with urllib.request.urlopen(source_url,timeout=40) as r:raw=r.read()
                    image=Image.open(io.BytesIO(raw)).convert('RGB');image.thumbnail((1280,1280),Image.Resampling.LANCZOS);image.save(path,quality=92)
                labels=[];classes=[]
                for ann in annotations[number]:
                    mapped=MAPPING.get(cats[ann['category_id']])
                    if mapped is None or ann.get('iscrowd'):continue
                    x,y,w,h=ann['bbox'];iw,ih=im['width'],im['height']
                    if min(w,h)<3:continue
                    labels.append(f'{CLASSES.index(mapped)} {(x+w/2)/iw:.7f} {(y+h/2)/ih:.7f} {w/iw:.7f} {h/ih:.7f}');classes.append(mapped)
                label=dst/'labels'/split/(name+'.txt');label.parent.mkdir(parents=True,exist_ok=True);label.write_text('\n'.join(labels))
                return {'image':str(path.relative_to(dst)),'source':'COCO 2017','official_split':official,'id':number,'license_id':im['license'],'source_url':im['coco_url'],'split':split},Counter(classes)
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                for i,(record,classes) in enumerate(pool.map(process,selected)):
                    records.append(record);counts.update(classes);counts[f'{record["split"]}_images']+=1
                    if i%50==0:print('COCO prepared',i+1,dict(counts),flush=True)
            licenses=data['licenses'];del data,annotations,present
    (dst/'coco-manifest.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in records));(dst/'coco-licenses.json').write_text(json.dumps(licenses,indent=2))
    print('COCO preparation complete',dict(counts),flush=True)
if __name__=='__main__':main()
