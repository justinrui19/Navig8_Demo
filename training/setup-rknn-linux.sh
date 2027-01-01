#!/bin/bash
# Create the RKNN Toolkit2 1.6.0 environment used by convert.py.
# Needs x86_64 Linux (or WSL 2) with Python 3.10.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work_root="${NAVIG8_RKNN_ROOT:-$HOME/navig8-rknn}"
mkdir -p "$work_root/downloads" "$work_root/logs"
python3 -c 'import sys,platform; assert sys.version_info[:2] == (3,10) and platform.machine() == "x86_64", "Use x86_64 Linux with Python 3.10"'
python3 -m venv "$work_root/venv-rknn-1.6"
venv_python="$work_root/venv-rknn-1.6/bin/python"
wheel_name='rknn_toolkit2-1.6.0+81f21f4d-cp310-cp310-linux_x86_64.whl'
wheel_path="$work_root/downloads/$wheel_name"
if [ ! -f "$wheel_path" ]; then
  curl --fail --location --retry 2 \
    "https://raw.githubusercontent.com/airockchip/rknn-toolkit2/b25dadacc24b88eb7dfcaa47c9c525ecca89b319/rknn-toolkit2/packages/$wheel_name" \
    --output "$wheel_path"
fi
sha256sum "$wheel_path" > "$work_root/logs/rknn-wheel-sha256.txt"
"$venv_python" -m pip install --disable-pip-version-check 'pip<26' 'setuptools<71' 'wheel<0.46'
"$venv_python" -m pip install --disable-pip-version-check --only-binary=:all: \
  'torch==1.13.1+cpu' --index-url https://download.pytorch.org/whl/cpu
"$venv_python" -m pip install --disable-pip-version-check --only-binary=:all: \
  --requirement "$script_dir/requirements-rknn-1.6.txt"
"$venv_python" -m pip install --disable-pip-version-check --no-deps "$wheel_path"
"$venv_python" -c 'from rknn.api import RKNN; import numpy,torch,tensorflow,onnx; print("RKNN_IMPORT_OK", numpy.__version__,torch.__version__,tensorflow.__version__,onnx.__version__)'
"$venv_python" -m pip freeze > "$work_root/logs/requirements-rknn-1.6-resolved.txt"
printf 'RKNN_SETUP_COMPLETE\n'
