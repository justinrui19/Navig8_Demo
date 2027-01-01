"""Select independent calibration images and balanced training examples, never val/test labels."""
import hashlib
import json
import random
import shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def main():
    rng=random.Random(42);data=ROOT/'data/dataset';dest=ROOT/'data/quantization';(dest/'images').mkdir(parents=True,exist_ok=True)
    selected=list(sorted((data/'images/calibration').glob('*.jpg')))
    training=[data/line.removeprefix('./') for line in (data/'train.txt').read_text().splitlines()];rng.shuffle(training)
    classes={p:{int(line.split()[0]) for line in (data/'labels/train'/p.with_suffix('.txt').name).read_text().splitlines()} for p in training}
    for c in [8,3,4,5,6,7,2,0,1]:
        choices=[p for p in training if c in classes[p] and p not in selected];selected.extend(choices[:min(9,200-len(selected))])
    selected.extend(p for p in training if p not in selected);selected=selected[:200]
    records=[]
    for index,p in enumerate(selected):
        dst=dest/'images'/f'{index:04d}.jpg';shutil.copy2(p,dst);records.append({'file':dst.name,'source':p.relative_to(ROOT).as_posix(),'sha256':hashlib.sha256(dst.read_bytes()).hexdigest(),'use':'quantization only'})
    (dest/'selection.json').write_text(json.dumps({'seed':42,'count':len(records),'images':records,'evaluation_images_used':False},indent=2))
    prefix=(dest/'images').as_posix()+'/'
    (dest/'calibration.txt').write_text(''.join(prefix+r['file']+'\n' for r in records));print('Selected calibration images:',len(records),flush=True)
if __name__=='__main__':main()
