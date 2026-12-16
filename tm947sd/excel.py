from __future__ import annotations
import csv
import os
import threading
from .ingredients import convert_temp
from datetime import datetime
from pathlib import Path
from .models import CHANNELS

SHEET_SUMMARY = "Summary"

HDR_TIME = "Date/Time"
SHEET_LOG = "Log"

CSV_LOCK = threading.Lock()


def export_xlsx(csv_path: Path, label: str = "") -> Path:
    """Build a formatted .xlsx (table + chart + summary) from a CSV log."""
    from openpyxl import Workbook
    from openpyxl.chart import Reference, ScatterChart, Series
    from openpyxl.chart.marker import Marker
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.datetime import to_excel

    with CSV_LOCK, open(csv_path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError(f"CSV vazio: {csv_path}")

    header = rows[0]
    data = rows[1:]
    has_ing_cols = len(header) >= 10 or any(len(r) >= 10 for r in data)
    label = label or csv_path.parent.name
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
                value = float(cell)
                if len(r) > 5 and r[5] in ("°C", "°F") and unit in ("°C", "°F"):
                    value = convert_temp(value, r[5], unit)
                vals.append(value)
                has_data[c] = True
            else:
                vals.append(None)
        ing_vals = [r[5 + c] if len(r) > 5 + c else "" for c in CHANNELS] if has_ing_cols else []
        ws.append([ts] + vals + ing_vals)
        for col in range(6, 6 + len(ing_vals)):
            ws.cell(len(timestamps) + 1, col).data_type = "s"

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
        chart.title = f"Temperatura · {label}"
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
    sm.append(["Canal", "Amostras", "Mínimo", "Média", "Máximo"])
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
    sm["A7"] = "Aparelho"
    sm["B7"] = label
    sm["B7"].data_type = "s"

    out = csv_path.with_suffix(".xlsx")
    tmp = csv_path.with_name(csv_path.stem + ".tmp.xlsx")
    try:
        wb.save(tmp)
        os.replace(tmp, out)
    finally:
        wb.close()
        tmp.unlink(missing_ok=True)
    return out

