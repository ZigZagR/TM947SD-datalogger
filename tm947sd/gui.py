from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from serial.tools import list_ports

from .ingredients import (DEFAULT_INGREDIENTS_XLSX, NO_INGREDIENT_LABEL, classify_temp,
                          create_sample_ingredients_xlsx, load_ingredients_xlsx)
from .manager import Manager
from .history import History
from .mobile import MobileServer, interfaces
from .process import Process, WINDOW, clock
from .models import CHANNELS, DeviceConfig, Ingredient, Snap, Snapshot
from .storage import Recorder
from .simulator import DEMO, MODES

BG = "#0D1625"
PANEL = "#19283B"
MUTED = "#B0C2D8"
ACCENT = "#63E6CA"
WHITE = "#F4F8FF"


def label(parent, text="", size=10, color=WHITE, bold=False, **kwargs):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color,
                    font=("Segoe UI", size, "bold" if bold else "normal"), **kwargs)


def button(parent, text, command, primary=False):
    return tk.Button(parent, text=text, command=command, relief="flat", cursor="hand2",
                     font=("Segoe UI", 10, "bold"), padx=10, pady=5, bd=0,
                     bg=ACCENT if primary else "#30445E", fg=BG if primary else WHITE,
                     activebackground="#B8F3E7", activeforeground=BG)


def plot(canvas: tk.Canvas, process: Process, color: str):
    canvas.delete("all")
    values = [v for _, v in process.points if v is not None]
    if not values:
        return
    w, h = canvas.winfo_width(), canvas.winfo_height()
    low, high = min(values), max(values)
    if process.ingredient:
        low = min(low, process.ingredient.min_temp)
        high = max(high, process.ingredient.max_temp)
    scale = (h - 8) / max(1, high - low)
    def y(value):
        return h - 4 - (value - low) * scale
    if process.ingredient:
        canvas.create_rectangle(0, y(process.ingredient.max_temp), w, y(process.ingredient.min_temp),
                                fill="#23483F", outline="")
    end = process.points[-1][0]
    span = min(WINDOW, max(30, end - process.points[0][0]))
    line = []
    for stamp, value in process.points:
        if value is None:
            if len(line) >= 4:
                canvas.create_line(*line, fill=color, width=2)
            line = []
        else:
            line.extend([w-5 - (end-stamp)*(w-10)/span, y(value)])
    if len(line) >= 4:
        canvas.create_line(*line, fill=color, width=2)
    if line:
        x, last = line[-2:]
        canvas.create_oval(x-3, last-3, x+3, last+3, fill=color, outline="")
    canvas.create_text(4, 2, anchor="nw", fill=MUTED, text=f"−{int(span)}s", font=("Segoe UI", 8))


