"""Exclusive ownership shared by server startup and offline maintenance."""
import os
from pathlib import Path

if os.name == 'nt':
    import msvcrt
else:
    import fcntl


class DataLock:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.handle = None

    def acquire(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.root / 'server.lock', 'a+b')
        try:
            if os.name == 'nt':
                if os.fstat(self.handle.fileno()).st_size == 0:
                    self.handle.write(b'0')
                    self.handle.flush()
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.close()
            raise RuntimeError('Another server owns this data folder. Wait for it to stop and retry.') from exc
        return self

    def close(self):
        if self.handle is not None:
            if os.name != 'nt':
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.close()
