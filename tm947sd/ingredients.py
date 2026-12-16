from __future__ import annotations
import math
import unicodedata
from pathlib import Path
from .models import Ingredient, BandStyle

DEFAULT_INGREDIENTS_XLSX = "ingredientes.xlsx"
NO_INGREDIENT_LABEL = "-- Sem ingrediente --"


# Paleta com contraste alto para leitura em ambiente fabril
BAND_OFF = BandStyle("DESLIGADO", "DESLIGADO / AMBIENTE", "#E5E7EB", "#1F2937", "#4B5563", "#CBD5E1")
BAND_NONE = BandStyle("SEM_ING", "SELECIONE UM INGREDIENTE", "#F3F4F6", "#111827", "#4B5563", "#CBD5E1")
BAND_UNKNOWN = BandStyle("UNIDADE", "UNIDADE DESCONHECIDA", "#E5E7EB", "#1F2937", "#4B5563", "#CBD5E1")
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

    if unit not in ("°C", "°F"):
        return BAND_UNKNOWN
    v = convert_temp(value, unit, ing.unit)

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
    col_burn = find_col("queimado", "queimando", "queimadomin", "critico", "muitoquentemax", "limitequeima")
    col_unit = find_col("unidade", "unit")
    col_notes = find_col("observacoes", "observacao", "obs", "notas", "detalhes")

    if col_name is None or col_min is None or col_max is None:
        raise ValueError(
            "O Excel precisa ter ao menos as colunas 'Ingrediente', 'Min' e 'Max'."
        )

    def cell(row: tuple, idx: int | None) -> object:
        return row[idx] if idx is not None and idx < len(row) else None

    catalog: dict[str, Ingredient] = {}
    for number, row in enumerate(rows[1:], 2):
        raw_name = cell(row, col_name)
        name = str(raw_name).strip() if raw_name is not None else ""
        if not name:
            continue

        min_v = _to_float(cell(row, col_min))
        max_v = _to_float(cell(row, col_max))
        if min_v is None or max_v is None or not all(map(math.isfinite, (min_v, max_v))):
            raise ValueError(f"Min ou Max inválido na linha {number}")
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
