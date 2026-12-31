"""A line now and then while something long is at work (a restore, a database loading), so nobody
takes a quiet setup for a stopped one."""

import contextlib
import threading

EVERY_SECONDS = 30


class Progress:
    """How much of a job is done, as its worker counts it: called with (done, total)."""

    def __init__(self):
        self.done, self.total = 0, 0

    def __call__(self, done, total):
        self.done, self.total = done, total

    @property
    def percent(self):
        return min(100, self.done * 100 // self.total) if self.total else 0


@contextlib.contextmanager
def said_while(output, say, every=EVERY_SECONDS):
    """While this is active, `output(say())` every `every` seconds."""
    ended = threading.Event()

    def tell():
        while not ended.wait(every):
            output(say())

    teller = threading.Thread(target=tell, daemon=True)
    teller.start()
    try:
        yield
    finally:
        ended.set()
        teller.join()
