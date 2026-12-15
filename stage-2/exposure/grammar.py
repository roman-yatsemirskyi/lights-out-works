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

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
DEFAULT_ECOSYSTEM = "plain"
MAX_VERSION_LENGTH = 64

# One comparable key per version (ADR-13).  Two keys of one ecosystem compare with ``<`` and
# ``==`` exactly as the specification orders the versions, so a key also serves as a dictionary
# key: the keys of two texts are equal exactly when the texts are the same version.  Keys of
# different ecosystems are never compared (a package is its ecosystem and its name together).
Version = tuple
# A package is its ecosystem and its name; the tuple order is the order of a deployment's packages.
PackageKey = tuple[str, str]

# A number is a non-negative integer of at most 9 digits without a leading zero, so no
# conversion to ``int`` can fail or grow.
_NUM = r"(?:0|[1-9][0-9]{0,8})"
_NUM_RE = re.compile(_NUM)
_PLAIN_RE = re.compile(r"(%s)\.(%s)\.(%s)" % (_NUM, _NUM, _NUM))
_IDENT = r"[0-9A-Za-z-]+"
_WREN_RE = re.compile(r"(%s)\.(%s)\.(%s)(?:-(%s(?:\.%s)*))?(?:\+%s(?:\.%s)*)?"
                      % (_NUM, _NUM, _NUM, _IDENT, _IDENT, _IDENT, _IDENT))
_HERON_RE = re.compile(r"(?:(%s)!)?(%s(?:\.%s){0,4})(?:(a|b|rc)(%s)|\.(post|dev)(%s))?"
                       % (_NUM, _NUM, _NUM, _NUM, _NUM))
_CRANE_RE = re.compile(r"(?:(%s):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?" % _NUM)
_LONG_DIGIT_RUN_RE = re.compile(r"[0-9]{10}")
_PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def is_int(value: Any) -> bool:
    """True for a JSON integer: an ``int`` that is not a ``bool`` (floats never get here)."""
    return type(value) is int


def is_day(value: Any) -> bool:
    """True when ``value`` is an integer from 0 to DMAX."""
    return is_int(value) and 0 <= value <= DMAX


def is_ecosystem(value: Any) -> bool:
    """True when ``value`` is the name of an ecosystem (a list or a number never is)."""
    return isinstance(value, str) and value in ECOSYSTEMS


def _plain_key(text: str) -> Optional[Version]:
    match = _PLAIN_RE.fullmatch(text)
    if match is None:
        return None
    return tuple(int(part) for part in match.groups())


def _wren_key(text: str) -> Optional[Version]:
    match = _WREN_RE.fullmatch(text)
    if match is None:
        return None
    major, minor, patch, pre = match.groups()
    if pre is None:
        return int(major), int(minor), int(patch), (1,)                # a release is newer than its pre-releases
    identifiers = []
    for identifier in pre.split("."):
        if identifier.isdigit():                                       # numeric: a number, newer than any other
            if _NUM_RE.fullmatch(identifier) is None:
                return None
            identifiers.append((1, int(identifier)))
        else:
            identifiers.append((0, identifier))                        # alphanumeric: by characters
    return int(major), int(minor), int(patch), (0, tuple(identifiers))


_HERON_RANK = {"dev": 0, "a": 1, "b": 2, "rc": 3, "post": 5}
_HERON_NO_SUFFIX = 4
_HERON_RELEASE_PARTS = 5


def _heron_key(text: str) -> Optional[Version]:
    match = _HERON_RE.fullmatch(text)
    if match is None:
        return None
    epoch, release, pre_kind, pre_number, dot_kind, dot_number = match.groups()
    numbers = [int(part) for part in release.split(".")]
    numbers += [0] * (_HERON_RELEASE_PARTS - len(numbers))             # 2, 2.0 and 2.0.0.0.0 are one release
    if pre_kind is not None:
        rank, number = _HERON_RANK[pre_kind], int(pre_number)
    elif dot_kind is not None:
        rank, number = _HERON_RANK[dot_kind], int(dot_number)
    else:
        rank, number = _HERON_NO_SUFFIX, 0
    return int(epoch) if epoch is not None else 0, tuple(numbers), rank, number


_CRANE_END = 1
_CRANE_RANK = {"~": 0, ".": 200, "+": 201}                              # "~" sorts before the end, letters after it
_CRANE_LETTER_BASE = 10                                                 # a letter ranks by its code plus this


def _crane_part_key(text: str) -> Version:
    """The key of an upstream part or a revision: runs of non-digits and digits, taken in turn.

    A non-digit run becomes the ranks of its characters followed by the end mark, so ``~`` ends
    before the end of the text and a letter after it.  A digit run becomes its number, 0 when
    absent.  The list is closed by a bare end mark.  That makes ``1.`` and ``1.0`` the same
    version and ``1.2~`` older than ``1.2``.
    """
    out: list = []
    length = len(text)
    position = 0
    while position < length:
        start = position
        while position < length and not text[position].isdigit():
            position += 1
        ranks = tuple(_CRANE_RANK[c] if c in _CRANE_RANK else ord(c) + _CRANE_LETTER_BASE
                      for c in text[start:position])
        out.append(ranks + (_CRANE_END,))
        start = position
        while position < length and text[position].isdigit():
            position += 1
        out.append(int(text[start:position]) if position > start else 0)
    out.append((_CRANE_END,))
    return tuple(out)


def _crane_key(text: str) -> Optional[Version]:
    match = _CRANE_RE.fullmatch(text)
    if match is None:
        return None
    epoch, upstream, revision = match.groups()
    if _LONG_DIGIT_RUN_RE.search(upstream) or (revision is not None and _LONG_DIGIT_RUN_RE.search(revision)):
        return None                                                    # a run of digits is at most 9 long
    return (int(epoch) if epoch is not None else 0, _crane_part_key(upstream),
            _crane_part_key(revision if revision is not None else "0"))


_KEYS = {"plain": _plain_key, "wren": _wren_key, "heron": _heron_key, "crane": _crane_key}


def parse_version(ecosystem: str, text: Any) -> Optional[Version]:
    """The comparable key of a version text of ``ecosystem``, or None when it is not a version.

    A value that is not a string, or a text of more than 64 characters, is not a version.
    """
    if not isinstance(text, str) or len(text) > MAX_VERSION_LENGTH:
        return None
    return _KEYS[ecosystem](text)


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
