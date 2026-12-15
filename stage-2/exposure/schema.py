"""Request validators: raw bytes or parsed JSON in, a normalised command or a 422 out.

A body, or an object inside it, with a member that is not named for it is refused,
as is a missing member, a wrong type or a value out of range.  The one exception is the
form of the dashboard (``dashboard_form``, DESIGN ADR-17): it is an urlencoded form, a
field it does not list is ignored and a missing field counts as empty; a listed field
given twice, a value outside its values and text that is not UTF-8 are refused.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, NoReturn, Optional
from urllib.parse import parse_qsl, unquote

from .errors import validation_failed
from .grammar import (DEFAULT_ECOSYSTEM, PackageKey, is_criticality, is_day, is_ecosystem, is_id, is_int,
                      is_package_name, is_windows, parse_version, Version)

MAX_RANGES = 10
MAX_KEY_LENGTH = 200


# ---------------------------------------------------------------- commands ----
@dataclass(frozen=True)
class ReleaseCmd:
    ecosystem: str
    package: str
    version: str
    version_key: Version
    day: int


@dataclass(frozen=True)
class YankCmd:
    ecosystem: str
    package: str
    version: str
    version_key: Version
    day: int


@dataclass(frozen=True)
class FreezeCmd:
    """A freeze of a deployment on every day from ``start`` to ``until``, asked for on ``day``."""
    deployment_id: str
    start: int
    until: int
    day: int


@dataclass(frozen=True)
class RangeCmd:
    introduced: Optional[str]
    fixed: Optional[str]
    introduced_key: Optional[Version]
    fixed_key: Optional[Version]


@dataclass(frozen=True)
class AdvisoryCmd:
    advisory_id: str
    ecosystem: str
    package: str
    ranges: tuple[RangeCmd, ...]
    severity: int
    likelihood: int
    day: int


@dataclass(frozen=True)
class ExploitedCmd:
    day: int


@dataclass(frozen=True)
class ScanCmd:
    """A scan: the day and every (package, version text, version key) the deployment runs,
    in order of ecosystem, then package name."""
    day: int
    packages: tuple[tuple[PackageKey, str, Version], ...]


@dataclass(frozen=True)
class ChangeCmd:
    day: int
    criticality: Optional[int]
    windows: Optional[tuple[int, ...]]


@dataclass(frozen=True)
class ExposureQuery:
    limit: int
    after: Optional[tuple[str, str]]
    deployment_id: Optional[str]
    ecosystem: Optional[str]


@dataclass(frozen=True)
class PlanCmd:
    day: int
    slots: int


@dataclass(frozen=True)
class TokenCmd:
    """Give a new token to a team (``team_id``) or to the feed / scanner (``role``)."""
    team_id: Optional[str]
    role: Optional[str]
    token: str
    day: int


@dataclass(frozen=True)
class TeamSpec:
    team_id: str
    token: str


@dataclass(frozen=True)
class DeploymentSpec:
    deployment_id: str
    team_id: str
    criticality: int
    windows: tuple[int, ...]


@dataclass(frozen=True)
class ResetCmd:
    teams: tuple[TeamSpec, ...]
    deployments: tuple[DeploymentSpec, ...]
    feed_token: str
    scanner_token: str
    ops_token: str


# ------------------------------------------------------------------ parsing ----
def _no_duplicate_names(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate member name")
        result[name] = value
    return result


def _reject_constant(_name: str) -> NoReturn:
    raise ValueError("NaN and Infinity are not JSON")


def _reject_float(_text: str) -> NoReturn:
    raise ValueError("numbers with a fraction or an exponent are not integers")


def parse_json(raw: bytes) -> Any:
    """Parse a request body as strict JSON.

    Raises ApiError 422 for invalid UTF-8, malformed JSON, repeated member names, NaN,
    Infinity, numbers that are not plain integers, integers too long to convert, and
    nesting too deep to parse.
    """
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_no_duplicate_names,
            parse_constant=_reject_constant,
            parse_float=_reject_float,
        )
    except (ValueError, RecursionError):
        raise validation_failed("the body is not valid JSON of the expected kind") from None


def canonical(value: Any) -> str:
    """The text that two bodies share exactly when they are the same JSON value."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


# --------------------------------------------------------------- primitives ----
def _object(body: Any, required: set[str], optional: frozenset[str] = frozenset()) -> dict:
    if not isinstance(body, dict):
        raise validation_failed("the body must be a JSON object")
    unknown = set(body) - required - optional
    if unknown:
        raise validation_failed("the body has a member that is not named for it")
    if not required <= set(body):
        raise validation_failed("the body lacks a required member")
    return body


