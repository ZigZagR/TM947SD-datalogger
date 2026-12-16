from __future__ import annotations

import json
import math
import os
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from .models import DeviceConfig


@dataclass(frozen=True)
class Config:
    devices: tuple[DeviceConfig, ...] = ()
    version: int = 1
    next_id: int = 1
    log_interval: float = 10
    xlsx_every: float = 60
    stale: float = 10

    def __post_init__(self):
        if self.version != 1 or type(self.next_id) is not int or self.next_id < 1:
            raise ValueError("Versão ou contador de aparelhos inválido")
        for seconds in (self.log_interval, self.xlsx_every, self.stale):
            if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("Intervalos devem ser números positivos e finitos")
        ports, ids = set(), set()
        for d in self.devices:
            if not all(isinstance(s, str) and s.strip() == s and s for s in (d.name, d.id, d.port)):
                raise ValueError("Informe nome, identificação e porta válidos")
            if not re.fullmatch(r"tm[0-9]+", d.id) or type(d.enabled) is not bool:
                raise ValueError("Identificador ou estado inválido")
            if d.id in ids or d.port.casefold() in ports:
                raise ValueError(f"Porta ou identificador repetido: {d.port} / {d.id}")
            ids.add(d.id)
            ports.add(d.port.casefold())
        highest = max((int(i[2:]) for i in ids), default=0)
        object.__setattr__(self, "next_id", max(self.next_id, highest + 1))

    def add(self, name: str, port: str) -> Config:
        device = DeviceConfig(f"tm{self.next_id:02d}", name.strip(), port.strip())
        return replace(self, devices=(*self.devices, device))

    def edit(self, device: DeviceConfig) -> Config:
        return replace(self, devices=tuple(device if d.id == device.id else d for d in self.devices))

    def remove(self, key: str) -> Config:
        return replace(self, devices=tuple(d for d in self.devices if d.id != key))

    @classmethod
    def load(cls, path: Path) -> Config:
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict) or not isinstance(raw.get("devices"), list):
            raise ValueError("Configuração sem lista de aparelhos")
        try:
            raw["devices"] = tuple(DeviceConfig(**d) for d in raw["devices"])
            return cls(**raw)
        except TypeError as exc:
            raise ValueError(f"Configuração inválida: {exc}") from exc

    def save(self, path: Path) -> None:
        f = NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8")
        tmp = Path(f.name)
        try:
            with f:
                json.dump(asdict(self), f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
