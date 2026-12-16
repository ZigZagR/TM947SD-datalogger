"""Trava liberada pelo sistema operacional quando o processo termina."""
import os
from contextlib import contextmanager
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def exclusive(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".monitor.lock").open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise AlreadyRunning("Já existe um monitor gravando nesta pasta.") from exc
        yield
