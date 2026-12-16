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

# ------------------------------------------------------------------ settings
BAUD = 9600
FRAME_LEN = 16
CHANNELS = (1, 2, 3, 4)
UNIT_MAP = {"01": "°C", "02": "°F"}  
HDR_TIME = "Date/Time"
SHEET_LOG = "Log"
SHEET_SUMMARY = "Summary"
DEFAULT_INGREDIENTS_XLSX = "ingredientes.xlsx"
NO_INGREDIENT_LABEL = "-- Sem ingrediente --"


# --------------------------------------------------- ingredientes & faixas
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


# Paleta com contraste alto para leitura em ambiente fabril
BAND_OFF = BandStyle("DESLIGADO", "DESLIGADO / AMBIENTE", "#E5E7EB", "#1F2937", "#4B5563", "#CBD5E1")
BAND_NONE = BandStyle("SEM_ING", "SELECIONE UM INGREDIENTE", "#F3F4F6", "#111827", "#4B5563", "#CBD5E1")
BAND_COLD = BandStyle("FRIO", "FRIO", "#1D4ED8", "#FFFFFF", "#DBEAFE", "#1E40AF")
BAND_OK = BandStyle("OK", "OK", "#15803D", "#FFFFFF", "#DCFCE7", "#166534")
BAND_WARN = BandStyle("ATENCAO", "ATENÇÃO P/ QUENTE", "#FACC15", "#111827", "#422006", "#CA8A04")
BAND_HOT = BandStyle("MUITO_QUENTE", "MUITO QUENTE", "#DC2626", "#FFFFFF", "#FEE2E2", "#991B1B")
BAND_BURNT = BandStyle("QUEIMADO", "QUEIMADO", "#09090B", "#FFFFFF", "#FCA5A5", "#EF4444")


def _norm_key(text: object) -> str:
    raw = str(text or "").strip().lower()
    raw = unicodedata.normalize("NFKD", raw)
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return "".join(ch for ch in raw if ch.isalnum())


def _to_float(val: object) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return None if math.isnan(val) else float(val)
    s = str(val).strip().replace("°C", "").replace("°F", "").replace(",", ".")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _norm_unit(val: object) -> str:
    s = str(val or "").strip().upper()
    if "F" in s:
        return "°F"
    return "°C"


def convert_temp(value: float, from_unit: str, to_unit: str) -> float:
    fu, tu = _norm_unit(from_unit), _norm_unit(to_unit)
    if fu == tu:
        return value
    if fu == "°F" and tu == "°C":
        return (value - 32.0) * 5.0 / 9.0
    if fu == "°C" and tu == "°F":
        return value * 9.0 / 5.0 + 32.0
    return value


def classify_temp(value: float | None, unit: str, ing: Ingredient | None) -> BandStyle:
    if value is None:
        return BAND_OFF
    if ing is None:
        return BAND_NONE

    v = convert_temp(value, unit, ing.unit) if unit in ("°C", "°F") else value

    if ing.ambiente_max is not None and ing.ambiente_max < ing.min_temp and v <= ing.ambiente_max:
        return BAND_OFF
    if v < ing.min_temp:
        return BAND_COLD
    if v <= ing.max_temp:
        return BAND_OK
    if v <= ing.atencao_max:
        return BAND_WARN
    if v < ing.queimado_min:
        return BAND_HOT
    return BAND_BURNT


