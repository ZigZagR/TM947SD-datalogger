from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from .config import Config
from .device import Device, Source
from .models import Snapshot


class Manager:
    """O controlador da interface é o único escritor da lista de aparelhos."""

    def __init__(self, config: Config, source: Source, path: Path | None = None,
                 excluded: frozenset[str] = frozenset()):
        self.lock = threading.Lock()
        self.path = path
        self.excluded = excluded
        self.source = source
        self.devices: dict[str, Device] = {}
        self.config = config

    def start(self) -> None:
        self.apply(self.config, save=False)

    def apply(self, config: Config, save: bool = True) -> None:
        if save and self.path:
            config.save(self.path)
        active = {d.id: d for d in config.devices if d.enabled and d.id not in self.excluded}
        with self.lock:
            retired = {k: d for k, d in self.devices.items()
                       if k not in active or active[k].port != d.config.port}
            for key, d in retired.items():
                d.stop.set()
                del self.devices[key]
        for d in retired.values():
            d.thread.join()
            logging.info("Encerrado %s", d.config.id)
        with self.lock:
            self.config = config
            for key, spec in active.items():
                if key in self.devices:
                    self.devices[key].config = spec
                    continue
                d = Device(spec, self.source)
                if key in retired:
                    d.selected.update(retired[key].selected)
                d.thread.start()
                self.devices[key] = d
                logging.info("Iniciado %s em %s", key, spec.port)

    def snapshots(self) -> list[Snapshot]:
        with self.lock:
            now = time.monotonic()
            return [d.snapshot(now, self.config.stale) for d in self.devices.values()]

    def close(self) -> None:
        self.apply(Config(), save=False)
