"""The service's state: plain data, no I/O, no clock."""
from __future__ import annotations

from bisect import insort
from dataclasses import dataclass, field
from typing import Optional

from .grammar import Version, in_range, version_text
from .schema import AdvisoryCmd, RangeCmd, ResetCmd

FEED = "feed"
SCANNER = "scanner"
OPS = "ops"
TEAM_PREFIX = "team:"


def team_caller(team_id: str) -> str:
    """The caller id of a team."""
    return TEAM_PREFIX + team_id


@dataclass
class Deployment:
    deployment_id: str
    team_id: str
    criticality: int
    windows: list[int]
    running: dict[str, Version] = field(default_factory=dict)   # package -> version it runs
    last_scan_day: Optional[int] = None

    def record(self) -> dict:
        """The deployment as the API shows it, packages in package order."""
        return {
            "deployment_id": self.deployment_id,
            "team_id": self.team_id,
            "criticality": self.criticality,
            "windows": list(self.windows),
            "packages": [{"package": p, "version": version_text(self.running[p])}
                         for p in sorted(self.running)],
            "last_scan_day": self.last_scan_day,
        }


@dataclass
class Advisory:
    advisory_id: str
    package: str
    ranges: tuple[RangeCmd, ...]
    severity: int
    likelihood: int
    published_day: int
    exploited_day: Optional[int] = None

    def record(self) -> dict:
        """The advisory as the API shows it."""
        return {
            "advisory_id": self.advisory_id,
            "package": self.package,
            "ranges": [{"introduced": r.introduced, "fixed": r.fixed} for r in self.ranges],
            "severity": self.severity,
            "likelihood": self.likelihood,
            "published_day": self.published_day,
            "exploited_day": self.exploited_day,
        }

    def covers(self, version: Version) -> bool:
        """True when ``version`` is inside one of the advisory's ranges."""
        return any(in_range(version, r.introduced_key, r.fixed_key) for r in self.ranges)

    @classmethod
    def from_command(cls, cmd: AdvisoryCmd) -> "Advisory":
        """A new, unflagged advisory published on the command's day."""
        return cls(cmd.advisory_id, cmd.package, cmd.ranges, cmd.severity, cmd.likelihood, cmd.day)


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
        self.releases: dict[tuple[str, str], int] = {}   # (package, version) -> release day
        self.versions_by_package: dict[str, list[Version]] = {}   # released versions, oldest first
        self.plans: dict[int, dict] = {}           # day -> the plan made for it
        self.advisories: dict[str, Advisory] = {}
        self.advisories_by_package: dict[str, list[Advisory]] = {}
        self.deployments_by_package: dict[str, set[str]] = {}   # package -> deployments running it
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

    def add_release(self, package: str, version: Version, day: int) -> bool:
        """Record a release; False (nothing recorded) when that package and version exist."""
        text = version_text(version)
        if (package, text) in self.releases:
            return False
        self.releases[(package, text)] = day
        insort(self.versions_by_package.setdefault(package, []), version)
        return True

    def add_advisory(self, advisory: Advisory) -> None:
        """Record a new advisory and index it by package."""
        self.advisories[advisory.advisory_id] = advisory
        self.advisories_by_package.setdefault(advisory.package, []).append(advisory)

    def set_running(self, deployment: Deployment, running: dict[str, Version], day: int) -> None:
        """Replace what a deployment runs (a scan) and keep the package index in step."""
        for package in deployment.running.keys() - running.keys():
            self.deployments_by_package[package].discard(deployment.deployment_id)
        for package in running:
            self.deployments_by_package.setdefault(package, set()).add(deployment.deployment_id)
        deployment.running = running
        deployment.last_scan_day = day
