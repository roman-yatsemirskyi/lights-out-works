"""Durable storage and the transfer document.

Two things live here because they share one format:

* the **export document** (``GET /_test/export``, ``POST /_test/import``): the whole state as
  ``{"format", "version", "state", "digest"}``; reading one back validates every member and
  every cross-reference, and builds a new ``State`` (the live one is never touched).  An import
  also takes a document that the first service exported (version 1); a snapshot file never
  does;
* the **store**: a snapshot file plus a journal in ``DATA_DIR``.  Each journal line is written
  to the operating system before the request is answered, so a killed process loses nothing it
  answered; the journal is flushed to the disk about every 50 ms, at every checkpoint and at a
  clean shutdown, so a power loss can lose the last 50 ms (DESIGN ADR-6, risk K6).

Layout of ``DATA_DIR`` (generation ``N`` counts the snapshots written so far)::

    snapshot-N.json   the export document of the state at the start of generation N
    journal-N.log     one line per request applied since: "<crc32 hex> <json>\\n"

A new generation is written to ``snapshot-N.json.tmp``, fsynced, renamed into place, and only
then are the older files removed, so a crash at any moment leaves a complete snapshot.  A
torn last journal line (a crash in the middle of an append) is cut off at the next start; a
damaged line anywhere else, a damaged snapshot, or a snapshot written by the first service
(document version 1) stops the start: the data is not silently replaced by an older or emptier
state.  A directory of the first service is refused before any file in it is removed or changed;
its state moves to this service by export there and import here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import zlib
from typing import Any, Iterable, Optional

from . import exposures, schema
from .errors import validation_failed
from .grammar import (is_criticality, is_day, is_ecosystem, is_id, is_int, is_package_name,
                      is_windows, parse_version)
from .state import (Advisory, Deployment, Exposure, FEED, OPS, Running, SCANNER, State,
                    StoredResponse, team_caller)

FORMAT = "exposure-state"
VERSION = 2
STAGE_ONE_VERSION = 1             # the version of the documents the first service exported
MAX_KEY_LENGTH = schema.MAX_KEY_LENGTH
SYNC_INTERVAL = 0.05              # seconds between flushes of the journal to the disk
STORAGE_EXIT = 1                  # the process exit code after a failed write to the data directory

_SNAPSHOT_RE = re.compile(r"snapshot-([0-9]+)\.json")
_JOURNAL_RE = re.compile(r"journal-([0-9]+)\.log")


class StorageError(Exception):
    """The data directory cannot be read or written, holds damaged data, or holds a snapshot
    written by the first service (a version 1 document), which this service does not read."""


# ================================================================ the document ====
def to_doc(state: State) -> dict:
    """The members of the ``state`` of an export document."""
    deployments = []
    for deployment_id in state.sorted_deployment_ids:
        deployment = state.deployments[deployment_id]
        deployments.append({
            "deployment_id": deployment.deployment_id,
            "team_id": deployment.team_id,
            "criticality": deployment.criticality,
            "windows": list(deployment.windows),
            "running": [{"ecosystem": e, "package": p, "version": deployment.running[(e, p)].text}
                        for e, p in sorted(deployment.running)],
            "last_scan_day": deployment.last_scan_day,
        })
    return {
        "teams": sorted(state.teams),
        "callers": [{"caller": c, "token": t} for c, t in sorted(state.caller_token.items())],
        "tokens_ever": sorted(state.tokens_ever),
        "deployments": deployments,
        "releases": [{"ecosystem": e, "package": p, "version": r.text, "day": r.day,
                      "yanked_day": r.yanked_day}
                     for (e, p), by_version in sorted(state.releases.items())
                     for _version, r in sorted(by_version.items())],
        "advisories": [a.record() for a in state.advisories.values()],
        "exposures": [
            {"deployment_id": d, "advisory_id": a,
             "opened_day": state.open_exposures[d][a].opened_day,
             "fix_by": state.open_exposures[d][a].fix_by}
            for d in sorted(state.open_exposures) for a in sorted(state.open_exposures[d])],
        "freezes": [{"deployment_id": d, "from": start, "until": until, "day": day}
                    for d in sorted(state.freezes) for start, until, day in state.freezes[d]],
        "plans": [state.plans[day] for day in sorted(state.plans)],
        "highest_day": state.highest_day,
        "stored": [
            {"caller": caller, "key": key, "request_id": s.request_id, "body": s.body,
             "status": s.status, "payload": s.payload}
            for (caller, key), s in sorted(state.stored.items())],
    }


def _digest(body: Any) -> str:
    return hashlib.sha256(schema.canonical(body).encode("ascii")).hexdigest()


def document(state: State) -> dict:
    """The export document of ``state``."""
    body = to_doc(state)
    return {"format": FORMAT, "version": VERSION, "state": body, "digest": _digest(body)}


def _bad(what: str = "the document is not an export of this service") -> Any:
    raise validation_failed(what)


def _obj(value: Any, keys: Iterable[str]) -> dict:
    keys = set(keys)
    if not isinstance(value, dict) or set(value) != keys:
        _bad()
    return value


def _list(value: Any) -> list:
    if not isinstance(value, list):
        _bad()
    return value


def _token(value: Any) -> str:
    if not isinstance(value, str) or not value:
        _bad()
    return value


def parse_document(parsed: Any) -> State:
    """The state an import document holds; 422 when anything about it is wrong.

    A document of the first service (version 1) is accepted too: its digest is checked on the
    document as received, then its state is turned into a version 2 state, in which every
    package is in ``plain``, no release is yanked and nothing is frozen; the one reader of
    version 2 validates the result.  Stored responses are copied untouched.
    """
    return _parse(parsed, (VERSION, STAGE_ONE_VERSION))


def parse_snapshot(parsed: Any) -> State:
    """The state a snapshot file holds: a version 2 document only.  A data directory of the
    first service is not read (ADR-15); its state moves by export and import.

    Raises ApiError 422 (``validation_failed``) for anything that is not a version 2 export of
    this service, a version 1 document included; ``Store._load_snapshot`` turns that into a
    StorageError."""
    return _parse(parsed, (VERSION,))


def _parse(parsed: Any, versions: tuple) -> State:
    doc = _obj(parsed, {"format", "version", "state", "digest"})
    if doc["format"] != FORMAT or not is_int(doc["version"]) or doc["version"] not in versions:
        _bad()
    body = doc["state"]
    try:
        if not isinstance(body, dict) or doc["digest"] != _digest(body):
            _bad("the digest of the document does not match its state")
    except (RecursionError, ValueError):             # nested too deep, or an integer too long
        _bad()
    if doc["version"] == STAGE_ONE_VERSION:
        body = stage_one_state(body)
    return from_doc(body)


def stage_one_state(body: dict) -> dict:
    """The version 2 ``state`` that means the same as a version 1 ``state``.

    Pure: it builds a new dict and checks only the shape it needs to read; the values are
    validated afterwards by ``from_doc``.  Raises ApiError 422 for a state of another shape.
    """
    body = _obj(body, ("teams", "callers", "tokens_ever", "deployments", "releases", "advisories",
                       "exposures", "plans", "highest_day", "stored"))

    def in_plain(entries: Any, keys: tuple) -> list:
        """Each entry has exactly the members it had in version 1, and now names ``plain``."""
        return [dict(_obj(entry, keys), ecosystem="plain") for entry in _list(entries)]

    deployments = []
    for entry in _list(body["deployments"]):
        entry = _obj(entry, ("deployment_id", "team_id", "criticality", "windows", "running",
                             "last_scan_day"))
        deployments.append(dict(entry, running=in_plain(entry["running"], ("package", "version"))))
    plans = []
    for entry in _list(body["plans"]):
        entry = _obj(entry, ("day", "slots", "upgrades"))
        plans.append(dict(entry, upgrades=in_plain(entry["upgrades"],
                                                   ("deployment_id", "package", "version"))))
    result = dict(body)
    result["deployments"] = deployments
    result["releases"] = [dict(r, yanked_day=None)
                          for r in in_plain(body["releases"], ("package", "version", "day"))]
    result["advisories"] = in_plain(body["advisories"], (
        "advisory_id", "package", "ranges", "severity", "likelihood", "published_day",
        "exploited_day"))
    result["plans"] = plans
    result["freezes"] = []
    return result


def from_doc(body: Any) -> State:
    """Validate the ``state`` of a document and build a new ``State`` from it."""
    body = _obj(body, ("teams", "callers", "tokens_ever", "deployments", "releases", "advisories",
                       "exposures", "freezes", "plans", "highest_day", "stored"))
    state = State()
    _read_teams_and_tokens(state, body)
    _read_releases(state, body["releases"])
    _read_deployments(state, body["deployments"])
    _read_advisories(state, body["advisories"])
    _read_exposures(state, body["exposures"])
    _read_plans(state, body["plans"])
    if not is_day(body["highest_day"]):
        _bad()
    state.highest_day = body["highest_day"]
    _read_freezes(state, body["freezes"])
    _check_yanks(state)
    _read_stored(state, body["stored"])
    return state


def _read_teams_and_tokens(state: State, body: dict) -> None:
    for team_id in _list(body["teams"]):
        if not is_id(team_id) or team_id in state.teams:
            _bad()
        state.teams.add(team_id)
    for entry in _list(body["callers"]):
        entry = _obj(entry, ("caller", "token"))
        caller, token = entry["caller"], _token(entry["token"])
        if (not isinstance(caller, str) or caller in state.caller_token
                or token in state.token_owner):
            _bad()
        state.caller_token[caller] = token
        state.token_owner[token] = caller
    expected = {FEED, SCANNER, OPS} | {team_caller(t) for t in state.teams}
    if state.caller_token and set(state.caller_token) != expected:
        _bad()
    if not state.caller_token and state.teams:
        _bad()
    for token in _list(body["tokens_ever"]):
        if _token(token) in state.tokens_ever:
            _bad()
        state.tokens_ever.add(token)
    if not set(state.token_owner) <= state.tokens_ever:
        _bad()


def _read_releases(state: State, entries: Any) -> None:
    for entry in _list(entries):
        entry = _obj(entry, ("ecosystem", "package", "version", "day", "yanked_day"))
        if not is_ecosystem(entry["ecosystem"]) or not is_package_name(entry["package"]):
            _bad()
        version = parse_version(entry["ecosystem"], entry["version"])
        yanked = entry["yanked_day"]
        if (version is None or not is_day(entry["day"])
                or (yanked is not None and (not is_day(yanked) or yanked < entry["day"]))):
            _bad()
        if not state.add_release((entry["ecosystem"], entry["package"]), entry["version"], version,
                                 entry["day"], yanked):
            _bad()


def _read_deployments(state: State, entries: Any) -> None:
    for entry in _list(entries):
        entry = _obj(entry, ("deployment_id", "team_id", "criticality", "windows", "running",
                             "last_scan_day"))
        deployment_id = entry["deployment_id"]
        if (not is_id(deployment_id) or deployment_id in state.deployments
                or not is_id(entry["team_id"]) or entry["team_id"] not in state.teams
                or not is_criticality(entry["criticality"])
                or not is_windows(entry["windows"])):
            _bad()
        last = entry["last_scan_day"]
        if last is not None and not is_day(last):
            _bad()
        deployment = Deployment(deployment_id, entry["team_id"], entry["criticality"],
                                list(entry["windows"]))
        running = {}
        for item in _list(entry["running"]):
            item = _obj(item, ("ecosystem", "package", "version"))
            if not is_ecosystem(item["ecosystem"]) or not is_package_name(item["package"]):
                _bad()
            package = (item["ecosystem"], item["package"])
            version = parse_version(item["ecosystem"], item["version"])
            if version is None or package in running or not state.is_released(package, version):
                _bad()
            running[package] = Running(item["version"], version)
        if running and last is None:
            _bad()
        state.deployments[deployment_id] = deployment
        if running:
            state.set_running(deployment, running, last)
        deployment.last_scan_day = last
    state.sorted_deployment_ids = sorted(state.deployments)


def _read_advisories(state: State, entries: Any) -> None:
    for entry in _list(entries):
        entry = _obj(entry, ("advisory_id", "ecosystem", "package", "ranges", "severity",
                             "likelihood", "published_day", "exploited_day"))
        command = schema.advisory_body({
            "advisory_id": entry["advisory_id"], "ecosystem": entry["ecosystem"],
            "package": entry["package"],
            "ranges": entry["ranges"], "severity": entry["severity"],
            "likelihood": entry["likelihood"], "day": entry["published_day"]})
        exploited = entry["exploited_day"]
        if command.advisory_id in state.advisories or (exploited is not None and not is_day(exploited)):
            _bad()
        advisory = Advisory.from_command(command)
        advisory.exploited_day = exploited
        state.add_advisory(advisory)


def _read_exposures(state: State, entries: Any) -> None:
    for entry in _list(entries):
        entry = _obj(entry, ("deployment_id", "advisory_id", "opened_day", "fix_by"))
        if not is_id(entry["deployment_id"]) or not is_id(entry["advisory_id"]):
            _bad()
        deployment = state.deployments.get(entry["deployment_id"])
        advisory = state.advisories.get(entry["advisory_id"])
        if deployment is None or advisory is None or not is_day(entry["opened_day"]):
            _bad()
        opened = state.open_exposures.setdefault(deployment.deployment_id, {})
        if (advisory.advisory_id in opened
                or entry["fix_by"] != exposures.fix_by_day(entry["opened_day"], advisory.severity)):
            _bad()
        opened[advisory.advisory_id] = Exposure(entry["opened_day"], entry["fix_by"])
    for deployment_id, deployment in state.deployments.items():     # exactly what holds is open
        holding = {a.advisory_id for p, running in deployment.running.items()
                   for a in state.advisories_by_package.get(p, ()) if a.covers(running.key)}
        if holding != set(state.open_exposures.get(deployment_id, ())):
            _bad()


def _read_freezes(state: State, entries: Any) -> None:
    for entry in _list(entries):
        entry = _obj(entry, ("deployment_id", "from", "until", "day"))
        start, until, day = entry["from"], entry["until"], entry["day"]
        if (not is_id(entry["deployment_id"]) or entry["deployment_id"] not in state.deployments
                or not (is_day(start) and is_day(until) and is_day(day))
                or not day <= start <= until or day > state.highest_day):
            _bad()
        state.freezes.setdefault(entry["deployment_id"], []).append((start, until, day))


def _check_yanks(state: State) -> None:
    """A release is yanked on a day the service has accepted."""
    for by_version in state.releases.values():
        for release in by_version.values():
            if release.yanked_day is not None and release.yanked_day > state.highest_day:
                _bad()


def _read_plans(state: State, entries: Any) -> None:
    for entry in _list(entries):
        entry = _obj(entry, ("day", "slots", "upgrades"))
        day, slots = entry["day"], entry["slots"]
        if not is_day(day) or day in state.plans or not is_int(slots) or not 0 <= slots <= schema.MAX_SLOTS:
            _bad()
        upgrades = []
        for item in _list(entry["upgrades"]):
            item = _obj(item, ("deployment_id", "ecosystem", "package", "version"))
            if (not is_id(item["deployment_id"]) or item["deployment_id"] not in state.deployments
                    or not is_ecosystem(item["ecosystem"])
                    or not is_package_name(item["package"])
                    or parse_version(item["ecosystem"], item["version"]) is None):
                _bad()
            upgrades.append(dict(item))
        state.plans[day] = {"day": day, "slots": slots, "upgrades": upgrades}


def _read_stored(state: State, entries: Any) -> None:
    for entry in _list(entries):
        entry = _obj(entry, ("caller", "key", "request_id", "body", "status", "payload"))
        caller, key = entry["caller"], entry["key"]
        status, payload = entry["status"], entry["payload"]
        if (not isinstance(caller, str) or caller not in state.caller_token or not isinstance(key, str)
                or not 1 <= len(key) <= MAX_KEY_LENGTH or (caller, key) in state.stored
                or not isinstance(entry["request_id"], str) or not isinstance(entry["body"], str)
                or not is_int(status) or not 100 <= status <= 599
                or (payload is not None and not isinstance(payload, dict))):
            _bad()
        state.stored[(caller, key)] = StoredResponse(entry["request_id"], entry["body"], status, payload)


# ==================================================================== the files ====
def _dump(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def journal_line(request: Any, result: Optional[dict] = None) -> bytes:
    """One journal line for a request: its checksum, a space, the JSON, a newline.

    ``request`` is a ``service.Request``; this module does not import the service, which
    imports it for the transfer document.  ``result`` is what replay must not compute again
    (the plan an accepted ``POST /plans`` answered), or None.
    """
    payload = _dump([request.method, request.path, request.query, list(request.authorization),
                     list(request.idempotency_key),
                     request.body.decode("utf-8", "surrogateescape"), result])
    return b"%08x %s\n" % (zlib.crc32(payload), payload)


def _parse_line(line: bytes, make_request: Any) -> Optional[tuple[Any, Optional[dict]]]:
    """The request and the kept result on a journal line (without its newline); None when the
    line is damaged.  A line written before results were kept has six fields: no result."""
    checksum, space, payload = line.partition(b" ")
    try:
        if not space or len(checksum) != 8 or int(checksum, 16) != zlib.crc32(payload):
            return None
        fields = json.loads(payload.decode("ascii"))
        if not isinstance(fields, list) or len(fields) not in (6, 7):
            return None
        method, path, query, authorization, keys, body = fields[:6]
        result = fields[6] if len(fields) == 7 else None
        if not (isinstance(method, str) and isinstance(path, str) and isinstance(query, str)
                and isinstance(body, str) and isinstance(authorization, list)
                and isinstance(keys, list) and (result is None or isinstance(result, dict))):
            return None
        return make_request(method, path, tuple(authorization), tuple(keys),
                            body.encode("utf-8", "surrogateescape"), query), result
    except (ValueError, UnicodeError):
        return None


class Store:
    """The files of one ``DATA_DIR``: recover them, then append and checkpoint."""

    def __init__(self, directory: str) -> None:
        self.directory = directory
        self.generation = 0
        # The journal is a file descriptor written with one unbuffered ``os.write`` per line:
        # when ``append`` returns the line is in the operating system, which keeps it if this
        # process is killed.  A background thread runs ``os.fsync`` about every SYNC_INTERVAL
        # seconds when lines were added, so a stalled disk never delays an answer; a host
        # power loss can lose the last interval of answered writes (DESIGN ADR-6, risk K6).
        # ``_lock`` guards the descriptor and ``_dirty``; ``_sync_lock`` is held while the
        # descriptor is flushed, swapped or closed, so it is never closed under an fsync.
        # Order of taking: ``_sync_lock``, then ``_lock``.
        self._fd: Optional[int] = None
        self._lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._dirty = False
        self._stop = threading.Event()
        self._syncer: Optional[threading.Thread] = None

    # ------------------------------------------------------------ paths ----
    def _snapshot(self, generation: int) -> str:
        return os.path.join(self.directory, "snapshot-%d.json" % generation)

    def _journal_path(self, generation: int) -> str:
        return os.path.join(self.directory, "journal-%d.log" % generation)

    def _sync_directory(self) -> None:
        if os.name != "posix":
            return                       # a directory cannot be opened for sync here
        fd = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    # --------------------------------------------------------- recovery ----
    def recover(self, service: Any, make_request: Any) -> int:
        """Load the saved state into ``service`` and open the journal; returns the lines replayed.

        ``make_request`` builds a ``service.Request`` from its six fields.  Raises
        StorageError when the directory cannot be used, when its data is damaged, or when its
        snapshot was written by the first service (document version 1).  The snapshot is read
        first, so a directory of the first service is refused with every file left as it was; a
        damaged journal line is found later, after an unfinished ``.tmp`` file has been removed.
        """
        try:
            os.makedirs(self.directory, exist_ok=True)
            names = os.listdir(self.directory)
            snapshots = sorted(int(m.group(1)) for n in names if (m := _SNAPSHOT_RE.fullmatch(n)))
            self.generation = snapshots[-1] if snapshots else 0
            if snapshots:                   # first, so that a directory refused here is left as it was
                service.state = self._load_snapshot(self.generation)
            for name in names:
                if name.endswith(".tmp"):
                    os.remove(os.path.join(self.directory, name))      # an unfinished checkpoint
            replayed = self._replay(service, make_request)
            self._remove_older(self.generation, names)
            self._fd = self._open_journal(self.generation)
        except OSError as exc:
            raise StorageError("cannot use the data directory %s: %s" % (self.directory, exc)) from exc
        if replayed:
            self.checkpoint(service.state)         # so the next start does not replay them again
        self._syncer = threading.Thread(target=self._sync_loop, name="journal-sync", daemon=True)
        self._syncer.start()
        return replayed

    @staticmethod
    def _open_journal_file(path: str) -> int:
        return os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)

    def _open_journal(self, generation: int) -> int:
        return self._open_journal_file(self._journal_path(generation))

    def _load_snapshot(self, generation: int) -> State:
        path = self._snapshot(generation)
        with open(path, "rb") as fh:
            raw = fh.read()
        try:
            parsed = schema.parse_json(raw)
            if (isinstance(parsed, dict) and parsed.get("format") == FORMAT
                    and is_int(parsed.get("version")) and parsed["version"] == STAGE_ONE_VERSION):
                raise StorageError(
                    "the snapshot %s was written by the first service (document version %d), whose "
                    "data directory this service does not read; export its state there and import "
                    "it here" % (path, STAGE_ONE_VERSION))
            return parse_snapshot(parsed)
        except StorageError:
            raise
        except Exception as exc:       # ApiError or anything else a damaged file can cause
            raise StorageError("the snapshot %s is damaged" % path) from exc

    def _replay(self, service: Any, make_request: Any) -> int:
        path = self._journal_path(self.generation)
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except FileNotFoundError:
            return 0
        lines = data.split(b"\n")
        tail = lines.pop()                          # what follows the last newline
        good, replayed = 0, 0
        for number, line in enumerate(lines):
            entry = _parse_line(line, make_request)
            if entry is None:
                if number == len(lines) - 1 and not tail:    # the last line, torn
                    break
                raise StorageError("line %d of %s is damaged" % (number + 1, path))
            service.replay(*entry)
            good += len(line) + 1
            replayed += 1
        if good != len(data):                       # a torn last line: cut it off
            with open(path, "r+b") as fh:
                fh.truncate(good)
                fh.flush()
                os.fsync(fh.fileno())
        return replayed

    def _remove_older(self, generation: int, names: list[str]) -> None:
        for name in names:
            match = _SNAPSHOT_RE.fullmatch(name) or _JOURNAL_RE.fullmatch(name)
            if match and int(match.group(1)) < generation:
                try:
                    os.remove(os.path.join(self.directory, name))
                except OSError:
                    pass                            # a leftover is harmless: the newest generation wins

    # ---------------------------------------------------------- writing ----
    def append(self, request: Any, result: Optional[dict] = None) -> None:
        """Write one applied request to the journal, into the operating system, at once.

        Callers hold one lock around the change and this call, so lines are in the order the
        changes were made.  ``result`` is kept with it for replay (see ``journal_line``).
        Raises StorageError when the line cannot be written; the file then has at most a
        torn last line, which the next start cuts off.
        """
        line = journal_line(request, result)
        try:
            with self._lock:
                if self._fd is None:
                    raise OSError("the journal is closed")
                view = memoryview(line)
                while view:                      # os.write may write less than all of it
                    view = view[os.write(self._fd, view):]
                self._dirty = True
        except OSError as exc:
            raise StorageError("cannot write the journal: %s" % exc) from exc

    def _sync_loop(self) -> None:
        """Flush the journal to the disk about every SYNC_INTERVAL seconds while lines are added.

        A failure is fatal: lines that were answered may not be on the disk, so nothing more is
        answered from this process.
        """
        while not self._stop.wait(SYNC_INTERVAL):
            try:
                self._sync()
            except StorageError as exc:
                print("exposure: %s" % exc, file=sys.stderr, flush=True)
                os._exit(STORAGE_EXIT)

    def _sync(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            self._dirty = False
        with self._sync_lock:
            try:
                if self._fd is not None:
                    os.fsync(self._fd)
            except OSError as exc:
                raise StorageError("cannot sync the journal: %s" % exc) from exc

    def checkpoint(self, state: State) -> None:
        """Make ``state`` the new snapshot and start an empty journal; raises StorageError."""
        generation = self.generation + 1
        final = self._snapshot(generation)
        temporary = final + ".tmp"
        try:
            with open(temporary, "wb") as fh:
                fh.write(_dump(document(state)))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temporary, final)
            journal = self._open_journal(generation)
            self._sync_directory()
        except OSError as exc:
            raise StorageError("cannot write the snapshot: %s" % exc) from exc
        with self._sync_lock:                    # nobody may be flushing the journal being closed
            with self._lock:
                old, self._fd, self.generation = self._fd, journal, generation
                self._dirty = False              # the snapshot holds every line of the old journal
            if old is not None:
                os.close(old)
        for stale in (self._snapshot(generation - 1), self._journal_path(generation - 1)):
            try:
                os.remove(stale)
            except OSError:
                pass

    def close(self) -> None:
        """Flush the journal to the disk and close it (the end of a clean shutdown).

        Raises StorageError when the flush fails.  After this, ``append`` fails.
        """
        self._stop.set()
        with self._sync_lock:
            with self._lock:
                fd, self._fd = self._fd, None
            if fd is None:
                return
            try:
                os.fsync(fd)
            except OSError as exc:
                raise StorageError("cannot sync the journal: %s" % exc) from exc
            finally:
                os.close(fd)
