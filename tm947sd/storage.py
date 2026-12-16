from __future__ import annotations

import csv
import logging
import threading
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from .excel import CSV_LOCK, export_xlsx
from .ingredients import convert_temp
from .manager import Manager
from .models import CHANNELS, Snapshot

HEADER = ["timestamp", "T1", "T2", "T3", "T4", "unit"] + [f"T{c}_ingrediente" for c in CHANNELS]


def append_csv(path: Path, when: datetime, snapshot: Snapshot) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = [snapshot.channels[c] for c in CHANNELS]
    unit = next(s.unit for s in samples if s.value is not None)
    values = []
    for s in samples:
        if s.value is None:
            values.append("")
        elif s.unit == unit:
            values.append(f"{s.value:.{s.decimals}f}")
        elif {unit, s.unit} == {"°C", "°F"}:
            values.append(f"{convert_temp(s.value, s.unit, unit):.3f}")
        else:
            raise ValueError("Unidades incompatíveis")
    with CSV_LOCK, path.open("a+", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if f.tell() == 0:
            writer.writerow(HEADER)
        else:
            f.seek(0)
            if next(csv.reader(f), []) != HEADER:
                raise ValueError(f"Cabeçalho incompatível em {path}")
            f.seek(0, 2)
        writer.writerow([when.isoformat(" ", timespec="milliseconds"), *values, unit,
                         *(s.ingredient for s in samples)])


class Recorder:
    """Um agendador e um exportador. Cada arquivo tem no máximo uma tarefa em espera."""

    def __init__(self, manager: Manager, root: Path):
        self.manager = manager
        self.root = root
        self.stop = threading.Event()
        self.condition = threading.Condition()
        self.dirty: dict[Path, str] = {}
        self.pending: OrderedDict[Path, str] = OrderedDict()
        self.errors: dict[Path, str] = {}
        self.last: dict[str, str] = {}
        self.closing = False
        self.scheduler = threading.Thread(target=self.run, name="CSV")
        self.worker = threading.Thread(target=self.export, name="Excel")

    def start(self) -> None:
        self.worker.start()
        self.scheduler.start()

    def close(self) -> None:
        self.stop.set()
        if self.scheduler.ident is not None:
            self.scheduler.join()
        with self.condition:
            self.enqueue()
            self.closing = True
            self.condition.notify()
        self.worker.join()

    def status(self, key: str) -> tuple[str, str]:
        with self.condition:
            errors = [msg for path, msg in self.errors.items() if path.parent.name == key]
            return self.last.get(key, "—"), " · ".join(errors)

    def sample(self, when: datetime) -> None:
        for snapshot in self.manager.snapshots():
            if all(s.value is None for s in snapshot.channels.values()):
                continue
            key = snapshot.device.id
            path = self.root / key / f"tm947sd_{when:%Y-%m-%d}.csv"
            try:
                append_csv(path, when, snapshot)
            except (OSError, ValueError, csv.Error) as exc:
                logging.exception("Falha de gravação em %s", path)
                with self.condition:
                    self.errors[path] = f"Erro CSV: {exc}"
                continue
            with self.condition:
                self.errors.pop(path, None)
                self.last[key] = when.strftime("%H:%M:%S")
                self.dirty[path] = f"{key} · {snapshot.device.name}"

    def enqueue(self) -> None:
        with self.condition:
            self.pending.update(self.dirty)
            self.dirty.clear()
            self.condition.notify()

    def export(self) -> None:
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.closing)
                if not self.pending:
                    return
                path, label = self.pending.popitem(last=False)
            target = path.with_suffix(".xlsx")
            try:
                export_xlsx(path, label)
            except Exception as exc:
                # Um erro interno do OpenPyXL também deve ficar isolado neste relatório.
                logging.exception("Falha ao exportar %s", path)
                with self.condition:
                    self.errors[target] = ("Feche o Excel para atualizar " + target.name
                                           if isinstance(exc, PermissionError) else f"Erro Excel: {exc}")
                    if path not in self.pending and not self.closing:
                        self.dirty.setdefault(path, label)
            else:
                with self.condition:
                    self.errors.pop(target, None)

    def run(self) -> None:
        cfg = self.manager.config
        now = time.monotonic()
        tick, refresh = now + cfg.log_interval, now + cfg.xlsx_every
        day = datetime.now().date()
        while not self.stop.wait(max(0, min(tick, refresh) - time.monotonic())):
            now = time.monotonic()
            when = datetime.now()
            if day != when.date():
                self.enqueue()
                day = when.date()
            if now >= tick:
                self.sample(when)
                tick += cfg.log_interval
                if tick <= now:
                    tick = now + cfg.log_interval
            if now >= refresh:
                self.enqueue()
                refresh = now + cfg.xlsx_every
