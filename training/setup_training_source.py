"""Apply the small, explicit training changes to the pinned Rockchip fork."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

COMMIT='d25a07534c14f44296f9444bab2aa5c601cdaaab'
FILES=['train.py','utils/augmentations.py','utils/general.py','utils/loss.py']
def replace_known(path,old,new):
    text=path.read_text()
    if old in text:path.write_text(text.replace(old,new))
    elif new not in text:raise ValueError('Upstream source changed; inspect '+str(path))
def capture(repo):
    patch=subprocess.check_output(['git','-C',str(repo),'diff','--binary','--',*FILES]);(repo.parent/'training-source.patch').write_bytes(patch)
    record={'upstream':'https://github.com/airockchip/yolov5','commit':COMMIT,'patch_sha256':hashlib.sha256(patch).hexdigest(),'files':{name:hashlib.sha256((repo/name).read_bytes()).hexdigest() for name in FILES},'changes':['Official font URL with working redirect','Realistic blur/compression augmentation','Disable mosaic for final ten epochs','Four-head objectness balance [4,2,1,0.4]; three-head models unchanged','Positive-only objectness supervision for dorie_hr_ partial-annotation images; mosaics/mixup prohibited for these images']}
    (repo.parent/'training-source.json').write_text(json.dumps(record,indent=2));print('Pinned training source and patch manifest saved.',flush=True)
def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--record-only',action='store_true');a=p.parse_args();repo=a.repo.resolve()
    current=subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()
    if current!=COMMIT:raise ValueError('Training source commit mismatch')
    if a.record_only:capture(repo);return
    if Path('/proc').exists():
        for process in Path('/proc').iterdir():
            if not process.name.isdigit() or int(process.name)==os.getpid():continue
            try:
                if (process/'cwd').resolve()!=repo:continue
                args=(process/'cmdline').read_bytes().split(b'\0')
                if any(Path(os.fsdecode(arg)).name=='train.py' for arg in args if arg):raise RuntimeError('Do not modify source while its trainer is running')
            except (FileNotFoundError,PermissionError,ProcessLookupError):pass
    replace_known(repo/'utils/general.py','https://ultralytics.com/assets/','https://github.com/ultralytics/assets/releases/download/v0.0.0/')
    replace_known(repo/'utils/augmentations.py','A.Blur(p=0.01)','A.Blur(blur_limit=3, p=0.04)')
    replace_known(repo/'utils/augmentations.py','A.ImageCompression(quality_lower=75, p=0.0)','A.ImageCompression(quality_lower=55, quality_upper=95, p=0.15)')
    target=repo/'train.py';text=target.read_text()
    if 'NAVIG8_CLOSE_MOSAIC' not in text:
        lines=text.splitlines();i=next(i for i,line in enumerate(lines) if line.startswith('    for epoch in range(start_epoch, epochs):  # epoch '));lines[i+1:i+1]=['        # NAVIG8_CLOSE_MOSAIC: preserve full-scene geometry for the final ten epochs.','        if epoch >= epochs - 10:','            dataset.mosaic = False'];target.write_text('\n'.join(lines)+'\n')
    target=repo/'utils/loss.py';text=target.read_text()
    if 'NAVIG8_P2_BALANCE' not in text:
        lines=text.splitlines();i=next(i for i,line in enumerate(lines) if 'self.balance =' in line);lines[i+1:i+1]=['        # NAVIG8_P2_BALANCE: retain coarse-head learning alongside the new fine head.','        if tuple(float(v) for v in m.stride) == (4.0, 8.0, 16.0, 32.0):','            self.balance = [4.0, 2.0, 1.0, 0.4]'];target.write_text('\n'.join(lines)+'\n')
    elif 'for v in det.stride' in text:target.write_text(text.replace('for v in det.stride','for v in m.stride'))
    text=target.read_text()
    if 'def navig8_objectness_loss(' not in text:
        helper='''# NAVIG8_PARTIAL_LABELS: unknown objects must not become negative examples.
def navig8_objectness_loss(loss_fn, logits, target, partial_images, matched):
    if partial_images is None or not any(partial_images):
        return loss_fn(logits, target)
    if not isinstance(loss_fn, nn.BCEWithLogitsLoss):
        raise ValueError('Partial image supervision requires plain BCE objectness')
    partial = torch.as_tensor(partial_images, dtype=torch.bool, device=logits.device)
    if partial.numel() != logits.shape[0]:
        raise ValueError('Partial annotation flags must match the batch')
    valid = (~partial).view(-1, 1, 1, 1).expand_as(target).clone()
    b, a, gj, gi = matched
    valid[b, a, gj, gi] = True
    losses = torch.nn.functional.binary_cross_entropy_with_logits(
        logits, target, weight=loss_fn.weight, pos_weight=loss_fn.pos_weight, reduction='none')
    weights = valid.to(losses.dtype)
    return (losses * weights).sum() / weights.sum().clamp_min(1)


'''
        text=text.replace('class ComputeLoss:',helper+'class ComputeLoss:');target.write_text(text)
    replace_known(target,'    selected = losses.masked_select(valid)\n    return selected.mean() if selected.numel() else logits.sum() * 0','    weights = valid.to(losses.dtype)\n    return (losses * weights).sum() / weights.sum().clamp_min(1)')
    replace_known(target,'def __call__(self, p, targets):  # predictions, targets',"def __call__(self, p, targets, partial_images=None):  # predictions, targets\n        if partial_images is not None and any(partial_images):\n            if any(self.hyp.get(key, 0.) > 0. for key in ('mosaic', 'mixup', 'copy_paste')):\n                raise ValueError('Partial-annotation images require mosaic/mixup/copy_paste disabled')")
    replace_known(target,'obji = self.BCEobj(pi[..., 4], tobj)','obji = navig8_objectness_loss(self.BCEobj, pi[..., 4], tobj, partial_images, (b, a, gj, gi))')
    replace_known(repo/'train.py','loss, loss_items = compute_loss(pred, targets.to(device))',"loss, loss_items = compute_loss(pred, targets.to(device), partial_images=[Path(path).name.startswith('dorie_hr_') for path in paths])")
    capture(repo)
if __name__=='__main__':main()
