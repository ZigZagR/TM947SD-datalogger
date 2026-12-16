"""Ensaio contínuo com quatro aparelhos, sem usar portas ou arquivos de produção."""
from __future__ import annotations

import argparse
import csv
import logging
import time
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from tm947sd.cli import build_parser, setup
from tm947sd.storage import Recorder


def run(seconds: int) -> None:
    folder = Path("logs/simulacao/estabilidade") / datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    logging.basicConfig(filename=folder / "status.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    args = build_parser().parse_args(["run", "--simulate", "--devices", "4"])
    manager = setup(args)
    recorder = Recorder(manager, folder)
    manager.start()
    recorder.start()
    start = time.monotonic()
    high = 0
    report = 0
    try:
        while time.monotonic() - start < seconds:
            time.sleep(1)
            elapsed = time.monotonic() - start
            views = manager.snapshots()
            live = sum(s.value is not None for v in views for s in v.channels.values())
            with recorder.condition:
                pending = len(recorder.pending)
                high = max(high, pending)
                if pending > 8 or recorder.errors or live != 16:
                    raise RuntimeError(f"Fila={pending}, canais={live}, erros={recorder.errors}")
            if not recorder.worker.is_alive() or not recorder.scheduler.is_alive():
                raise RuntimeError("Gravação interrompida")
            if elapsed >= report:
                logging.info("%.0fs, %d canais, fila %d, pico %d", elapsed, live, pending, high)
                report = elapsed + 60
    finally:
        recorder.close()
        manager.close()

    counts = []
    for i in range(1, 5):
        count = 0
        for path in (folder / f"tm{i:02d}").glob("*.csv"):
            with path.open(encoding="utf-8", newline="") as f:
                rows = list(csv.reader(f))[1:]
            book = load_workbook(path.with_suffix(".xlsx"), read_only=True)
            try:
                if book["Log"].max_row != len(rows) + 1 or any(not all(r[1:5]) for r in rows):
                    raise RuntimeError(f"Histórico incompleto: {path}")
            finally:
                book.close()
            count += len(rows)
        counts.append(count)
    if min(counts) < seconds // 10 - 1 or len(set(counts)) != 1 or recorder.errors:
        raise RuntimeError(f"Registros por aparelho: {counts}, erros: {recorder.errors}")
    logging.info("APROVADO · %s registros · fila máxima observada %d", counts, high)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=28800)
    try:
        run(parser.parse_args().seconds)
    except Exception:
        logging.exception("REPROVADO")
        raise
