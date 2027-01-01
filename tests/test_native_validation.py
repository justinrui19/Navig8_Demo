import numpy as np
from training.predict_exact import native_letterbox,native_postprocess,merge_central_poles

def test_roi_reprojection_retains_full_context_and_suppresses_duplicate_poles():
    pole={'class_name':'pole_bollard','confidence':.8,'box':[.35,.32,.45,.66]}
    person={'class_name':'person','confidence':.9,'box':[.05,.2,.2,.9]}
    tile=[{'class_name':'pole_bollard','confidence':.95,'box':[.2,.2,.4,.6]},
          {'class_name':'crosswalk','confidence':.99,'box':[.1,.4,.8,.7]},
          {'class_name':'pole_bollard','confidence':.99,'box':[0.,.2,.1,.6]}]
    result=merge_central_poles([pole,person],tile,(240,81,720,540),960,540)
    assert len(result)==2
    mapped=next(r for r in result if r['class_name']=='pole_bollard')
    assert mapped['confidence']==.95 and np.allclose(mapped['box'],[.35,.32,.45,.66])
    assert person in result

def test_native_letterbox_keeps_field_and_odd_padding():
    image=np.full((6,9,3),[7,29,201],np.uint8);result,g=native_letterbox(image,15)
    assert result.shape==(15,15,3) and g['top']==2 and g['left']==0
    assert (result[:2]==114).all() and (result[12:]==114).all()
    assert (result[2:12]==[7,29,201]).all()

def test_native_nms_is_class_specific_and_best_class_only():
    rows=np.zeros((3,14),np.float32);rows[:,:4]=[50,50,30,40];rows[:,4]=.9
    rows[0,5]=.9;rows[0,6]=.8;rows[1,5]=.8;rows[2,8]=.7
    geometry={'ratio':1.,'left':0,'top':0,'width':100,'height':100}
    result=native_postprocess(rows,geometry)
    assert [row['class_name'] for row in result]==['person','pole_bollard']