def _day(value: Any) -> int:
    if not is_day(value):
        raise validation_failed("day must be an integer from 0 up to the largest accepted day")
    return value


def _token(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise validation_failed("a token must be a non-empty string")
    return value


def _id(value: Any, what: str) -> str:
    if not is_id(value):
        raise validation_failed("%s must be 1 to 64 of A-Z a-z 0-9 _ . : -" % what)
    return value


def _package(value: Any) -> str:
    if not is_package_name(value):
        raise validation_failed("package must be a package name")
    return value


def _ecosystem(obj: dict) -> str:
    """The ecosystem a body names; a body that leaves it out names ``plain``."""
    if "ecosystem" not in obj:
        return DEFAULT_ECOSYSTEM
    if not is_ecosystem(obj["ecosystem"]):
        raise validation_failed("ecosystem must be plain, wren, heron or crane")
    return obj["ecosystem"]


def _version(ecosystem: str, value: Any) -> tuple[str, Version]:
    key = parse_version(ecosystem, value)
    if key is None:
        raise validation_failed("a version must be a version of its ecosystem, of at most 64 characters")
    return value, key


# ----------------------------------------------------------------- endpoints ----
def validate_idempotency_key(values: tuple[str, ...]) -> str:
    """The Idempotency-Key header: exactly one value of 1 to 200 characters after trimming."""
    if len(values) != 1:
        raise validation_failed("an Idempotency-Key header of 1 to 200 characters is required")
    key = values[0].strip(" \t")
    if not 1 <= len(key) <= MAX_KEY_LENGTH:
        raise validation_failed("an Idempotency-Key header of 1 to 200 characters is required")
    return key


def release_body(body: Any) -> ReleaseCmd:
    """Validate the body of POST /releases."""
    obj = _object(body, {"package", "version", "day"}, frozenset({"ecosystem"}))
    ecosystem = _ecosystem(obj)
    package = _package(obj["package"])
    version, key = _version(ecosystem, obj["version"])
    return ReleaseCmd(ecosystem, package, version, key, _day(obj["day"]))


def yank_body(body: Any) -> YankCmd:
    """Validate the body of POST /yanks (the members of a release, ``ecosystem`` optional)."""
    obj = _object(body, {"package", "version", "day"}, frozenset({"ecosystem"}))
    ecosystem = _ecosystem(obj)
    package = _package(obj["package"])
    version, key = _version(ecosystem, obj["version"])
    return YankCmd(ecosystem, package, version, key, _day(obj["day"]))


def freeze_body(body: Any) -> FreezeCmd:
    """Validate the body of POST /freezes: ``from`` is at least ``day`` and ``until`` at least ``from``."""
    obj = _object(body, {"deployment_id", "from", "until", "day"})
    deployment_id = _id(obj["deployment_id"], "deployment_id")
    start, until, day = obj["from"], obj["until"], obj["day"]
    if not (is_day(start) and is_day(until) and is_day(day)):
        raise validation_failed("from, until and day must be integers from 0 up to the largest accepted day")
    if not day <= start <= until:
        raise validation_failed("from must be at least day, and until at least from")
    return FreezeCmd(deployment_id, start, until, day)


def _range(value: Any, ecosystem: str) -> RangeCmd:
    obj = _object(value, {"introduced", "fixed"})
    ends: list[Optional[tuple[str, Version]]] = []
    for name in ("introduced", "fixed"):
        ends.append(None if obj[name] is None else _version(ecosystem, obj[name]))
    introduced, fixed = ends
    if introduced is not None and fixed is not None and not introduced[1] < fixed[1]:
        raise validation_failed("introduced must be older than fixed")
    return RangeCmd(introduced[0] if introduced else None, fixed[0] if fixed else None,
                    introduced[1] if introduced else None, fixed[1] if fixed else None)


def advisory_body(body: Any) -> AdvisoryCmd:
    """Validate the body of POST /advisories."""
    obj = _object(body, {"advisory_id", "package", "ranges", "severity", "likelihood", "day"},
                  frozenset({"ecosystem"}))
    ecosystem = _ecosystem(obj)
    advisory_id = _id(obj["advisory_id"], "advisory_id")
    package = _package(obj["package"])
    ranges = obj["ranges"]
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= MAX_RANGES:
        raise validation_failed("ranges must be a list of 1 to 10 ranges")
    parsed = tuple(_range(r, ecosystem) for r in ranges)
    severity, likelihood = obj["severity"], obj["likelihood"]
    if not is_int(severity) or not 0 <= severity <= 100:
        raise validation_failed("severity must be an integer from 0 to 100")
    if not is_int(likelihood) or not 0 <= likelihood <= 1000:
        raise validation_failed("likelihood must be an integer from 0 to 1000")
    return AdvisoryCmd(advisory_id, ecosystem, package, parsed, severity, likelihood, _day(obj["day"]))


def exploited_body(body: Any) -> ExploitedCmd:
    """Validate the body of POST /advisories/{id}/exploited."""
    return ExploitedCmd(_day(_object(body, {"day"})["day"]))


MAX_SLOTS = 1000


def plan_body(body: Any) -> PlanCmd:
    """Validate the body of POST /plans: a day and slots, an integer from 0 to 1,000."""
    obj = _object(body, {"day", "slots"})
    slots = obj["slots"]
    if not is_int(slots) or not 0 <= slots <= MAX_SLOTS:
        raise validation_failed("slots must be an integer from 0 to 1000")
    return PlanCmd(_day(obj["day"]), slots)


def scan_body(body: Any) -> ScanCmd:
    """Validate the body of POST /deployments/{id}/scans.

    A package (its ecosystem and its name together) may be listed once, however its version
    is written; the entries are returned in order of ecosystem, then package name.
    """
    obj = _object(body, {"day", "packages"})
    day = _day(obj["day"])
    if not isinstance(obj["packages"], list):
        raise validation_failed("packages must be a list")
    seen: dict[PackageKey, tuple[PackageKey, str, Version]] = {}
    for entry in obj["packages"]:
        item = _object(entry, {"package", "version"}, frozenset({"ecosystem"}))
        ecosystem = _ecosystem(item)
        package = _package(item["package"])
        version, key = _version(ecosystem, item["version"])
        if (ecosystem, package) in seen:
            raise validation_failed("a package may be listed once")
        seen[(ecosystem, package)] = ((ecosystem, package), version, key)
    return ScanCmd(day, tuple(seen[name] for name in sorted(seen)))


def change_body(body: Any) -> ChangeCmd:
    """Validate the body of POST /deployments/{id}/changes: a day and criticality and/or windows."""
    obj = _object(body, {"day"}, frozenset({"criticality", "windows"}))
    day = _day(obj["day"])
    if "criticality" not in obj and "windows" not in obj:
        raise validation_failed("a change names criticality, windows or both")
    criticality = windows = None
    if "criticality" in obj:
        if not is_criticality(obj["criticality"]):
            raise validation_failed("criticality must be an integer from 1 to 5")
        criticality = obj["criticality"]
    if "windows" in obj:
        if not is_windows(obj["windows"]):
            raise validation_failed("windows must be a non-empty list of distinct integers from 0 to 6")
        windows = tuple(obj["windows"])
    return ChangeCmd(day, criticality, windows)


_DIGITS_RE = re.compile(r"[0-9]+")
DEFAULT_LIMIT = 100
MAX_LIMIT = 500


def _limit(text: str) -> int:
    """The page size: ASCII digits (leading zeros allowed) read as an integer from 1 to 500.

    Leading zeros are stripped first, so a value is measured by its significant digits
    and a very long digit string is never converted.
    """
    significant = text.lstrip("0") if _DIGITS_RE.fullmatch(text) else ""
    if not significant or len(significant) > len(str(MAX_LIMIT)) or int(significant) > MAX_LIMIT:
        raise validation_failed("limit must be an integer from 1 to 500")
    return int(significant)


def exposure_query(raw: str) -> ExposureQuery:
    """Validate the query of GET /exposures.

    Values are percent-decoded once.  A parameter named twice is refused; a parameter the
    specification does not name is ignored.
    """
    values: dict[str, str] = {}
    for part in raw.split("&"):
        if not part:
            continue
        name, _, value = part.partition("=")
        name = unquote(name, errors="replace")
        if name not in ("limit", "after", "deployment_id", "ecosystem"):
            continue
        if name in values:
            raise validation_failed("a query parameter may be given once")
        values[name] = unquote(value, errors="replace")
    limit = DEFAULT_LIMIT
    if "limit" in values:
        limit = _limit(values["limit"])
    after = None
    if "after" in values:
        pieces = values["after"].split("/")
        if len(pieces) != 2 or not all(is_id(p) for p in pieces):
            raise validation_failed("after must be <deployment_id>/<advisory_id>")
        after = (pieces[0], pieces[1])
    deployment_id = values.get("deployment_id")
    if deployment_id is not None and not is_id(deployment_id):
        raise validation_failed("deployment_id must be a deployment id")
    ecosystem = values.get("ecosystem")
    if ecosystem is not None and not is_ecosystem(ecosystem):
        raise validation_failed("ecosystem must be plain, wren, heron or crane")
    return ExposureQuery(limit, after, deployment_id, ecosystem)


@dataclass(frozen=True)
class DashboardCmd:
    """The form of the dashboard page (DESIGN ADR-17), every field as the page sent it."""
    token: str          # the typed text, not trimmed
    action: str         # "", "open" or "refresh"
    ecosystem: str      # "" or an ecosystem
    last_open: str      # how the last open ended: "", "accepted" or "refused"
    kept: str           # the trimmed token of that open


DASHBOARD_FIELDS = ("token", "action", "ecosystem", "last_open", "kept")


def dashboard_form(raw: bytes) -> DashboardCmd:
    """Validate the body of POST /dashboard: the urlencoded form the page sends.

    The text must be UTF-8, a field the page has may be given once, a field it does not have is
    ignored, and a missing field counts as empty.  ``ecosystem``, ``action`` and ``last_open``
    take only the values the page gives them.
    """
    try:
        pairs = parse_qsl(raw.decode("utf-8"), keep_blank_values=True, errors="strict")
    except UnicodeDecodeError:
        raise validation_failed("the form is not UTF-8 text") from None
    values: dict[str, str] = {}
    for name, value in pairs:
        if name not in DASHBOARD_FIELDS:
            continue
        if name in values:
            raise validation_failed("a form field may be given once")
        values[name] = value
    cmd = DashboardCmd(*(values.get(name, "") for name in DASHBOARD_FIELDS))
    if cmd.action not in ("", "open", "refresh"):
        raise validation_failed("action must be open or refresh")
    if cmd.ecosystem != "" and not is_ecosystem(cmd.ecosystem):
        raise validation_failed("ecosystem must be empty, plain, wren, heron or crane")
    if cmd.last_open not in ("", "accepted", "refused"):
        raise validation_failed("last_open must be empty, accepted or refused")
    return cmd


def token_body(body: Any) -> TokenCmd:
    """Validate the body of POST /tokens: exactly one of team_id and role, plus token and day."""
    obj = _object(body, {"token", "day"}, frozenset({"team_id", "role"}))
    has_team, has_role = "team_id" in obj, "role" in obj
    if has_team == has_role:
        raise validation_failed("name exactly one of team_id and role")
    token = _token(obj["token"])
    day = _day(obj["day"])
    if has_team:
        return TokenCmd(_id(obj["team_id"], "team_id"), None, token, day)
    role = obj["role"]
    if not isinstance(role, str) or role not in ("feed", "scanner"):
        raise validation_failed("role must be feed or scanner")
    return TokenCmd(None, role, token, day)


def reset_body(body: Any) -> ResetCmd:
    """Validate the body of POST /_test/reset (ids and tokens unique, teams referenced exist)."""
    obj = _object(body, {"teams", "deployments", "feed_token", "scanner_token", "ops_token"})
    if not isinstance(obj["teams"], list) or not isinstance(obj["deployments"], list):
        raise validation_failed("teams and deployments must be lists")
    teams = []
    for entry in obj["teams"]:
        team = _object(entry, {"team_id", "token"})
        teams.append(TeamSpec(_id(team["team_id"], "team_id"), _token(team["token"])))
    deployments = []
    for entry in obj["deployments"]:
        dep = _object(entry, {"deployment_id", "team_id", "criticality", "windows"})
        if not is_criticality(dep["criticality"]):
            raise validation_failed("criticality must be an integer from 1 to 5")
        if not is_windows(dep["windows"]):
            raise validation_failed("windows must be a non-empty list of distinct integers from 0 to 6")
        deployments.append(DeploymentSpec(
            _id(dep["deployment_id"], "deployment_id"), _id(dep["team_id"], "team_id"),
            dep["criticality"], tuple(dep["windows"])))
    cmd = ResetCmd(tuple(teams), tuple(deployments), _token(obj["feed_token"]),
                   _token(obj["scanner_token"]), _token(obj["ops_token"]))
    _check_reset_uniqueness(cmd)
    return cmd


def _check_reset_uniqueness(cmd: ResetCmd) -> None:
    team_ids = [t.team_id for t in cmd.teams]
    if len(set(team_ids)) != len(team_ids):
        raise validation_failed("team ids must be unique")
    deployment_ids = [d.deployment_id for d in cmd.deployments]
    if len(set(deployment_ids)) != len(deployment_ids):
        raise validation_failed("deployment ids must be unique")
    known_teams = set(team_ids)
    if any(d.team_id not in known_teams for d in cmd.deployments):
        raise validation_failed("every deployment must belong to a listed team")
    tokens = [t.token for t in cmd.teams] + [cmd.feed_token, cmd.scanner_token, cmd.ops_token]
    if len(set(tokens)) != len(tokens):
        raise validation_failed("tokens must be unique across all callers")


