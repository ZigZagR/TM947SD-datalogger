from __future__ import annotations

import argparse
import logging
import math
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime
from functools import partial
from logging.handlers import RotatingFileHandler
from pathlib import Path

from serial.tools import list_ports

from .config import Config
from .device import serial_chunks
from .excel import export_xlsx
from .ingredients import DEFAULT_INGREDIENTS_XLSX, create_sample_ingredients_xlsx
from .manager import Manager
from .instance import AlreadyRunning, exclusive
from .models import CHANNELS, DeviceConfig, Reading
from .protocol import FrameParser
from .simulator import DEMO, Simulation, simulate
from .storage import Recorder


def channels(args: argparse.Namespace) -> tuple[int, ...]:
    selected = tuple(int(x) for x in args.sim_channels.split(","))
    if not set(selected).issubset(CHANNELS):
        raise ValueError("Escolha canais de 1 a 4")
    return selected


def setup(args: argparse.Namespace) -> Manager:
    path = Path(args.config)
    excluded = frozenset()
    if args.simulate:
        if args.port or args.devices < 1:
            raise ValueError("Use --simulate sem portas e com ao menos um aparelho")
        cfg = Config()
        for i in range(1, args.devices + 1):
            cfg = cfg.add(f"Simulador {i:02d}", f"SIM{i}")
        cfg = replace(cfg, devices=tuple(replace(d, ingredients=(DEMO.name,) * 4) for d in cfg.devices))
        source = Simulation(channels(args), args.sim_faults)
    else:
        if args.devices != 1 or args.sim_faults:
            raise ValueError("--devices e --sim-faults exigem --simulate")
        cfg = Config.load(path)
        source = partial(serial_chunks, dtr=args.dtr, rts=args.rts)
        if args.port:
            requested = set()
            for port in args.port:
                key = port.strip().casefold()
                if key in requested:
                    raise ValueError(f"Porta repetida: {port}")
                requested.add(key)
                existing = next((d for d in cfg.devices if d.port.casefold() == key), None)
                if existing is None:
                    cfg = cfg.add(f"Termômetro {cfg.next_id:02d}", port)
                elif not existing.enabled:
                    cfg = cfg.edit(replace(existing, enabled=True))
            excluded = frozenset(d.id for d in cfg.devices if d.port.casefold() not in requested)
        if not args.gui and not any(d.enabled for d in cfg.devices):
            raise ValueError("Informe --port COM3, use --simulate ou cadastre aparelhos com --gui")
    overrides = {k: getattr(args, k) for k in ("log_interval", "xlsx_every", "stale")
                 if getattr(args, k) is not None}
    cfg = replace(cfg, **overrides)
    if not args.simulate and (args.port or overrides):
        cfg.save(path)
    return Manager(cfg, source, None if args.simulate else path, excluded)


def console(manager: Manager, recorder: Recorder, stop: threading.Event) -> None:
    while not stop.is_set():
        for view in manager.snapshots():
            values = "  ".join(
                f"T{ch}={s.value:.{s.decimals}f}{s.unit}" if s.value is not None
                else f"T{ch}=" + ("sem sensor" if s.opened else "---")
                for ch, s in view.channels.items())
            d = view.device
            last, error = recorder.status(d.id)
            print(f"{d.id} {d.name} ({d.port}) {values} | quadros {view.frames} "
                  f"descartes {view.dropped} | CSV {last} {view.error} {error}", flush=True)
        stop.wait(1)


def cmd_run(args: argparse.Namespace) -> None:
    if not math.isfinite(args.duration) or args.duration < 0:
        raise ValueError("Duração inválida")
    root = Path(args.outdir)
    if args.simulate:
        root /= "simulacao"
    try:
        with exclusive(root):
            monitor(args, root)
    except AlreadyRunning as exc:
        if not args.gui:
            raise ValueError(str(exc)) from exc
        from tkinter import messagebox
        messagebox.showinfo("TM947SD", str(exc))


def monitor(args: argparse.Namespace, root: Path) -> None:
    manager = setup(args)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[RotatingFileHandler(root / "app.log", maxBytes=2_000_000,
                                                      backupCount=3, encoding="utf-8")])
    recorder = Recorder(manager, root)
    stop = threading.Event()
    timer = threading.Timer(args.duration, stop.set) if args.duration else None
    try:
        manager.start()
        recorder.start()
        if timer:
            timer.start()
        if args.gui:
            from .gui import Dashboard
            Dashboard(manager, recorder, stop, args).run()
        else:
            console(manager, recorder, stop)
    except KeyboardInterrupt:
        pass
    finally:
        if timer:
            timer.cancel()
        recorder.stop.set()
        manager.close()
        if recorder.worker.ident is not None:
            recorder.close()
        logging.shutdown()


