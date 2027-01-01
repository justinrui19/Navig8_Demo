"""Add a few explicit bollard training crops to a separate calibration profile."""
import hashlib
import argparse
import json
from pathlib import Path
import shutil
ROOT=Path(__file__).resolve().parents[1]
def main():
    p=argparse.ArgumentParser();p.add_argument('--hires',action='store_true');a=p.parse_args()
    base=ROOT/'data/quantization';dest=ROOT/'data'/('quantization-bollards-hires' if a.hires else 'quantization-bollards');manifest=json.loads((base/'selection.json').read_text());assert manifest['evaluation_images_used'] is False
    crop_root=ROOT/'data'/('bollard-crops-hires' if a.hires else 'bollard-crops');crops=json.loads((crop_root/'manifest.json').read_text());assert crops['source_split']=='train only'
    chosen=[];parents=set()
    for row in sorted(crops['images'],key=lambda r:hashlib.sha256(('calibration-bollards-v1:'+r['image']).encode()).digest()):
        if row['parent'] in parents:continue
        chosen.append(row);parents.add(row['parent'])
        if len(chosen)==5:break
    assert len(chosen)==5
    (dest/'images').mkdir(parents=True,exist_ok=True);records=[]
    for row in manifest['images']:
        source=base/'images'/row['file'];assert hashlib.sha256(source.read_bytes()).hexdigest()==row['sha256'];shutil.copy2(source,dest/'images'/row['file']);records.append(row)
    for row in chosen:
        source=crop_root/row['image'];assert row['source_split']=='DORIE official train' and hashlib.sha256(source.read_bytes()).hexdigest()==row['sha256']
        name=f'{len(records):04d}.jpg';shutil.copy2(source,dest/'images'/name);records.append({'file':name,'source':source.relative_to(ROOT).as_posix(),'sha256':row['sha256'],'parent_source_frame':row['parent'],'use':'quantization only; supplemental training crop'})
    result={'seed':42,'count':len(records),'images':records,'evaluation_images_used':False,'base_selection_sha256':hashlib.sha256((base/'selection.json').read_bytes()).hexdigest(),'supplement_source':'DORIE official training split, CC BY 4.0, 10.5281/zenodo.17277466','note':'Separate calibration profile; the previous 200-image profile is preserved.'}
    (dest/'selection.json').write_text(json.dumps(result,indent=2));prefix=(dest/'images').as_posix()+'/'
    (dest/'calibration.txt').write_text(''.join(prefix+r['file']+'\n' for r in records));print('Bollard calibration profile:',len(records),'images; validation/test excluded')
if __name__=='__main__':main()
