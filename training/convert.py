"""Run in the pinned Linux RKNN 1.6 environment. Never upgrades that environment."""
import argparse
import hashlib
import json
from pathlib import Path
import onnx
import cv2
from onnx import shape_inference
from rknn.api import RKNN
from predict_exact import native_letterbox

def main():
    p=argparse.ArgumentParser();p.add_argument('onnx',type=Path);p.add_argument('--size',type=int,default=480);p.add_argument('--calibration',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--manifest',type=Path,required=True);a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=True)
    if ' ' in str(a.output):raise ValueError('Use a Linux output directory without spaces for RKNN dataset paths')
    calibration_dir=a.output/'calibration';calibration_dir.mkdir(exist_ok=True)
    prepared=[];records=[];selection_path=a.calibration.parent/'selection.json';selection=None
    if selection_path.exists():
        selection=json.loads(selection_path.read_text())
        if selection.get('evaluation_images_used') is not False:raise ValueError('Calibration selection must explicitly exclude evaluation images')
        expected={r['file']:r for r in selection['images']}
        listed=[Path(s.strip()) for s in a.calibration.read_text().splitlines()]
        if len(expected)!=len(listed) or set(expected)!={p.name for p in listed}:raise ValueError('Calibration selection/list mismatch')
        for source in listed:
            row=expected[source.name]
            if not any(segment in row['source'].replace('\\','/') for segment in ['/images/train/','/images/calibration/']):raise ValueError('Calibration source is not training or separately reserved calibration')
            if hashlib.sha256(source.read_bytes()).hexdigest()!=row['sha256']:raise ValueError('Calibration source hash mismatch')
    for i,line in enumerate(a.calibration.read_text().splitlines()):
        image=cv2.imread(line.strip())
        if image is None:raise ValueError(f'Cannot read calibration image {i}')
        # Spatial preprocessing is identical to native inference. Keep BGR only
        # while writing PNG; Toolkit2 reads the PNG in RGB order.
        target,geometry=native_letterbox(image,a.size)
        path=calibration_dir/f'{i:04d}.png';cv2.imwrite(str(path),target);prepared.append(str(path))
        records.append({'source_sha256':hashlib.sha256(Path(line.strip()).read_bytes()).hexdigest(),'prepared_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'geometry':geometry})
    if len(prepared)<32:raise ValueError('Need at least 32 representative calibration images')
    dataset=a.output/'calibration.txt';dataset.write_text('\n'.join(prepared)+'\n')
    model=onnx.load(a.onnx)
    if len(model.graph.input)!=1:raise ValueError('Expected one input')
    dims=model.graph.input[0].type.tensor_type.shape.dim
    dims[0].dim_value=1;dims[2].dim_value=a.size;dims[3].dim_value=a.size
    del model.graph.value_info[:]
    for out in model.graph.output:
        for dim in out.type.tensor_type.shape.dim:dim.ClearField('dim_value');dim.ClearField('dim_param')
    model=shape_inference.infer_shapes(model)
    producers={out:node for node in model.graph.node for out in node.output}
    if len(model.graph.output) not in (3,4):raise ValueError('Expected three or four YOLOv5 branch outputs')
    for out in model.graph.output:
        if producers[out.name].op_type!='Sigmoid':raise ValueError('This decoder expects sigmoid branch outputs')
    onnx.checker.check_model(model);graph=a.output/'model.onnx';onnx.save(model,graph)
    rknn=RKNN(verbose=False)
    try:
        rknn.config(mean_values=[[0,0,0]],std_values=[[255,255,255]],target_platform='rv1106',optimization_level=3)
        if rknn.load_onnx(model=str(graph))!=0:raise RuntimeError('ONNX load failed')
        if rknn.build(do_quantization=True,dataset=str(dataset))!=0:raise RuntimeError('RKNN build failed')
        path=a.output/'model.rknn'
        if rknn.export_rknn(str(path))!=0:raise RuntimeError('RKNN export failed')
    finally:rknn.release()
    spec=json.loads(a.manifest.read_text());source_id=spec['id'];prior_validation=spec.get('validation','')
    spec.update(input_size=a.size,padding=114,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),id=f'{source_id}-int8',name=f'{spec.get("name","Navig8")} · {a.size} INT8',compiler='RKNN Toolkit2 1.6.0',validation='compatibility_candidate; deployed accuracy not validated',source_onnx_sha256=hashlib.sha256(graph.read_bytes()).hexdigest())
    if not spec.get('capabilities'):spec['validation']=prior_validation+'; INT8 conversion only, not tested on board'
    spec['preprocessing']={'input':'RGB uint8 NHWC','normalization':'mean [0,0,0], std [255,255,255] in compiled graph','resize':'OpenCV INTER_LINEAR; native float32 ratio and round','letterbox_padding':114,'crop':False}
    spec['quantization']={'type':'INT8','calibration_images':len(prepared),'list_sha256':hashlib.sha256(a.calibration.read_bytes()).hexdigest(),'prepared_images_manifest':'calibration-provenance.json','evaluation_images_used':False if selection is not None else None,'selection_sha256':hashlib.sha256(selection_path.read_bytes()).hexdigest() if selection is not None else None,'source_selection_verified':selection is not None}
    if selection is not None:(a.output/'calibration-selection.json').write_text(json.dumps(selection,indent=2))
    (a.output/'calibration-provenance.json').write_text(json.dumps({'count':len(records),'images':records},indent=2))
    (a.output/'model.json').write_text(json.dumps(spec,indent=2))
    print('EXPORTED',str(path),flush=True)
if __name__=='__main__':main()
