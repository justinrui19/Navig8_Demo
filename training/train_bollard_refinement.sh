#!/usr/bin/env bash
# Stage 2: refine the stage 1 model with high-resolution crops and DORIE bollards.
# Validation and test images are unchanged.
set -euo pipefail
export NAVIG8_TRAIN_ROOT="${NAVIG8_TRAIN_ROOT:-$PWD}"
cd "$NAVIG8_TRAIN_ROOT"
name=small-relu-bollards-v5
parent=small-relu-v4
export WANDB_MODE=disabled COMET_MODE=disabled YOLOv5_AUTOINSTALL=false OMP_NUM_THREADS=8 OPENBLAS_NUM_THREADS=4
python3 setup_training_source.py --repo yolov5
venv/bin/python - "$name" "$parent" <<'PY'
import hashlib,json,os,sys,yaml,torch
from pathlib import Path
root=Path(os.environ['NAVIG8_TRAIN_ROOT']);name,parent=sys.argv[1:];sys.path.insert(0,str(root/'yolov5'))
manifest=json.loads((root/'dataset/bollard-manifest.json').read_text());assert manifest['source_split']=='train only'
context=json.loads((root/'dataset/context-hires-manifest.json').read_text());assert context['labels_changed'] is False and context['validation_test_changed'] is False
assert manifest['schema']=='dorie-v2-original-resolution-before-cropping'
for row in manifest['images']:
 assert row['source_split']=='DORIE official train'
 path=root/'dataset'/row['image'];assert hashlib.sha256(path.read_bytes()).hexdigest()==row['sha256']
weights=root/'runs'/parent/'weights/best.pt';ckpt=torch.load(weights,map_location='cpu');model=ckpt.get('ema') or ckpt['model'];assert model.model[-1].nc==9
hyp=yaml.safe_load((root/'runs'/parent/'hyp.yaml').read_text());hyp.update(lr0=.00025,lrf=.2,warmup_epochs=1.0,mosaic=0.,mixup=0.,copy_paste=0.,scale=.15,hsv_s=.3,hsv_v=.25,degrees=1.0)
(root/f'hyp-{name}.yaml').write_text(yaml.safe_dump(hyp,sort_keys=False))
metadata={'name':name,'parent_run':parent,'source_checkpoint_sha256':hashlib.sha256(weights.read_bytes()).hexdigest(),'recipe_sha256':hashlib.sha256((root/'train_bollard_refinement.sh').read_bytes()).hexdigest(),'dataset_schema':'v4 original labels + DORIE train-only bollard crops','supplement_manifest_sha256':hashlib.sha256((root/'dataset/bollard-manifest.json').read_bytes()).hexdigest(),'validation_test_changed':False,'source_frames':manifest['counts']['source_images'],'new_context_crops':manifest['counts']['crops'],'training_images':len((root/'dataset/train-crops-bollards.txt').read_text().splitlines()),'sampling':'uniform images; no inverse-frequency image resampling','optimizer':'AdamW','epochs':20,'patience':8,'seed':42,'batch':32,'hyperparameters':hyp,'heads':model.model[-1].nl,'gpu':torch.cuda.get_device_name(0),'torch':torch.__version__,'limitations':manifest['evaluation']}
metadata.update(context_manifest_sha256=hashlib.sha256((root/'dataset/context-hires-manifest.json').read_bytes()).hexdigest(),supplement_schema=manifest['schema'],crop_preparation='Original-resolution Vistas and DORIE sources cropped before resizing; COCO native-size crops preserved')
metadata['partial_label_policy']='DORIE crops supervise matched positive anchors; unannotated background is ignored. No cross-image augmentation.'
(root/f'training-{name}.json').write_text(json.dumps(metadata,indent=2));print('Verified supplemental training data and parent model.',flush=True)
PY
cd yolov5
../venv/bin/python train.py --weights "../runs/$parent/weights/best.pt" --hyp "../hyp-${name}.yaml" --data ../dataset/dataset-crops-bollards.yaml --imgsz 640 --batch-size 32 --epochs 20 --patience 8 --workers 8 --cache ram --seed 42 --noautoanchor --optimizer AdamW --cos-lr --save-period 5 --project ../runs --name "$name" --exist-ok
cd ..
for size in 480 640; do
 venv/bin/python predict_exact.py --repo yolov5 --weights "runs/$name/weights/best.pt" --dataset dataset --size "$size" --batch 16 --device 0 --output "exact-validation/${name}-${size}.jsonl"
done
venv/bin/pip freeze > "requirements-${name}.txt"
venv/bin/python - "$name" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,'yolov5');from utils.general import strip_optimizer
for path in (Path('runs')/sys.argv[1]/'weights').glob('epoch*.pt'):strip_optimizer(path)
PY
tar -czf "results-${name}.tar.gz" "runs/$name" "training-${name}.json" "requirements-${name}.txt" "hyp-${name}.yaml" train_bollard_refinement.sh setup_training_source.py training-source.patch training-source.json dataset/bollard-manifest.json dataset/context-hires-manifest.json "exact-validation/${name}-480.jsonl" "exact-validation/${name}-640.jsonl"
touch "COMPLETE-${name}"
echo "Completed ${name}."