class Card(tk.Frame):
    def __init__(self, parent, channel: int, selected: str, select, large: bool, toggle):
        super().__init__(parent, padx=12, pady=10)
        self.title = label(self, f"T{channel}", 11, bold=True, anchor="w", width=1)
        self.title.pack(fill="x")
        self.value = label(self, size=32 if large else 22, bold=True)
        self.value.pack(expand=True)
        self.status = label(self, size=10, bold=True)
        self.status.pack()
        self.graph = tk.Canvas(self, bg=BG, height=56 if large else 38, width=1, highlightthickness=0)
        self.graph.pack(fill="x", pady=3)
        self.stats = label(self, size=9)
        self.stats.pack(fill="x")
        self.details = label(self, wraplength=360) if large else None
        if self.details:
            self.details.pack(pady=4)
        self.combo = ttk.Combobox(self, state="readonly", width=12, font=("Segoe UI", 11))
        self.combo.set(selected or NO_INGREDIENT_LABEL)
        self.combo.pack(fill="x", pady=(8, 0))
        self.combo.bind("<<ComboboxSelected>>", lambda _: select(
            "" if self.combo.get() == NO_INGREDIENT_LABEL else self.combo.get()))
        self.combo.bind("<MouseWheel>", lambda _: "break")
        self.lot_button = button(self, "Iniciar lote", toggle)
        self.lot_button.pack(fill="x", pady=(5, 0))
        self.previous = None

    def render(self, s: Snap, p: Process):
        ingredient = p.ingredient
        peak = "—" if p.peak is None else f"{p.peak:.1f} {p.unit}".replace(".", ",")
        self.stats.configure(text=f"Máx. {peak}   ·   {p.trend()}\nIdeal contínuo  {clock(p.streak)}")
        plot(self.graph, p, "#FF9A83" if p.alarm else ACCENT)
        current = (s.value, s.decimals, s.unit, s.opened, ingredient, p.lot, p.muted)
        if self.previous == current:
            return
        self.previous = current
        self.combo.configure(state="disabled" if p.lot else "readonly")
        self.lot_button.configure(text=f"Finalizar · {p.lot}" if p.lot else "Iniciar lote", width=1,
                                  state="normal" if p.lot or (ingredient and p.points[-1][1] is not None)
                                  else "disabled")
        style = classify_temp(s.value, s.unit, ingredient)
        self.stats.configure(bg=style.bg, fg=style.sub_fg)
        self.configure(bg=style.bg)
        self.title.configure(bg=style.bg, fg=style.sub_fg)
        value = "—" if s.value is None else f"{s.value:.{s.decimals}f} {s.unit}".replace(".", ",")
        status = style.label if s.value is not None else ("SEM SENSOR" if s.opened else "SEM DADOS")
        self.value.configure(bg=style.bg, fg=style.fg, text=value)
        if s.ingredient and ingredient is None and s.value is not None:
            status = "INGREDIENTE AUSENTE"
        self.status.configure(bg=style.bg, fg=style.sub_fg, text=status + (" · MUDO" if p.muted else ""))
        if self.details:
            text = ""
            if ingredient:
                i = ingredient
                ambient = f"Ambiente ≤ {i.ambiente_max:g} · " if i.ambiente_max is not None else ""
                text = (f"{i.kind} · {ambient}Ideal {i.min_temp:g}–{i.max_temp:g} {i.unit}\n"
                        f"Atenção até {i.atencao_max:g} · Queimado ≥ {i.queimado_min:g}\n{i.notes}")
            self.details.configure(bg=style.bg, fg=style.sub_fg, text=text)


