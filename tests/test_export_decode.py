import numpy as np
from training.check_export_parity import decode_branches
from training.predict_exact import native_postprocess

def test_four_heads_preserve_locations_classes_and_anchor_extents():
    outputs=[];anchors=[]
    for stride in (4,8,16,32):
        grid=128//stride;raw=np.zeros((1,42,grid,grid),np.float32)
        raw[0,0:4,3,2]=.5;raw[0,4,3,2]=.95;raw[0,13,3,2]=1
        outputs.append(raw);anchors.append([8,16,8,16,8,16])
    rows=decode_branches(outputs,anchors,128)
    result=native_postprocess(rows,{'ratio':1.,'left':0,'top':0,'width':128,'height':128},minimum=.3)
    assert len(result)==4
    centers=[]
    for item in result:
        assert item['class_name']=='crosswalk'
        x1,y1,x2,y2=item['box'];centers.append(((x1+x2)*64,(y1+y2)*64))
        assert np.isclose((x2-x1)*128,8) and np.isclose((y2-y1)*128,16)
    assert sorted(centers)==[(10.,14.),(20.,28.),(40.,56.),(80.,112.)]
