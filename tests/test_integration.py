import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from tm947sd.cli import build_parser, setup
from tm947sd.config import Config
from tm947sd.device import Device, serial_chunks
from tm947sd.ingredients import classify_temp, load_ingredients_xlsx
from tm947sd.models import Ingredient
from tm947sd.protocol import FrameParser, encode_frame
from tests.test_protocol import ACTIVE


class IntegrationTests(unittest.TestCase):
    def test_port_reordering(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"

            def select(*opts):
                args = build_parser().parse_args(["run", "--config", str(path), *opts])
                return setup(args)

            original = select("--port", "COM3", "--port", "COM4")
            reverse = select("--port", "COM4", "--port", "COM3")
            self.assertEqual(original.config, reverse.config)
            self.assertEqual(select("--port", "COM4").excluded, {"tm01"})
            self.assertEqual(select().config, original.config)
            with self.assertRaises(ValueError):
                select("--port", "COM4", "--port", "com4")
            select("--simulate", "--devices", "4")
            self.assertEqual(Config.load(path), original.config)

    def test_reconnect(self):
        # Uma metade do quadro em cada sessão jamais pode virar uma leitura.
        calls = []

        def source(spec, stop):
            calls.append(spec.port)
            if len(calls) == 1:
                yield ACTIVE[:8]
                raise OSError("Porta ocupada")
            yield ACTIVE[8:] + encode_frame(2, 100)
            stop.set()

        reader = Device(Config().add("A", "COM5").devices[0], source)
        with patch.object(reader.stop, "wait") as waiting, self.assertLogs():
            reader.read()
        waiting.assert_called_once_with(3)
        self.assertEqual(reader.frames, 1)
        self.assertEqual(reader.dropped, 8)
        self.assertFalse(reader.latest)

    def test_port_release(self):
        stop = threading.Event()
        with patch("tm947sd.device.serial.Serial") as serial:
            port = serial.return_value.__enter__.return_value
            port.in_waiting = len(ACTIVE)
            port.read.return_value = ACTIVE
            src = serial_chunks(Config().add("A", "COM3").devices[0], stop)
            self.assertEqual(next(src), ACTIVE)
            stop.set()
            self.assertEqual(list(src), [])
            serial.return_value.__exit__.assert_called_once()
            serial.assert_called_once_with("COM3", 9600, bytesize=8, parity="N", stopbits=1, timeout=0.5)

    def test_bands_and_template(self):
        self.assertEqual(load_ingredients_xlsx(Path("exemplo.xlsx")), {})
        ing = Ingredient("Teste", "A", 20, 30, 10, 40, 50)
        self.assertEqual([classify_temp(t, "°C", ing).code for t in (10, 11, 20, 30, 40, 41, 50)],
                         ["DESLIGADO", "FRIO", "OK", "OK", "ATENCAO", "MUITO_QUENTE", "QUEIMADO"])
        self.assertEqual(classify_temp(68, "°F", ing).code, "OK")

    def test_corrupt_delimiters(self):
        parser = FrameParser()
        self.assertEqual(parser.feed(b"!" + ACTIVE[1:] + ACTIVE[:-1] + b"!" + ACTIVE),
                         FrameParser().feed(ACTIVE))
        self.assertEqual(parser.dropped, 32)
