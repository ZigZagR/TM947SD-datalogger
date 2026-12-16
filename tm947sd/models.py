from __future__ import annotations
from dataclasses import dataclass

CHANNELS = (1, 2, 3, 4)


@dataclass(frozen=True)
class Ingredient:
    name: str
    kind: str
    min_temp: float
    max_temp: float
    ambiente_max: float | None
    atencao_max: float
    queimado_min: float
    unit: str = "°C"
    notes: str = ""


@dataclass(frozen=True)
class BandStyle:
    code: str
    label: str
    bg: str
    fg: str
    sub_fg: str
    border: str


@dataclass(frozen=True)
class Reading:
    channel: int
    value: float
    unit: str
    decimals: int


@dataclass(frozen=True)
class Snap:
    value: float | None  # None = no data / stale
    unit: str
    decimals: int
    age: float | None  # seconds since this channel's last frame
    ingredient: str = ""
    opened: bool = False


@dataclass(frozen=True)
class DeviceConfig:
    id: str
    name: str
    port: str
    enabled: bool = True


@dataclass(frozen=True)
class Snapshot:
    device: DeviceConfig
    channels: dict[int, Snap]
    connected: bool
    error: str
    frames: int
    dropped: int
    last_frame: str

