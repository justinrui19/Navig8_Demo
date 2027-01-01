"""Synthetic gradient/integration checks, not recognition-accuracy evidence."""
import argparse
import json
from pathlib import Path
import sys

def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--initial',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--device',choices=['cpu','cuda'],default='cpu');p.add_argument('--amp',action='store_true');a=p.parse_args()
    import torch
    torch.manual_seed(42);torch.set_num_threads(2);sys.path.insert(0,str(a.repo));from utils.loss import navig8_objectness_loss,ComputeLoss
    criterion=torch.nn.BCEWithLogitsLoss(pos_weight=torch.tensor(1.))
    logits=torch.zeros((2,1,2,2),requires_grad=True);target=torch.zeros_like(logits)
    matched=tuple(torch.tensor([0],dtype=torch.long) for _ in range(4))
    loss=navig8_objectness_loss(criterion,logits,target,[True,False],matched);loss.backward()
    unknown=logits.grad[0].flatten()[1:];assert torch.equal(unknown,torch.zeros_like(unknown))
    assert logits.grad[0,0,0,0].abs()>0 and torch.all(logits.grad[1].abs()>0)
    normal=navig8_objectness_loss(criterion,logits.detach(),target,[False,False],matched);assert torch.equal(normal,criterion(logits.detach(),target))
    empty=torch.zeros((1,1,2,2),requires_grad=True);none=tuple(torch.empty(0,dtype=torch.long) for _ in range(4));zero=navig8_objectness_loss(criterion,empty,torch.zeros_like(empty),[True],none);zero.backward();assert zero.item()==0 and empty.grad.abs().sum()==0
    checkpoint=torch.load(a.initial,map_location='cpu');model=(checkpoint.get('ema') or checkpoint['model']).float().train().to(a.device)
    for parameter in model.parameters():parameter.requires_grad_(True)
    model.hyp={'box':.075,'obj':1.,'cls':1.,'cls_pw':1.,'obj_pw':1.,'label_smoothing':0.,'fl_gamma':0.,'anchor_t':4.,'mosaic':0.,'mixup':0.,'copy_paste':0.}
    compute=ComputeLoss(model);images=torch.randn(2,3,128,128,device=a.device);targets=torch.tensor([[0,3,.5,.7,.1,.4],[1,0,.3,.5,.2,.5]],device=a.device)
    with torch.cuda.amp.autocast(enabled=a.amp and a.device=='cuda'):
        prediction=model(images);total,components=compute(prediction,targets,partial_images=[True,False])
    assert torch.isfinite(total).all();total.backward();grads=[p.grad for p in model.parameters() if p.grad is not None];assert grads and all(torch.isfinite(g).all() for g in grads) and any(torch.any(g!=0) for g in grads)
    model.hyp['mosaic']=.1
    try:compute(prediction,targets,partial_images=[True,False])
    except ValueError as error:assert 'disabled' in str(error)
    else:raise AssertionError('Mixed-image augmentation must be rejected for partial labels')
    report={'purpose':'Synthetic gradient and one-batch training integration smoke check; not accuracy','passed':True,'torch':torch.__version__,'device':a.device,'amp':a.amp,'heads':model.model[-1].nl,'parameters':sum(p.numel() for p in model.parameters()),'unknown_background_gradient_max':float(unknown.abs().max()),'matched_anchor_gradient':float(logits.grad[0,0,0,0]),'regular_image_background_gradient_min':float(logits.grad[1].abs().min()),'all_partial_empty_targets_zero_loss':True,'normal_batch_matches_original_bce':True,'cross_image_augmentation_guard':True,'synthetic_train_loss':float(total.detach().cpu()),'components':components.cpu().tolist(),'finite_parameter_gradient_tensors':len(grads)}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2),flush=True)
if __name__=='__main__':main()
