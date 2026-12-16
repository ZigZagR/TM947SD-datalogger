from __future__ import annotations

import argparse
import logging
import threading
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import messagebox, ttk

from serial.tools import list_ports

from .ingredients import (DEFAULT_INGREDIENTS_XLSX, NO_INGREDIENT_LABEL, classify_temp,
                          create_sample_ingredients_xlsx, load_ingredients_xlsx)
from .manager import Manager
from .models import CHANNELS, DeviceConfig, Ingredient, Snap, Snapshot
from .storage import Recorder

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


class Card(tk.Frame):
    def __init__(self, parent, channel: int, selected: str, select, large: bool):
        super().__init__(parent, padx=12, pady=10)
        self.title = label(self, f"T{channel}", 11, bold=True, anchor="w")
        self.title.pack(fill="x")
        self.value = label(self, size=42 if large else 24, bold=True)
        self.value.pack(expand=True)
        self.status = label(self, size=10, bold=True)
        self.status.pack()
        self.details = label(self, wraplength=360) if large else None
        if self.details:
            self.details.pack(pady=4)
        self.combo = ttk.Combobox(self, state="readonly", width=12, font=("Segoe UI", 11))
        self.combo.set(selected or NO_INGREDIENT_LABEL)
        self.combo.pack(fill="x", pady=(8, 0))
        self.combo.bind("<<ComboboxSelected>>", lambda _: select(
            "" if self.combo.get() == NO_INGREDIENT_LABEL else self.combo.get()))
        self.combo.bind("<MouseWheel>", lambda _: "break")
        self.previous = None

    def render(self, s: Snap, ingredient: Ingredient | None):
        current = (s.value, s.decimals, s.unit, s.opened, ingredient)
        if self.previous == current:
            return
        self.previous = current
        style = classify_temp(s.value, s.unit, ingredient)
        self.configure(bg=style.bg)
        self.title.configure(bg=style.bg, fg=style.sub_fg)
        value = "—" if s.value is None else f"{s.value:.{s.decimals}f} {s.unit}".replace(".", ",")
        status = style.label if s.value is not None else ("SEM SENSOR" if s.opened else "SEM DADOS")
        self.value.configure(bg=style.bg, fg=style.fg, text=value)
        self.status.configure(bg=style.bg, fg=style.sub_fg, text=status)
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
        button(head, "Editar", lambda: app.edit(spec)).pack(side="right")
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
            card = Card(grid, ch, device.selected[ch], lambda name, c=ch: device.select(c, name), large)
            card.combo.configure(values=[NO_INGREDIENT_LABEL, *app.catalog])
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
            self.cards[ch].render(sample, self.app.catalog.get(sample.ingredient))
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
        self.panels: dict[str, Panel] = {}
        self.focus = None
        self.root = root = tk.Tk()
        root.title("TM947SD · Monitoramento")
        root.configure(bg=BG)
        root.geometry(f"{min(1320, root.winfo_screenwidth()-40)}x{min(850, root.winfo_screenheight()-90)}")
        root.minsize(600, 400)
        root.attributes("-fullscreen", args.fullscreen)
        root.protocol("WM_DELETE_WINDOW", self.stop.set)
        root.bind("<F11>", self.fullscreen)
        root.bind("<Escape>", lambda _: root.attributes("-fullscreen", False))
        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=16, pady=14)
        label(bar, "TM947SD", 17, bold=True).pack(side="left")
        label(bar, "SIMULAÇÃO" if args.simulate else "MONITORAMENTO", 10, ACCENT, True).pack(side="left", padx=12)
        button(bar, "+ Adicionar", self.edit, True).pack(side="right")
        button(bar, "Tela cheia", self.fullscreen).pack(side="right", padx=6)
        footer = tk.Frame(root, bg=BG)
        footer.pack(side="bottom", fill="x", padx=16, pady=10)
        button(footer, "Recarregar ingredientes", self.reload).pack(side="right")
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

    def fullscreen(self, event=None):
        self.root.attributes("-fullscreen", not self.root.attributes("-fullscreen"))

    def reload(self, initial=False):
        try:
            if initial and self.path == Path(DEFAULT_INGREDIENTS_XLSX) and not self.path.exists():
                create_sample_ingredients_xlsx(self.path)
            catalog = load_ingredients_xlsx(self.path)
        except Exception as exc:
            logging.exception("Falha ao carregar catálogo")
            self.notice.configure(text=f"Catálogo mantido · {exc}", fg="#FFB5A8")
            return
        if self.catalog and not catalog:
            self.notice.configure(text="Planilha vazia · catálogo anterior mantido", fg="#FFB5A8")
            return
        self.catalog = catalog
        self.notice.configure(text=f"{len(catalog)} ingredientes  ·  {self.path.name}", fg=MUTED)
        for device in self.manager.devices.values():
            for ch, name in device.selected.items():
                if name and name not in catalog:
                    device.select(ch, "")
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
        self.canvas.itemconfigure(self.window, width=width)
        n = max(1, min(len(self.panels), width // 540))
        for i in range(max(n, self.columns)):
            self.body.columnconfigure(i, weight=int(i < n), uniform="devices" if i < n else "")
        self.columns = n
        for i, panel in enumerate(self.panels.values()):
            panel.grid(row=i//n, column=i%n, sticky="nsew", padx=6, pady=6)

    def edit(self, spec: DeviceConfig | None = None):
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
                    new = new.edit(replace(device, name=name.get().strip(), port=port.get().strip(),
                                           enabled=enabled.get()))
                self.manager.apply(new)
            except (ValueError, OSError) as exc:
                messagebox.showerror("Cadastro", str(exc), parent=dialog)
                return
            dialog.destroy()
            self.rebuild()

        button(dialog, "Salvar", save, True).pack(side="right", pady=(14, 0))
        if spec:
            button(dialog, "Remover", lambda: save(True)).pack(side="left", pady=(14, 0))

    def tick(self):
        if self.stop.is_set():
            self.root.destroy()
            return
        views = self.manager.snapshots()
        for view in views:
            panel = self.panels.get(view.device.id)
            if panel:
                panel.render(view)
        connected = sum(v.connected for v in views)
        active = sum(s.value is not None for v in views for s in v.channels.values())
        self.overview.configure(text=f"{connected}/{len(views)} conectados   ·   {active} sensores ativos")
        self.root.after(400, self.tick)

    def run(self):
        self.tick()
        self.root.mainloop()
