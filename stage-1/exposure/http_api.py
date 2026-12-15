"""HTTP adapter: framing, routing hand-over, JSON encoding, the global lock.

Built on the standard library's threading HTTP server.  Everything the specification
refuses at the transport level (a body over the limit, a bad Content-Length, both
Content-Length and Transfer-Encoding, a transfer coding other than ``chunked``, a bad
chunk) is answered ``422 validation_failed`` and the connection is closed afterwards.
"""
from __future__ import annotations

import _thread
import json
import os
import re
import socket
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from .errors import ApiError, validation_failed
from .service import Request, Response, SNAPSHOT, Service
from .store import StorageError, Store

MAX_BODY = 1024 * 1024            # every request body, decoded size
MAX_IMPORT_BODY = 64 * 1024 * 1024   # the body of POST /_test/import: a whole exported state
IMPORT_PATH = "/_test/import"
STORAGE_EXIT = 1                  # the process exit code after a failed write to the data directory
MAX_LINE = 8192                   # a chunk-size line or a trailer line
MAX_TRAILERS = 100
DRAIN_LIMIT = 4 * 1024 * 1024     # unread input discarded after a refusal, so the answer arrives
DRAIN_TIMEOUT = 1.0
_LENGTH_RE = re.compile(r"[0-9]{1,18}")
_CHUNK_SIZE_RE = re.compile(r"([0-9A-Fa-f]{1,16})[ \t]*(?:;.*)?", re.DOTALL)


_ABSOLUTE_FORM_RE = re.compile(r"https?://[^/?#]*([^?#]*(?:[?#].*)?)", re.IGNORECASE | re.DOTALL)


def _header_text(value: str) -> str:
    """A header value as text: the standard parser reads header bytes as Latin-1, so the
    bytes are decoded again as UTF-8 (the encoding of the JSON tokens and keys); a value
    that is not valid UTF-8 stays as Latin-1."""
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


class _FramingError(Exception):
    """The request cannot be framed; answer 422 and close the connection."""


class _Truncated(Exception):
    """The client went away or stalled in the middle of a body; close without an answer."""


def encode(body: dict) -> bytes:
    """The JSON text of an answer body (ASCII only, no whitespace)."""
    return json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode("ascii")


