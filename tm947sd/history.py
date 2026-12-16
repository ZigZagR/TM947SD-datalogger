from __future__ import annotations

import csv
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .excel import CSV_LOCK


def histories(root: Path, lots: bool) -> list[Path]:
    files = list(root.glob("tm*/lotes.csv" if lots else "tm*/tm947sd_*.csv"))
    if not lots:
        files.extend(root.glob("tm947sd_*.csv"))
    return sorted(files, key=lambda p: (p.name, p.parent.name), reverse=True)


def page(path: Path, offset: int, search: str):
    with CSV_LOCK, path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header = next(reader, [])
        rows = [row for row in reader if search.casefold() in " ".join(row).casefold()]
    rows.reverse()
    return header, rows[offset:offset+100], len(rows)


class History(tk.Toplevel):
    def __init__(self, parent, root: Path):
        super().__init__(parent)
        self.title("Histórico · TM947SD")
        self.geometry("1040x540")
        self.folder = root
        controls = ttk.Frame(self, padding=10)
        controls.pack(fill="x")
        self.kind = ttk.Combobox(controls, state="readonly", values=["Leituras", "Lotes"], width=12)
        self.kind.current(0)
        self.kind.pack(side="left")
        self.kind.bind("<<ComboboxSelected>>", self.refresh)
        self.file = ttk.Combobox(controls, state="readonly", width=38)
        self.file.pack(side="left", padx=8)
        self.file.bind("<<ComboboxSelected>>", lambda _: self.show())
        self.search = ttk.Entry(controls)
        self.search.pack(side="left", fill="x", expand=True)
        self.search.bind("<Return>", lambda _: self.show())
        ttk.Button(controls, text="Buscar", command=self.show).pack(side="left", padx=5)
        ttk.Button(controls, text="Atualizar", command=self.refresh).pack(side="left")
        nav = ttk.Frame(self, padding=10)
        nav.pack(side="bottom", fill="x")
        self.status = ttk.Label(nav)
        self.status.pack(side="left")
        self.older = ttk.Button(nav, text="Mais antigos", command=lambda: self.show(self.offset+100))
        self.older.pack(side="right")
        self.newer = ttk.Button(nav, text="Mais recentes", command=lambda: self.show(self.offset-100))
        self.newer.pack(side="right")
        self.table = ttk.Treeview(self, show="headings")
        horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.table.xview)
        horizontal.pack(side="bottom", fill="x")
        vertical = ttk.Scrollbar(self, command=self.table.yview)
        vertical.pack(side="right", fill="y")
        self.table.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        self.table.pack(fill="both", expand=True)
        self.refresh()

    def refresh(self, event=None):
        self.files = histories(self.folder, self.kind.current() == 1)
        names = [str(p.relative_to(self.folder)) for p in self.files]
        self.file.configure(values=names)
        if self.file.get() not in names:
            self.file.set(names[0] if names else "")
        self.show()

    def show(self, offset=0):
        self.offset = max(0, offset)
        self.table.delete(*self.table.get_children())
        self.table.configure(columns=())
        self.newer.configure(state="disabled")
        self.older.configure(state="disabled")
        if self.file.current() < 0:
            self.status.configure(text="Nenhum histórico disponível")
            return
        try:
            headers, rows, count = page(self.files[self.file.current()], self.offset, self.search.get())
        except (OSError, csv.Error, UnicodeError) as exc:
            self.status.configure(text=str(exc))
            return
        self.table.configure(columns=list(range(len(headers))))
        for i, title in enumerate(headers):
            self.table.heading(i, text=title)
            self.table.column(i, width=185 if not i else max(84, len(title)*10), stretch=False)
        for row in rows:
            self.table.insert("", "end", values=row)
        self.status.configure(text=f"{count} registros · página {self.offset//100+1}")
        self.newer.configure(state="normal" if self.offset else "disabled")
        self.older.configure(state="normal" if self.offset+100 < count else "disabled")
