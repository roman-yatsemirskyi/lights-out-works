"""The patch plan of a day: ``starting_policy`` is the specification's starting policy
(section 14 with the rules of stage 2), and ``ACTIVE`` names the function that serves
``POST /plans`` (DESIGN ADR-16).

Starting policy: for a plan, list each open exposure on a deployment that is in window on
the plan's day and not frozen, and which some target would close.  A target of a package the
deployment runs is a released version that is not yanked and is newer than the one the
deployment runs; it closes an exposure when it lies outside every range of the advisory.
Rank the exposures by weight on that day, highest first; on a tie, the lower deployment id,
then the lower advisory id.  Take them in order: if the plan has no upgrade yet for that
deployment and package, add one to the oldest target that closes the exposure and keeps the
plan within ``slots``.  An exposure that no such target closes is passed over, and the walk
goes on to the end of the list.

Slots: each upgrade of a plain package takes a slot of its own; the upgrades of one wren,
heron or crane package to the same version take one slot together, on however many
deployments.  So when the slots are full, a target the plan already holds still fits.

The plan follows rules 3 and 4 of section 1: only deployments in window and not frozen, only
packages they run, only released newer versions that are not yanked, at most one upgrade per
deployment and package, at most ``slots`` slots, and fewer only when the list of closable
exposures ended.
"""
from __future__ import annotations

from bisect import bisect_right
from typing import Callable

from .exposures import weight
from .grammar import PackageKey, Version
from .state import State

PLAIN = "plain"


def _upgrade(state: State, deployment_id: str, package: PackageKey, version: Version) -> dict:
    """One upgrade of a plan; its version is written as it was released."""
    return {"deployment_id": deployment_id, "ecosystem": package[0], "package": package[1],
            "version": state.releases[package][version].text}


def _upgrade_order(upgrade: dict) -> tuple[str, str, str]:
    """Upgrades are sorted by deployment id, then ecosystem, then package."""
    return upgrade["deployment_id"], upgrade["ecosystem"], upgrade["package"]


def _targets(state: State, advisory_id: str, running: Version,
             memo: dict[tuple[str, Version], list[Version]]) -> list[Version]:
    """The keys of the targets that close an exposure of ``advisory_id`` for a deployment that
    runs the version with key ``running``, oldest first: released, not yanked, newer, and
    outside every range of the advisory.  A version written another way is the same version,
    not a newer one."""
    found = memo.get((advisory_id, running))
    if found is None:
        advisory = state.advisories[advisory_id]
        package = advisory.package_key
        released = state.versions_by_package.get(package, [])
        by_version = state.releases.get(package, {})
        found = memo[(advisory_id, running)] = [
            version for version in released[bisect_right(released, running):]
            if by_version[version].yanked_day is None and not advisory.covers(version)]
    return found


def starting_policy(state: State, day: int, slots: int) -> list[dict]:
    """The upgrades of the plan for ``day``, sorted by (deployment id, ecosystem, package)."""
    if slots <= 0:
        return []
    window = day % 7
    memo: dict[tuple[str, Version], list[Version]] = {}
    ranked = []
    for deployment_id, open_for in state.open_exposures.items():
        deployment = state.deployments[deployment_id]
        if window not in deployment.windows or state.frozen(deployment_id, day):
            continue
        for advisory_id, exposure in open_for.items():
            advisory = state.advisories[advisory_id]
            package = advisory.package_key
            targets = _targets(state, advisory_id, deployment.running[package].key, memo)
            if targets:
                ranked.append((-weight(deployment.criticality, advisory, exposure, day),
                               deployment_id, advisory_id, package, targets))
    ranked.sort(key=lambda item: item[:3])
    chosen: dict[tuple[str, PackageKey], Version] = {}
    shared: set[tuple[PackageKey, Version]] = set()   # (package, version) of non-plain upgrades
    used = 0
    for _negative_weight, deployment_id, _advisory_id, package, targets in ranked:
        if (deployment_id, package) in chosen:
            continue
        plain = package[0] == PLAIN
        if used < slots:
            target = targets[0]                   # a free slot holds any target
        elif plain:
            continue                              # a plain upgrade needs a slot of its own
        else:
            target = next((t for t in targets if (package, t) in shared), None)
            if target is None:
                continue
        chosen[(deployment_id, package)] = target
        if plain:
            used += 1
        elif (package, target) not in shared:
            shared.add((package, target))
            used += 1
    return sorted((_upgrade(state, deployment_id, package, version)
                   for (deployment_id, package), version in chosen.items()), key=_upgrade_order)


# The one planner that serves POST /plans.  Nothing else selects it (DESIGN ADR-16).
ACTIVE: Callable[[State, int, int], list[dict]] = starting_policy
