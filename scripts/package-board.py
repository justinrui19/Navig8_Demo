"""Assemble build/board: the application, private libraries, model and configuration."""
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / 'external/Luckfox-Pico-docs/Code/luckfox_pico_rkmpi_example'


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def package():
    spec = json.loads((ROOT / 'model/model.json').read_text())
    weights = ROOT / 'model/model.rknn'
    if not weights.is_file():
        raise FileNotFoundError('model/model.rknn is missing')
    if sha256(weights) != spec['sha256']:
        raise ValueError('model/model.rknn does not match the SHA-256 in model/model.json')
    binary = ROOT / 'build/native/navig8'
    if not binary.is_file():
        raise FileNotFoundError('build/native/navig8 is missing. Run scripts/build-native.sh first.')
    dst = ROOT / 'build/board'
    if dst.exists():
        if dst.is_symlink():
            raise RuntimeError('Unexpected build bundle path')
        shutil.rmtree(dst)
    (dst / 'lib').mkdir(parents=True)
    (dst / 'assets').mkdir()
    shutil.copy2(binary, dst / 'navig8')
    shutil.copy2(VENDOR / 'lib/uclibc/librknnmrt.so', dst / 'lib/librknnmrt.so')
    shutil.copy2(VENDOR / 'lib/uclibc/librga.so', dst / 'lib/librga.so')
    shutil.copy2(weights, dst / 'model.rknn')
    shutil.copy2(ROOT / 'model/model.json', dst / 'model.json')
    shutil.copy2(ROOT / 'config/calibration.json', dst / 'calibration.json')
    shutil.copy2(ROOT / 'config/field.json', dst / 'field.json')
    shutil.copy2(ROOT / 'config/haptics.json', dst / 'haptics.json')
    shutil.copy2(ROOT / 'scripts/board-runner.sh', dst / 'runner.sh')
    shutil.copy2(ROOT / 'external/rknn_model_zoo/examples/yolov5/model/bus.jpg', dst / 'assets/bus.jpg')
    (dst / 'assets.json').write_text(json.dumps([dict(id='reference-bus', file='bus.jpg', name='Street with bus', type='image',
        source_url='https://github.com/airockchip/rknn_model_zoo/tree/main/examples/yolov5/model')], indent=2))
    hashes = {p.relative_to(dst).as_posix(): sha256(p) for p in dst.rglob('*') if p.is_file()}
    # Calibration and field settings are updated in place on the board.
    mutable = ['calibration.json', 'field.json']
    (dst / 'bundle.json').write_text(json.dumps({'files': hashes, 'mutable': mutable,
        'features': ['field-recorder-v1', 'motor-output-v1']}, indent=2))
    (dst / 'SHA256SUMS').write_text(''.join(f'{digest}  {name}\n' for name, digest in sorted(hashes.items())
        if name not in mutable), newline='\n')
    total = sum(p.stat().st_size for p in dst.rglob('*') if p.is_file())
    if total > 32 * 1024 * 1024:
        raise RuntimeError('Bundle exceeds 32 MB')
    print(f'Bundle ready: {dst} ({total / 1024 / 1024:.1f} MiB)')
    return dst


if __name__ == '__main__':
    package()