def load_ingredients_xlsx(path: Path) -> dict[str, Ingredient]:
    """Lê a lista de ingredientes e suas faixas de um arquivo .xlsx."""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb["Ingredientes"] if "Ingredientes" in wb.sheetnames else wb.active
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    if not rows:
        return {}

    header = [_norm_key(c) for c in rows[0]]

    def find_col(*aliases: str) -> int | None:
        for alias in aliases:
            if alias in header:
                return header.index(alias)
        return None

    col_name = find_col("ingrediente", "nome", "produto", "material")
    col_kind = find_col("tipo", "categoria", "classe", "grupo")
    col_amb = find_col("ambientemax", "desligadomax", "ambiente", "desligado", "tempambiente")
    col_min = find_col("min", "minimo", "tmin", "tempmin")
    col_max = find_col("max", "maximo", "tmax", "tempmax")
    col_warn = find_col("atencao", "atencaomax", "alerta", "alertamax", "quente")
    col_burn = find_col("queimado", "queimadomin", "critico", "muitoquentemax", "limitequeima")
    col_unit = find_col("unidade", "unit")
    col_notes = find_col("observacoes", "observacao", "obs", "notas", "detalhes")

    if col_name is None or col_min is None or col_max is None:
        raise ValueError(
            "O Excel precisa ter ao menos as colunas 'Ingrediente', 'Min' e 'Max'."
        )

    def cell(row: tuple, idx: int | None) -> object:
        return row[idx] if idx is not None and idx < len(row) else None

    catalog: dict[str, Ingredient] = {}
    for row in rows[1:]:
        raw_name = cell(row, col_name)
        name = str(raw_name).strip() if raw_name is not None else ""
        if not name:
            continue

        min_v = _to_float(cell(row, col_min))
        max_v = _to_float(cell(row, col_max))
        if min_v is None or max_v is None:
            continue
        if max_v < min_v:
            min_v, max_v = max_v, min_v

        span = max(max_v - min_v, 10.0)
        amb_v = _to_float(cell(row, col_amb))
        warn_v = _to_float(cell(row, col_warn))
        burn_v = _to_float(cell(row, col_burn))

        if warn_v is None or warn_v <= max_v:
            warn_v = round(max_v + span * 0.5, 1)
        if burn_v is None or burn_v <= warn_v:
            burn_v = round(warn_v + span * 0.5, 1)

        kind = str(cell(row, col_kind) or "Geral").strip() or "Geral"
        unit = _norm_unit(cell(row, col_unit))
        notes = str(cell(row, col_notes) or "").strip()

        key = name
        if key in catalog:
            key = f"{name} ({kind})"

        catalog[key] = Ingredient(
            name=key,
            kind=kind,
            min_temp=min_v,
            max_temp=max_v,
            ambiente_max=amb_v,
            atencao_max=warn_v,
            queimado_min=burn_v,
            unit=unit,
            notes=notes,
        )
    return catalog


