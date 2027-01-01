import pytest
from bridge.device_lock import DeviceLease,BoardBusy


def test_competing_device_operation_is_rejected_and_lease_releases(tmp_path):
    path=tmp_path/'device.lock'
    with DeviceLease(path):
        with pytest.raises(BoardBusy):
            with DeviceLease(path):
                pytest.fail('Competing operation acquired the device')
    with DeviceLease(path):
        pass


def test_failed_operation_does_not_leave_device_locked(tmp_path):
    path=tmp_path/'device.lock'
    with pytest.raises(RuntimeError):
        with DeviceLease(path):
            raise RuntimeError('Interrupted test')
    with DeviceLease(path):
        pass
