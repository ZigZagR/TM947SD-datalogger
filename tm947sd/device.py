from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Callable, Iterator

import serial

from .models import CHANNELS, DeviceConfig, Reading, Snap, Snapshot
from .protocol import BAUD, FrameParser

Source = Callable[[DeviceConfig, threading.Event], Iterator[bytes]]


def serial_chunks(device: DeviceConfig, stop: threading.Event, *,
                  dtr: bool = True, rts: bool = False) -> Iterator[bytes]:
    with serial.Serial(device.port, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.5) as port:
        port.dtr, port.rts = dtr, rts
        while not stop.is_set():
            yield port.read(max(1, port.in_waiting))


class Device:
    def __init__(self, config: DeviceConfig, source: Source):
        self.config = config
        self.source = source
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.read, name=config.id)
        self.latest: dict[int, tuple[Reading | None, float]] = {}
        self.selected = dict(zip(CHANNELS, config.ingredients))
        self.error = self.last_frame = ""
        self.frames = self.dropped = 0
        self.connected = False

    def select(self, ch: int, ingredient: str) -> None:
        with self.lock:
            self.selected[ch] = ingredient

    def ingest(self, parser: FrameParser, chunk: bytes) -> None:
        before = parser.dropped
        events = parser.events(chunk)
        with self.lock:
            self.dropped += parser.dropped - before
            if events:
                self.connected = True
                self.error = ""
                self.last_frame = datetime.now().strftime("%H:%M:%S")
                self.frames += len(events)
                for ch, reading in events:
                    self.latest[ch] = reading, time.monotonic()

    def disconnect(self, error: str = "") -> None:
        with self.lock:
            self.connected = False
            self.latest.clear()
            self.error = error

    def read(self) -> None:
        while not self.stop.is_set():
            parser = FrameParser()
            try:
                for chunk in self.source(self.config, self.stop):
                    if chunk:
                        self.ingest(parser, chunk)
                if not self.stop.is_set():
                    raise OSError("Fluxo serial encerrado")
            except (OSError, ValueError) as exc:
                self.disconnect(f"Falha na porta {self.config.port}: {exc}")
                logging.warning("%s %s", self.config.id, self.error)
                self.stop.wait(3)
        self.disconnect()

    def snapshot(self, now: float, stale: float) -> Snapshot:
        with self.lock:
            channels = {}
            for ch in CHANNELS:
                r, timestamp = self.latest.get(ch, (None, None))
                age = None if timestamp is None else max(0, now - timestamp)
                fresh = age is not None and age <= stale
                channels[ch] = Snap(r.value if r and fresh else None, r.unit if r else "",
                                    r.decimals if r else 1, age, self.selected[ch], fresh and r is None)
            connected = self.connected and any(
                s.age is not None and s.age <= stale for s in channels.values())
            return Snapshot(self.config, channels, connected, self.error,
                            self.frames, self.dropped, self.last_frame)