def create_sample_ingredients_xlsx(path: Path) -> Path:
    """Cria uma planilha modelo com exemplos de diferentes tipos de ingredientes."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Ingredientes"

    headers = [
        "Ingrediente",
        "Tipo",
        "Ambiente_Max",
        "Min",
        "Max",
        "Atencao",
        "Queimado",
        "Unidade",
        "Observacoes",
    ]
    ws.append(headers)

    samples = [
        ("Cera de Carnaúba", "Cera / Lipídio", 35, 82, 88, 95, 105, "°C", "Fusão controlada; evitar escurecimento"),
        ("Óleo Vegetal Refinado", "Óleo", 35, 60, 75, 85, 100, "°C", "Aquecimento brando antes da mistura"),
        ("Emulsão Cosmética Base", "Emulsão", 30, 68, 74, 80, 88, "°C", "Fase aquosa/oleosa sensível"),
        ("Manteiga de Karité", "Manteiga", 30, 42, 50, 58, 68, "°C", "Não ultrapassar 60°C para manter textura"),
        ("Resina Termoplástica A", "Resina / Polímero", 40, 165, 185, 198, 215, "°C", "Extrusão / mistura quente"),
        ("Argila Secagem Estufa", "Mineral / Argila", 35, 105, 125, 145, 170, "°C", "Remoção de umidade sem calcinação"),
        ("Extrato Botânico Sensível", "Extrato / Ativo", None, 18, 28, 35, 45, "°C", "Adicionar a frio; degrada acima de 35°C"),
        ("Chocolate / Cobertura", "Alimento", 22, 30, 32, 36, 45, "°C", "Temperagem precisa"),
    ]
    for row in samples:
        ws.append(list(row))

    head_fill = PatternFill("solid", fgColor="1F3A5F")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    widths = [28, 20, 15, 10, 10, 12, 12, 10, 40]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"

    # Aba auxiliar explicando cores e colunas
    info = wb.create_sheet("Instrucoes")
    info.append(["Cor / Estado", "Regra aplicada pelo programa"])
    rules = [
        ("Branco / Cinza (Desligado)", "Sem sensor, sem ingrediente selecionado, ou temperatura <= Ambiente_Max"),
        ("Azul (Frio)", "Acima de Ambiente_Max e menor que Min"),
        ("Verde (OK)", "Entre Min e Max (inclusive)"),
        ("Amarelo (Atenção p/ quente)", "Acima de Max até Atencao (inclusive)"),
        ("Vermelho (Muito quente)", "Acima de Atencao e menor que Queimado"),
        ("Preto (Queimado)", "Maior ou igual a Queimado"),
    ]
    for r in rules:
        info.append(list(r))
    for cell in info[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
    info.column_dimensions["A"].width = 30
    info.column_dimensions["B"].width = 68

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# ------------------------------------------------------------- frame parsing
@dataclass(frozen=True)
class Reading:
    channel: int
    value: float
    unit: str
    decimals: int


def try_parse_window(w: bytes) -> Reading | None:
    """Parse exactly 16 bytes. Returns None if they do not look like a frame."""
    if len(w) != FRAME_LEN:
        return None
    if w[1:2] != b"4":  # D14
        return None
    if w[2:3] not in (b"1", b"2", b"3", b"4"):  # D13 channel
        return None
    if not w[3:5].isdigit():  # D12, D11 unit code
        return None
    if w[5:6] not in (b"0", b"1"):  # D10 polarity
        return None
    if w[6:7] not in (b"0", b"1", b"2", b"3"):  # D9 decimal places
        return None
    digits = w[7:15]  # D8..D1, most significant digit first
    if not digits.isdigit():
        return None
    decimals = int(w[6:7])
    number = int(digits)
    value = number / (10 ** decimals)
    if w[5:6] == b"1" and number != 0:
        value = -value
    unit_code = w[3:5].decode("ascii")
    return Reading(int(w[2:3]), value, UNIT_MAP.get(unit_code, f"u{unit_code}"), decimals)


def is_open_probe(w: bytes) -> bool:
    """Quadro de canal sem sensor: últimos 4 dígitos vêm como 0x18."""
    return (len(w) == FRAME_LEN and w[1:2] == b"4"
            and w[2:3] in (b"1", b"2", b"3", b"4")
            and w[11:15] == b"\x18\x18\x18\x18")


class FrameParser:
    """Re-synchronising stream parser: feed it whatever chunks the port gives."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.dropped = 0

    def feed(self, data: bytes) -> list[Reading]:
        self.buf += data
        out: list[Reading] = []
        while len(self.buf) >= FRAME_LEN:
            r = try_parse_window(bytes(self.buf[:FRAME_LEN]))
            if r is not None:
                out.append(r)
                del self.buf[:FRAME_LEN]
            elif is_open_probe(bytes(self.buf[:FRAME_LEN])):
                del self.buf[:FRAME_LEN]
            else:
                del self.buf[0]
                self.dropped += 1
        return out


def encode_frame(channel: int, value: float, unit_code: str = "01") -> bytes:
    """Build a frame the way the manual describes it (used by the simulator/tests)."""
    decimals = 1 if abs(value) < 1000 else 0
    digits = f"{round(abs(value) * 10 ** decimals):08d}"
    pol = b"1" if value < 0 else b"0"
    return (b"\x02" + b"4" + str(channel).encode() + unit_code.encode()
            + pol + str(decimals).encode() + digits.encode() + b"\x0d")


# --------------------------------------------------------------- shared state
@dataclass
class Snap:
    value: float | None  # None = no data / stale
    unit: str
    decimals: int
    age: float | None  # seconds since this channel's last frame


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