def cmd_capture(args) -> None:
    if bool(args.port) == args.simulate or not math.isfinite(args.seconds) or args.seconds <= 0:
        raise ValueError("Use uma porta ou --simulate e uma duração positiva")
    device = DeviceConfig("tm01", "Captura", args.port or "SIM1")
    source = (partial(simulate, channels=channels(args)) if args.simulate
              else partial(serial_chunks, dtr=args.dtr, rts=args.rts))
    outdir = Path(args.outdir) / ("simulacao" if args.simulate else "")
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stop = threading.Event()
    parser = FrameParser()
    raw = bytearray()
    lines: list[str] = []
    readings: list[Reading] = []
    end = time.monotonic() + args.seconds
    print(f"Capturando por {args.seconds:g}s ... (DTR={'on' if args.dtr else 'off'}, RTS={'on' if args.rts else 'off'})")
    for chunk in source(device, stop):
        if chunk:
            raw += chunk
            readings += parser.feed(chunk)
            line = (f"{datetime.now():%H:%M:%S.%f}"[:-3]
                    + f"  {len(chunk):3d} B  {chunk.hex(' ')}  |"
                    + "".join(chr(b) if 32 <= b < 127 else "." for b in chunk) + "|")
            lines.append(line)
            print(line)
        if time.monotonic() >= end:
            break
    stop.set()
    bin_path = outdir / f"capture_{stamp}.bin"
    txt_path = outdir / f"capture_{stamp}.txt"
    bin_path.write_bytes(bytes(raw))
    txt_path.write_text("\n".join(lines), encoding="utf-8")
    per_ch = {c: sum(1 for r in readings if r.channel == c) for c in CHANNELS}
    print(f"\n{len(raw)} bytes, {len(readings)} quadros válidos {per_ch}, "
          f"{parser.dropped} bytes descartados")
    for r in readings[:8]:
        print(f"  T{r.channel} = {r.value:.{r.decimals}f} {r.unit}")
    if not readings:
        print("\nNenhum quadro válido. Confira a porta, DTR, RTS, cabo e alimentação.")
    print(f"\nArquivos: {bin_path}\n       {txt_path}")


def cmd_ports(_args) -> None:
    ports = list_ports.comports()
    if not ports:
        print("Nenhuma porta serial encontrada.")
    for port in ports:
        print(f"{port.device}  {port.description}")


def cmd_export(args) -> None:
    print(export_xlsx(Path(args.csv)))


def cmd_init_ingredients(args) -> None:
    path = Path(args.file)
    if path.exists():
        raise ValueError(f"O arquivo já existe: {path}. Escolha outro com --file.")
    print(create_sample_ingredients_xlsx(path))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Monitor de termômetros TM947SD")
    commands = parser.add_subparsers(dest="cmd", required=True)
    run = commands.add_parser("run", help="Monitorar e gravar leituras")
    cap = commands.add_parser("capture", help="Diagnosticar a saída serial")
    for cmd in (run, cap):
        cmd.add_argument("--port", action="append" if cmd is run else "store",
                         help="Porta serial, por exemplo COM3")
        cmd.add_argument("--simulate", action="store_true")
        cmd.add_argument("--sim-channels", default="1,2,3,4")
        cmd.add_argument("--dtr", action=argparse.BooleanOptionalAction, default=True)
        cmd.add_argument("--rts", action="store_true")
        cmd.add_argument("--outdir", default="logs")
    run.add_argument("--devices", type=int, default=1, help="Quantidade de simuladores")
    run.add_argument("--sim-faults", action="store_true", help="Simular falhas no primeiro aparelho")
    run.add_argument("--config", default="config.json")
    run.add_argument("--ingredients", default=DEFAULT_INGREDIENTS_XLSX)
    for option in ("log-interval", "xlsx-every", "stale"):
        run.add_argument("--" + option, type=float, help="Intervalo em segundos")
    run.add_argument("--gui", action="store_true")
    run.add_argument("--fullscreen", action="store_true")
    run.add_argument("--duration", type=float, default=0)
    run.set_defaults(func=cmd_run)
    cap.add_argument("--seconds", type=float, default=20)
    cap.set_defaults(func=cmd_capture)
    commands.add_parser("ports", help="Listar portas seriais").set_defaults(func=cmd_ports)
    export = commands.add_parser("export", help="Converter CSV em Excel")
    export.add_argument("csv")
    export.set_defaults(func=cmd_export)
    init = commands.add_parser("init-ingredients", help="Criar modelo de ingredientes")
    init.add_argument("--file", default=DEFAULT_INGREDIENTS_XLSX)
    init.set_defaults(func=cmd_init_ingredients)
    return parser


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
    except (OSError, ValueError, ImportError) as exc:
        parser.error(str(exc))
