"""Fit class-balanced YOLOv5 anchors; preserve coverage for wide crossing boxes."""
import json
import argparse
from pathlib import Path
import numpy as np
from scipy.cluster.vq import kmeans2
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
BASELINE=np.array([[2.029296875,10.5078125],[6.5,6.34765625],[2.59375,27.46875],[7.44921875,20.75],[20.515625,15.765625],[9.09375,64.1875],[45.90625,34.90625],[29.375,108.8125],[131.25,120.6875]])
def score(wh,anchors):
    ratio=wh[:,None,:]/anchors[None,:,:];return np.minimum(ratio,1/ratio).min(2).max(1)
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--include-crops',action='store_true');parser.add_argument('--heads',type=int,choices=[3,4],default=3);parser.add_argument('--output',type=Path,default=ROOT/'training/anchors-balanced.json');args=parser.parse_args()
    rng=np.random.default_rng(42);root=ROOT/'data/dataset';names=json.loads((root/'audit.json').read_text())['classes'];groups=[[] for _ in names]
    sources=[(root/entry.removeprefix('./'),root/'labels/train'/Path(entry).with_suffix('.txt').name) for entry in (root/'train.txt').read_text().splitlines()]
    if args.include_crops:
        crop_root=ROOT/'data/crops';manifest=json.loads((crop_root/'manifest.json').read_text());sources.extend((crop_root/'images/train'/row['image'],crop_root/'labels/train'/Path(row['image']).with_suffix('.txt').name) for row in manifest['records'])
    for path,label_path in sources:
        with Image.open(path) as im:w,h=im.size
        for line in label_path.read_text().splitlines():
            if not line.strip():continue
            c,x,y,bw,bh=map(float,line.split());groups[int(c)].append([bw*w*640/max(w,h),bh*h*640/max(w,h)])
    groups=[np.array(x) for x in groups];sample=[]
    sample_classes=[]
    for cls,group in enumerate(groups):
        valid=group[(group>=2).any(1)];chosen=valid[rng.choice(len(valid),size=min(1500,len(valid)),replace=False)];sample.extend(chosen);sample_classes.extend([cls]*len(chosen))
    sample=np.array(sample);centers,_=kmeans2(np.log(sample),args.heads*3,iter=60,minit='++',seed=42);anchors=np.exp(centers)
    sample_classes=np.array(sample_classes)
    envelope=json.loads((ROOT/'training/evaluation.json').read_text())['prominent_image_objects']
    prominent=np.array([w>=envelope[names[c]]['min_width']*640/480 and h>=envelope[names[c]]['min_height']*640/480 for (w,h),c in zip(sample,sample_classes)])
    tall_poles=(sample_classes==3)&(sample[:,0]>=5.33)&(sample[:,1]>=160)
    def fitness(candidate):
        best=score(sample,candidate);coverage=[float(np.mean(best[sample_classes==c]>.25)) for c in range(9)]
        penalty=2*sum(max(0,.985-coverage[c]) for c in [0,1,2,3,8])+.5*sum(max(0,.97-coverage[c]) for c in [4,5,6,7])
        for c in [0,1,2,3,8]:
            subset=prominent&(sample_classes==c)
            if subset.any():penalty+=2*max(0,.99-float(np.mean(best[subset]>.25)))
        if tall_poles.any():penalty+=4*max(0,.995-float(np.mean(best[tall_poles]>.25)))
        return float(np.mean(best*(best>.25)))-penalty
    # A second starting point retains the proven thin-pole priors while adding
    # a wide crossing prior; select by the same class-coverage objective.
    alternate=BASELINE.copy();alternate[4]=[220,30]
    if args.heads==4:alternate=np.vstack([alternate,[[5,4],[200,15],[12,160]]])
    if fitness(alternate)>fitness(anchors):anchors=alternate
    alternate=anchors.copy();alternate[np.argsort(alternate.prod(1))[-3]]=[12,160]
    if fitness(alternate)>fitness(anchors):anchors=alternate
    best=fitness(anchors)
    for i in range(2000):
        mutation=np.clip(1+rng.normal(0,.10,anchors.shape)*(rng.random(anchors.shape)<.9),.3,3);candidate=np.clip(anchors*mutation,2,640);value=fitness(candidate)
        if value>best:best=value;anchors=candidate
    anchors=anchors[np.argsort(anchors.prod(1))].round(2)
    report={'input_size':640,'heads':args.heads,'seed':42,'dataset_schema':json.loads((root/'audit.json').read_text())['schema'],'include_train_crops':args.include_crops,'rule':'Class-balanced sampling including thin objects; 2000 mutations with coverage penalties for required classes, prominent objects and tall visible poles; anchor_t=4','anchors':anchors.reshape(args.heads,6).tolist(),'baseline_anchors':BASELINE.reshape(3,6).tolist(),'classes':{}}
    for name,group in zip(names,groups):
        row={}
        for label,values in [('baseline',BASELINE),('balanced',anchors)]:
            fit=score(group,values);row[label+'_best_possible_recall']=round(float(np.mean(fit>.25)),5);row[label+'_mean_best_ratio']=round(float(np.mean(fit)),5)
            spec=envelope[name];visible=(group[:,0]>=spec['min_width']*640/480)&(group[:,1]>=spec['min_height']*640/480)
            row[label+'_prominent_shape_coverage']=round(float(np.mean(fit[visible]>.25)),5) if visible.any() else None
            if name=='pole_bollard':
                tall=(group[:,0]>=5.33)&(group[:,1]>=160);row[label+'_tall_pole_shape_coverage']=round(float(np.mean(fit[tall]>.25)),5) if tall.any() else None
        report['classes'][name]=row
    args.output.write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
if __name__=='__main__':main()
