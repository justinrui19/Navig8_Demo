"""Evaluate saved YOLO/board predictions, retaining full and size-conditioned results."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]

def xyxy(row):
    x,y,w,h=row;return np.array([x-w/2,y-h/2,x+w/2,y+h/2])
def ious(box,boxes):
    if not len(boxes):return np.array([])
    area=np.maximum(0,np.minimum(box[2:],boxes[:,2:])-np.maximum(box[:2],boxes[:,:2])).prod(1)
    return area/np.maximum(1e-12,(box[2:]-box[:2]).prod()+(boxes[:,2:]-boxes[:,:2]).prod(1)-area)
def average_precision(recall,precision):
    if not len(recall):return 0.
    precision=np.maximum.accumulate(precision[::-1])[::-1]
    indices=np.searchsorted(recall,np.linspace(0,1,101),side='left')
    return float(np.mean([precision[index] if index<len(precision) else 0. for index in indices]))

def evaluate(images,names,config,mode='all',thresholds=None,pole_band=None):
    results={};thresholds=thresholds or {}
    for cls,name in enumerate(names):
        scores=[];matches=[];positives=0
        for image in images:
            scale=np.array(image['size'])/max(image['size'])*480
            gt=[r for r in image['labels'] if r['class_id']==cls];boxes=np.array([r['box'] for r in gt]).reshape(-1,4)
            allowed=np.ones(len(gt),dtype=bool)
            if mode=='prominent':
                spec=config['prominent_image_objects'][name];allowed=np.array([(r['box'][2]-r['box'][0])*scale[0]>=spec['min_width'] and (r['box'][3]-r['box'][1])*scale[1]>=spec['min_height'] for r in gt],dtype=bool)
            if pole_band is not None:
                if name!='pole_bollard':continue
                allowed=np.array([pole_band[0]<=(r['box'][2]-r['box'][0])*scale[0]<pole_band[1] for r in gt],dtype=bool)
            positives+=int(allowed.sum());used=set()
            preds=sorted([r for r in image['predictions'] if r['class_id']==cls],key=lambda r:-r['confidence'])
            for pred in preds:
                overlap=ious(np.array(pred['box']),boxes);eligible=[i for i in np.argsort(-overlap) if i not in used and overlap[i]>=config['iou_threshold']]
                valid_match=next((i for i in eligible if allowed[i]),None)
                chosen=valid_match if valid_match is not None else eligible[0] if eligible else None
                if chosen is not None:
                    used.add(chosen)
                    if not allowed[chosen]:continue
                    hit=1
                else:
                    if mode=='prominent':
                        spec=config['prominent_image_objects'][name];b=pred['box']
                        if (b[2]-b[0])*scale[0]<spec['min_width'] or (b[3]-b[1])*scale[1]<spec['min_height']:continue
                    if pole_band is not None:
                        b=pred['box']
                        if not pole_band[0]<=(b[2]-b[0])*scale[0]<pole_band[1]:continue
                    hit=0
                scores.append(pred['confidence']);matches.append(hit)
        order=np.argsort(-np.array(scores),kind='stable');s=np.array(scores)[order];tp=np.cumsum(np.array(matches)[order]);fp=np.arange(1,len(order)+1)-tp
        recall=tp/max(positives,1);precision=tp/np.maximum(tp+fp,1);f1=2*precision*recall/np.maximum(precision+recall,1e-12)
        # An INT8 score can occur many times. A threshold includes the whole
        # tied-score group; intermediate ranks are not attainable thresholds.
        endpoints=np.r_[np.flatnonzero(s[:-1]!=s[1:]),len(s)-1] if len(s) else np.array([],dtype=int)
        best=int(endpoints[np.argmax(f1[endpoints])]) if len(endpoints) else None
        selected=float(thresholds.get(name,s[best] if best is not None else .3));keep=s>=selected
        count=int(keep.sum());true=int(tp[count-1]) if count else 0
        results[name]={'ground_truth_instances':positives,'predictions_at_threshold':count,'true_positives':true,'false_positives':count-true,'precision':true/count if count else 0.,'recall':true/positives if positives else 0.,'ap50':average_precision(recall,precision) if positives and len(s) else 0.,'confidence_threshold':selected,'enough_instances_100':positives>=100}
    return results

def load_images(dataset,split,predictions,board_jsonl=None,limit=50):
    by_key={}
    if board_jsonl:
        for line in board_jsonl.read_text().splitlines():
            row=json.loads(line)
            if row.get('kind')=='summary':continue
            if 'error' in row:raise ValueError('Failed board prediction: '+str(row))
            if row['key'] in by_key:raise ValueError('Duplicate prediction key: '+row['key'])
            by_key[row['key']]=row
    names=json.loads((dataset/'audit.json').read_text())['classes'];images=[]
    for entry in (dataset/f'{split}.txt').read_text().splitlines():
        path=dataset/entry.removeprefix('./');labels=[]
        with Image.open(path) as im:size=list(im.size)
        for line in (dataset/'labels'/split/path.with_suffix('.txt').name).read_text().splitlines():
            c,*box=map(float,line.split());labels.append({'class_id':int(c),'box':xyxy(box).tolist()})
        preds=[]
        if board_jsonl:
            if path.stem not in by_key:raise ValueError('Missing board result: '+path.stem)
            row=by_key[path.stem]
            if [row.get('width'),row.get('height')]!=size:raise ValueError('Prediction/source geometry mismatch: '+path.stem)
            for result in row['detections']:
                box=result['box'];confidence=result['confidence']
                if len(box)!=4 or not np.isfinite(box).all() or not np.isfinite(confidence) or confidence<0:raise ValueError('Invalid prediction values: '+path.stem)
                if box[2]<box[0] or box[3]<box[1]:raise ValueError('Inverted prediction box: '+path.stem)
            preds=[{'class_id':names.index(r['class_name']),'box':np.clip(r['box'],0,1).tolist(),'confidence':r['confidence']} for r in row['detections']]
        else:
            pred=predictions/path.with_suffix('.txt').name
            if pred.exists():
                for line in pred.read_text().splitlines():
                    c,x,y,w,h,confidence=map(float,line.split());preds.append({'class_id':int(c),'box':np.clip(xyxy([x,y,w,h]),0,1).tolist(),'confidence':confidence})
        images.append({'key':path.stem,'size':size,'labels':labels,'predictions':sorted(preds,key=lambda r:-r['confidence'])[:limit]})
    return images,names

def prediction_provenance(path,expected_count):
    raw=path.read_bytes();lines=raw.splitlines()
    if not lines:raise ValueError('Empty prediction file')
    summary=json.loads(lines[-1])
    if summary.get('kind')!='summary' or summary.get('processed')!=expected_count or summary.get('errors')!=0:raise ValueError('Complete, error-free prediction summary required')
    if len(lines)!=expected_count+1:raise ValueError('Unexpected prediction record count')
    return {**summary,'predictions_sha256':hashlib.sha256(raw).hexdigest()}

def main():
    p=argparse.ArgumentParser();p.add_argument('--dataset',type=Path,default=ROOT/'data/dataset');p.add_argument('--predictions',type=Path);p.add_argument('--board-jsonl','--jsonl',type=Path);p.add_argument('--split',choices=['val','test'],default='val');p.add_argument('--thresholds',type=Path);p.add_argument('--output',type=Path,required=True);p.add_argument('--model-id',required=True);a=p.parse_args()
    if not a.predictions and not a.board_jsonl:raise ValueError('Saved prediction directory or board JSONL required')
    if a.split=='test' and not a.thresholds:raise ValueError('Final test requires validation-frozen thresholds')
    config=json.loads((ROOT/'training/evaluation.json').read_text());images,names=load_images(a.dataset,a.split,a.predictions,a.board_jsonl,config['max_detections_per_image'])
    thresholds=json.loads(a.thresholds.read_text()) if a.thresholds else None
    prominent=evaluate(images,names,config,'prominent',thresholds)
    if thresholds is None:thresholds={name:r['confidence_threshold'] for name,r in prominent.items()}
    report={'model_id':a.model_id,'split':a.split,'images':len(images),'evaluation_config':config,'evaluator_version':'v2-tied-score-thresholds','prediction_source':prediction_provenance(a.board_jsonl,len(images)) if a.board_jsonl else {'backend':'YOLO text predictions; provenance supplied separately'},'threshold_selection':'max F1 at complete tied-score groups on prominent validation objects' if not a.thresholds else str(a.thresholds),'thresholds':thresholds,'complete_set':evaluate(images,names,config,'all',thresholds),'prominent_image_objects':evaluate(images,names,config,'prominent',thresholds),'pole_width_bands':{str(band):evaluate(images,names,config,'all',thresholds,band)['pole_bollard'] for band in config['pole_width_bands']}}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(report,indent=2));a.output.with_name(a.output.stem+'-thresholds.json').write_text(json.dumps(thresholds,indent=2))
    print('Model:',a.model_id,' / split:',a.split)
    for name,row in report['prominent_image_objects'].items():print(f"{name:14s}  N={row['ground_truth_instances']:4d}  P={row['precision']:.3f}  R={row['recall']:.3f}  AP50={row['ap50']:.3f}")
if __name__=='__main__':main()
