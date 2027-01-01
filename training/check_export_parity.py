"""Check ONNX branch decoding against its trusted training checkpoint on CPU.

This checks export and decoding only. INT8 parity requires the actual board.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path
import cv2
import numpy as np
if __package__:
    from .predict_exact import native_letterbox,native_postprocess,overlaps
else:
    from predict_exact import native_letterbox,native_postprocess,overlaps

def decode_branches(outputs,anchors,size):
    rows=[]
    if len(outputs)!=len(anchors):raise ValueError('Output/anchor count mismatch')
    for raw,prior in zip(outputs,anchors):
        n,c,h,w=raw.shape
        if n!=1 or c!=42 or h!=w:raise ValueError('Expected batch-one square nine-class branch')
        values=raw.reshape(n,3,14,h,w).transpose(0,1,3,4,2).copy()
        if values.min()<-1e-6 or values.max()>1.000001:raise ValueError('Expected sigmoid outputs')
        y,x=np.mgrid[:h,:w];grid=np.stack((x,y),-1).astype(np.float32)[None,None]
        values[...,:2]=(values[...,:2]*2-.5+grid)*np.float32(size/h)
        values[...,2:4]=(values[...,2:4]*2)**2*np.array(prior,np.float32).reshape(1,3,1,1,2)
        rows.append(values.reshape(-1,14))
    return np.concatenate(rows)
def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--weights',type=Path,required=True);p.add_argument('--onnx',type=Path,required=True);p.add_argument('--manifest',type=Path,required=True);p.add_argument('--dataset',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--samples',type=int,default=32);a=p.parse_args()
    import torch,onnxruntime as ort
    torch.set_num_threads(2);cv2.setNumThreads(2);sys.path.insert(0,str(a.repo));from models.experimental import attempt_load
    model=attempt_load(a.weights,device=torch.device('cpu'),inplace=True,fuse=True).float().eval();spec=json.loads(a.manifest.read_text());size=spec['input_size']
    options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1;session=ort.InferenceSession(str(a.onnx),sess_options=options,providers=['CPUExecutionProvider'])
    entries=(a.dataset/'val.txt').read_text().splitlines();chosen=sorted(entries,key=lambda x:hashlib.sha256(('export-parity-v1:'+x).encode()).digest())[:a.samples]
    rows=[]
    with torch.inference_mode():
        for entry in chosen:
            path=a.dataset/entry.removeprefix('./');image=cv2.imread(str(path));image,g=native_letterbox(cv2.cvtColor(image,cv2.COLOR_BGR2RGB),size);tensor=np.ascontiguousarray(image.transpose(2,0,1)[None]).astype(np.float32)/np.float32(255)
            expected=model(torch.from_numpy(tensor))[0][0].numpy();actual=decode_branches(session.run(None,{session.get_inputs()[0].name:tensor}),spec['anchors'],size)
            if actual.shape!=expected.shape:raise ValueError('Decoded output shape mismatch')
            diff=np.abs(actual-expected);conf_expected=expected[:,4]*expected[:,5:].max(1);conf_actual=actual[:,4]*actual[:,5:].max(1)
            relevant=np.maximum(conf_expected,conf_actual)>=.05
            # Large empty-background boxes can amplify rounding; decisions use
            # relevant rows, while maximum raw differences remain recorded.
            probability_close=bool(np.allclose(actual[:,4:],expected[:,4:],rtol=.001,atol=.00001))
            stats={'key':path.stem,'decoded_rows':len(actual),'max_box_error_pixels':float(diff[:,:4].max()),'relevant_max_box_error_pixels':float(diff[relevant,:4].max()) if relevant.any() else 0.,'max_probability_error':float(diff[:,4:].max()),'probabilities_allclose':probability_close,'relevant_rows':int(relevant.sum())}
            ep=native_postprocess(expected,g,minimum=.30);ap=native_postprocess(actual,g,minimum=.30);unmatched=list(range(len(ep)));ious_matched=[]
            for pred in ap:
                candidates=[i for i in unmatched if ep[i]['class_name']==pred['class_name']]
                scores=overlaps(np.array(pred['box']),np.array([ep[i]['box'] for i in candidates]).reshape(-1,4))
                if not candidates or scores.max()<.99:break
                selected=int(scores.argmax());unmatched.remove(candidates[selected]);ious_matched.append(float(scores[selected]))
            stats.update(expected_detections=len(ep),actual_detections=len(ap),matched_iou_099=len(ious_matched),detections_agree=len(ious_matched)==len(ap)==len(ep));rows.append(stats);print(path.stem,stats,flush=True)
    report={'purpose':'FP32 CPU Torch-to-ONNX export and native branch-decoder parity; not INT8 or on-device validation','weights_sha256':hashlib.sha256(a.weights.read_bytes()).hexdigest(),'onnx_sha256':hashlib.sha256(a.onnx.read_bytes()).hexdigest(),'input_size':size,'samples':len(rows),'selection':'SHA256 export-parity-v1 deterministic validation subset','head_count':len(spec['anchors']),'torch':torch.__version__,'onnxruntime':ort.__version__,'criteria':{'version':'fp32-export-v2','relevant_max_box_error_pixels':.1,'probability_absolute_tolerance':.00001,'probability_relative_tolerance':.001,'all_detection_sets_agree_iou_099':True,'rationale':'Use mixed absolute/relative probability tolerance for distinct FP32 convolution backends; retain raw maximum residuals. This does not change recognition accuracy gates.'},'passed':all(r['relevant_max_box_error_pixels']<=.1 and r['probabilities_allclose'] and r['detections_agree'] for r in rows),'images':rows}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(report,indent=2));print('PARITY',report['passed'],a.output,flush=True)
    if not report['passed']:raise SystemExit(1)
if __name__=='__main__':main()
