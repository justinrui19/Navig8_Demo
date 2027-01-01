"""FP32 validation with the native application's RGB/letterbox and postprocessor.

Use only official or locally trained checkpoints. This is training evaluation,
not the live application and not an on-device performance measurement.
"""
import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path
import cv2
import numpy as np

CLASSES=['person','vehicle','cycle','pole_bollard','barrier','bin','bench','chair','crosswalk']

def native_letterbox(rgb,size):
    h,w=rgb.shape[:2]
    if not h or not w or rgb.ndim!=3 or rgb.shape[2]!=3 or rgb.dtype!=np.uint8:raise ValueError('Expected nonempty uint8 RGB image')
    ratio=np.float32(min(np.float32(size)/np.float32(w),np.float32(size)/np.float32(h)))
    nw=int(np.floor(np.float32(w)*ratio+np.float32(.5)));nh=int(np.floor(np.float32(h)*ratio+np.float32(.5)))
    left=(size-nw)//2;top=(size-nh)//2
    target=np.full((size,size,3),114,np.uint8);target[top:top+nh,left:left+nw]=cv2.resize(rgb,(nw,nh),interpolation=cv2.INTER_LINEAR)
    return target,{'ratio':float(ratio),'left':left,'top':top,'width':w,'height':h}

def overlaps(box,boxes):
    if not len(boxes):return np.array([])
    intersection=np.maximum(0,np.minimum(box[2:],boxes[:,2:])-np.maximum(box[:2],boxes[:,:2])).prod(1)
    return intersection/np.maximum(np.float32(1e-12),(box[2:]-box[:2]).prod()+(boxes[:,2:]-boxes[:,:2]).prod(1)-intersection)

def native_postprocess(rows,geometry,minimum=.001,nms=.45,max_candidates=200,max_detections=50):
    rows=np.asarray(rows,np.float32)
    if rows.ndim!=2 or rows.shape[1]!=14 or not np.isfinite(rows).all():raise ValueError('Expected finite decoded nine-class YOLO rows')
    classes=rows[:,5:].argmax(1);scores=rows[:,4]*rows[np.arange(len(rows)),5+classes]
    keep=scores>=minimum;rows=rows[keep];classes=classes[keep];scores=scores[keep]
    boxes=np.empty((len(rows),4),np.float32)
    for axis in [0,1]:
        pad=np.float32(geometry['left'] if axis==0 else geometry['top']);extent=np.float32(geometry['width'] if axis==0 else geometry['height']);ratio=np.float32(geometry['ratio'])
        boxes[:,axis]=(rows[:,axis]-rows[:,axis+2]*np.float32(.5)-pad)/ratio/extent
        boxes[:,axis+2]=(rows[:,axis]+rows[:,axis+2]*np.float32(.5)-pad)/ratio/extent
    inside=(boxes[:,2]>0)&(boxes[:,3]>0)&(boxes[:,0]<1)&(boxes[:,1]<1)
    boxes=boxes[inside];scores=scores[inside];classes=classes[inside]
    order=np.argsort(-scores,kind='stable')[:max_candidates];selected=[]
    for index in order:
        same=[old for old in selected if classes[old]==classes[index]]
        if same and np.any(overlaps(boxes[index],boxes[same])>nms):continue
        selected.append(index)
        if len(selected)>=max_detections:break
    return [{'class_name':CLASSES[int(classes[i])],'confidence':float(scores[i]),'box':boxes[i].tolist()} for i in selected]

def central_crop(rgb):
    h,w=rgb.shape[:2];left=w//4;right=w-left;top=int(np.floor(h*.15))
    return rgb[top:h,left:right],(left,top,right,h)

