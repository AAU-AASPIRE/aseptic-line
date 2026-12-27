"""A Modbus TCP server for the equipment simulator (module_sim.py): what FORTE reaches with ``modbus[...]`` in its
IO parameters. It answers function codes 1 to 6, 15 and 16 for any object with ``read_bits``, ``read_regs``,
``write_bit`` and ``write_reg``."""
from __future__ import annotations

import logging
import socketserver
import struct
import threading
import time

log = logging.getLogger(__name__)


def _pack_bits(bits) -> bytes:
    data = bytearray((len(bits) + 7) // 8)
    for i, b in enumerate(bits):
        if b:
            data[i // 8] |= 1 << (i % 8)
    return bytes([len(data)]) + bytes(data)


def answer(registers, pdu: bytes) -> bytes:
    """The reply to one request (function codes 1-6, 15, 16; else exception 1, malformed: 3)."""
    fc = pdu[0]
    try:
        if fc in (1, 2):
            start, count = struct.unpack(">HH", pdu[1:5])
            return bytes([fc]) + _pack_bits(registers.read_bits("c" if fc == 1 else "d", start, count))
        if fc in (3, 4):
            start, count = struct.unpack(">HH", pdu[1:5])
            regs = registers.read_regs("h" if fc == 3 else "i", start, count)
            return bytes([fc, 2 * count]) + b"".join(struct.pack(">H", r) for r in regs)
        if fc == 5:
            address, value = struct.unpack(">HH", pdu[1:5])
            registers.write_bit(address, value == 0xFF00)
            return pdu[:5]
        if fc == 6:
            address, value = struct.unpack(">HH", pdu[1:5])
            registers.write_reg(address, value)
            return pdu[:5]
        if fc == 15:
            start, count, _ = struct.unpack(">HHB", pdu[1:6])
            for i in range(count):
                registers.write_bit(start + i, bool(pdu[6 + i // 8] >> (i % 8) & 1))
            return pdu[:5]
        if fc == 16:
            start, count, _ = struct.unpack(">HHB", pdu[1:6])
            for i in range(count):
                registers.write_reg(start + i, struct.unpack(">H", pdu[6 + 2 * i:8 + 2 * i])[0])
            return pdu[:5]
    except (IndexError, struct.error):
        return bytes([fc | 0x80, 3])
    return bytes([fc | 0x80, 1])


class Handler(socketserver.BaseRequestHandler):
    """One client's connection; the server's ``registers`` answer."""

    def handle(self):
        try:
            while True:
                header = self._recv(7)
                if not header:
                    return
                tid, pid, length, unit = struct.unpack(">HHHB", header)
                pdu = self._recv(length - 1)
                if not pdu:
                    return
                reply = answer(self.server.registers, pdu)
                self.request.sendall(struct.pack(">HHHB", tid, pid, len(reply) + 1, unit) + reply)
        except (ConnectionResetError, ConnectionAbortedError):
            pass

    def _recv(self, n: int) -> bytes | None:
        data = b""
        while len(data) < n:
            chunk = self.request.recv(n - len(data))
            if not chunk:
                return None
            data += chunk
        return data


class ModbusServer(socketserver.ThreadingTCPServer):
    """Threaded Modbus TCP server that also calls ``step`` (seconds since the last) every ``period`` s; use as a
    context manager."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, registers, step, host: str = "127.0.0.1", port: int = 1502, period: float = 0.01):
        super().__init__((host, port), Handler)
        self.registers, self._step = registers, step
        self._halt = threading.Event()
        self._workers = [threading.Thread(target=self.serve_forever, daemon=True),
                         threading.Thread(target=self._loop, args=(period,), daemon=True)]

    def _loop(self, period: float) -> None:
        last = time.monotonic()
        while not self._halt.wait(period):
            now = time.monotonic()
            try:
                self._step(now - last)
            except Exception:                            # noqa: BLE001 (the points stay served)
                log.exception("the points' step")
            last = now

    def __enter__(self):
        for t in self._workers:
            t.start()
        return self

    def __exit__(self, *args):
        self._halt.set()
        self.shutdown()
        self.server_close()
