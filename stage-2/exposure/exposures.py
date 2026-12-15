"""Exposure lifecycle, weights and the summary (specification sections 9 and 11).

An exposure is one deployment exposed to one advisory: the deployment runs the
advisory's package at a version inside one of its ranges.  It opens on the day that
starts to hold (a scan day or the advisory's publication day), keeps its fix-by day for
as long as it stays open, and closes on the day it stops holding.
"""
from __future__ import annotations

from bisect import bisect_left
from typing import Iterator, Optional

from .state import Advisory, Deployment, Exposure, State

EXPLOITED_FACTOR = 10
OVERDUE_FACTOR = 5


def fix_by_day(opened_day: int, severity: int) -> int:
    """The fix-by day of an exposure opened on ``opened_day`` for an advisory of ``severity``."""
    if severity >= 90:
        return opened_day + 7
    if severity >= 70:
        return opened_day + 30
    if severity >= 40:
        return opened_day + 90
    return opened_day + 180


def sync_deployment(state: State, deployment: Deployment, day: int) -> None:
    """After a scan on ``day``: close what no longer holds, open what holds now, keep the rest."""
    holding = {
        advisory.advisory_id: advisory
        for package, running in deployment.running.items()
        for advisory in state.advisories_by_package.get(package, ())
        if advisory.covers(running.key)
    }
    current = state.open_exposures.setdefault(deployment.deployment_id, {})
    for advisory_id in [a for a in current if a not in holding]:
        del current[advisory_id]
    for advisory_id, advisory in holding.items():
        if advisory_id not in current:
            current[advisory_id] = Exposure(day, fix_by_day(day, advisory.severity))


def open_for_advisory(state: State, advisory: Advisory) -> None:
    """After an advisory is published: open an exposure for every deployment it already reaches."""
    for deployment_id in state.deployments_by_package.get(advisory.package_key, ()):
        running = state.deployments[deployment_id].running[advisory.package_key]
        if advisory.covers(running.key):
            state.open_exposures.setdefault(deployment_id, {})[advisory.advisory_id] = Exposure(
                advisory.published_day, fix_by_day(advisory.published_day, advisory.severity))


def _exploited(advisory: Advisory) -> bool:
    return advisory.exploited_day is not None


def record(state: State, deployment_id: str, advisory_id: str, exposure: Exposure) -> dict:
    """The exposure as the API shows it."""
    advisory = state.advisories[advisory_id]
    running = state.deployments[deployment_id].running[advisory.package_key]
    return {
        "deployment_id": deployment_id,
        "advisory_id": advisory_id,
        "ecosystem": advisory.ecosystem,
        "package": advisory.package,
        "version": running.text,
        "opened_day": exposure.opened_day,
        "fix_by": exposure.fix_by,
        "exploited": _exploited(advisory),
        "overdue": state.highest_day > exposure.fix_by,
    }


def _walk(state: State, deployment_ids: list[str]) -> Iterator[tuple[str, str, Exposure]]:
    """Open exposures of the given (sorted) deployments, in deployment then advisory order."""
    for deployment_id in deployment_ids:
        exposures = state.open_exposures.get(deployment_id)
        if exposures:
            for advisory_id in sorted(exposures):
                yield deployment_id, advisory_id, exposures[advisory_id]


def listing(state: State, deployment_ids: list[str], limit: int,
            after: Optional[tuple[str, str]], ecosystem: Optional[str] = None) -> tuple[list[dict], bool]:
    """One page: up to ``limit`` exposures that sort after ``after``, and whether more follow.

    ``deployment_ids`` are the deployments to list, in order.  With ``ecosystem`` only the
    exposures of packages of that ecosystem are listed; the others are skipped, not counted.
    """
    if after is not None:
        deployment_ids = deployment_ids[bisect_left(deployment_ids, after[0]):]
    page: list[dict] = []
    for deployment_id, advisory_id, exposure in _walk(state, deployment_ids):
        if after is not None and (deployment_id, advisory_id) <= after:
            continue
        if ecosystem is not None and state.advisories[advisory_id].ecosystem != ecosystem:
            continue
        if len(page) == limit:
            return page, True
        page.append(record(state, deployment_id, advisory_id, exposure))
    return page, False


def weight(criticality: int, advisory: Advisory, exposure: Exposure, day: int) -> int:
    """The weight of an open exposure on ``day``, with the criticality the deployment has then."""
    result = criticality * advisory.severity
    if advisory.exploited_day is not None and advisory.exploited_day <= day:
        result *= EXPLOITED_FACTOR
    if day > exposure.fix_by:
        result *= OVERDUE_FACTOR
    return result


def summary(state: State) -> dict:
    """The fleet as of the highest accepted day."""
    day = state.highest_day
    open_count = overdue = exploited_open = risk = 0
    for deployment_id, exposures in state.open_exposures.items():
        criticality = state.deployments[deployment_id].criticality
        for advisory_id, exposure in exposures.items():
            advisory = state.advisories[advisory_id]
            open_count += 1
            exploited_open += _exploited(advisory)
            overdue += day > exposure.fix_by
            risk += weight(criticality, advisory, exposure, day)
    return {"day": day, "open_exposures": open_count, "overdue": overdue,
            "exploited_open": exploited_open, "risk": risk}
