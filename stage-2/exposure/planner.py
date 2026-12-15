"""The patch plan of a day: ``plan`` is the service's planner (DESIGN ADR-9); ``starting_policy``
is the specification's starting policy (section 14), kept as the zero mark to compare with.

Starting policy: for a plan, list each open exposure on a deployment whose windows include the plan's
day and which some released version newer than the one the deployment runs would close.
Rank them by weight on that day, highest first; on a tie, the lower deployment id, then
the lower advisory id.  Take them in order: if the plan has no upgrade yet for that
deployment and package, add one to the oldest released version newer than the one the
deployment runs that lies outside every range of that advisory.  Stop when the plan has
``slots`` upgrades or the list ends.

The plan follows rules 3 and 4 of section 1: only deployments in window, only packages
they run, only released newer versions, at most one upgrade per deployment and package,
at most ``slots`` upgrades, and fewer only when the list of closable exposures ended.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Optional

from .exposures import weight
from .grammar import PackageKey, Version
from .state import Advisory, Deployment, State


def closing_version(state: State, deployment: Deployment, advisory: Advisory) -> Optional[Version]:
    """The key of the oldest released version newer than the one ``deployment`` runs that is
    outside every range of ``advisory``; None when there is none.  A version written another
    way is the same version, not a newer one."""
    released = state.versions_by_package.get(advisory.package_key, [])
    running = deployment.running[advisory.package_key].key
    for version in released[bisect_right(released, running):]:
        if not advisory.covers(version):
            return version
    return None


EXPLOITED_X = 10_000          # the expected exploit factor of an exploited advisory (x 1000)
LIKELIHOOD_BASE = 1_000       # an advisory not yet exploited: 1000 + 9 x likelihood (x 1000)
LIKELIHOOD_FACTOR = 9
MAX_HORIZON = 7


def _horizon(windows: frozenset[int], day: int) -> int:
    """Days from ``day`` to the deployment's next window day after it (1 to 7)."""
    today = day % 7
    for ahead in range(1, MAX_HORIZON + 1):
        if (today + ahead) % 7 in windows:
            return ahead
    return MAX_HORIZON                           # unreachable: windows is never empty


def _factor(advisory: Advisory) -> int:
    """Expected exploit factor of an advisory, times 1000."""
    if advisory.exploited_day is not None:
        return EXPLOITED_X
    return LIKELIHOOD_BASE + LIKELIHOOD_FACTOR * advisory.likelihood


def _exposed_cost(advisory: Advisory, fix_by: int, day: int, horizon: int) -> int:
    """What an open exposure is expected to cost over the next ``horizon`` days (criticality 1):
    the sum over the days of severity x exploit factor x (5 on a day past its fix-by day)."""
    overdue_days = horizon if day > fix_by else max(0, horizon - 1 - (fix_by - day))
    days = horizon + 4 * overdue_days            # each overdue day counts 5, the others 1
    return advisory.severity * _factor(advisory) * days


class _PackageView:
    """What one plan needs to know about a package, worked out once (R2.1)."""

    def __init__(self, state: State, package: PackageKey) -> None:
        self.versions = state.versions_by_package.get(package, [])
        self.advisories = state.advisories_by_package.get(package, [])
        # bit i of covers[id] is set when the advisory's ranges hold the i-th released version
        self.covers: dict[str, int] = {}
        for advisory in self.advisories:
            mask = 0
            for index, version in enumerate(self.versions):
                if advisory.covers(version):
                    mask |= 1 << index
            self.covers[advisory.advisory_id] = mask


def _best_target(view: _PackageView, running: int, exposed: tuple[tuple[str, int], ...],
                 day: int, horizon: int, state: State) -> Optional[tuple[int, int]]:
    """The released version to move to, and the value of moving (criticality 1).

    ``running`` is the index of the running version, ``exposed`` the (advisory id, fix-by day)
    of the pair's open exposures.  A candidate closes at least one of them; its value is the
    expected cost of the exposures it closes less that of the exposures it opens (advisories
    that hold the candidate but not the running version).  The largest value wins, the oldest
    version on a tie.  None when no released newer version closes any of them.
    """
    advisories = state.advisories
    exposed_ids = {advisory_id for advisory_id, _fix_by in exposed}
    exposed_cost = [(view.covers[advisory_id],
                     _exposed_cost(advisories[advisory_id], fix_by, day, horizon))
                    for advisory_id, fix_by in exposed]
    opened_cost = [(view.covers[a.advisory_id], a.severity * _factor(a) * horizon)
                   for a in view.advisories if a.advisory_id not in exposed_ids]
    best: Optional[tuple[int, int]] = None
    for index in range(running + 1, len(view.versions)):
        closed_any = False
        closed = 0
        for mask, cost in exposed_cost:
            if not mask >> index & 1:
                closed_any = True
                closed += cost
        if not closed_any:
            continue
        opened = 0
        for mask, cost in opened_cost:
            if mask >> index & 1:
                opened += cost
        value = closed - opened
        if best is None or value > best[1]:
            best = (index, value)
    return best