def export_xlsx(csv_path: Path) -> Path:
    """Build a formatted .xlsx (table + chart + summary) from a CSV log."""
    from openpyxl import Workbook
    from openpyxl.chart import Reference, ScatterChart, Series
    from openpyxl.chart.marker import Marker
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.datetime import to_excel

    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError(f"CSV vazio: {csv_path}")

    header = rows[0]
    data = rows[1:]
    has_ing_cols = len(header) >= 10
    unit = next((r[5] for r in reversed(data) if len(r) > 5 and r[5]), "")
    suffix = f" ({unit})" if unit else ""

    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_LOG

    out_headers = [HDR_TIME] + [f"T{c}{suffix}" for c in CHANNELS]
    if has_ing_cols:
        out_headers += [f"T{c} Ingrediente" for c in CHANNELS]
    ws.append(out_headers)

    has_data = {c: False for c in CHANNELS}
    timestamps: list[datetime] = []
    for r in data:
        try:
            ts = datetime.fromisoformat(r[0])
        except (ValueError, IndexError):
            continue
        timestamps.append(ts)
        vals: list[float | None] = []
        for i, c in enumerate(CHANNELS, start=1):
            cell = r[i] if i < len(r) else ""
            if cell != "":
                vals.append(float(cell))
                has_data[c] = True
            else:
                vals.append(None)
        ing_vals = [r[5 + c] if len(r) > 5 + c else "" for c in CHANNELS] if has_ing_cols else []
        ws.append([ts] + vals + ing_vals)

    n = ws.max_row
    total_cols = len(out_headers)

    head_fill = PatternFill("solid", fgColor="1F3A5F")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in ws.iter_rows(min_row=2, max_row=n):
        row[0].number_format = "dd/mm/yyyy hh:mm:ss"
        for cell in row[1:1 + len(CHANNELS)]:
            cell.number_format = "0.0"

    ws.column_dimensions["A"].width = 21
    for col in range(2, len(CHANNELS) + 2):
        ws.column_dimensions[get_column_letter(col)].width = 14
    if has_ing_cols:
        for col in range(len(CHANNELS) + 2, total_cols + 1):
            ws.column_dimensions[get_column_letter(col)].width = 22
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(total_cols)}{n}"

    if n > 1 and any(has_data.values()):
        chart = ScatterChart()
        chart.scatterStyle = "line"
        chart.title = "Temperature"
        chart.height, chart.width = 12, 26
        chart.y_axis.title = unit or "Temp"
        chart.x_axis.title = "Horário"
        chart.x_axis.number_format = "hh:mm:ss"
        chart.x_axis.tickLblPos = "low"
        chart.x_axis.delete = False
        chart.y_axis.delete = False

        if len(timestamps) >= 2:
            t_min = to_excel(min(timestamps))
            t_max = to_excel(max(timestamps))
            if t_max > t_min:
                chart.x_axis.scaling.min = t_min
                chart.x_axis.scaling.max = t_max

        xvalues = Reference(ws, min_col=1, min_row=2, max_row=n)
        series_colors = {1: "1D4ED8", 2: "DC2626", 3: "15803D", 4: "7C3AED"}
        for c in CHANNELS:
            if has_data[c]:
                values = Reference(ws, min_col=c + 1, min_row=1, max_row=n)
                s = Series(values, xvalues, title_from_data=True)
                s.smooth = False
                s.marker = Marker(symbol="none")
                s.graphicalProperties.line.solidFill = series_colors[c]
                s.graphicalProperties.line.width = 22225  # ~1.75 pt
                chart.series.append(s)

        ws.add_chart(chart, "K2" if has_ing_cols else "H2")

    sm = wb.create_sheet(SHEET_SUMMARY)
    sm.append(["Channel", "Samples", "Min", "Average", "Max"])
    for c in CHANNELS:
        col = get_column_letter(c + 1)
        rng = f"{SHEET_LOG}!{col}2:{col}{max(n, 2)}"
        sm.append([
            f"T{c}{suffix}",
            f"=COUNT({rng})",
            f'=IF(COUNT({rng})=0,"",MIN({rng}))',
            f'=IF(COUNT({rng})=0,"",AVERAGE({rng}))',
            f'=IF(COUNT({rng})=0,"",MAX({rng}))',
        ])
    for cell in sm[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center")
    for row in sm.iter_rows(min_row=2, max_row=1 + len(CHANNELS), min_col=3, max_col=5):
        for cell in row:
            cell.number_format = "0.0"
    for col in "ABCDE":
        sm.column_dimensions[col].width = 14

    out = csv_path.with_suffix(".xlsx")
    tmp = csv_path.with_name(csv_path.stem + ".tmp.xlsx")
    wb.save(tmp)
    try:
        os.replace(tmp, out)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise
    return out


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