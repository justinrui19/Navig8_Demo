#!/usr/bin/env bash
# Stage 1: train the three-head YOLOv5s-ReLU detector on the nine-class dataset.
set -euo pipefail
export NAVIG8_TRAIN_ROOT="${NAVIG8_TRAIN_ROOT:-$PWD}"
cd "$NAVIG8_TRAIN_ROOT"
export WANDB_MODE=disabled COMET_MODE=disabled YOLOv5_AUTOINSTALL=false OMP_NUM_THREADS=8 OPENBLAS_NUM_THREADS=4
venv/bin/python - <<'PY'
import json,os,yaml,torch,hashlib
from pathlib import Path
root=Path(os.environ['NAVIG8_TRAIN_ROOT']);audit=json.loads((root/'dataset/audit.json').read_text());assert audit['schema']=='instance-bounds-v4-crosswalk-human-instances'
anchors=json.loads((root/'anchors-v4.json').read_text());assert anchors['dataset_schema']==audit['schema'] and anchors['include_train_crops']
cfg=yaml.safe_load((root/'yolov5/models/yolov5s.yaml').read_text());cfg.update(nc=9,anchors=anchors['anchors'],activation='nn.ReLU()');(root/'small-v4.yaml').write_text(yaml.safe_dump(cfg,sort_keys=False))
hyp=yaml.safe_load((root/'yolov5/data/hyps/hyp.scratch-low.yaml').read_text());hyp.update(lr0=.001,lrf=.1,warmup_epochs=3.0,mosaic=.35,scale=.25,hsv_s=.35,hsv_v=.25,degrees=2.0);(root/'hyp-small-v4.yaml').write_text(yaml.safe_dump(hyp,sort_keys=False))
weights_hash=hashlib.sha256((root/'yolov5s.pt').read_bytes()).hexdigest();assert weights_hash=='8b3b748c1e592ddd8868022e8732fde20025197328490623cc16c6f24d0782ee'
metadata={'name':'small-relu-v4','architecture':cfg,'hyperparameters':hyp,'optimizer':'AdamW','seed':42,'epochs':80,'early_stopping_patience':15,'batch_size':32,'training_images':12305,'context_crops':3600,'dataset_schema':audit['schema'],'pretrained_weights_sha256':weights_hash,'training_commit':'d25a07534c14f44296f9444bab2aa5c601cdaaab','torch':torch.__version__,'gpu':torch.cuda.get_device_name(0),'note':'ReLU architecture receives full custom training; activation replacement is not treated as pretrained accuracy equivalence.'};(root/'training-small-v4.json').write_text(json.dumps(metadata,indent=2))
assert torch.cuda.is_available()
assert 'NAVIG8_CLOSE_MOSAIC' in (root/'yolov5/train.py').read_text()
print('Verified v4 data, pretrained checkpoint, class-balanced anchors and GPU.',flush=True)
PY
venv/bin/pip freeze > requirements-small-v4.txt
cd yolov5
../venv/bin/python train.py --weights ../yolov5s.pt --cfg ../small-v4.yaml --hyp ../hyp-small-v4.yaml --data ../dataset/dataset-crops.yaml --imgsz 640 --batch-size 32 --epochs 80 --patience 15 --workers 8 --cache ram --seed 42 --image-weights --noautoanchor --optimizer AdamW --cos-lr --project ../runs --name small-relu-v4 --exist-ok
cd ..
tar -czf results-small-relu-v4.tar.gz runs/small-relu-v4 training-small-v4.json requirements-small-v4.txt anchors-v4.json hyp-small-v4.yaml small-v4.yaml dataset/audit.json dataset/crop-manifest.json
touch COMPLETE-small-relu-v4
echo 'Completed small-relu-v4.'
