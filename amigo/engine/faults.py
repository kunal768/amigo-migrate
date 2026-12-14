"""Test-only fault injection. Does nothing unless AMIGO_FAULT is set.

AMIGO_FAULT=pause_in_copy:<n>   the n-th COPY this process starts pauses after
                                its first block, touches AMIGO_FAULT_FILE, and
                                sleeps, so a test can SIGKILL it mid-COPY.
"""

import itertools
import os
import threading
import time
from pathlib import Path

_copies = itertools.count(1)
_lock = threading.Lock()


def pause_in_copy() -> None:
    spec = os.environ.get("AMIGO_FAULT", "")
    if not spec.startswith("pause_in_copy:"):
        return
    with _lock:
        n = next(_copies)
    if n == int(spec.split(":", 1)[1]):
        Path(os.environ["AMIGO_FAULT_FILE"]).write_text(f"{os.getpid()} paused in COPY #{n}\n")
        time.sleep(3600)
