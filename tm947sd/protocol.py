from __future__ import annotations
from .models import Reading

# ------------------------------------------------------------------ settings
BAUD = 9600
FRAME_LEN = 16
UNIT_MAP = {"01": "°C", "02": "°F"}


def try_parse_window(w: bytes) -> Reading | None:
    """Parse exactly 16 bytes. Returns None if they do not look like a frame."""
    if len(w) != FRAME_LEN or w[0] != 2 or w[-1] != 13:
        return None
    if w[1:2] != b"4":  # D14
        return None
    if w[2:3] not in (b"1", b"2", b"3", b"4"):  # D13 channel
        return None
    if not w[3:5].isdigit():  # D12, D11 unit code
        return None
    if w[5:6] not in (b"0", b"1"):  # D10 polarity
        return None
    if w[6:7] not in (b"0", b"1", b"2", b"3"):  # D9 decimal places
        return None
    digits = w[7:15]  # D8..D1, most significant digit first
    if not digits.isdigit():
        return None
    decimals = int(w[6:7])
    number = int(digits)
    value = number / (10 ** decimals)
    if w[5:6] == b"1" and number != 0:
        value = -value
    unit_code = w[3:5].decode("ascii")
    return Reading(int(w[2:3]), value, UNIT_MAP.get(unit_code, f"u{unit_code}"), decimals)


def is_open_probe(w: bytes) -> bool:
    """Quadro de canal sem sensor: últimos 4 dígitos vêm como 0x18."""
    return (len(w) == FRAME_LEN and w[0] == 2 and w[-1] == 13 and w[1:2] == b"4"
            and w[2:3] in (b"1", b"2", b"3", b"4")
            and w[11:15] == b"\x18\x18\x18\x18")


class FrameParser:
    """Re-synchronising stream parser: feed it whatever chunks the port gives."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.dropped = 0

    def feed(self, data: bytes) -> list[Reading]:
        return [r for _, r in self.events(data) if r is not None]

    def events(self, data: bytes) -> list[tuple[int, Reading | None]]:
        """None indica uma sonda aberta, na ordem em que chegou."""
        self.buf += data
        out = []
        while len(self.buf) >= FRAME_LEN:
            r = try_parse_window(bytes(self.buf[:FRAME_LEN]))
            if r is not None:
                out.append((r.channel, r))
                del self.buf[:FRAME_LEN]
            elif is_open_probe(bytes(self.buf[:FRAME_LEN])):
                out.append((int(self.buf[2:3]), None))
                del self.buf[:FRAME_LEN]
            else:
                del self.buf[0]
                self.dropped += 1
        return out


def encode_frame(channel: int, value: float, unit_code: str = "01") -> bytes:
    """Build a frame the way the manual describes it (used by the simulator/tests)."""
    decimals = 1 if abs(value) < 1000 else 0
    digits = f"{round(abs(value) * 10 ** decimals):08d}"
    pol = b"1" if value < 0 else b"0"
    return (b"\x02" + b"4" + str(channel).encode() + unit_code.encode()
            + pol + str(decimals).encode() + digits.encode() + b"\x0d")


