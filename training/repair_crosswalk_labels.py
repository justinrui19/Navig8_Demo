"""Repair only crosswalk rows from Vistas' human-annotated crossing instance IDs."""
import argparse
import concurrent.futures
import io
import json
import zipfile
from collections import Counter
from pathlib import Path
import cv2
import numpy as np
from PIL import Image
from prepare_vistas import ROOT,boxes
SCHEMA='instance-bounds-v4-crosswalk-human-instances'
def main():
    p=argparse.ArgumentParser();p.add_argument('archive',type=Path,help='Mapillary Vistas v2.0 zip');archive=p.parse_args().archive
    data=ROOT/'data/dataset';cv2.setNumThreads(1);totals=Counter()
    with zipfile.ZipFile(archive) as z:
        config=json.loads(z.read('config_v2.0.json'));tasks=[]
        for split in ['train','val','test']:
            official='training' if split=='train' else 'validation'
            for path in sorted((data/'labels'/split).glob('map_*.txt')):tasks.append((path,official,split))
        def process(task):
            path,official,split=task;key=path.stem.removeprefix('map_');instance=np.array(Image.open(io.BytesIO(z.read(f'{official}/v2.0/instances/{key}.png'))),dtype=np.uint16)
            before=path.read_text().splitlines();after=[line for line in before if not line.startswith('8 ')]
            crossings=[row for row in boxes(instance,config) if row[0]==8]
            after.extend(' '.join([str(int(row[0]))]+[f'{v:.7f}' for v in row[1:]]) for row in crossings);path.write_text('\n'.join(after)+('\n' if after else ''))
            return Counter({split+'_images':1,split+'_old_crosswalks':sum(line.startswith('8 ') for line in before),split+'_new_crosswalks':len(crossings),'changed_images':int(before!=after)})
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for i,counts in enumerate(pool.map(process,tasks)):
                totals.update(counts)
                if i%250==0:print('Repaired masks',i+1,'/',len(tasks),flush=True)
    provenance=json.loads((data/'provenance.json').read_text());provenance['schema']=SCHEMA;provenance['crosswalk_repair']=dict(totals);(data/'provenance.json').write_text(json.dumps(provenance,indent=2))
    report={'schema':SCHEMA,'rule':'Use human crossing IDs for instanced labels; geometric grouping only for semantic fallback','counts':dict(totals),'other_class_rows_changed':False};(data/'crosswalk-repair.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
if __name__=='__main__':main()
