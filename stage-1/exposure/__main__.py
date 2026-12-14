"""Process entry: ``python -m exposure`` serves the API on ``$PORT`` (default 8080).

Exit codes: 0 after SIGTERM or SIGINT; 2 when PORT is not a port number or the port
cannot be bound.
"""
from __future__ import annotations

import os
import signal
import sys
import threading
from typing import Mapping, Optional

from .http_api import make_server

DEFAULT_PORT = 8080
# Days are accepted up to 4,000 digits; keep the runtime's own limit on converting integers
# to and from text at its default so that a longer number is refused quickly, never parsed.
INT_DIGITS_LIMIT = 4300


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


def main() -> int:
    """Serve until a termination signal arrives."""
    sys.set_int_max_str_digits(INT_DIGITS_LIMIT)
    try:
        port = read_port(os.environ)
        server = make_server(port)
    except (ValueError, OSError) as exc:
        print("exposure: cannot start: %s" % exc, file=sys.stderr)
        return 2

    def stop(_signum: int, _frame: Optional[object]) -> None:
        # shutdown() waits for the serving loop, which runs in this thread: ask from another one
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print("exposure: serving on port %d" % port, flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
