from __future__ import annotations

import math
import random
import threading
import time
from typing import Iterator

from .models import CHANNELS, DeviceConfig
from .protocol import encode_frame


def simulate(device: DeviceConfig, stop: threading.Event, *,
             channels: tuple[int, ...] = CHANNELS, faults: bool = False) -> Iterator[bytes]:
    """Reproduz fragmentação e ruído. As falhas opcionais afetam apenas tm01."""
    index = int(device.id[2:])
    rng = random.Random(index)
    start = time.monotonic()
    while not stop.is_set():
        elapsed = time.monotonic() - start
        if faults and index == 1 and elapsed >= 10:
            raise OSError("Desconexão simulada")
        buf = bytearray()
        for ch, base, amplitude in zip(CHANNELS, (28, 85, 94, 185), (18, 12, 15, 35)):
            if ch not in channels:
                continue
            value = base + amplitude * math.sin(elapsed / 10 + ch + index) + rng.uniform(-0.1, 0.1)
            frame = encode_frame(ch, value)
            if faults and index == 1 and ch == 1 and 4 <= elapsed < 7:
                frame = frame[:11] + b"\x18" * 4 + b"\r"
            buf.extend(frame)
        if rng.random() < 0.05:
            buf[:0] = b"\xff"
        while buf:
            size = rng.randint(3, 20)
            yield bytes(buf[:size])
            del buf[:size]
        stop.wait(0.5)
