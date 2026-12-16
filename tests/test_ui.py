import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path

from tm947sd.cli import build_parser, setup
from tm947sd.gui import Dashboard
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
        dashboard.tick()
        dashboard.root.update()
        self.assertEqual(len(dashboard.panels), 2)
        card = dashboard.panels["tm01"].cards[1]
        card.combo.current(1)
        card.combo.event_generate("<<ComboboxSelected>>")
        dashboard.root.update()
        self.assertTrue(manager.devices["tm01"].selected[1])
        self.assertFalse(manager.devices["tm02"].selected[1])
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
