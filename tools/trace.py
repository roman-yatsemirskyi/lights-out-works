#!/usr/bin/env python3
"""Requirement traceability: every requirement has a stage, and later a test.

Reads REQUIREMENTS.md (lines starting with an id such as R1, R2.3), DESIGN.md
and the test files of the job in the current directory, then prints a matrix.

  python tools/trace.py            # requirements must each appear in DESIGN.md
  python tools/trace.py --tests    # ...and in at least one test file

Exit code 0 when nothing is missing, 1 otherwise.
"""
import re
import sys
from pathlib import Path

ID = re.compile(r"\bR\d+(?:\.\d+)?\b")


def main(argv):
    want_tests = "--tests" in argv
    req = Path("REQUIREMENTS.md")
    if not req.exists():
        print("missing REQUIREMENTS.md")
        return 1
    ids = []
    for line in req.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*(?:[-*]|#+)?\s*\**(R\d+(?:\.\d+)?)\b", line)
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    if not ids:
        print("REQUIREMENTS.md has no requirement ids (R1, R2, ...)")
        return 1
    design = Path("DESIGN.md").read_text(encoding="utf-8") if Path("DESIGN.md").exists() else ""
    tests = ""
    if Path("tests").is_dir():
        tests = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sorted(Path("tests").rglob("*.py")))
    in_design = set(ID.findall(design))
    in_tests = set(re.findall(r"R\d+(?:\.\d+)?", tests.replace("_", ".").upper().replace("TEST.R", "R")))
    missing = 0
    print(f"{'requirement':<12}{'design':<8}{'tests' if want_tests else ''}")
    for rid in ids:
        d = "yes" if rid in in_design else "NO"
        t = ("yes" if rid in in_tests else "NO") if want_tests else ""
        if d == "NO" or t == "NO":
            missing += 1
        print(f"{rid:<12}{d:<8}{t}")
    print(f"{len(ids)} requirements, {missing} not traced")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
