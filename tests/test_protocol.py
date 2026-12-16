import unittest
from pathlib import Path

from tm947sd.protocol import FrameParser, encode_frame, is_open_probe, try_parse_window

# Quadros observados na saída de 16 bytes, inclusive sonda aberta em T2.
ACTIVE = b"\x0241010100000245\r"
OPEN = b"\x024201010000" + b"\x18" * 4 + b"\r"


class ProtocolTests(unittest.TestCase):
    def test_fragmentation(self):
        for offset in range(1, 16):
            parser = FrameParser()
            self.assertEqual(parser.feed(b"xx" + ACTIVE[:offset]), [])
            self.assertEqual(parser.feed(ACTIVE[offset:])[0].value, 24.5)
            self.assertEqual(parser.dropped, 2)

    def test_channels(self):
        for channel in range(1, 5):
            reading = try_parse_window(encode_frame(channel, -14.5, "02"))
            self.assertEqual((reading.channel, reading.value, reading.unit), (channel, -14.5, "°F"))
        self.assertTrue(is_open_probe(OPEN))
        self.assertIsNone(try_parse_window(OPEN))

    def test_local_capture(self):
        path = Path("logs/capture_20261211_145602.bin")
        if not path.exists():
            self.skipTest("Captura local indisponível")
        parser = FrameParser()
        raw = path.read_bytes()
        readings = [r for i in range(0, len(raw), 7) for r in parser.feed(raw[i:i+7])]
        self.assertEqual(readings[0].value, 24.5)
        self.assertIn(OPEN, raw)
        self.assertEqual(parser.dropped, 0)
