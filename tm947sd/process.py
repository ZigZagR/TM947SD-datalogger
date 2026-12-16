"""Indicadores de processo por canal e eventos de lote."""
from __future__ import annotations

import csv
from collections import deque
from datetime import datetime
from pathlib import Path

from .ingredients import classify_temp, convert_temp
from .models import Ingredient, Snap

WINDOW = 300
REPEAT = 10
LOT_HEADER = ("Horário", "Evento", "Lote", "Aparelho", "Canal", "Nome", "Ingrediente",
              "Duração", "Tempo ideal", "Máxima", "Unidade", "Faixa ideal")


def clock(seconds: float) -> str:
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours:02d}:{rest//60:02d}:{rest%60:02d}"


class Process:
    def __init__(self):
        self.reset()

    def reset(self):
        self.points: deque[tuple[float, float | None]] = deque(maxlen=1000)
        self.ingredient: Ingredient | None = None
        self.unit = ""
        self.peak = None
        self.ideal = self.streak = 0.0
        self.last: float | None = None
        self.code = ""
        self.muted = False
        self.next_sound = 0.0
        self.lot = ""
        self.start = 0.0

    @property
    def alarm(self) -> bool:
        return self.code in ("MUITO_QUENTE", "QUEIMADO")

    def sound_due(self, now: float) -> bool:
        if self.alarm and not self.muted and now >= self.next_sound:
            self.next_sound = now + REPEAT
            return True
        return False

    def update(self, now: float, sample: Snap, ingredient: Ingredient | None):
        if self.lot:
            ingredient = self.ingredient
        unit = ingredient.unit if ingredient else sample.unit or self.unit
        if ingredient != self.ingredient or unit != self.unit:
            self.reset()
            self.ingredient = ingredient
            self.unit = unit
        value = sample.value
        if value is not None:
            value = convert_temp(value, sample.unit, unit) if sample.unit in ("°C", "°F") else None
        code = classify_temp(value, unit, ingredient).code
        elapsed = now - self.last if self.last is not None else 0
        if elapsed > 2:
            self.points.append((now - .01, None))
        if code == self.code == "OK" and elapsed <= 2:
            self.streak += elapsed
            self.ideal += elapsed
        else:
            self.streak = 0
        if code != self.code:
            self.muted = False
            self.next_sound = 0
        self.code, self.last = code, now
        if value is not None:
            self.peak = value if self.peak is None else max(value, self.peak)
        self.points.append((now, value))
        while self.points and self.points[0][0] < now - WINDOW:
            self.points.popleft()

    def trend(self) -> str:
        if not self.points or self.points[-1][1] is None:
            return "—"
        now, value = self.points[-1]
        for t, v in reversed(self.points):
            if v is None:
                return "—"
            if now - t >= 10:
                change = value - v
                if abs(change) < (0.5 if self.unit == "°C" else 0.9):
                    return "Estável"
                return "↑ Aquecendo" if change > 0 else "↓ Esfriando"
        return "—"

    def record(self, folder: Path, channel: int, name: str, event: str, now: float, lot=""):
        ingredient = self.ingredient
        if not ingredient:
            raise ValueError("Selecione um ingrediente válido")
        if event == "Início":
            if self.lot or not lot.strip() or not self.points or self.points[-1][1] is None:
                raise ValueError("É preciso ter uma leitura válida e um nome de lote")
            peak = self.points[-1][1]
            duration = ideal = 0
        else:
            if not self.lot:
                raise ValueError("Nenhum lote em andamento")
            lot, peak = self.lot, self.peak
            duration, ideal = now - self.start, self.ideal
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "lotes.csv").open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if f.tell() == 0:
                writer.writerow(LOT_HEADER)
            writer.writerow([datetime.now().isoformat(" ", timespec="seconds"), event, lot,
                             folder.name, f"T{channel}", name, ingredient.name, clock(duration),
                             clock(ideal), f"{peak:.1f}", self.unit,
                             f"{ingredient.min_temp:g}–{ingredient.max_temp:g}"])
        if event == "Início":
            self.lot, self.start, self.peak = lot, now, peak
            self.ideal = self.streak = 0
            self.last = now
            self.points.clear()
            self.points.append((now, peak))
        else:
            self.lot = ""