def _upgrade(state: State, deployment_id: str, package: PackageKey, version: Version) -> dict:
    """One upgrade of a plan; its version is written as it was released."""
    return {"deployment_id": deployment_id, "ecosystem": package[0], "package": package[1],
            "version": state.releases[package][version].text}


def _upgrade_order(upgrade: dict) -> tuple[str, str, str]:
    """Upgrades are sorted by deployment id, then ecosystem, then package."""
    return upgrade["deployment_id"], upgrade["ecosystem"], upgrade["package"]


def plan(state: State, day: int, slots: int) -> list[dict]:
    """The upgrades of the plan for ``day`` (specification section 14 leaves the policy open).

    Candidates are the (deployment, package) pairs of deployments in window on ``day`` that
    have an open exposure some released newer version closes.  For each pair the version
    that closes the most expected cost without opening more is chosen; pairs are ranked by
    that value (times the deployment's criticality), then deployment id, then package, and
    the first ``slots`` are taken.  Every candidate is taken when there are at most
    ``slots`` of them, so the plan has fewer upgrades only when the candidates ended.
    Sorted by (deployment id, ecosystem, package).
    """
    views: dict[PackageKey, _PackageView] = {}
    memo: dict[tuple, Optional[tuple[int, int]]] = {}
    today = day % 7
    ranked = []
    for deployment_id, open_for in state.open_exposures.items():
        deployment = state.deployments[deployment_id]
        if today not in deployment.windows or not open_for:
            continue
        horizon = _horizon(frozenset(deployment.windows), day)
        by_package: dict[PackageKey, list[tuple[str, int]]] = {}
        for advisory_id, exposure in open_for.items():
            by_package.setdefault(state.advisories[advisory_id].package_key, []).append(
                (advisory_id, exposure.fix_by))
        for package, exposed in by_package.items():
            view = views.get(package)
            if view is None:
                view = views[package] = _PackageView(state, package)
            running = bisect_left(view.versions, deployment.running[package].key)
            signature = tuple(sorted(exposed))
            key = (package, running, horizon, signature)
            if key not in memo:
                memo[key] = _best_target(view, running, signature, day, horizon, state)
            best = memo[key]
            if best is not None:
                index, value = best
                ranked.append((-deployment.criticality * value, deployment_id, package,
                               view.versions[index]))
    ranked.sort(key=lambda item: item[:3])
    return sorted(
        (_upgrade(state, deployment_id, package, version)
         for _value, deployment_id, package, version in ranked[:slots]),
        key=_upgrade_order)


def starting_policy(state: State, day: int, slots: int) -> list[dict]:
    """The upgrades of the plan for ``day``, sorted by (deployment id, ecosystem, package)."""
    window = day % 7
    ranked = []
    for deployment_id, exposures in state.open_exposures.items():
        deployment = state.deployments[deployment_id]
        if window not in deployment.windows:
            continue
        for advisory_id, exposure in exposures.items():
            advisory = state.advisories[advisory_id]
            target = closing_version(state, deployment, advisory)
            if target is not None:
                ranked.append((-weight(deployment.criticality, advisory, exposure, day),
                               deployment_id, advisory_id, advisory.package_key, target))
    ranked.sort(key=lambda item: item[:3])
    chosen: dict[tuple[str, PackageKey], Version] = {}
    for _negative_weight, deployment_id, _advisory_id, package, target in ranked:
        if len(chosen) >= slots:
            break
        chosen.setdefault((deployment_id, package), target)
    return sorted((_upgrade(state, deployment_id, package, version)
                   for (deployment_id, package), version in chosen.items()), key=_upgrade_order)
