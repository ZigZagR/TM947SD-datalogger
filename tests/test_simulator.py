import time
import unittest
from unittest.mock import patch
from threading import Event

from tm947sd.config import Config
from tm947sd.manager import Manager
from tm947sd.simulator import DEMO, MODES, Simulation, simulate, temperature
from tm947sd.ingredients import classify_temp
from tm947sd.protocol import FrameParser


class SimulationTests(unittest.TestCase):
    def test_profiles(self):
        phases = {classify_temp(temperature(DEMO, "Ciclo", t, 1, 1), "°C", DEMO).code
                  for t in range(120)}
        self.assertEqual(phases, {"DESLIGADO", "FRIO", "OK", "ATENCAO"})
        expected = ["DESLIGADO", "FRIO", "OK", "ATENCAO", "MUITO_QUENTE", "QUEIMADO"]
        for mode, code in zip(MODES[1:-1], expected):
            self.assertEqual(classify_temp(temperature(DEMO, mode, 0, 1, 1), "°C", DEMO).code, code)

    def test_controlled_stream(self):
        control = Simulation()
        device = Config().add("A", "SIM1").devices[0]
        control.configure(device.id, 1, DEMO, "Sem sensor")
        control.configure(device.id, 2, DEMO, "Muito quente")
        self.assertEqual(control.get("tm02", 2)[1], "Ciclo")
        parser = FrameParser()
        events = {}
        for chunk in control(device, Event()):
            events.update(parser.events(chunk))
            if len(events) == 4:
                break
        self.assertIsNone(events[1])
        self.assertEqual(classify_temp(events[2].value, events[2].unit, DEMO).code, "MUITO_QUENTE")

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
