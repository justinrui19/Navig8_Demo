# Detector

| Property | Value |
| --- | --- |
| Architecture | YOLOv5s with ReLU activations, three detection heads |
| Parameters | 7,043,902 |
| Input | 640 × 640 RGB, letterboxed |
| Precision | INT8 |
| Compiler | RKNN Toolkit2 1.6.0, target RV1106 |
| Classes | person, vehicle, cycle, pole/bollard, barrier, bin, bench, chair, crosswalk |
| Compiled network | `model/model.rknn` |
| SHA-256 | `cf595f96fbbd1ee6cc0e17edfd35470fb91ecc0c894a86bd2f2cca0f2d8f072e` |

`model/model.json` holds the anchors, labels and confidence thresholds that the board application loads with the network.

## Accuracy

The compiled INT8 network was run on the board over all 1,209 validation images.

| Class | Precision | Recall | AP50 | Objects |
| --- | --- | --- | --- | --- |
| Vehicle | 96.0% | 93.9% | 94.3% | 1,113 |
| Person | 87.8% | 77.3% | 79.7% | 559 |
| Cycle | 83.9% | 76.8% | 77.7% | 95 |
| Crosswalk | 81.3% | 64.9% | 66.1% | 168 |
| Pole/bollard | 67.9% | 52.1% | 52.4% | 4,851 |

A detection counts as correct at 0.5 overlap. The table covers objects above a minimum size in the image; for example, a person at least 16 × 48 pixels when the image is scaled to 480 pixels on its longest side. The size rules for every class are in `training/evaluation.json`.

Confidence thresholds were chosen on these same validation images with the full-precision model, then kept fixed for the INT8 network. A separate test set of 1,114 images has not been evaluated.

Poles are the weakest class: many are only a few pixels wide at this resolution. Barrier, bin, bench and chair are also detected, but the table does not cover them.

## Speed on the board

Measured with the live camera over 60 seconds and 500 decisions.

| Stage | Median | 95th percentile |
| --- | --- | --- |
| Resize | 3.5 ms | 5.6 ms |
| Network | 80.5 ms | 82.8 ms |
| Decode | 2.7 ms | 5.5 ms |
| Capture to decision | 91.1 ms | 94.4 ms |

These times exclude video transfer and display on a computer.

## Training data

| Source | Training images |
| --- | --- |
| Mapillary Vistas and COCO | 8,705 |
| Crops of small objects from those images | 3,600 |
| Bollard crops from 62 DORIE images | 723 |
| Total | 13,028 |

Images that were nearly identical across the training, validation and test sets were removed from training. No validation or test images were used for training or for INT8 calibration, which used 205 separate images.

DORIE labels only some of the objects in each image. For those crops, the training loss ignores unlabelled areas instead of treating them as empty.

Training ran in two stages on one RTX A5000 GPU with AdamW, batch size 32 and seed 42: up to 80 epochs on the base images and crops, then up to 20 epochs at a lower learning rate with the higher-resolution crops and the bollards.

## Reproduce the model

The steps below need the [Mapillary Vistas v2.0](https://www.mapillary.com/dataset/vistas) archive, a Linux machine with an NVIDIA GPU for training, and x86_64 Linux with Python 3.10 for conversion. Dataset scripts also need `scipy` and `stream-unzip`.

Prepare the data from the `navig8` folder:

```bash
python training/prepare_vistas_zip.py vistas-v2.zip
python training/prepare_coco.py
python training/repair_crosswalk_labels.py vistas-v2.zip
python training/audit_dataset.py
python training/prepare_crops.py
python training/upgrade_context_crops.py vistas-v2.zip

mkdir -p data/bollards-dorie
curl https://zenodo.org/api/records/17277466 -o data/bollards-dorie/zenodo.json
python training/prepare_bollards_dorie.py --full-resolution

python training/make_calibration.py
python training/extend_calibration.py --hires
python training/assemble_dataset.py ~/navig8-train
```

`training/anchors-v4.json` contains the anchors used. `training/fit_anchors.py --include-crops` recalculates them.

Train:

```bash
cp training/* ~/navig8-train/ && cd ~/navig8-train
git clone https://github.com/airockchip/yolov5
git -C yolov5 checkout d25a07534c14f44296f9444bab2aa5c601cdaaab
python3 -m venv venv
venv/bin/pip install torch==2.2.2 torchvision==0.17.2 -r yolov5/requirements.txt
curl -L https://github.com/ultralytics/yolov5/releases/download/v7.0/yolov5s.pt -o yolov5s.pt

venv/bin/python setup_training_source.py --repo yolov5
bash train_small_v4.sh
bash train_bollard_refinement.sh
```

Export and convert:

```bash
venv/bin/python export_detector.py --repo yolov5 --size 640 \
  --weights runs/small-relu-bollards-v5/weights/best.pt --output small-relu-bollards-v5-640-export

cd -
bash training/setup-rknn-linux.sh
~/navig8-rknn/venv-rknn-1.6/bin/python training/convert.py \
  ~/navig8-train/small-relu-bollards-v5-640-export/model.onnx --size 640 \
  --calibration data/quantization-bollards-hires/calibration.txt \
  --manifest ~/navig8-train/small-relu-bollards-v5-640-export/model.json \
  --output build/model
```

Training is not bit-for-bit repeatable across machines, so a retrained network will have a different checksum and slightly different accuracy. To deploy one, copy its `model.rknn` and `model.json` into `model/`, and set its class thresholds with `training/evaluate_predictions.py`.
