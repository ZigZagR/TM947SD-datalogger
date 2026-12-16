import time
import unittest
from unittest.mock import patch
from threading import Event

from tm947sd.config import Config
from tm947sd.manager import Manager
from tm947sd.simulator import simulate
from tm947sd.protocol import FrameParser


class SimulationTests(unittest.TestCase):
    def test_sixteen_channels(self):
        cfg = Config()
        for i in range(4):
            cfg = cfg.add(str(i), f"SIM{i}")
        manager = Manager(cfg, simulate)
        self.addCleanup(manager.close)
        manager.start()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            data = manager.snapshots()
            if all(d.frames >= 4 for d in data):
                break
            time.sleep(.01)
        self.assertEqual(sum(s.value is not None for d in data for s in d.channels.values()), 16)
        self.assertEqual(len({d.channels[1].value for d in data}), 4)

    def test_faults(self):
        device = Config().add("A", "SIM1").devices[0]
        parser = FrameParser()
        with patch("tm947sd.simulator.time.monotonic", side_effect=[0, 5, 11]):
            with self.assertRaises(OSError):
                for chunk in simulate(device, Event(), faults=True):
                    for ch, r in parser.events(chunk):
                        if ch == 1:
                            self.assertIsNone(r)
