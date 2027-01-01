import asyncio
import json
from types import SimpleNamespace

from bridge.protocol import decode


def test_return_from_recording_refreshes_live_model_before_source_command(monkeypatch):
    import bridge.app as app
    events = []

    async def end_replay():
        events.append(('end_replay', None))

    async def broadcast(packet):
        events.append(('browser', decode(packet)[0]))

    async def command(message):
        events.append(('board', message))

    live_hello = {'kind':'hello', 'session_id':'live-session', 'model':{'id':'custom-int8'}, 'assets':[]}
    stub = SimpleNamespace(connected=True, hello=live_hello, end_replay=end_replay, broadcast=broadcast, command=command)
    monkeypatch.setattr(app, 'bridge', stub)
    asyncio.run(app.source(app.SourceRequest(mode='live')))
    assert events == [('end_replay', None), ('browser', {'kind':'decoder_reset'}),
        ('browser', live_hello), ('board', {'op':'source', 'mode':'live', 'asset_id':''})]


def test_unregistered_image_is_rejected_without_changing_live_source(monkeypatch):
    import bridge.app as app
    from fastapi import HTTPException
    import pytest
    monkeypatch.setattr(app, 'bridge', SimpleNamespace(connected=True, hello={'assets':[{'id':'approved-image'}]}))
    with pytest.raises(HTTPException) as error:
        asyncio.run(app.source(app.SourceRequest(mode='board-image', asset_id='unregistered')))
    assert error.value.status_code == 400


def test_automatic_failed_starts_are_bounded(monkeypatch):
    import contextlib
    import bridge.app as app
    calls=[]
    def fake_adb(*args):
        calls.append(args)
        return 'Luckfox Pico Max' if 'cat /proc/device-tree/model' in args else ''
    monkeypatch.setattr(app,'adb',fake_adb)
    monkeypatch.setattr(app,'DeviceLease',contextlib.nullcontext)
    instance=app.Bridge();instance.auto_start=True
    async def exercise():
        for _ in range(3):await instance.ensure_board()
        import pytest
        with pytest.raises(RuntimeError,match='three starts'):await instance.ensure_board()
    asyncio.run(exercise())
    assert not instance.auto_start
    assert sum('nohup sh' in args[-1] for args in calls)==3


def test_retrieval_observer_does_not_start_the_board_application(monkeypatch):
    import bridge.app as app
    instance=app.Bridge();instance.device_enabled=False;instance.auto_start=True
    monkeypatch.setattr(app,'bridge',instance)
    def prohibited(*args):raise AssertionError('Retrieval mode attempted a device launch')
    monkeypatch.setattr(app,'adb',prohibited)
    async def exercise():
        result=await app.observe_device()
        assert result['host_startup_disabled']
        await instance.ensure_board()
    asyncio.run(exercise())
    assert instance.device_enabled and not instance.auto_start
