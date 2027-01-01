# Third-party software and data

## Software

| Component | Use | Source and licence |
| --- | --- | --- |
| Luckfox Pico SDK and RKMPI example | Compiler, camera and video libraries | [luckfox-pico](https://github.com/LuckfoxTECH/luckfox-pico), [Luckfox-Pico-docs](https://github.com/LuckfoxTECH/Luckfox-Pico-docs); see upstream terms |
| Rockchip RKNN runtime and Toolkit2 1.6.0 | NPU inference and model conversion | [rknn-toolkit2](https://github.com/airockchip/rknn-toolkit2); see upstream terms |
| RKNN Model Zoo | Reference test image | [rknn_model_zoo](https://github.com/airockchip/rknn_model_zoo); see upstream terms |
| YOLOv5, Rockchip fork | Network architecture, training and export | [airockchip/yolov5](https://github.com/airockchip/yolov5); GPL-3.0 |
| OpenCV | Image processing | [opencv.org](https://opencv.org); Apache 2.0 |
| nlohmann/json 3.11.3 | JSON in the board application | [nlohmann/json](https://github.com/nlohmann/json); MIT |
| FastAPI, Uvicorn, websockets | Local server | MIT, BSD, BSD |
| React, Motion, Lucide | Viewer | MIT, MIT, ISC |

`scripts/fetch-dependencies.sh` downloads the Luckfox and Rockchip files at fixed versions. They are not included in this folder.

## Training data

| Dataset | Licence |
| --- | --- |
| [Mapillary Vistas v2.0](https://www.mapillary.com/dataset/vistas) | CC BY-NC-SA 4.0 |
| [COCO 2017](https://cocodataset.org) | Annotations CC BY 4.0; images under their original Flickr licences |
| [DORIE](https://zenodo.org/records/17277466), Katsamenis et al., doi:10.5281/zenodo.17277466 | CC BY 4.0 |

No dataset images are included. Because Mapillary Vistas is licensed for non-commercial use, treat the trained network as non-commercial too.
