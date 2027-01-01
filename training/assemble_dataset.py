"""Collect the prepared images, labels and manifests into <output>/dataset for training."""
import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def add_crops(source, output):
    """Copy train-only crops and return their entries for the image list."""
    entries = []
    for image in sorted((source / 'images/train').glob('*.jpg')):
        copy(image, output / 'images/train' / image.name)
        copy(source / 'labels/train' / f'{image.stem}.txt', output / 'labels/train' / f'{image.stem}.txt')
        entries.append('./images/train/' + image.name)
    return entries


def assemble(data, output):
    base, dataset = data / 'dataset', output / 'dataset'
    for split in ('train', 'val', 'test'):
        for entry in (base / f'{split}.txt').read_text().splitlines():
            image = Path(entry.removeprefix('./'))
            copy(base / image, dataset / image)
            label = Path('labels', split, f'{image.stem}.txt')
            copy(base / label, dataset / label)
        copy(base / f'{split}.txt', dataset / f'{split}.txt')
    copy(base / 'audit.json', dataset / 'audit.json')

    original = (base / 'train.txt').read_text().splitlines()
    stage1 = original + add_crops(data / 'crops', dataset)
    context = original + add_crops(data / 'context-hires', dataset)
    stage2 = context + add_crops(data / 'bollard-crops-hires', dataset)
    copy(data / 'crops/manifest.json', dataset / 'crop-manifest.json')
    copy(data / 'context-hires/manifest.json', dataset / 'context-hires-manifest.json')
    bollards = json.loads((data / 'bollard-crops-hires/manifest.json').read_text())
    for row in bollards['images']:
        row['image'] = 'images/train/' + Path(row['image']).name
    (dataset / 'bollard-manifest.json').write_text(json.dumps(bollards, indent=2))

    names = json.loads((base / 'audit.json').read_text())['classes']
    for name, entries in (('train-crops', stage1), ('train-crops-bollards', stage2)):
        if len(set(entries)) != len(entries):
            raise ValueError(f'Duplicate entries in {name}')
        (dataset / f'{name}.txt').write_text('\n'.join(entries) + '\n')
        config = [f'path: {dataset.resolve()}', f'train: {name}.txt', 'val: val.txt', 'test: test.txt', 'names:']
        config += [f'  {index}: {label}' for index, label in enumerate(names)]
        (dataset / f'dataset-{name.removeprefix("train-")}.yaml').write_text('\n'.join(config) + '\n')
    print(f'Stage 1: {len(stage1)} training images. Stage 2: {len(stage2)} training images.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='training directory, used as NAVIG8_TRAIN_ROOT')
    assemble(ROOT / 'data', parser.parse_args().output)
