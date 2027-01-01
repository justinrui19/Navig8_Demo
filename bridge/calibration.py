"""Measured calibration only. Does not estimate distances from object size."""
import hashlib
import json
import time
from pathlib import Path
import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
WORK=ROOT/'data/calibration'
PATTERN=(9,6)

def capture(raw:bytes,kind='ground'):
    image=cv2.imdecode(np.frombuffer(raw,np.uint8),cv2.IMREAD_COLOR)
    if image is None:raise ValueError('Invalid JPEG')
    h,w=image.shape[:2]
    if w>4096 or h>4096:raise ValueError('Calibration frame too large')
    WORK.mkdir(parents=True,exist_ok=True)
    (ROOT/'data').mkdir(exist_ok=True)
    (ROOT/'data/current-frame.jpg').write_bytes(raw)
    if kind!='intrinsics':
        metadata={'width':w,'height':h,'frame_sha256':hashlib.sha256(raw).hexdigest()}
        (WORK/'ground-frame.json').write_text(json.dumps(metadata,indent=2))
        return metadata
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
    found,corners=cv2.findChessboardCornersSB(gray,PATTERN,cv2.CALIB_CB_NORMALIZE_IMAGE)
    if not found:raise ValueError('The full 9 × 6 inner-corner checkerboard is not visible')
    flattened=corners.reshape(-1,2)/[w,h]
    existing=sorted(WORK.glob('corners-*.json'))
    for p in existing:
        old=json.loads(p.read_text())
        if old['width']!=w or old['height']!=h:raise ValueError('Camera geometry changed; clear the pose collection first')
        if np.mean(np.linalg.norm(flattened-np.array(old['normalized_corners']),axis=1))<.025:
            raise ValueError('Pose too similar. Move or tilt the checkerboard/camera before capturing again.')
    record={'width':w,'height':h,'corners':corners.reshape(-1,2).tolist(),'normalized_corners':flattened.tolist()}
    index=len(existing);(WORK/f'corners-{index:03d}.json').write_text(json.dumps(record));(WORK/f'pose-{index:03d}.jpg').write_bytes(raw)
    return {'accepted_poses':index+1,'width':w,'height':h}

def intrinsics(square_mm:float):
    if not 1<=square_mm<=200:raise ValueError('Enter measured checkerboard square size in mm')
    poses=[json.loads(p.read_text()) for p in sorted(WORK.glob('corners-*.json'))]
    if len(poses)<8:raise ValueError('Capture at least 8 distinct checkerboard poses; 15 is preferred')
    w,h=poses[0]['width'],poses[0]['height']
    grid=np.zeros((PATTERN[0]*PATTERN[1],3),np.float32);grid[:,:2]=np.mgrid[0:PATTERN[0],0:PATTERN[1]].T.reshape(-1,2)*(square_mm/1000)
    rms,k,d,_,_=cv2.calibrateCamera([grid]*len(poses),[np.array(p['corners'],np.float32).reshape(-1,1,2) for p in poses],(w,h),None,None)
    if not np.isfinite(rms) or rms>1.0:raise ValueError(f'Reprojection error {rms:.2f}px exceeds 1px. Capture sharper, more varied poses.')
    record={'width':w,'height':h,'matrix':k.tolist(),'distortion':d.ravel()[:5].tolist(),'rms_px':rms,'poses':len(poses),'square_mm':square_mm}
    (WORK/'intrinsics.json').write_text(json.dumps(record,indent=2));return record

def fit(payload):
    path=WORK/'intrinsics.json'
    method=payload.get('method','intrinsic')
    if method not in ('intrinsic','empirical'):raise ValueError('Unknown calibration method')
    if method=='intrinsic':
        if not path.exists():raise ValueError('Complete intrinsic calibration first')
        intr=json.loads(path.read_text());w,h=intr['width'],intr['height'];k=np.array(intr['matrix']);d=np.array(intr['distortion'])
    else:
        frame=WORK/'ground-frame.json'
        if not frame.exists():raise ValueError('Capture the fixed-mount ground image first')
        intr=json.loads(frame.read_text());w,h=intr['width'],intr['height'];k=d=None
    height=float(payload.get('height_m',0));pitch=float(payload.get('pitch_deg',float('nan')))
    if not .2<=height<=2.5 or not np.isfinite(pitch) or not -30<=pitch<=80:raise ValueError('Enter the measured mount height and downward pitch')
    points=payload.get('points',[]);fitting=[p for p in points if p.get('role')=='fit'];holdout=[p for p in points if p.get('role')=='holdout']
    if len(fitting)<4 or len(holdout)<3:raise ValueError('Need at least 4 measured fitting points and 3 independent holdout points')
    def arrays(items):
        uv=np.array([[p['u'],p['v']] for p in items],np.float64);world=np.array([[p['x'],p['z']] for p in items],np.float64)
        if not np.isfinite(uv).all() or not np.isfinite(world).all() or (uv<0).any() or (uv>1).any() or (world[:,1]<=0).any():raise ValueError('Invalid measured point')
        undistorted=cv2.undistortPoints((uv*[w,h]).reshape(-1,1,2),k,d,P=k).reshape(-1,2)/[w,h] if k is not None else uv
        return undistorted,world
    uv,world=arrays(fitting);homography,_=cv2.findHomography(uv,world,0)
    if homography is None or not np.isfinite(homography).all() or abs(np.linalg.det(homography))<1e-8:raise ValueError('Degenerate ground points; spread them across left/right and near/far')
    test_uv,test_world=arrays(holdout);pred=cv2.perspectiveTransform(test_uv.reshape(-1,1,2),homography).reshape(-1,2)
    errors=np.linalg.norm(pred-test_world,axis=1);limits=np.maximum(.35,.25*test_world[:,1])
    if np.percentile(errors/limits,90)>1:raise ValueError(f'Holdout check failed: p90 position error {np.percentile(errors,90):.2f}m. Recheck measurements/mount.')
    min_m=float(min(test_world[:,1]));max_m=float(max(test_world[:,1]))
    if max_m-min_m<1 or min_m<.5 or max_m>5:raise ValueError('Holdout points must span at least 1m within the visible 0.5–5m region')
    near=float(payload.get('near_warning_m',1.5))
    if not min_m<=near<max_m:raise ValueError('Near warning threshold must lie within the validated visible interval')
    footprint=cv2.convexHull(np.array([[p['u'],p['v']] for p in points],np.float32)).reshape(-1,2).tolist()
    profile={'validated':True,'method':method,'width':w,'height':h,'homography':homography.ravel().tolist(),'min_m':max(.75,min_m),'max_m':min(5.0,max_m),'image_footprint':footprint,'height_m':height,'pitch_deg':pitch,'fixed_mount':True,'holdout_errors_m':errors.tolist(),'p90_error_m':float(np.percentile(errors,90)),'created_at':time.strftime('%Y-%m-%dT%H:%M:%S'),'points':points,'required_075_to_3m_interval_passed':min_m<=.75 and max_m>=3.0}
    profile['near_warning_m']=near
    if k is not None:profile.update(intrinsics=[k[0,0]/w,k[1,1]/h,k[0,2]/w,k[1,2]/h],distortion=intr['distortion'])
    else:profile['scope']='Empirical ground-plane fit within measured image footprint only; lens intrinsics are not claimed calibrated.'
    profile['id']=hashlib.sha256(json.dumps(profile,sort_keys=True).encode()).hexdigest()[:16]
    (ROOT/'config/calibration.json').write_text(json.dumps(profile,indent=2));return profile