class Panel(tk.Frame):
    def __init__(self, app: Dashboard, spec: DeviceConfig, large: bool):
        super().__init__(app.body, bg=PANEL, padx=10, pady=10)
        self.app = app
        self.spec = spec
        head = tk.Frame(self, bg=PANEL)
        head.pack(fill="x")
        button(head, "Editar", lambda: app.edit(next(d for d in app.manager.config.devices
                                                   if d.id == spec.id))).pack(side="right")
        self.cards = {}
        device = app.manager.devices.get(spec.id)
        if device:
            button(head, "Voltar" if app.focus else "Ampliar",
                   lambda: app.rebuild(None if app.focus else spec.id)).pack(side="right", padx=6)
        label(head, spec.name, 14, bold=True, anchor="w", width=1).pack(fill="x", expand=True)
        self.info = label(self, f"{spec.id}  ·  {spec.port}  ·  Desativado", color=MUTED, anchor="w")
        self.info.pack(fill="x", pady=5)
        if not device:
            return
        grid = tk.Frame(self, bg=PANEL)
        grid.pack(fill="both", expand=True)
        for n in (0, 1):
            grid.columnconfigure(n, weight=1, uniform="cols")
            grid.rowconfigure(n, weight=1, uniform="rows")
        for ch in CHANNELS:
            card = Card(grid, ch, device.selected[ch], lambda name, c=ch: app.select(spec.id, c, name),
                        large, lambda c=ch: app.toggle_lot(spec.id, c))
            if spec.names[ch-1]:
                card.title.configure(text=f"T{ch} · {spec.names[ch-1]}")
            card.combo.configure(values=[NO_INGREDIENT_LABEL, *app.catalog])
            if app.simulated:
                controls = app.manager.source
                mode = ttk.Combobox(card, state="readonly", values=MODES, width=14)
                mode.set(controls.get(spec.id, ch)[1])
                mode.pack(before=card.lot_button, fill="x", pady=(5, 0))
                mode.bind("<MouseWheel>", lambda _: "break")
                mode.bind("<<ComboboxSelected>>", lambda event, c=ch:
                          app.scenario(spec.id, c, event.widget.get()))
                card.mode = mode
                if ch not in controls.channels:
                    mode.set("Canal inativo")
                    mode.configure(state="disabled")
            card.grid(row=(ch-1)//2, column=(ch-1)%2, sticky="nsew", padx=3, pady=3)
            self.cards[ch] = card
        self.footer = label(self, color=MUTED, anchor="w", justify="left", wraplength=460)
        self.footer.pack(fill="x", pady=(6, 0))

    def render(self, view: Snapshot):
        state = "Conectado" if view.connected else ("Reconectando" if view.error else "Sem dados")
        self.info.configure(text=f"●  {state}   ·   {view.device.port}   ·   {view.device.id}"
                            f"   ·   Leitura {view.last_frame or '—'}",
                            fg=ACCENT if view.connected else "#FFCB78")
        for ch, sample in view.channels.items():
            self.cards[ch].render(sample, self.app.processes[view.device.id, ch])
        last, error = self.app.recorder.status(view.device.id)
        message = "  ·  ".join(filter(None, (view.error, error)))
        self.footer.configure(text=message or f"CSV {last}   ·   {view.frames} quadros   ·   {view.dropped} bytes descartados",
                              fg="#FFB5A8" if message else MUTED)


class Dashboard:
    def __init__(self, manager: Manager, recorder: Recorder, stop: threading.Event,
                 args: argparse.Namespace):
        self.manager, self.recorder, self.stop = manager, recorder, stop
        self.simulated = args.simulate
        self.path = Path(args.ingredients)
        self.catalog: dict[str, Ingredient] = {}
        if self.simulated:
            self.catalog[DEMO.name] = DEMO
        self.panels: dict[str, Panel] = {}
        self.processes: dict[tuple[str, int], Process] = {}
        self.focus = None
        self.mobile = None
        self.mobile_dialog = None
        self.root = root = tk.Tk()
        icon = Path(__file__).with_name("TM947SD.ico")
        if icon.exists():
            root.iconbitmap(str(icon))
        root.title("TM947SD · Simulador 2.3" if args.simulate else "TM947SD · Monitoramento 2.3")
        root.configure(bg=BG)
        root.geometry(f"{min(1320, root.winfo_screenwidth()-40)}x{min(850, root.winfo_screenheight()-90)}")
        root.minsize(700, 400)
        root.attributes("-fullscreen", args.fullscreen)
        root.protocol("WM_DELETE_WINDOW", self.request_close)
        root.bind("<F11>", self.fullscreen)
        root.bind("<Escape>", lambda _: root.attributes("-fullscreen", False))
        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=16, pady=14)
        label(bar, "TM947SD", 17, bold=True).pack(side="left")
        label(bar, "SIMULAÇÃO" if args.simulate else "MONITORAMENTO", 10, ACCENT, True).pack(side="left", padx=12)
        button(bar, "+ Adicionar", self.edit, True).pack(side="right")
        button(bar, "Tela cheia", self.fullscreen).pack(side="right", padx=6)
        button(bar, "Histórico", lambda: History(root, recorder.root)).pack(side="right")
        self.share = button(bar, "Celular", self.mobile_settings)
        self.share.pack(side="right", padx=6)
        self.alarm_bar = tk.Frame(root, bg="#861F30", padx=10, pady=4)
        self.alarm_text = label(self.alarm_bar, bold=True, anchor="w", justify="left")
        self.mute_button = button(self.alarm_bar, "Silenciar", self.mute)
        self.mute_button.pack(side="right")
        self.alarm_text.pack(side="left", fill="x", expand=True)
        footer = tk.Frame(root, bg=BG)
        footer.pack(side="bottom", fill="x", padx=16, pady=10)
        button(footer, "Recarregar ingredientes", self.reload).pack(side="right")
        if not self.simulated:
            button(footer, "Simulador", self.open_simulator).pack(side="right", padx=6)
        self.overview = label(footer, anchor="w", bold=True)
        self.overview.pack(fill="x")
        self.notice = label(footer, color=MUTED, anchor="w")
        self.notice.pack(fill="x")
        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(root, command=self.canvas.yview)
        scroll.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(fill="both", expand=True, padx=(10, 0))
        self.body = tk.Frame(self.canvas, bg=BG)
        self.window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.layout)
        root.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(-int(e.delta/120), "units"))
        self.columns = 0
        self.reload(initial=True)
        self.rebuild()

    def open_simulator(self):
        cmd = [sys.executable]
        env = os.environ.copy()
        if getattr(sys, "frozen", False):
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            cmd.extend(["--data-dir", str(Path.cwd())])
        else:
            cmd.append(str(Path(__file__).resolve().parent.parent / "tm947sd_logger.py"))
        try:
            subprocess.Popen([*cmd, "run", "--gui", "--simulate", "--devices", "2",
                              "--ingredients", str(self.path), "--outdir", str(self.recorder.root)], env=env)
        except OSError as exc:
            messagebox.showerror("Simulador", str(exc), parent=self.root)

    def scenario(self, key, channel, mode=None):
        process = self.processes.get((key, channel))
        name = self.manager.devices[key].selected[channel]
        ingredient = process.ingredient if process and process.lot else self.catalog.get(name)
        self.manager.source.configure(key, channel, ingredient, mode)

    def mobile_settings(self):
        if self.mobile_dialog and self.mobile_dialog.winfo_exists():
            self.mobile_dialog.lift()
            return
        dialog = self.mobile_dialog = tk.Toplevel(self.root, bg=PANEL, padx=18, pady=16)
        dialog.title("Acesso pelo celular")
        dialog.transient(self.root)
        label(dialog, "Monitor no celular", 15, bold=True).pack(anchor="w")
        label(dialog, "Use a mesma rede Wi-Fi privada do computador. O acesso é somente "
              "para leitura, por HTTP sem criptografia. Quem tiver o link na rede pode ver "
              "as medições até você desativar.", wraplength=375, justify="left").pack(pady=8)
        addresses = sorted(interfaces(), key=lambda ip: not ip.startswith("192.168."))
        address = ttk.Combobox(dialog, values=addresses, state="readonly")
        address.pack(fill="x")
        if addresses:
            address.current(0)
        info = label(dialog, color=ACCENT, wraplength=370, justify="left")
        info.pack(pady=6)
        qr = tk.Label(dialog, bg=PANEL, bd=0)
        qr.pack()
        actions = tk.Frame(dialog, bg=PANEL)
        actions.pack(fill="x", pady=(12, 0))

        def copy():
            if self.mobile:
                self.root.clipboard_clear()
                self.root.clipboard_append(self.mobile.url)
                info.configure(text="Link copiado. Compartilhe apenas com pessoas autorizadas.")

        def draw():
            if not self.mobile:
                self.share.configure(text="Celular", fg=WHITE)
                address.configure(state="readonly")
                qr.configure(image="")
                qr.image = None
                info.configure(text="Selecione o IP da rede e ative para gerar o QR Code."
                               if addresses else "Nenhuma rede privada encontrada. Conecte e reabra esta janela.")
                toggle.configure(text="Ativar", state="normal" if addresses else "disabled")
                copy_button.configure(state="disabled")
                return
            import qrcode
            self.share.configure(text="Celular •", fg=ACCENT)
            address.set(self.mobile.server_address[0])
            address.configure(state="disabled")
            toggle.configure(text="Desativar")
            copy_button.configure(state="normal")
            code = qrcode.QRCode(border=4)
            code.add_data(self.mobile.url)
            cells = code.get_matrix()
            image = tk.PhotoImage(width=len(cells), height=len(cells))
            image.put(" ".join("{" + " ".join("#000" if bit else "#fff" for bit in row)
                               + "}" for row in cells))
            qr.image = image.zoom(max(1, 260 // len(cells)))
            qr.configure(image=qr.image)
            info.configure(text="Escaneie o QR Code com a câmera. Fechar esta janela mantém o acesso ativo.")

        def switch():
            if self.mobile:
                self.mobile.close()
                self.mobile = None
            else:
                try:
                    import qrcode
                    self.mobile = MobileServer(address.get())
                except (OSError, ImportError, ValueError) as exc:
                    messagebox.showerror("Falha ao ativar acesso", str(exc), parent=dialog)
                    return
            draw()

        toggle = button(actions, "Ativar", switch, True)
        toggle.pack(side="left")
        copy_button = button(actions, "Copiar link", copy)
        copy_button.pack(side="right")
        draw()

    def fullscreen(self, event=None):
        self.root.attributes("-fullscreen", not self.root.attributes("-fullscreen"))

    def select(self, key, channel, name):
        try:
            self.manager.select(key, channel, name)
            self.processes.pop((key, channel), None)
            if self.simulated:
                self.scenario(key, channel)
        except OSError as exc:
            self.rebuild(self.focus)
            messagebox.showerror("Não foi possível salvar", str(exc), parent=self.root)

    def reload(self, initial=False):
        try:
            if self.simulated and initial and not self.path.exists():
                self.notice.configure(text="Cera · demo   ·   Escolha um cenário abaixo do ingrediente")
                return
            if initial and self.path == Path(DEFAULT_INGREDIENTS_XLSX) and not self.path.exists():
                create_sample_ingredients_xlsx(self.path)
            catalog = load_ingredients_xlsx(self.path)
        except Exception as exc:
            logging.exception("Falha ao carregar catálogo")
            self.notice.configure(text=f"Catálogo mantido · {exc}", fg="#FFB5A8")
            return
        if self.simulated:
            catalog = {DEMO.name: DEMO, **{k: v for k, v in catalog.items() if k != DEMO.name}}
        if self.catalog and not catalog:
            self.notice.configure(text="Planilha vazia · catálogo anterior mantido", fg="#FFB5A8")
            return
        self.catalog = catalog
        if self.simulated:
            for key in self.manager.devices:
                for channel in CHANNELS:
                    self.scenario(key, channel)
        notice = ("Escolha um cenário abaixo de cada ingrediente" if self.simulated
                  else f"{len(catalog)} ingredientes  ·  {self.path.name}")
        self.notice.configure(text=notice, fg=MUTED)
        missing = {name for spec in self.manager.config.devices for name in spec.ingredients
                   if name and name not in catalog}
        if missing:
            self.notice.configure(text="Sem faixas para " + ", ".join(sorted(missing)), fg="#FFB5A8")
        if not initial:
            self.rebuild(self.focus)

    def rebuild(self, focus=None):
        self.focus = focus
        for child in self.body.winfo_children():
            child.destroy()
        self.panels.clear()
        visible = [d for d in self.manager.config.devices
                   if d.id not in self.manager.excluded and (not focus or d.id == focus)]
        for spec in visible:
            self.panels[spec.id] = Panel(self, spec, len(visible) == 1)
        if not visible:
            label(self.body, "Adicione um termômetro para começar.", 14, MUTED).grid(pady=60)
        self.layout()
        self.canvas.yview_moveto(0)

    def layout(self, event=None):
        width = max(1, self.canvas.winfo_width())
        self.alarm_text.configure(wraplength=max(300, width-185))
        self.canvas.itemconfigure(self.window, width=width)
        n = max(1, min(len(self.panels), width // 540))
        for i in range(max(n, self.columns)):
            self.body.columnconfigure(i, weight=int(i < n), uniform="devices" if i < n else "")
        self.columns = n
        for i, panel in enumerate(self.panels.values()):
            panel.grid(row=i//n, column=i%n, sticky="nsew", padx=6, pady=6)

    def edit(self, spec: DeviceConfig | None = None):
        if spec and any(k == spec.id and p.lot for (k, _), p in self.processes.items()):
            messagebox.showinfo("Lote em andamento", "Finalize os lotes deste aparelho antes de editá-lo.")
            return
        cfg = self.manager.config
        dialog = tk.Toplevel(self.root, bg=PANEL, padx=20, pady=18)
        dialog.title("Editar termômetro" if spec else "Adicionar termômetro")
        dialog.transient(self.root)
        dialog.grab_set()
        number = cfg.next_id
        name = tk.StringVar(value=spec.name if spec else f"Termômetro {number:02d}")
        port = tk.StringVar(value=spec.port if spec else (f"SIM{number}" if self.simulated else ""))
        enabled = tk.BooleanVar(value=spec.enabled if spec else True)
        label(dialog, "Nome do aparelho").pack(anchor="w")
        ttk.Entry(dialog, textvariable=name, width=38).pack(fill="x", pady=(4, 12))
        label(dialog, "Porta serial").pack(anchor="w")
        ports = [port.get()] if self.simulated else [p.device for p in list_ports.comports()]
        ttk.Combobox(dialog, values=ports, textvariable=port,
                     state="disabled" if self.simulated else "normal").pack(fill="x", pady=5)
        label(dialog, "Nomes dos canais (opcional)").pack(anchor="w", pady=(8, 3))
        names = []
        for ch in CHANNELS:
            row = tk.Frame(dialog, bg=PANEL)
            row.pack(fill="x", pady=2)
            label(row, f"T{ch}").pack(side="left", padx=(0, 8))
            field = tk.StringVar(value=spec.names[ch-1] if spec else "")
            names.append(field)
            ttk.Entry(row, textvariable=field).pack(fill="x")
        tk.Checkbutton(dialog, text="Ativo", variable=enabled, bg=PANEL, fg=WHITE,
                       selectcolor=BG, activebackground=PANEL, activeforeground=WHITE).pack(anchor="w")

        def save(remove=False):
            try:
                if remove:
                    if not messagebox.askyesno("Remover", "Remover o cadastro e manter os registros?", parent=dialog):
                        return
                    new = cfg.remove(spec.id)
                else:
                    new = cfg if spec else cfg.add(name.get(), port.get())
                    device = spec or new.devices[-1]
                    if self.simulated and spec is None:
                        device = replace(device, ingredients=(DEMO.name,) * 4)
                    new = new.edit(replace(device, name=name.get().strip(), port=port.get().strip(),
                                           enabled=enabled.get(), names=tuple(n.get().strip() for n in names)))
                self.manager.apply(new)
                if spec and (remove or not enabled.get() or spec.port != port.get().strip()):
                    for ch in CHANNELS:
                        self.processes.pop((spec.id, ch), None)
            except (ValueError, OSError) as exc:
                messagebox.showerror("Cadastro", str(exc), parent=dialog)
                return
            dialog.destroy()
            self.rebuild()

        button(dialog, "Salvar", save, True).pack(side="right", pady=(14, 0))
        if spec:
            button(dialog, "Remover", lambda: save(True)).pack(side="left", pady=(14, 0))

    def mute(self):
        for p in self.processes.values():
            if p.alarm:
                p.muted = True

    def toggle_lot(self, key, ch, interrupted=False):
        device = self.manager.devices[key].config
        p = self.processes.get((key, ch))
        if p is None:
            return
        lot = ""
        event = "Interrompido" if interrupted else "Fim"
        if not p.lot:
            lot = simpledialog.askstring("Iniciar lote", f"{device.name} · T{ch} · Nome ou código do lote",
                                         parent=self.root)
            if not lot:
                return
            event = "Início"
        elif not interrupted and not messagebox.askyesno("Finalizar lote", f"Finalizar {p.lot}?", parent=self.root):
            return
        try:
            p.record(self.recorder.root / key, ch, device.names[ch-1], event,
                     time.monotonic(), lot.strip())
        except (OSError, ValueError) as exc:
            logging.exception("Falha no registro do lote")
            if not interrupted:
                messagebox.showerror("Registro de lote", str(exc), parent=self.root)
                return
            raise
        if self.simulated:
            self.scenario(key, ch)
        if key in self.panels:
            self.panels[key].cards[ch].combo.configure(state="disabled" if p.lot else "readonly")

    def request_close(self):
        if any(p.lot for p in self.processes.values()) and not messagebox.askyesno(
                "Lotes ativos", "Fechar e registrar os lotes ativos como interrompidos?", parent=self.root):
            return
        self.stop.set()

    def tick(self):
        if self.stop.is_set():
            for (key, ch), p in self.processes.items():
                if p.lot:
                    try:
                        self.toggle_lot(key, ch, interrupted=True)
                    except (OSError, ValueError) as exc:
                        if not messagebox.askyesno("Falha ao gravar", f"{exc}\nSair sem gravar o fim do lote?"):
                            self.stop.clear()
                            self.root.after(400, self.tick)
                            return
            self.root.destroy()
            return
        views = self.manager.snapshots()
        now = time.monotonic()
        alarms = []
        ring = False
        for view in views:
            for ch, sample in view.channels.items():
                key = view.device.id, ch
                if key not in self.processes:
                    self.processes[key] = Process()
                process = self.processes[key]
                process.update(now, sample, self.catalog.get(sample.ingredient))
                if process.alarm:
                    alarms.append(f"{view.device.name} T{ch} · {process.code.replace('_', ' ')}")
                    ring |= process.sound_due(now)
            panel = self.panels.get(view.device.id)
            if panel:
                panel.render(view)
        if self.mobile:
            self.mobile.publish(views, self.processes, self.simulated)
        if ring:
            self.root.bell()
        if alarms:
            audible = any(p.alarm and not p.muted for p in self.processes.values())
            self.mute_button.configure(text="Silenciar" if audible else "Silenciado",
                                       state="normal" if audible else "disabled")
            self.alarm_text.configure(text="     |     ".join(alarms))
            if not self.alarm_bar.winfo_manager():
                self.alarm_bar.pack(fill="x", before=self.canvas, padx=16, pady=(0, 6))
        else:
            self.alarm_bar.pack_forget()
        connected = sum(v.connected for v in views)
        active = sum(s.value is not None for v in views for s in v.channels.values())
        self.overview.configure(text=f"{connected}/{len(views)} conectados   ·   {active} sensores ativos")
        self.root.after(400, self.tick)

    def run(self):
        try:
            self.tick()
            self.root.mainloop()
        finally:
            if self.mobile:
                self.mobile.close()
                self.mobile = None