class Handler(BaseHTTPRequestHandler):
    """One connection; ``self.server`` carries the service and the lock."""

    protocol_version = "HTTP/1.1"
    server_version = "exposure"
    sys_version = ""
    timeout = 30                      # an idle keep-alive connection is closed after 30 s
    wbufsize = 64 * 1024              # headers and body leave in one packet
    disable_nagle_algorithm = True

    # ---------------------------------------------------------------- reading ----
    def _read_exact(self, size: int) -> bytes:
        try:
            data = self.rfile.read(size)
        except OSError:
            raise _Truncated() from None
        if len(data) < size:
            raise _Truncated()
        return data

    def _read_line(self) -> bytes:
        try:
            line = self.rfile.readline(MAX_LINE + 1)
        except OSError:
            raise _Truncated() from None
        if not line:
            raise _Truncated()
        if len(line) > MAX_LINE or not line.endswith(b"\r\n"):
            raise _FramingError("a chunked body line is too long or not terminated by CRLF")
        return line[:-2]

    def _read_chunked(self, limit: int) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            match = _CHUNK_SIZE_RE.fullmatch(self._read_line().decode("latin-1"))
            if match is None:
                raise _FramingError("malformed chunk size")
            size = int(match.group(1), 16)
            if size == 0:
                break
            total += size
            if total > limit:
                raise _FramingError("the body is larger than %d bytes" % limit)
            chunks.append(self._read_exact(size))
            if self._read_exact(2) != b"\r\n":
                raise _FramingError("a chunk is not followed by CRLF")
        for _ in range(MAX_TRAILERS):          # trailer fields are read and discarded
            if not self._read_line():
                return b"".join(chunks)
        raise _FramingError("too many trailer fields")

    def _read_body(self, limit: int) -> bytes:
        """The request body (at most ``limit`` bytes), framed by Content-Length or chunked coding."""
        lengths = self.headers.get_all("Content-Length") or []
        codings = self.headers.get_all("Transfer-Encoding") or []
        if lengths and codings:
            raise _FramingError("both Content-Length and Transfer-Encoding are present")
        if codings:
            if len(codings) != 1 or codings[0].strip().lower() != "chunked":
                raise _FramingError("only the chunked transfer coding is supported")
            return self._read_chunked(limit)
        if not lengths:
            return b""
        if len(lengths) != 1 or _LENGTH_RE.fullmatch(lengths[0].strip(" \t")) is None:
            raise _FramingError("Content-Length is not a number")
        size = int(lengths[0])
        if size > limit:
            raise _FramingError("the body is larger than %d bytes" % limit)
        return self._read_exact(size)

    # ---------------------------------------------------------------- writing ----
    def _send(self, response: Response, close: bool = False) -> None:
        payload = b"" if response.body is None else encode(response.body)
        self.send_response(response.status)
        if response.body is not None:
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if payload and self.command != "HEAD":
            self.wfile.write(payload)

    def _send_error(self, err: ApiError, close: bool) -> None:
        self._send(Response(err.status, err.body()), close=close)

    def send_error(self, code, message=None, explain=None):  # noqa: N802 (stdlib signature)
        """Parser-level refusals of the standard handler, in the service's error shape."""
        err = (ApiError(404, "not_found", "no such endpoint") if code in (404, 501)
               else validation_failed("the request could not be understood"))
        self._send_error(err, close=True)

    def _refuse_and_close(self, err: ApiError) -> None:
        """Answer from what was read so far, then close without leaving unread input behind."""
        self._send_error(err, close=True)
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(DRAIN_TIMEOUT)
            drained = 0
            while drained < DRAIN_LIMIT:
                part = self.connection.recv(65536)
                if not part:
                    break
                drained += len(part)
        except OSError:
            pass

    def log_message(self, format, *args):  # noqa: A002 (stdlib signature)
        """Requests are not logged: tokens travel in headers and bodies."""

    # ---------------------------------------------------------------- serving ----
    def _target(self) -> tuple[str, str]:
        """The path and the raw query string of the request target (no fragment).

        The standard handler collapses leading slashes in ``self.path``, so the raw
        request line is used.  An absolute-form target (``http://host/path``) is reduced
        to its path; any other target that does not start with ``/`` has no route.
        """
        words = self.requestline.split()
        target = words[1] if len(words) >= 2 else ""
        absolute = _ABSOLUTE_FORM_RE.fullmatch(target)
        if absolute is not None:
            target = absolute.group(1)
            if not target.startswith("/"):
                target = "/" + target
        path, _, rest = target.partition("?")
        return path.partition("#")[0], rest.partition("#")[0]

    def _die(self) -> None:
        """The disk failed: tell the client, then stop at once.

        The state in memory has changed but the change is not on disk, so no other request may
        be answered from it; a restart reads what the disk holds.
        """
        try:
            self._send(Response(500, {"error": {"code": "internal_error", "message": "storage failure"}}),
                       close=True)
            self.wfile.flush()
        except OSError:
            pass
        os._exit(STORAGE_EXIT)

    def _serve(self) -> None:
        path, query = self._target()
        limit = MAX_IMPORT_BODY if (self.command == "POST" and path == IMPORT_PATH) else MAX_BODY
        try:
            body = self._read_body(limit)
        except _FramingError as exc:
            self._refuse_and_close(validation_failed(str(exc)))
            return
        except _Truncated:
            self.close_connection = True
            return
        request = Request(
            self.command, path,
            tuple(_header_text(v) for v in self.headers.get_all("Authorization") or ()),
            tuple(_header_text(v) for v in self.headers.get_all("Idempotency-Key") or ()),
            body, query,
        )
        server: "ExposureServer" = self.server  # type: ignore[assignment]
        store = server.store
        try:
            # The change and its journal line are made under the one lock, so lines are in
            # the order of the changes.  The disk flush happens after the lock is released:
            # requests that arrive meanwhile are applied and share the next flush.
            with server.lock:
                response = server.service.handle(request)
                if store is not None:
                    try:
                        if response.persist == SNAPSHOT:
                            store.checkpoint(server.service.state)
                        elif response.persist:
                            store.append(request)
                    except StorageError as exc:
                        print("exposure: %s" % exc, file=sys.stderr, flush=True)
                        self._die()
                    pending = store.written
            if store is not None:
                # Nothing is answered before everything it could show is on disk: a write's own
                # line, and the lines of earlier writes that a read or a repeated key may show.
                try:
                    store.wait_durable(pending)
                except StorageError as exc:
                    print("exposure: %s" % exc, file=sys.stderr, flush=True)
                    self._die()
        except Exception:                                 # a defect: never leak details
            traceback.print_exc(file=sys.stderr)
            response = Response(500, {"error": {"code": "internal_error", "message": "internal error"}})
        self._send(response)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _serve


class ExposureServer(ThreadingHTTPServer):
    """The HTTP server with the service and the one global lock."""

    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = sys.platform != "win32"   # on Windows it would allow stealing the port

    def process_request(self, request, client_address):  # noqa: D102 (stdlib signature)
        """Serve the connection in a new thread, without waiting for that thread to start.

        ``Thread.start`` blocks the accepting thread until the new thread has run once; with
        dozens of busy threads that wait is many milliseconds per connection, and 50
        connections that arrive together queue behind it.
        """
        _thread.start_new_thread(self.process_request_thread, (request, client_address))

    def __init__(self, address: tuple[str, int], service: Service, store: Optional[Store] = None) -> None:
        self.service = service
        self.store = store          # None: nothing is kept on disk
        self.lock = threading.Lock()
        super().__init__(address, Handler)


def make_server(port: int, service: Optional[Service] = None, store: Optional[Store] = None,
                host: str = "0.0.0.0") -> ExposureServer:
    """Bind the server to ``host:port`` (not yet serving)."""
    return ExposureServer((host, port), service or Service(), store)
