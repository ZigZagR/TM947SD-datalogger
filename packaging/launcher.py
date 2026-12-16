"""Entrada do executável Windows, também usada pelo instalador."""
import os
import sys
from pathlib import Path
from tkinter import messagebox

from tm947sd.cli import main


def data_folder() -> Path:
    project = Path.home() / "Termometro"
    if (project / "tm947sd_logger.py").exists():
        return project
    return Path(os.environ["LOCALAPPDATA"]) / "TM947SD" / "Dados"


if __name__ == "__main__":
    try:
        home = data_folder()
        if len(sys.argv) > 1 and sys.argv[1] == "--data-dir":
            home = Path(sys.argv[2]).resolve()
            del sys.argv[1:3]
        home.mkdir(parents=True, exist_ok=True)
        os.chdir(home)
        if len(sys.argv) == 1:
            sys.argv.extend(["run", "--gui"])
        main()
    except (Exception, SystemExit) as exc:
        if isinstance(exc, SystemExit) and not exc.code:
            raise
        messagebox.showerror("TM947SD · Falha ao iniciar", f"{exc}\nConfira a pasta de dados e o arquivo config.json.")
        raise SystemExit(1)
