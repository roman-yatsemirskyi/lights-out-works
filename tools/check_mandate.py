#!/usr/bin/env python3
"""Check seat mandates for task-specific detail.

A mandate must stay generic: it says what a seat owns, how it picks up work,
how it passes work on and when it says no. Anything tied to one task
(endpoint paths, status codes, field names, file names, superlatives) belongs
in the job message, not in the mandate.

Usage: python tools/check_mandate.py mandates/*.md
Exit code 0 when every file is clean, 1 otherwise.
"""
import re
import sys

REQUIRED = ["## Owns", "## Picks up work", "## Passes work on", "## Says no when"]

RULES = [
    ("endpoint path", re.compile(r"(?<![\w.])/(?:[a-z0-9_{}-]+/)+[a-z0-9_{}-]*", re.I)),
    ("status code", re.compile(r"\b(?:HTTP\s*)?[1-5]\d\d\b(?=\s*(?:status|error|response|OK|Created|Not Found|Bad Request|Unauthorized|Forbidden|Conflict)|\b)", re.I)),
    ("field name in code", re.compile(r"`[^`]*(?:_|\.|\(|\[)[^`]*`")),
    ("file name", re.compile(r"\b[\w-]+\.(?:py|js|ts|go|rs|java|json|ya?ml|toml|sql|html|css)\b")),
    ("superlative", re.compile(r"\b(?:best|fastest|cheapest|simplest|most \w+|least \w+|perfect|world-class)\b", re.I)),
]

STATUS_ONLY = re.compile(r"\b(?:HTTP\s*[1-5]\d\d|[1-5]\d\d\s+(?:status|error|response))\b", re.I)


def check(path):
    findings = []
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        return [(path, 0, "unreadable", str(exc))]
    for head in REQUIRED:
        if not re.search(r"^" + re.escape(head) + r"\s*$", text, re.M):
            findings.append((path, 0, "missing section", head))
    for no, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):
            continue
        for kind, rx in RULES:
            if kind == "status code":
                hits = [m.group(0) for m in STATUS_ONLY.finditer(line)]
            else:
                hits = [m.group(0) for m in rx.finditer(line)]
            for hit in hits:
                findings.append((path, no, kind, hit.strip()))
    return findings


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    all_findings = []
    for path in argv:
        all_findings.extend(check(path))
    for path, no, kind, hit in all_findings:
        print(f"{path}:{no}: {kind}: {hit}")
    print(f"checked {len(argv)} files, {len(all_findings)} findings")
    return 1 if all_findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
