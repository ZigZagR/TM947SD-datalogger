import tempfile
import unittest
from pathlib import Path

from tm947sd.config import Config
from tm947sd.history import histories, page
from tm947sd.instance import AlreadyRunning, exclusive
from tm947sd.manager import Manager
from tm947sd.models import Ingredient, Snap
from tm947sd.process import Process
from tests.test_manager import idle


ING = Ingredient("Cera", "A", 20, 30, 10, 40, 50)


def sample(value):
    return Snap(value, "°C", 1, 0, "Cera")


class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.p = Process()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_alarm(self):
        p = self.p
        p.update(0, sample(40), ING)
        self.assertFalse(p.sound_due(0))
        p.update(1, sample(41), ING)
        self.assertTrue(p.sound_due(1))
        self.assertFalse(p.sound_due(10))
        self.assertTrue(p.sound_due(11))
        p.muted = True
        p.update(21, sample(43), ING)
        self.assertFalse(p.sound_due(21))
        p.update(22, sample(50), ING)
        self.assertTrue(p.sound_due(22))
        p.update(23, sample(None), ING)
        self.assertFalse(p.alarm)
        p.update(24, sample(51), ING)
        self.assertTrue(p.sound_due(24))
        p.update(25, sample(20), ING)
        self.assertFalse(p.sound_due(25))

    def test_lot(self):
        p = self.p
        folder = self.root / "tm01"
        p.update(0, sample(70), ING)
        p.update(1, sample(25), ING)
        p.record(folder, 1, "Panela", "Início", 1, "ABC")
        p.update(2, sample(26), None)
        p.update(3, sample(None), ING)
        self.assertEqual(p.streak, 0)
        p.update(4, sample(28), ING)
        p.update(5, sample(27), ING)
        self.assertEqual((p.streak, p.ideal, p.peak), (1, 2, 28))
        p.record(folder, 1, "Panela", "Fim", 5)
        self.assertFalse(p.lot)
        path, = histories(self.root, True)
        _, rows, count = page(path, 0, "abc")
        self.assertEqual(count, 2)
        self.assertEqual(rows[0][1:10], ["Fim", "ABC", "tm01", "T1", "Panela", "Cera",
                                        "00:00:04", "00:00:02", "28.0"])

    def test_window(self):
        for n in range(701):
            self.p.update(n, sample(n), ING)
        self.assertLessEqual(len(self.p.points), 301)
        self.assertIn("Aquecendo", self.p.trend())
        self.p.update(701, sample(None), ING)
        self.assertEqual(self.p.trend(), "—")

    def test_restart(self):
        path = self.root / "config.json"
        cfg = Config.load(Path("config.example.json"))
        manager = Manager(cfg, idle, path)
        manager.start()
        try:
            manager.select("tm02", 2, "Cera")
        finally:
            manager.close()
        second = Manager(Config.load(path), idle, path)
        second.start()
        try:
            self.assertEqual(second.devices["tm02"].selected[2], "Cera")
            self.assertFalse(second.devices["tm01"].selected[2])
        finally:
            second.close()

    def test_exclusive(self):
        with exclusive(self.root):
            with self.assertRaises(AlreadyRunning), exclusive(self.root):
                self.fail("Segunda instância permitida")
        with exclusive(self.root):
            pass
