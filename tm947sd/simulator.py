from __future__ import annotations

import math
import random
import threading
import time
from typing import Iterator

from .models import CHANNELS, DeviceConfig, Ingredient
from .protocol import encode_frame

DEMO = Ingredient("Cera · demo", "Simulação", 70, 80, 30, 85, 93)
MODES = ("Ciclo", "Ambiente", "Frio", "Ideal", "Atenção", "Muito quente", "Queimado", "Sem sensor")


def temperature(ing: Ingredient, mode: str, elapsed: float, index: int, ch: int) -> float:
    """Ciclo de dois minutos com rampa, patamar, sobre-elevação e resfriamento."""
    lo, hi = ing.min_temp, ing.max_temp
    width = max(1, hi - lo)
    ambient = ing.ambiente_max
    if ambient is None or ambient >= lo:
        ambient = lo - 2 * width
    cold = (ambient + lo) / 2
    ideal = (lo + hi) / 2
    warm = (hi + ing.atencao_max) / 2
    if mode != "Ciclo":
        return {"Ambiente": ambient - 1, "Frio": cold, "Ideal": ideal, "Atenção": warm,
                "Muito quente": (ing.atencao_max + ing.queimado_min) / 2,
                "Queimado": ing.queimado_min + 2}[mode]
    t = (elapsed + (44, 12, 77, 108)[ch-1] + 13 * (index-1)) % 120
    stages = [(0, ambient-2), (36, ideal), (68, ideal), (76, warm),
              (81, warm), (92, ideal), (116, ambient-2), (120, ambient-2)]
    for (a, start), (b, end) in zip(stages, stages[1:]):
        if t < b:
            u = (t-a) / (b-a)
            return start + (end-start) * u*u*(3-2*u) + min(.4, width/10)*math.sin(t/3+index)


class Simulation:
    def __init__(self, channels=CHANNELS, faults=False):
        self.channels = channels
        self.faults = faults
        self.lock = threading.Lock()
        self.settings = {}

    def configure(self, key, ch, ingredient, mode=None):
        with self.lock:
            previous = self.settings.get((key, ch), (DEMO, "Ciclo"))
            self.settings[key, ch] = (ingredient or DEMO, mode or previous[1])

    def get(self, key, ch):
        with self.lock:
            return self.settings.get((key, ch), (DEMO, "Ciclo"))

    def __call__(self, device, stop):
        return simulate(device, stop, channels=self.channels, faults=self.faults, controls=self)


def simulate(device: DeviceConfig, stop: threading.Event, *,
             channels: tuple[int, ...] = CHANNELS, faults: bool = False,
             controls: Simulation | None = None) -> Iterator[bytes]:
    """Reproduz fragmentação e ruído. As falhas opcionais afetam apenas tm01."""
    index = int(device.id[2:])
    rng = random.Random(index)
    start = time.monotonic()
    while not stop.is_set():
        elapsed = time.monotonic() - start
        if faults and index == 1 and elapsed >= 10:
            raise OSError("Desconexão simulada")
        buf = bytearray()
        for ch in dict.fromkeys(channels):
            ing, mode = controls.get(device.id, ch) if controls else (DEMO, "Ciclo")
            opened = mode == "Sem sensor" or (faults and index == 1 and ch == 1 and 4 <= elapsed < 7)
            value = 0 if opened else temperature(ing, mode, elapsed, index, ch)
            if mode == "Ciclo":
                value += rng.uniform(-0.1, 0.1)
            frame = encode_frame(ch, value, "02" if ing.unit == "°F" else "01")
            if opened:
                frame = frame[:11] + b"\x18" * 4 + b"\r"
            buf.extend(frame)
        if rng.random() < 0.05:
            buf[:0] = b"\xff"
        while buf:
            size = rng.randint(3, 20)
            yield bytes(buf[:size])
            del buf[:size]
        stop.wait(0.5)
