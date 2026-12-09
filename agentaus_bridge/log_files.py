"""Dated log lines, and a log file that is rotated instead of growing for ever.

The service writes to /tmp/agentaus-bridge.log through its stdout and stderr (launchd's
StandardOutPath/StandardErrorPath, the installer's log file). Measured 8 Dec 2026: 74k lines
over 23 days in one 9 MB file, every line stamped with the time of day only, so day
boundaries could only be found where the clock went backwards and before/after comparisons
were guesswork.

Lines now carry the date. And when the process's stderr *is* the configured log file (the
service, not a terminal or a test), the file is rotated once it passes BRIDGE_LOG_MAX_MB:
renamed to `.1` (older copies shift up to BRIDGE_LOG_BACKUPS) and a fresh file is put on
descriptors 1 and 2, so a crash's traceback lands in the new file too. Renaming is safe
under launchd, which holds the descriptor rather than the name.
"""
from __future__ import annotations

import logging
import os
import stat
import sys

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"

# How many records between two size checks: an fstat is cheap, but not free.
_CHECK_EVERY = 200


def configure(level: int) -> None:
    logging.basicConfig(level=level, format=FORMAT, datefmt=DATEFMT)


def _same_file(fd: int, path: str) -> bool:
    try:
        held, named = os.fstat(fd), os.stat(path)
    except OSError:
        return False
    return (stat.S_ISREG(held.st_mode)
            and (held.st_dev, held.st_ino) == (named.st_dev, named.st_ino))


class Rotator:
    """Rotates `path` when the process's stderr is that file and it has grown past
    `max_bytes`. Does nothing otherwise."""

    def __init__(self, path: str, max_bytes: int, backups: int, fd: int = 2,
                 also: tuple[int, ...] = (1,)) -> None:
        self.path = path
        self.max_bytes = max_bytes
        self.backups = max(1, backups)
        self.fd = fd
        self.also = also
        self._seen = 0

    def active(self) -> bool:
        return bool(self.path) and self.max_bytes > 0 and _same_file(self.fd, self.path)

    def maybe_rotate(self) -> bool:
        if not self.active():
            return False
        try:
            if os.fstat(self.fd).st_size < self.max_bytes:
                return False
        except OSError:
            return False
        return self.rotate()

    def rotate(self) -> bool:
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:  # noqa: BLE001 - a closed stream has nothing to flush
                pass
        try:
            for n in range(self.backups - 1, 0, -1):
                older = f"{self.path}.{n}"
                if os.path.exists(older):
                    os.replace(older, f"{self.path}.{n + 1}")
            os.replace(self.path, f"{self.path}.1")
            new = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        except OSError as exc:
            logging.getLogger("agentaus-bridge").warning(
                "log rotation of %s failed (%s); still writing to the old file", self.path, exc)
            return False
        try:
            for target in (self.fd, *self.also):
                if _same_file(target, f"{self.path}.1"):
                    os.dup2(new, target)
        finally:
            os.close(new)
        logging.getLogger("agentaus-bridge").info(
            "log rotated: the previous log is %s.1 (%d kept)", self.path, self.backups)
        return True

    def tick(self) -> None:
        """Called once per log record; checks the size every _CHECK_EVERY records."""
        self._seen += 1
        if self._seen % _CHECK_EVERY == 0:
            self.maybe_rotate()


class _RotateFilter(logging.Filter):
    def __init__(self, rotator: Rotator) -> None:
        super().__init__()
        self.rotator = rotator

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            self.rotator.tick()
        except Exception:  # noqa: BLE001 - logging must never fail over rotation
            pass
        return True


def install_rotation(path: str, max_mb: float, backups: int) -> Rotator | None:
    """Rotate `path` now if it is over size, and from now on as it grows. None when the
    process is not writing to `path` (a terminal, a test, another log file)."""
    rotator = Rotator(path, int(max_mb * 1024 * 1024), backups)
    if not rotator.active():
        return None
    rotator.maybe_rotate()
    for handler in logging.getLogger().handlers:
        handler.addFilter(_RotateFilter(rotator))
    return rotator
