import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from tm947sd.cli import build_parser, setup
from tm947sd.gui import Dashboard
from tm947sd.history import History
from tm947sd.models import Ingredient
from tm947sd.ingredients import create_sample_ingredients_xlsx
from tm947sd.storage import Recorder


class DashboardTests(unittest.TestCase):
    def test_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ingredients = create_sample_ingredients_xlsx(root / "test.xlsx")
            args = build_parser().parse_args(["run", "--simulate", "--devices", "2",
                                              "--ingredients", str(ingredients)])
            manager = setup(args)
            manager.start()
            try:
                self.check_dashboard(manager, root, args)
            finally:
                manager.close()

    def check_dashboard(self, manager, root, args):
        try:
            dashboard = Dashboard(manager, Recorder(manager, root), threading.Event(), args)
        except tk.TclError as exc:
            if "display" in str(exc):
                self.skipTest(str(exc))
            raise
        self.addCleanup(dashboard.root.destroy)
        dashboard.root.withdraw()
        with patch("tm947sd.gui.subprocess.Popen") as spawn:
            dashboard.open_simulator()
            command = spawn.call_args.args[0]
            self.assertIn("--simulate", command)
            self.assertEqual(command[command.index("--devices")+1], "2")
            self.assertNotIn("--port", command)
        dashboard.tick()
        dashboard.root.update()
        self.assertEqual(len(dashboard.panels), 2)
        card = dashboard.panels["tm01"].cards[1]
        card.combo.current(2)
        card.combo.event_generate("<<ComboboxSelected>>")
        dashboard.root.update()
        self.assertTrue(manager.devices["tm01"].selected[1])
        self.assertEqual(manager.devices["tm02"].selected[1], "Cera · demo")
        card.mode.set("Atenção")
        card.mode.event_generate("<<ComboboxSelected>>")
        self.assertEqual(manager.source.get("tm01", 1)[1], "Atenção")
        self.assertEqual(manager.source.get("tm02", 1)[1], "Ciclo")
        dashboard.rebuild("tm01")
        self.assertEqual(len(dashboard.panels), 1)
        self.assertEqual(len(dashboard.panels["tm01"].cards), 4)
        catalog = dashboard.catalog
        dashboard.path = root / "ausente.xlsx"
        with self.assertLogs():
            dashboard.reload()
        self.assertIs(dashboard.catalog, catalog)
        dashboard.rebuild()
        dashboard.edit()
        dialog = next(w for w in dashboard.root.winfo_children() if isinstance(w, tk.Toplevel))
        save = next(w for w in dialog.winfo_children() if isinstance(w, tk.Button) and w["text"] == "Salvar")
        save.invoke()
        self.assertEqual(len(dashboard.panels), 3)
        dashboard.catalog["Teste"] = Ingredient("Teste", "A", 0, 1, -1, 2, 3)
        dashboard.select("tm01", 1, "Teste")
        with patch.object(dashboard.root, "bell") as sound:
            dashboard.tick()
            sound.assert_called_once()
            dashboard.mute()
            dashboard.tick()
            sound.assert_called_once()
        with patch("tm947sd.gui.simpledialog.askstring", return_value="L-01"):
            dashboard.toggle_lot("tm01", 1)
        dashboard.rebuild("tm02")
        dashboard.toggle_lot("tm01", 1, interrupted=True)
        history = History(dashboard.root, root)
        history.kind.current(1)
        history.refresh()
        self.assertEqual(len(history.table.get_children()), 2)
        history.destroy()
