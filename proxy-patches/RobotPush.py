"""Observe robot-to-cloud push frames without changing the relayed bytes.

Only 0x0003 data frames are decoded. Return status/notice payloads to the bridge;
never log payloads, credentials or raw frames. TCP recv boundaries are not frames.
"""
import json
import logging

from PacketParser import Server_Packet

_LOGGER = logging.getLogger(__name__)
MAX_FRAME = 1 << 20


class Observer:
    def __init__(self):
        self.buffers = {}

    def forget(self, client):
        self.buffers.pop(client, None)

    def feed(self, client, chunk, push_key):
        buf = self.buffers.get(client, b'') + chunk
        found = []
        while len(buf) >= 4:
            if buf[:2] != b'\x00\x05':
                pos = buf.find(b'\x00\x05', 1)
                buf = buf[pos:] if pos >= 0 else buf[-1:]
                continue
            kind = int.from_bytes(buf[2:4], 'big')
            if kind in (0, 1):
                buf = buf[4:]
                continue
            if len(buf) < 6:
                break
            n = int.from_bytes(buf[4:6], 'big')
            if kind != 3:
                if len(buf) < 6 + n:
                    break
                buf = buf[6 + n:]
                continue
            hdr = 10 + n
            if len(buf) < hdr:
                break
            total = hdr + int.from_bytes(buf[6 + n:hdr], 'big')
            if total > MAX_FRAME or total < hdr + 16:
                buf = buf[1:]
                continue
            if len(buf) < total:
                break
            frame, buf = buf[:total], buf[total:]
            try:
                packet = Server_Packet(frame, push_key)
                payload = packet.payload_json
                if not isinstance(payload, dict):
                    continue
                value = payload.get('data', payload)
                if isinstance(value, str):
                    value = json.loads(value)
                if not isinstance(value, dict):
                    continue
                # Only a status or notice is actionable. Unexpected formats are
                # deliberately ignored, not logged with potentially sensitive data.
                info = value.get('infoType')
                if str(info) in ('20001', '20003') and isinstance(value.get('data'), dict):
                    found.append(value)
                else:
                    _LOGGER.debug('Unrecognised robot push infoType: %s', str(info)[:16])
            except Exception:
                # The parser can raise Exception for unknown packet variants. Observation
                # must never affect forwarding or leak the frame in an exception log.
                _LOGGER.debug('Could not decode robot push data frame')
        self.buffers[client] = buf[-MAX_FRAME:]
        return found
