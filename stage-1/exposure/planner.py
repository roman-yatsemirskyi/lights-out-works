"""The patch plan of a day: the specification's starting policy (section 14).

For a plan, list each open exposure on a deployment whose windows include the plan's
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

from bisect import bisect_right
from typing import Optional

from .exposures import weight
from .grammar import Version, version_text
from .state import Advisory, Deployment, State


def closing_version(state: State, deployment: Deployment, advisory: Advisory) -> Optional[Version]:
    """The oldest released version newer than the one ``deployment`` runs that is outside every
    range of ``advisory``; None when there is none."""
    released = state.versions_by_package.get(advisory.package, [])
    running = deployment.running[advisory.package]
    for version in released[bisect_right(released, running):]:
        if not advisory.covers(version):
            return version
    return None


def starting_policy(state: State, day: int, slots: int) -> list[dict]:
    """The upgrades of the plan for ``day``, sorted by (deployment id, package)."""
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
                               deployment_id, advisory_id, advisory.package, target))
    ranked.sort(key=lambda item: item[:3])
    chosen: dict[tuple[str, str], Version] = {}
    for _negative_weight, deployment_id, _advisory_id, package, target in ranked:
        if len(chosen) >= slots:
            break
        chosen.setdefault((deployment_id, package), target)
    return [{"deployment_id": deployment_id, "package": package, "version": version_text(version)}
            for (deployment_id, package), version in sorted(chosen.items())]
