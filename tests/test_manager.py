import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from tm947sd.config import Config
from tm947sd.manager import Manager
from tm947sd.protocol import FrameParser, encode_frame
from tests.test_protocol import OPEN


def idle(device, stop):
    stop.wait()
    yield b""


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.config = Config().add("A", "COM3").add("B", "COM4")
        self.manager = Manager(self.config, idle)
        self.addCleanup(self.manager.close)
        self.manager.start()

    def test_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            self.config.save(path)
            self.assertEqual(Config.load(path), self.config)
            with self.assertRaises(ValueError):
                self.config.add("C", "com3")
            self.assertEqual(self.config.remove("tm02").add("C", "COM5").devices[-1].id, "tm03")
            with self.assertRaises(ValueError):
                replace(self.config, stale=float("nan"))

    def test_isolation(self):
        a, b = self.manager.devices.values()
        a.ingest(FrameParser(), encode_frame(2, 50))
        b.ingest(FrameParser(), encode_frame(2, 90))
        a.select(2, "Cera")
        a.ingest(FrameParser(), OPEN)
        first, second = self.manager.snapshots()
        self.assertTrue(first.channels[2].opened)
        self.assertIsNone(first.channels[2].value)
        self.assertEqual(second.channels[2].value, 90)
        self.assertEqual(second.channels[2].ingredient, "")
        self.assertIsNone(b.snapshot(time.monotonic() + 11, 10).channels[2].value)
        b.disconnect()
        self.assertIsNone(self.manager.snapshots()[1].channels[2].value)

    def test_switch(self):
        a, b = self.manager.devices.values()
        changed = replace(a.config, name="Nova", port="COM8")
        self.manager.apply(self.config.edit(changed))
        self.assertFalse(a.thread.is_alive())
        self.assertIs(self.manager.devices["tm02"], b)
        self.assertEqual(self.manager.devices["tm01"].config, changed)
        self.manager.apply(self.config.edit(replace(changed, enabled=False)))
        self.assertEqual(list(self.manager.devices), ["tm02"])
