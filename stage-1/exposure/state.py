"""The service's state: plain data, no I/O, no clock."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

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
    packages: list[dict] = field(default_factory=list)
    last_scan_day: Optional[int] = None

    def record(self) -> dict:
        """The deployment as the API shows it."""
        return {
            "deployment_id": self.deployment_id,
            "team_id": self.team_id,
            "criticality": self.criticality,
            "windows": list(self.windows),
            "packages": [dict(p) for p in self.packages],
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

    @classmethod
    def from_command(cls, cmd: AdvisoryCmd) -> "Advisory":
        """A new, unflagged advisory published on the command's day."""
        return cls(cmd.advisory_id, cmd.package, cmd.ranges, cmd.severity, cmd.likelihood, cmd.day)


@dataclass(frozen=True)
class StoredResponse:
    """What a keyed request answered, kept so that a repeat gets the same answer (section 12)."""
    request_id: str   # method and decoded path
    body: str         # canonical text of the request body
    status: int
    payload: Optional[dict]


class State:
    """Teams, callers and tokens, deployments, releases, advisories, stored responses, highest day."""

    def __init__(self) -> None:
        self.teams: set[str] = set()
        self.deployments: dict[str, Deployment] = {}
        self.token_owner: dict[str, str] = {}      # a current token -> caller id
        self.caller_token: dict[str, str] = {}     # caller id -> its current token
        self.tokens_ever: set[str] = set()         # every token any caller holds or has held
        self.releases: dict[tuple[str, str], int] = {}   # (package, version) -> release day
        self.advisories: dict[str, Advisory] = {}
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
