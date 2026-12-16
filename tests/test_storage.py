import csv
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from tm947sd.config import Config
from tm947sd.excel import export_xlsx
from tm947sd.manager import Manager
from tm947sd.protocol import FrameParser, encode_frame
from tm947sd.storage import HEADER, Recorder
from tests.test_manager import idle


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        manager = Manager(Config.load(Path("config.example.json")), idle)
        self.addCleanup(manager.close)
        manager.start()
        for i, d in enumerate(manager.devices.values(), 1):
            d.select(1, f"Produto {i}")
            d.ingest(FrameParser(), encode_frame(1, i * 20))
        self.log = Recorder(manager, self.root)

    def test_export(self):
        self.log.start()
        for day in (1, 2):
            self.log.sample(datetime(2026, 1, day))
        self.log.close()
        self.assertEqual(len(list(self.root.rglob("*.xlsx"))), 4)
        for i in (1, 2):
            path = self.root / f"tm0{i}" / "tm947sd_2026-01-01.xlsx"
            book = load_workbook(path)
            self.assertEqual(book["Log"]["B2"].value, i * 20)
            self.assertEqual(book["Log"]["F2"].value, f"Produto {i}")
            self.assertIn(f"tm0{i}", book["Summary"]["B7"].value)
            self.assertEqual(len(book["Log"]._charts), 1)
            book.close()

    def test_blocked(self):
        self.log.sample(datetime.now())
        for _ in range(10):
            self.log.enqueue()
            self.log.sample(datetime.now())
        self.assertEqual(len(self.log.pending), 2)
        self.log.closing = True
        with patch("tm947sd.storage.export_xlsx", side_effect=PermissionError), self.assertLogs():
            self.log.export()
        self.assertIn("Excel", self.log.status("tm01")[1])
        self.log.enqueue()
        self.log.export()
        self.assertFalse(self.log.errors)

    def test_legacy(self):
        path = self.root / "old.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([HEADER[:6], ["2026-01-01 12:00:00", 20, "", "", "", "°C"]])
        book = load_workbook(export_xlsx(path))
        self.assertEqual(book["Log"].max_column, 5)
        book.close()
