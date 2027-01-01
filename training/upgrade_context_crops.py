"""Re-extract existing train crops from original Vistas JPEGs before resizing.

The selected parents, normalized crop geometry, labels and all evaluation data
stay fixed. New file names keep the stage 1 dataset unchanged.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
import hashlib
import io
import json
from pathlib import Path
import shutil
import zipfile
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
def main():
    data=ROOT/'data/dataset';old=ROOT/'data/crops';dest=ROOT/'data/context-hires';(dest/'images/train').mkdir(parents=True,exist_ok=True);(dest/'labels/train').mkdir(parents=True,exist_ok=True)
    source_manifest=json.loads((old/'manifest.json').read_text());parents={Path(s).name for s in (data/'train.txt').read_text().splitlines()};groups=defaultdict(list)
    for row in source_manifest['records']:
        assert row['parent_split']=='train' and row['parent'] in parents;groups[row['parent']].append(row)
    p=argparse.ArgumentParser();p.add_argument('archive',type=Path,help='Mapillary Vistas v2.0 zip');archive=p.parse_args().archive;records=[]
    with zipfile.ZipFile(archive) as z:
        def process(pair):
            parent,items=pair;source=data/'images/train'/parent;result=[]
            with Image.open(source) as prepared:pw,ph=prepared.size
            if parent.startswith('map_'):
                member='training/images/'+Path(parent).stem.removeprefix('map_')+'.jpg';raw=z.read(member);image=Image.open(io.BytesIO(raw)).convert('RGB');iw,ih=image.size;source_hash=hashlib.sha256(raw).hexdigest();crc=z.getinfo(member).CRC
            else:image=None;iw,ih=pw,ph;source_hash=hashlib.sha256(source.read_bytes()).hexdigest();crc=None
            for row in items:
                output_name='hires_'+row['image'];output=dest/'images/train'/output_name
                if image is not None:
                    l,t,r,b=row['crop_pixels'];extent=(l/pw*iw,t/ph*ih,r/pw*iw,b/ph*ih);cw=extent[2]-extent[0];ch=extent[3]-extent[1];scale=min(1.,960/max(cw,ch));size=(max(1,round(cw*scale)),max(1,round(ch*scale)))
                    crop=image.transform(size,Image.Transform.EXTENT,extent,resample=Image.Resampling.BICUBIC);crop.save(output,quality=93)
                else:shutil.copy2(old/'images/train'/row['image'],output)
                label=old/'labels/train'/Path(row['image']).with_suffix('.txt').name;destination=dest/'labels/train'/Path(output_name).with_suffix('.txt').name;shutil.copy2(label,destination)
                assert label.read_bytes()==destination.read_bytes()
                result.append({**row,'image':output_name,'original_crop_image':row['image'],'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'label_sha256':hashlib.sha256(destination.read_bytes()).hexdigest(),'original_source_sha256':source_hash,'source_zip_crc32':crc,'original_source_size':[iw,ih],'crop_geometry_reference_size':[pw,ph],'method':'original-resolution extent crop before resize' if image is not None else 'COCO native-size compact crop preserved'})
            return result
        with ThreadPoolExecutor(max_workers=3) as pool:
            for index,result in enumerate(pool.map(process,sorted(groups.items()))):
                records.extend(result)
                if index%100==0:print('Original source groups processed',index+1,'/ crops',len(records),flush=True)
    assert len(records)==3600
    report={'schema':'v5-context-original-resolution-before-cropping','seed':42,'source_split':'train only','count':len(records),'parent_frames':len(groups),'source_crop_manifest_sha256':hashlib.sha256((old/'manifest.json').read_bytes()).hexdigest(),'labels_changed':False,'validation_test_changed':False,'notes':'Same selected parents and normalized crop geometry. Original-resolution Vistas JPEGs are cropped before resizing to at most 960 pixels. COCO native-size crops are unchanged. The old v4 crop files remain intact.','records':records}
    (dest/'manifest.json').write_text(json.dumps(report,indent=2));print('UPGRADED CONTEXT CROPS',len(records),'from',len(groups),'original train parents',flush=True)
if __name__=='__main__':main()
