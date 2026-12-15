"""The service's state: plain data, no I/O, no clock."""
from __future__ import annotations

from bisect import insort
from dataclasses import dataclass, field
from typing import NamedTuple, Optional

from .grammar import PackageKey, Version, in_range
from .schema import AdvisoryCmd, RangeCmd, ResetCmd

FEED = "feed"
SCANNER = "scanner"
OPS = "ops"
TEAM_PREFIX = "team:"


def team_caller(team_id: str) -> str:
    """The caller id of a team."""
    return TEAM_PREFIX + team_id


class Running(NamedTuple):
    """What a deployment runs of one package: the version text as the latest scan wrote it,
    and its key (the same version has one key however it is written)."""
    text: str
    key: Version


@dataclass
class Release:
    """A released version of a package, as the feed wrote it, and the day it was yanked (or None)."""
    text: str
    day: int
    yanked_day: Optional[int] = None


@dataclass
class Deployment:
    deployment_id: str
    team_id: str
    criticality: int
    windows: list[int]
    running: dict[PackageKey, Running] = field(default_factory=dict)   # package -> what it runs
    last_scan_day: Optional[int] = None

    def record(self) -> dict:
        """The deployment as the API shows it, packages in order of ecosystem, then name."""
        return {
            "deployment_id": self.deployment_id,
            "team_id": self.team_id,
            "criticality": self.criticality,
            "windows": list(self.windows),
            "packages": [{"ecosystem": ecosystem, "package": package,
                          "version": self.running[(ecosystem, package)].text}
                         for ecosystem, package in sorted(self.running)],
            "last_scan_day": self.last_scan_day,
        }


@dataclass
class Advisory:
    advisory_id: str
    ecosystem: str
    package: str
    ranges: tuple[RangeCmd, ...]
    severity: int
    likelihood: int
    published_day: int
    exploited_day: Optional[int] = None

    @property
    def package_key(self) -> PackageKey:
        """The package the advisory is about: its ecosystem and its name."""
        return self.ecosystem, self.package

    def record(self) -> dict:
        """The advisory as the API shows it."""
        return {
            "advisory_id": self.advisory_id,
            "ecosystem": self.ecosystem,
            "package": self.package,
            "ranges": [{"introduced": r.introduced, "fixed": r.fixed} for r in self.ranges],
            "severity": self.severity,
            "likelihood": self.likelihood,
            "published_day": self.published_day,
            "exploited_day": self.exploited_day,
        }

    def covers(self, version: Version) -> bool:
        """True when the version with this key is inside one of the advisory's ranges."""
        return any(in_range(version, r.introduced_key, r.fixed_key) for r in self.ranges)

    @classmethod
    def from_command(cls, cmd: AdvisoryCmd) -> "Advisory":
        """A new, unflagged advisory published on the command's day."""
        return cls(cmd.advisory_id, cmd.ecosystem, cmd.package, cmd.ranges, cmd.severity,
                   cmd.likelihood, cmd.day)


@dataclass(frozen=True)
class Exposure:
    """An open exposure; its fix-by day is fixed when it opens and never changes."""
    opened_day: int
    fix_by: int


@dataclass(frozen=True)
class StoredResponse:
    """What a keyed request answered, kept so that a repeat gets the same answer (section 12)."""
    request_id: str   # method and decoded path
    body: str         # canonical text of the request body
    status: int
    payload: Optional[dict]


class State:
    """Teams, callers and tokens, deployments, releases, advisories, exposures, stored responses."""

    def __init__(self) -> None:
        self.teams: set[str] = set()
        self.deployments: dict[str, Deployment] = {}
        self.sorted_deployment_ids: list[str] = []
        self.token_owner: dict[str, str] = {}      # a current token -> caller id
        self.caller_token: dict[str, str] = {}     # caller id -> its current token
        self.tokens_ever: set[str] = set()         # every token any caller holds or has held
        self.releases: dict[PackageKey, dict[Version, Release]] = {}   # package -> version key -> release
        self.versions_by_package: dict[PackageKey, list[Version]] = {}   # released version keys, oldest first
        self.freezes: dict[str, list[tuple[int, int, int]]] = {}   # deployment -> (from, until, day) of each freeze
        self.plans: dict[int, dict] = {}           # day -> the plan made for it
        self.advisories: dict[str, Advisory] = {}
        self.advisories_by_package: dict[PackageKey, list[Advisory]] = {}
        self.deployments_by_package: dict[PackageKey, set[str]] = {}   # package -> deployments running it
        self.open_exposures: dict[str, dict[str, Exposure]] = {}   # deployment -> advisory -> exposure
        self.stored: dict[tuple[str, str], StoredResponse] = {}   # (caller id, key) -> response
        self.highest_day = 0

    @classmethod
    def from_reset(cls, cmd: ResetCmd) -> "State":
        """The state after POST /_test/reset: no releases, advisories, scans or stored responses."""
        state = cls()
        for team in cmd.teams:
            state.teams.add(team.team_id)
            state.set_token(team_caller(team.team_id), team.token)
        state.set_token(FEED, cmd.feed_token)
        state.set_token(SCANNER, cmd.scanner_token)
        state.set_token(OPS, cmd.ops_token)
        for spec in cmd.deployments:
            state.deployments[spec.deployment_id] = Deployment(
                spec.deployment_id, spec.team_id, spec.criticality, list(spec.windows))
        state.sorted_deployment_ids = sorted(state.deployments)
        return state

    def set_token(self, caller: str, token: str) -> None:
        """Make ``token`` the caller's only token; the old one becomes unknown but stays taken."""
        old = self.caller_token.get(caller)
        if old is not None:
            del self.token_owner[old]
        self.caller_token[caller] = token
        self.token_owner[token] = caller
        self.tokens_ever.add(token)

    def raise_day(self, day: int) -> None:
        """Record an accepted day (the highest accepted day only ever rises)."""
        if day > self.highest_day:
            self.highest_day = day

    def frozen(self, deployment_id: str, day: int) -> bool:
        """True when ``day`` lies in the span, ends included, of one of the deployment's freezes."""
        return any(start <= day <= until for start, until, _day in self.freezes.get(deployment_id, ()))

    def is_released(self, package: PackageKey, version: Version) -> bool:
        """True when the package has a release that is the same version as ``version``."""
        return version in self.releases.get(package, ())

    def add_release(self, package: PackageKey, text: str, version: Version, day: int,
                    yanked_day: Optional[int] = None) -> bool:
        """Record a release; False (nothing recorded) when the package has that version already,
        however the text is written."""
        by_version = self.releases.setdefault(package, {})
        if version in by_version:
            return False
        by_version[version] = Release(text, day, yanked_day)
        insort(self.versions_by_package.setdefault(package, []), version)
        return True

    def add_advisory(self, advisory: Advisory) -> None:
        """Record a new advisory and index it by package."""
        self.advisories[advisory.advisory_id] = advisory
        self.advisories_by_package.setdefault(advisory.package_key, []).append(advisory)

    def set_running(self, deployment: Deployment, running: dict[PackageKey, Running], day: int) -> None:
        """Replace what a deployment runs (a scan) and keep the package index in step."""
        for package in deployment.running.keys() - running.keys():
            self.deployments_by_package[package].discard(deployment.deployment_id)
        for package in running:
            self.deployments_by_package.setdefault(package, set()).add(deployment.deployment_id)
        deployment.running = running
        deployment.last_scan_day = day
