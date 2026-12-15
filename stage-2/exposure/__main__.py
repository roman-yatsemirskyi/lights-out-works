"""Process entry: ``python -m exposure`` serves the API on ``$PORT`` (default 8080).

The state is kept in ``$DATA_DIR`` (default ``exposure-data`` in the working directory): it is read
before the port is opened, so ``GET /health`` answers only once everything saved is loaded.
Every answered change is in the operating system before its answer is sent, and reaches the
disk within about 50 ms and at a clean shutdown.

Exit codes: 0 after SIGTERM or SIGINT; 1 when a write or a flush of the data directory fails
(while serving the answer to that request is 500; the next start reads what the disk holds);
2 when PORT is not a port number or the port cannot be bound; 3 when the data directory
cannot be used, holds damaged data, or holds a snapshot written by the first service (nothing
is served; a directory of the first service is left exactly as it was, and its state moves to
this service by export there and import here).
"""
from __future__ import annotations

import os
import signal
import sys
import threading
from typing import Mapping, Optional

from .http_api import make_server
from .service import Request, Service
from .store import STORAGE_EXIT, StorageError, Store

DEFAULT_PORT = 8080
DEFAULT_DATA_DIR = "exposure-data"
# Days are accepted up to 4,000 digits; keep the runtime's own limit on converting integers
# to and from text at its default so that a longer number is refused quickly, never parsed.
INT_DIGITS_LIMIT = 4300
# With 50 connections in flight every request thread wants the interpreter many times (each
# read and write of a socket); the default 5 ms before a waiting thread may take its turn
# adds up to most of a request's time.  A shorter wait keeps each request's latency low.
SWITCH_INTERVAL = 0.0005


def read_port(environ: Mapping[str, str]) -> int:
    """The port named by ``PORT``, or 8080 when it is not set.

    Raises ValueError when ``PORT`` is set to something that is not a port number.
    """
    text = environ.get("PORT")
    if text is None or text == "":
        return DEFAULT_PORT
    if not text.isascii() or not text.isdigit() or not 0 < int(text) < 65536:
        raise ValueError("PORT must be a port number from 1 to 65535")
    return int(text)


def read_data_dir(environ: Mapping[str, str]) -> str:
    """The folder named by ``DATA_DIR``, or ``exposure-data`` when it is not set."""
    return environ.get("DATA_DIR") or DEFAULT_DATA_DIR


def main() -> int:
    """Load the saved state, then serve until a termination signal arrives."""
    sys.set_int_max_str_digits(INT_DIGITS_LIMIT)
    sys.setswitchinterval(SWITCH_INTERVAL)
    try:
        port = read_port(os.environ)
    except ValueError as exc:
        print("exposure: cannot start: %s" % exc, file=sys.stderr)
        return 2
    service = Service()
    store = Store(read_data_dir(os.environ))
    try:
        replayed = store.recover(service, Request)
    except StorageError as exc:
        print("exposure: cannot start: %s" % exc, file=sys.stderr)
        return 3
    try:
        server = make_server(port, service, store)
    except OSError as exc:
        print("exposure: cannot start: %s" % exc, file=sys.stderr)
        store.close()
        return 2

    def stop(_signum: int, _frame: Optional[object]) -> None:
        # shutdown() waits for the serving loop, which runs in this thread: ask from another one
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print("exposure: serving on port %d (%d journal entries replayed)" % (port, replayed), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    try:
        with server.lock:           # a request being answered finishes its journal line first
            store.close()           # the journal reaches the disk before the process ends
    except StorageError as exc:
        print("exposure: %s" % exc, file=sys.stderr)
        return STORAGE_EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
