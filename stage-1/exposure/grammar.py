"""Value grammar of the specification: days, versions, names, ids, windows.

Every pattern is matched with ``re.fullmatch`` on explicit ASCII classes: ``$`` would
accept a trailing newline and ``\\d`` would accept other scripts' digits.
"""
from __future__ import annotations

import re
from typing import Any, Optional

# The largest accepted day (assumption Q7): every value derived from a day (fix-by day,
# planner horizon) then still fits the runtime's integer-to-text limit of 4,300 digits.
DMAX = 10 ** 4000 - 1

Version = tuple[int, int, int]

_VERSION_RE = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")
_PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def is_int(value: Any) -> bool:
    """True for a JSON integer: an ``int`` that is not a ``bool`` (floats never get here)."""
    return type(value) is int


def is_day(value: Any) -> bool:
    """True when ``value`` is an integer from 0 to DMAX."""
    return is_int(value) and 0 <= value <= DMAX


def parse_version(text: Any) -> Optional[Version]:
    """The (major, minor, patch) of a version text, or None when it is not a version.

    Components compare as numbers, so tuples order versions as the specification does.
    """
    if not isinstance(text, str):
        return None
    match = _VERSION_RE.fullmatch(text)
    if match is None:
        return None
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch)


def version_text(version: Version) -> str:
    """The text of a version (components have no leading zeros, so this is the original text)."""
    return "%d.%d.%d" % version


def in_range(version: Version, introduced: Optional[Version], fixed: Optional[Version]) -> bool:
    """True when ``version`` is at least ``introduced`` (if given) and older than ``fixed`` (if given)."""
    return (introduced is None or version >= introduced) and (fixed is None or version < fixed)


def is_package_name(value: Any) -> bool:
    """True when ``value`` is a package name."""
    return isinstance(value, str) and _PACKAGE_RE.fullmatch(value) is not None


def is_id(value: Any) -> bool:
    """True when ``value`` is a team, deployment or advisory id."""
    return isinstance(value, str) and _ID_RE.fullmatch(value) is not None


def is_criticality(value: Any) -> bool:
    """True when ``value`` is an integer from 1 to 5."""
    return is_int(value) and 1 <= value <= 5


def is_windows(value: Any) -> bool:
    """True when ``value`` is a non-empty list of distinct integers from 0 to 6."""
    return (
        isinstance(value, list)
        and 0 < len(value) <= 7
        and all(is_int(w) and 0 <= w <= 6 for w in value)
        and len(set(value)) == len(value)
    )
