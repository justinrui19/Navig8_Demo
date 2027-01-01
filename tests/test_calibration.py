import numpy as np
import pytest
from bridge.calibration import fit

def test_distance_requires_measured_intrinsics(tmp_path,monkeypatch):
    import bridge.calibration as calibration
    monkeypatch.setattr(calibration,'WORK',tmp_path)
    with pytest.raises(ValueError,match='intrinsic'):fit({'points':[]})


def test_empirical_fit_keeps_visible_interval_and_independent_holdouts(tmp_path,monkeypatch):
    import json
    import bridge.calibration as calibration
    monkeypatch.setattr(calibration,'WORK',tmp_path)
    monkeypatch.setattr(calibration,'ROOT',tmp_path)
    (tmp_path/'config').mkdir()
    (tmp_path/'ground-frame.json').write_text(json.dumps({'width':960,'height':540,'frame_sha256':'fixture'}))
    # Known projection: x=(u-.5)/(v-.4), z=.5/(v-.4). The held-out points
    # are different physical positions from the four fitting corners.
    def point(x,z,role):return dict(u=x/(2*z)+.5,v=.5/z+.4,x=x,z=z,role=role)
    points=[point(x,z,'fit') for x in [-.6,.6] for z in [1.5,3.0]]
    points += [point(0,z,'holdout') for z in [1.5,2.25,3.0]]
    result=fit(dict(method='empirical',height_m=1.55,pitch_deg=15,points=points))
    assert result['validated'] and result['min_m']==1.5 and result['max_m']==3.0
    assert not result['required_075_to_3m_interval_passed']
    assert 'intrinsics' not in result and len(result['image_footprint'])==4
    assert result['p90_error_m']<.001
