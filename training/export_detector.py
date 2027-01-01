"""Export a trusted YOLOv5 checkpoint and its exact native decoder manifest."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

CLASSES=['person','vehicle','cycle','pole_bollard','barrier','bin','bench','chair','crosswalk']
def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--weights',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--size',type=int,default=640);p.add_argument('--probe-nine-classes',action='store_true');p.add_argument('--untrained-initialization',action='store_true');p.add_argument('--architecture',default='yolov5n');p.add_argument('--relu',action='store_true');a=p.parse_args()
    import torch
    sys.path.insert(0,str(a.repo));from models.yolo import Model
    a.output.mkdir(parents=True,exist_ok=True)
    # Only load explicitly supplied official or locally trained checkpoints.
    ckpt=torch.load(a.weights,map_location='cpu');source=ckpt.get('ema') or ckpt['model']
    if a.probe_nine_classes:
        import yaml
        config=yaml.safe_load((a.repo/'models'/f'{a.architecture}.yaml').read_text())
        if a.relu:config['activation']='nn.ReLU()'
        model=Model(config,ch=3,nc=9)
        state={k:v for k,v in source.float().state_dict().items() if k in model.state_dict() and model.state_dict()[k].shape==v.shape}
        model.load_state_dict(state,strict=False);model.names=CLASSES
    else:model=source.float()
    target=a.output/'checkpoint.pt';torch.save({'model':model.half(),'ema':None,'epoch':-1},target)
    heads=model.model[-1].nl
    anchors=(model.model[-1].anchors.float()*model.model[-1].stride.float().view(heads,1,1)).reshape(heads,6).tolist()
    if heads==4:
        exporter=a.repo/'export.py';text=exporter.read_text()
        old='model.model[-1].stride.reshape(3,1).repeat(1,3).reshape(-1,1)* model.model[-1].anchors.reshape(9,2)'
        replacement='(model.model[-1].stride.reshape(-1,1,1)*model.model[-1].anchors).reshape(-1,2)'
        if old in text:exporter.write_text(text.replace(old,replacement))
        elif replacement not in text:raise ValueError('Inspect upstream anchor serialization before exporting four heads')
    labels=model.names
    if isinstance(labels,dict):labels=[labels[i] for i in sorted(labels)]
    if list(labels)!=CLASSES:raise ValueError('This exporter requires the exact nine-class Navig8 map')
    env={**os.environ,'YOLOv5_AUTOINSTALL':'false','OMP_NUM_THREADS':'2','OPENBLAS_NUM_THREADS':'2'}
    subprocess.run([sys.executable,str(a.repo/'export.py'),'--weights',str(target),'--include','onnx','--opset','12','--imgsz',str(a.size),'--rknpu'],cwd=a.output,env=env,check=True)
    exported=a.output/'checkpoint.onnx';final=a.output/'model.onnx';exported.replace(final)
    spec={'id':a.output.name.removesuffix('-export'),'name':'Navig8 · nine-class probe' if a.probe_nine_classes else 'Navig8 outdoor','format':'yolov5_sigmoid_nhwc','input_size':a.size,'padding':114,'labels':labels,'mapping':{},'anchors':anchors,'confidence':.30,'nms':.45,'capabilities':[],'trained_classes':[] if a.probe_nine_classes or a.untrained_initialization else labels,'validation':'UNTRAINED HEAD: ABI compatibility test only' if a.probe_nine_classes else 'pending held-out INT8 validation','source_checkpoint_sha256':hashlib.sha256(a.weights.read_bytes()).hexdigest()}
    spec['head_count']=heads
    spec['strides']=model.model[-1].stride.float().tolist()
    spec['parameters']=sum(p.numel() for p in model.parameters())
    spec['activations']=sorted({m.__class__.__name__ for m in model.modules() if isinstance(m,(torch.nn.SiLU,torch.nn.ReLU))})
    if a.untrained_initialization:spec.update(capabilities=[],validation='INITIALIZATION ONLY: architecture compatibility probe; not a trained detector',name='Navig8 · P2 initialization probe')
    (a.output/'model.json').write_text(json.dumps(spec,indent=2));print('Exported graph and decoder manifest',final,flush=True)
if __name__=='__main__':main()
