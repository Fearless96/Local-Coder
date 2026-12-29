"""One running copy per port. The system frees the lock by itself when a copy ends, however it ends."""
import os
import signal
import time

from common import HOME

if os.name == "nt":
    import msvcrt
else:
    import fcntl

FAR = 1000                                       # Windows shuts off the locked byte, so it is not in the text


class Lock:
    def __init__(self, port):
        HOME.mkdir(parents=True, exist_ok=True)
        self.path, self.file = HOME / f"running-{port}", None

    def take(self):
        """Whether this is now the only copy."""
        file = open(self.path, "a+b", buffering=0)
        try:
            if os.name == "nt":
                file.seek(FAR)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            return False
        file.truncate(0)
        file.write(str(os.getpid()).encode())
        self.file = file
        return True

    def free(self):
        if self.file:
            if os.name == "nt":
                self.file.seek(FAR)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            self.file.close()
            self.file = None

    def end_other(self):
        """End the copy that holds the lock. Only that copy can have written the number in it."""
        try:
            with open(self.path, "rb", buffering=0) as f:
                pid = int(f.read(20))
            if pid != os.getpid():
                os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        except (OSError, ValueError):
            pass

    def wait(self, answers, patience=20):
        """Get the lock. Returns what answers() says if another copy is fine, or None when we have the lock."""
        end = time.monotonic() + patience
        while not self.take():
            found = answers()
            if found is not None:
                return found
            if time.monotonic() > end:
                self.end_other()
                end = time.monotonic() + 5
            time.sleep(0.3)
        return None
