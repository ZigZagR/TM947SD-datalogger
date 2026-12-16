#!/usr/bin/env python3
"""
TM-947SD (Lutron) - real-time reader + Excel logger + GUI por ingrediente.

Reads the meter's RS232 stream (3.5 mm jack, 9600 N 8 1, 16-character frames),
shows the 4 channels live in separate cards with ingredient selectors and
temperature-band colors, and logs them to CSV (crash-safe) and formatted Excel.

Install (on the factory PC):
    pip install pyserial openpyxl          (Python 3.9+)

Typical use:
    python tm947sd_logger.py ports                       # list serial ports
    python tm947sd_logger.py init-ingredients            # cria ingredientes.xlsx modelo
    python tm947sd_logger.py capture --port COM3         # FIRST: record raw bytes
    python tm947sd_logger.py run --port COM3 --gui       # cards 2x2 + seletor + log
    python tm947sd_logger.py run --simulate --gui        # teste sem hardware
    python tm947sd_logger.py export logs/tm947sd_2026-12-01.csv   # rebuild .xlsx
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import random
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tm947sd.protocol import BAUD, FrameParser, encode_frame, try_parse_window, is_open_probe
from tm947sd.models import CHANNELS, Reading, Snap, Ingredient, BandStyle
from tm947sd.ingredients import (BAND_OFF, DEFAULT_INGREDIENTS_XLSX, NO_INGREDIENT_LABEL,
    classify_temp, create_sample_ingredients_xlsx, load_ingredients_xlsx)
from tm947sd.excel import export_xlsx


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.latest: dict[int, tuple[Reading, float]] = {}
        self.selected_ingredients: dict[int, str] = {ch: "" for ch in CHANNELS}
        self.frames = 0
        self.dropped = 0
        self.error: str | None = None
        self.note: str | None = None

    def update(self, r: Reading) -> None:
        with self.lock:
            self.latest[r.channel] = (r, time.monotonic())
            self.frames += 1

    def set_ingredient(self, channel: int, name: str) -> None:
        with self.lock:
            self.selected_ingredients[channel] = "" if name == NO_INGREDIENT_LABEL else name

    def get_ingredients(self) -> dict[int, str]:
        with self.lock:
            return dict(self.selected_ingredients)

    def snapshot(self, stale_s: float) -> dict[int, Snap]:
        now = time.monotonic()
        out: dict[int, Snap] = {}
        with self.lock:
            for ch in CHANNELS:
                item = self.latest.get(ch)
                if item is None:
                    out[ch] = Snap(None, "", 1, None)
                else:
                    r, t = item
                    age = now - t
                    out[ch] = Snap(r.value if age <= stale_s else None, r.unit, r.decimals, age)
        return out


# -------------------------------------------------------------------- sources
def serial_chunks(args, stop: threading.Event):
    import serial  # pyserial

    ser = serial.Serial(args.port, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.5)
    try:
        ser.dtr = args.dtr
        ser.rts = args.rts
        while not stop.is_set():
            yield ser.read(max(1, ser.in_waiting))
    finally:
        ser.close()


def sim_chunks(args, stop: threading.Event):
    """Fake meter: oscila temperaturas para testar as faixas de cor na GUI."""
    chans = [int(x) for x in args.sim_channels.split(",") if x.strip()]
    # T1 ambiente->frio, T2 faixa OK cera, T3 atenção/muito quente, T4 queimado/resina
    base = {1: 28.0, 2: 85.0, 3: 94.0, 4: 185.0}
    amp = {1: 18.0, 2: 12.0, 3: 15.0, 4: 35.0}
    rng = random.Random(42)
    t0 = time.monotonic()
    while not stop.is_set():
        t = time.monotonic() - t0
        buf = bytearray()
        for ch in chans:
            val = base.get(ch, 50.0) + amp.get(ch, 10.0) * math.sin(t / 10 + ch) + rng.uniform(-0.1, 0.1)
            buf += encode_frame(ch, val)
        if rng.random() < 0.05:
            buf = bytearray(b"\xff") + buf
        i = 0
        while i < len(buf):
            n = rng.randint(3, 20)
            yield bytes(buf[i:i + n])
            i += n
            time.sleep(0.01)
        yield b""
        stop.wait(0.5)


def chunks(args, stop: threading.Event):
    return sim_chunks(args, stop) if args.simulate else serial_chunks(args, stop)


def reader_thread(state: State, args, stop: threading.Event) -> None:
    parser = FrameParser()
    while not stop.is_set():
        try:
            for chunk in chunks(args, stop):
                for r in parser.feed(chunk):
                    state.update(r)
                state.dropped = parser.dropped
                state.error = None
        except Exception as exc:
            state.error = f"{type(exc).__name__}: {exc}"
            stop.wait(3)


# ------------------------------------------------------------------- logging
def csv_path_for(outdir: Path, when: datetime) -> Path:
    return outdir / f"tm947sd_{when:%Y-%m-%d}.csv"


def append_csv_row(
    path: Path,
    when: datetime,
    snap: dict[int, Snap],
    selected: dict[int, str],
) -> None:
    new = not path.exists()
    unit = next((s.unit for s in snap.values() if s.value is not None), "")
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(
                ["timestamp"]
                + [f"T{c}" for c in CHANNELS]
                + ["unit"]
                + [f"T{c}_ingrediente" for c in CHANNELS]
            )
        row = [when.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]]
        for c in CHANNELS:
            s = snap[c]
            row.append("" if s.value is None else f"{s.value:.{s.decimals}f}")
        row.append(unit)
        for c in CHANNELS:
            row.append(selected.get(c, ""))
        w.writerow(row)

def safe_export(csv_path: Path, state: State) -> None:
    try:
        out = export_xlsx(csv_path)
        state.note = f"Excel updated {datetime.now():%H:%M:%S}: {out}"
    except PermissionError:
        state.note = "Excel file is open in Excel - close it; will retry next cycle"
    except Exception as exc:
        state.note = f"Excel export failed: {type(exc).__name__}: {exc}"


def logger_thread(state: State, args, stop: threading.Event) -> None:
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    active: Path | None = None
    now = time.monotonic()
    next_tick = now + args.log_interval
    next_xlsx = now + args.xlsx_every
    while not stop.wait(0.2):
        now = time.monotonic()
        if now >= next_tick:
            next_tick += args.log_interval
            if next_tick < now:
                next_tick = now + args.log_interval
            when = datetime.now()
            path = csv_path_for(outdir, when)
            snap = state.snapshot(args.stale)
            if any(s.value is not None for s in snap.values()):
                if active is not None and path != active:
                    safe_export(active, state)
                try:
                    append_csv_row(path, when, snap, state.get_ingredients())
                    active = path
                except OSError as exc:
                    state.note = f"CSV write failed: {exc}"
        if now >= next_xlsx:
            next_xlsx = now + args.xlsx_every
            if active is not None:
                safe_export(active, state)
    if active is not None:
        safe_export(active, state)


# ------------------------------------------------------------------- display
def format_screen(state: State, args, label: str) -> list[str]:
    snap = state.snapshot(args.stale)
    lines = [f"TM-947SD  {datetime.now():%Y-%m-%d %H:%M:%S}   source: {label}", ""]
    for ch in CHANNELS:
        s = snap[ch]
        if s.value is not None:
            txt = f"{s.value:>9.{s.decimals}f} {s.unit}"
        elif s.age is None:
            txt = "      ---   (no data yet)"
        else:
            txt = f"      ---   (no data for {s.age:.0f}s)"
        lines.append(f"  T{ch}  {txt}")
    lines += ["", f"frames: {state.frames}   discarded bytes: {state.dropped}"]
    if state.error:
        lines.append(f"PORT ERROR: {state.error} (retrying)")
    elif state.frames == 0:
        lines.append("No valid frames yet - check cable, port and DTR (try the capture command)")
    if state.note:
        lines.append(state.note)
    lines.append(f"CSV every {args.log_interval:g}s -> {args.outdir}   "
                 f"Excel refresh every {args.xlsx_every:g}s   Ctrl+C to stop")
    return lines


def run_console(state: State, args, stop: threading.Event, label: str) -> None:
    tty = sys.stdout.isatty()
    while not stop.wait(0.5 if tty else 1.0):
        if tty:
            os.system("cls" if os.name == "nt" else "clear")
            print("\n".join(format_screen(state, args, label)), flush=True)
        else:
            snap = state.snapshot(args.stale)
            parts = [f"T{c}=" + ("---" if snap[c].value is None
                                 else f"{snap[c].value:.{snap[c].decimals}f}{snap[c].unit}")
                     for c in CHANNELS]
            print(f"{datetime.now():%H:%M:%S}  " + "  ".join(parts), flush=True)


def run_gui(state: State, args, stop: threading.Event, label: str) -> None:
    import tkinter as tk
    from tkinter import ttk

    ing_path = Path(args.ingredients)
    catalog: dict[str, Ingredient] = {}
    ing_status = ""

    def load_catalog(create_if_missing: bool = False) -> None:
        nonlocal catalog, ing_status
        try:
            if not ing_path.exists() and create_if_missing:
                create_sample_ingredients_xlsx(ing_path)
            catalog = load_ingredients_xlsx(ing_path)
            ing_status = f"Ingredientes: {len(catalog)} ({ing_path.name})"
        except Exception as exc:
            catalog = {}
            ing_status = f"Erro ao ler {ing_path.name}: {exc}"

    load_catalog(create_if_missing=(args.ingredients == DEFAULT_INGREDIENTS_XLSX))

    win_bg = "#111827"
    root = tk.Tk()
    root.title("TM-947SD - Monitor de Temperatura por Ingrediente")
    root.configure(bg=win_bg)
    root.geometry("1120x720")
    root.minsize(820, 560)
    root.attributes("-fullscreen", args.fullscreen)

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Ing.TCombobox", font=("Segoe UI", 12), padding=5)

    # Grid principal: 2x2 cards + barra de status inferior
    grid_frame = tk.Frame(root, bg=win_bg)
    grid_frame.pack(fill="both", expand=True, padx=14, pady=(14, 6))
    for r in range(2):
        grid_frame.rowconfigure(r, weight=1, uniform="row")
    for c in range(2):
        grid_frame.columnconfigure(c, weight=1, uniform="col")

    cards: dict[int, dict[str, object]] = {}
    combo_values = [NO_INGREDIENT_LABEL] + list(catalog.keys())

    for idx, ch in enumerate(CHANNELS):
        row, col = divmod(idx, 2)

        outer = tk.Frame(grid_frame, bg=BAND_OFF.border, padx=3, pady=3)
        outer.grid(row=row, column=col, padx=8, pady=8, sticky="nsew")

        card = tk.Frame(outer, bg=BAND_OFF.bg, padx=18, pady=14)
        card.pack(fill="both", expand=True)

        # Topo do card: Canal + Tipo + Estado
        top = tk.Frame(card, bg=BAND_OFF.bg)
        top.pack(fill="x")

        lbl_ch = tk.Label(top, text=f"CANAL T{ch}", font=("Segoe UI", 16, "bold"),
                          bg=BAND_OFF.bg, fg=BAND_OFF.fg)
        lbl_ch.pack(side="left")

        lbl_status = tk.Label(top, text=BAND_OFF.label, font=("Segoe UI", 12, "bold"),
                              bg=BAND_OFF.bg, fg=BAND_OFF.sub_fg)
        lbl_status.pack(side="right")

        lbl_kind = tk.Label(card, text="", font=("Segoe UI", 11),
                            bg=BAND_OFF.bg, fg=BAND_OFF.sub_fg, anchor="w")
        lbl_kind.pack(fill="x", pady=(2, 0))

        # Centro: temperatura gigante
        lbl_temp = tk.Label(card, text="---", font=("Consolas", 56, "bold"),
                            bg=BAND_OFF.bg, fg=BAND_OFF.fg)
        lbl_temp.pack(expand=True, fill="both", pady=(4, 4))

        # Faixas + observação do ingrediente
        lbl_limits = tk.Label(card, text="", font=("Segoe UI", 10),
                              bg=BAND_OFF.bg, fg=BAND_OFF.sub_fg, anchor="w")
        lbl_limits.pack(fill="x")

        lbl_notes = tk.Label(card, text="", font=("Segoe UI", 9, "italic"),
                             bg=BAND_OFF.bg, fg=BAND_OFF.sub_fg, anchor="w")
        lbl_notes.pack(fill="x", pady=(0, 8))

        # Rodapé do card: seletor de ingrediente (independente, sem trava de unicidade)
        sel_bar = tk.Frame(card, bg=BAND_OFF.bg)
        sel_bar.pack(fill="x", side="bottom")

        lbl_sel = tk.Label(sel_bar, text="Ingrediente:", font=("Segoe UI", 10, "bold"),
                           bg=BAND_OFF.bg, fg=BAND_OFF.fg)
        lbl_sel.pack(side="left", padx=(0, 8))

        var = tk.StringVar(value=NO_INGREDIENT_LABEL)
        combo = ttk.Combobox(sel_bar, textvariable=var, values=combo_values,
                             state="readonly", style="Ing.TCombobox")
        combo.pack(side="left", fill="x", expand=True)

        def _on_select(event, channel=ch, v=var, cb=combo) -> None:
            state.set_ingredient(channel, v.get())
            cb.selection_clear()
            root.focus_set()

        combo.bind("<<ComboboxSelected>>", _on_select)

        cards[ch] = {
            "outer": outer,
            "card": card,
            "top": top,
            "sel_bar": sel_bar,
            "lbl_ch": lbl_ch,
            "lbl_status": lbl_status,
            "lbl_kind": lbl_kind,
            "lbl_temp": lbl_temp,
            "lbl_limits": lbl_limits,
            "lbl_notes": lbl_notes,
            "lbl_sel": lbl_sel,
            "var": var,
            "combo": combo,
        }

    # Barra inferior: status + botão recarregar Excel
    footer = tk.Frame(root, bg=win_bg, padx=18, pady=8)
    footer.pack(fill="x", side="bottom")

    status_lbl = tk.Label(footer, text="", font=("Segoe UI", 10),
                          fg="#9CA3AF", bg=win_bg, anchor="w", justify="left")
    status_lbl.pack(side="left", fill="x", expand=True)

    def reload_excel() -> None:
        load_catalog(create_if_missing=False)
        vals = [NO_INGREDIENT_LABEL] + list(catalog.keys())
        for ch in CHANNELS:
            cb: ttk.Combobox = cards[ch]["combo"]  # type: ignore[assignment]
            var: tk.StringVar = cards[ch]["var"]  # type: ignore[assignment]
            cb["values"] = vals
            if var.get() not in vals:
                var.set(NO_INGREDIENT_LABEL)
                state.set_ingredient(ch, "")

    btn_reload = tk.Button(
        footer,
        text="Recarregar Excel",
        command=reload_excel,
        font=("Segoe UI", 10, "bold"),
        bg="#1F2937",
        fg="#F9FAFB",
        activebackground="#374151",
        activeforeground="#FFFFFF",
        relief="flat",
        padx=12,
        pady=4,
        cursor="hand2",
    )
    btn_reload.pack(side="right", padx=(10, 0))

    root.bind("<F11>", lambda e: root.attributes("-fullscreen", not root.attributes("-fullscreen")))
    root.bind("<Escape>", lambda e: root.attributes("-fullscreen", False))
    root.protocol("WM_DELETE_WINDOW", lambda: (stop.set(), root.destroy()))

    def apply_card_style(ch: int, band: BandStyle) -> None:
        c = cards[ch]
        c["outer"].config(bg=band.border)  # type: ignore[union-attr]
        for key in ("card", "top", "sel_bar"):
            c[key].config(bg=band.bg)  # type: ignore[union-attr]
        for key in ("lbl_ch", "lbl_temp", "lbl_sel"):
            c[key].config(bg=band.bg, fg=band.fg)  # type: ignore[union-attr]
        for key in ("lbl_status", "lbl_kind", "lbl_limits", "lbl_notes"):
            c[key].config(bg=band.bg, fg=band.sub_fg)  # type: ignore[union-attr]

    def tick() -> None:
        snap = state.snapshot(args.stale)
        for ch in CHANNELS:
            s = snap[ch]
            c = cards[ch]
            sel_name = c["var"].get()  # type: ignore[union-attr]
            ing = catalog.get(sel_name) if sel_name != NO_INGREDIENT_LABEL else None

            band = classify_temp(s.value, s.unit, ing)
            apply_card_style(ch, band)

            if s.value is None:
                c["lbl_temp"].config(text="---")  # type: ignore[union-attr]
                status_txt = "DESLIGADO / SEM SENSOR" if s.age is None else f"SEM DADOS ({s.age:.0f}s)"
            else:
                c["lbl_temp"].config(text=f"{s.value:.{s.decimals}f} {s.unit}")  # type: ignore[union-attr]
                status_txt = band.label

            c["lbl_status"].config(text=status_txt)  # type: ignore[union-attr]

            if ing is not None:
                c["lbl_kind"].config(text=f"Tipo: {ing.kind}")  # type: ignore[union-attr]
                amb_txt = f"Amb ≤ {ing.ambiente_max:g} | " if ing.ambiente_max is not None else ""
                c["lbl_limits"].config(  # type: ignore[union-attr]
                    text=(
                        f"{amb_txt}Ideal: {ing.min_temp:g}–{ing.max_temp:g}{ing.unit}  |  "
                        f"Atenção: ≤{ing.atencao_max:g}{ing.unit}  |  "
                        f"Queimado: ≥{ing.queimado_min:g}{ing.unit}"
                    )
                )
                c["lbl_notes"].config(text=ing.notes)  # type: ignore[union-attr]
            else:
                c["lbl_kind"].config(text="")  # type: ignore[union-attr]
                c["lbl_limits"].config(text="Selecione um ingrediente abaixo para ativar as faixas de cor")  # type: ignore[union-attr]
                c["lbl_notes"].config(text="")  # type: ignore[union-attr]

        msg = [f"{label}  |  {ing_status}  |  frames: {state.frames}  |  {datetime.now():%Y-%m-%d %H:%M:%S}  (F11 = tela cheia)"]
        if state.error:
            msg.append(f"ERRO PORTA: {state.error}")
        if state.note:
            msg.append(state.note)
        status_lbl.config(text="\n".join(msg))

        if stop.is_set():
            root.destroy()
        else:
            root.after(400, tick)

    tick()
    root.mainloop()


# ------------------------------------------------------------------- commands
def need_source(args) -> None:
    if args.simulate:
        return
    if not args.port:
        sys.exit("Give --port (e.g. COM3), or use --simulate. List ports with: ports")
    try:
        import serial  # noqa: F401
    except ImportError:
        sys.exit("pyserial is missing. Install it with: pip install pyserial")


def cmd_run(args) -> None:
    need_source(args)
    label = "SIMULATOR" if args.simulate else f"{args.port} @ {BAUD} 8N1"
    stop = threading.Event()
    state = State()
    reader = threading.Thread(target=reader_thread, args=(state, args, stop), daemon=True)
    logger = threading.Thread(target=logger_thread, args=(state, args, stop))
    reader.start()
    logger.start()
    if args.duration > 0:
        threading.Timer(args.duration, stop.set).start()
    try:
        (run_gui if args.gui else run_console)(state, args, stop, label)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        logger.join(timeout=30)
    print(state.note or "stopped")


def cmd_capture(args) -> None:
    need_source(args)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stop = threading.Event()
    parser = FrameParser()
    raw = bytearray()
    lines: list[str] = []
    readings: list[Reading] = []
    end = time.monotonic() + args.seconds
    print(f"Capturing {args.seconds:g}s ... (DTR={'on' if args.dtr else 'off'}, RTS={'on' if args.rts else 'off'})")
    for chunk in chunks(args, stop):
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
    print(f"\n{len(raw)} bytes, {len(readings)} valid frames {per_ch}, "
          f"{parser.dropped} bytes discarded")
    for r in readings[:8]:
        print(f"  T{r.channel} = {r.value:.{r.decimals}f} {r.unit}")
    if not readings:
        print("\nNo valid frames. Check: right COM port, DTR on/off (--no-dtr), --rts, cable type,\n"
              "the meter is powered on, and look at the hex dump above.")
    print(f"\nSaved: {bin_path}\n       {txt_path}")


def cmd_ports(_args) -> None:
    try:
        from serial.tools import list_ports
    except ImportError:
        sys.exit("pyserial is missing. Install it with: pip install pyserial")
    found = list(list_ports.comports())
    if not found:
        print("No serial ports found.")
    for p in found:
        print(f"{p.device}\t{p.description}")


def cmd_export(args) -> None:
    print(export_xlsx(Path(args.csv)))


def cmd_init_ingredients(args) -> None:
    out = create_sample_ingredients_xlsx(Path(args.file))
    print(f"Planilha de ingredientes criada: {out}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="TM-947SD reader / logger",
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--port", help="COM3 (Windows) or /dev/ttyUSB0 (Linux)")
        sp.add_argument("--simulate", action="store_true", help="fake meter, no hardware")
        sp.add_argument("--sim-channels", default="1,2,3,4", help="channels the simulator sends")
        sp.add_argument("--dtr", action=argparse.BooleanOptionalAction, default=True,
                        help="assert DTR (default on)")
        sp.add_argument("--rts", action="store_true", help="assert RTS (default off)")
        sp.add_argument("--outdir", default="logs", help="folder for logs/captures (default: logs)")

    run = sub.add_parser("run", help="live display + logging")
    common(run)
    run.add_argument("--ingredients", default=DEFAULT_INGREDIENTS_XLSX,
                     help=f"planilha .xlsx com ingredientes e faixas (padrão: {DEFAULT_INGREDIENTS_XLSX})")
    run.add_argument("--log-interval", type=float, default=10.0,
                     help="seconds between log rows (default 10)")
    run.add_argument("--xlsx-every", type=float, default=60.0, help="seconds between Excel refreshes")
    run.add_argument("--stale", type=float, default=10.0,
                     help="seconds without a frame before a channel shows '---'")
    run.add_argument("--gui", action="store_true", help="janela 2x2 com seletor e cores por faixa")
    run.add_argument("--fullscreen", action="store_true", help="with --gui: start fullscreen (F11 toggles)")
    run.add_argument("--duration", type=float, default=0, help="stop after N seconds (0 = run forever)")
    run.set_defaults(func=cmd_run)

    cap = sub.add_parser("capture", help="record raw bytes to verify the frame format")
    common(cap)
    cap.add_argument("--seconds", type=float, default=20)
    cap.set_defaults(func=cmd_capture)

    ports = sub.add_parser("ports", help="list serial ports")
    ports.set_defaults(func=cmd_ports)

    exp = sub.add_parser("export", help="rebuild the .xlsx from a CSV log")
    exp.add_argument("csv")
    exp.set_defaults(func=cmd_export)

    init_ing = sub.add_parser("init-ingredients", help="cria uma planilha ingredientes.xlsx de exemplo")
    init_ing.add_argument("--file", default=DEFAULT_INGREDIENTS_XLSX,
                          help=f"caminho do arquivo (padrão: {DEFAULT_INGREDIENTS_XLSX})")
    init_ing.set_defaults(func=cmd_init_ingredients)
    return p


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
