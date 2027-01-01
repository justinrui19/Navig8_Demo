import asyncio
import json
import struct

MAX_HEADER = 65536
MAX_PAYLOAD = 4 * 1024 * 1024

def encode(header: dict, payload: bytes = b'') -> bytes:
    raw = json.dumps(header, separators=(',', ':'), allow_nan=False).encode()
    if len(raw) > MAX_HEADER or len(payload) > MAX_PAYLOAD:
        raise ValueError('Message exceeds protocol limits')
    return struct.pack('!II', len(raw), len(payload)) + raw + payload

def decode(packet: bytes):
    if len(packet) < 8: raise ValueError('Truncated envelope')
    nh, np = struct.unpack('!II', packet[:8])
    if not 0 < nh <= MAX_HEADER or np > MAX_PAYLOAD: raise ValueError('Invalid message lengths')
    if len(packet) != 8 + nh + np: raise ValueError('Truncated or trailing message')
    header = json.loads(packet[8:8+nh])
    if not isinstance(header, dict): raise ValueError('Header must be an object')
    if header.get('protocol_version', 1) != 1: raise ValueError('Unsupported protocol version')
    return header, packet[8+nh:]

async def read_packet(reader: asyncio.StreamReader):
    prefix = await reader.readexactly(8)
    nh, np = struct.unpack('!II', prefix)
    if not 0 < nh <= MAX_HEADER or np > MAX_PAYLOAD: raise ValueError('Invalid message lengths')
    packet = prefix + await reader.readexactly(nh + np)
    header, payload = decode(packet)
    return header, payload, packet