def merge_central_poles(full,tile,rect,width,height,nms=.45):
    left,top,right,bottom=rect;extra=[]
    for item in tile:
        if item['class_name']!='pole_bollard':continue
        x1,y1,x2,y2=item['box']
        # Supplement only complete tile observations; retain full-frame boxes.
        if min(x1,y1)<.02 or max(x2,y2)>.98:continue
        box=[(left+x1*(right-left))/width,(top+y1*(bottom-top))/height,(left+x2*(right-left))/width,(top+y2*(bottom-top))/height]
        extra.append({**item,'box':box})
    selected=[]
    for item in sorted(full+extra,key=lambda r:-r['confidence']):
        previous=[r['box'] for r in selected if r['class_name']==item['class_name']]
        if previous and np.any(overlaps(np.array(item['box']),np.array(previous))>nms):continue
        selected.append(item)
        if len(selected)>=50:break
    return selected

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--repo',type=Path,required=True);parser.add_argument('--weights',type=Path,required=True);parser.add_argument('--dataset',type=Path,required=True);parser.add_argument('--split',choices=['val','test'],default='val');parser.add_argument('--size',type=int,choices=[480,640],default=640);parser.add_argument('--batch',type=int,default=16);parser.add_argument('--device',default='0');parser.add_argument('--output',type=Path,required=True);parser.add_argument('--central-poles',action='store_true',help='Offline experiment: retain full frame and add one central pole-only pass');a=parser.parse_args()
    import torch
    torch.backends.cuda.matmul.allow_tf32=False;torch.backends.cudnn.allow_tf32=False
    torch.set_num_threads(4);cv2.setNumThreads(2);sys.path.insert(0,str(a.repo));from models.experimental import attempt_load
    device=torch.device('cpu' if a.device=='cpu' else 'cuda:'+a.device);model=attempt_load(a.weights,device=device,inplace=True,fuse=True).float().eval()
    names=model.names
    if isinstance(names,dict):names=[names[i] for i in sorted(names)]
    if list(names)!=CLASSES:raise ValueError('Checkpoint class map does not match Navig8')
    paths=[a.dataset/line.removeprefix('./') for line in (a.dataset/f'{a.split}.txt').read_text().splitlines()]
    a.output.parent.mkdir(parents=True,exist_ok=True);started=time.monotonic();processed=0
    with a.output.open('w') as file,torch.inference_mode():
        for offset in range(0,len(paths),a.batch):
            group=paths[offset:offset+a.batch];packed=[];geometry=[];tiles=[];tile_geometry=[];rectangles=[]
            for path in group:
                image=cv2.imread(str(path))
                if image is None:raise ValueError('Cannot decode '+str(path))
                rgb=cv2.cvtColor(image,cv2.COLOR_BGR2RGB);image,g=native_letterbox(rgb,a.size);packed.append(image);geometry.append(g)
                if a.central_poles:
                    crop,rect=central_crop(rgb);tile,tg=native_letterbox(crop,a.size);tiles.append(tile);tile_geometry.append(tg);rectangles.append(rect)
            tensor=torch.from_numpy(np.ascontiguousarray(np.stack(packed).transpose(0,3,1,2))).to(device).float()/255.
            output=model(tensor,augment=False)
            if isinstance(output,tuple):output=output[0]
            if not isinstance(output,torch.Tensor) or output.ndim!=3 or output.shape[-1]!=14:raise ValueError('Expected decoded PyTorch detector output')
            decoded=output.cpu().numpy()
            tile_decoded=None
            if a.central_poles:
                tensor=torch.from_numpy(np.ascontiguousarray(np.stack(tiles).transpose(0,3,1,2))).to(device).float()/255.
                output=model(tensor,augment=False)
                if isinstance(output,tuple):output=output[0]
                tile_decoded=output.cpu().numpy()
            for index,(path,rows,g) in enumerate(zip(group,decoded,geometry)):
                detections=native_postprocess(rows,g)
                if a.central_poles:detections=merge_central_poles(detections,native_postprocess(tile_decoded[index],tile_geometry[index]),rectangles[index],g['width'],g['height'])
                result={'key':path.stem,'width':g['width'],'height':g['height'],'detections':detections,'on_device':False,'backend':'torch-fp32-native-preprocessing','inference_strategy':'full + central pole pass' if a.central_poles else 'full frame'}
                file.write(json.dumps(result)+'\n');processed+=1
            file.flush()
            if offset%160==0:print(f'Validated {processed}/{len(paths)} images at {a.size}',flush=True)
        summary={'kind':'summary','processed':processed,'errors':0,'on_device':False,'backend':'torch-fp32-native-preprocessing','inference_location':str(device),'input_size':a.size,'split':a.split,'weights_sha256':hashlib.sha256(a.weights.read_bytes()).hexdigest(),'torch':torch.__version__,'elapsed_s':round(time.monotonic()-started,3),'minimum_score':.001,'nms_iou':.45,'max_candidates':200,'max_detections':50,'preprocessing':'RGB uint8, native float32 round/letterbox, pad114, linear resize, /255','inference_strategy':'full frame plus central pole-only pass; x 0.25–0.75, y 0.15–1.0; reject tile-boundary boxes; merge NMS0.45' if a.central_poles else 'full frame','note':'Accuracy evaluation only; GPU/CPU timings are not board performance. Optional extra pole pass is an offline experiment, not deployed native functionality.'};file.write(json.dumps(summary)+'\n')
    print(json.dumps(summary,indent=2),flush=True)
if __name__=='__main__':main()
