import asyncio
import struct
import pytest
from bridge.protocol import encode,decode,read_packet

def test_binary_roundtrip():
    header={'kind':'video','capture_pts_us':123456789,'frame_id':42}
    payload=b'\x00\x00\x00\x01\x65\xff'
    assert decode(encode(header,payload))==(header,payload)

@pytest.mark.parametrize('packet',[b'',struct.pack('!II',65537,0),struct.pack('!II',1,5*1024*1024),struct.pack('!II',2,0)+b'{}trailing'])
def test_invalid_lengths(packet):
    with pytest.raises(ValueError):decode(packet)

def test_fragmented_stream():
    async def exercise():
        reader=asyncio.StreamReader();raw=encode({'kind':'state'},b'abc')
        async def feed():
            for byte in raw:reader.feed_data(bytes([byte]));await asyncio.sleep(0)
        task=asyncio.create_task(feed());h,p,result=await read_packet(reader);await task
        assert h['kind']=='state' and p==b'abc' and result==raw
    asyncio.run(exercise())
