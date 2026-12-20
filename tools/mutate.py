#!/usr/bin/env python3
"""Mutation check: plant small faults in the product code and count how many the tests catch.

Run it through the factory so the result is evidence:
  python tools/factory.py verify <job> --stage R --role qa -- python tools/mutate.py --src <package> -- python -m pytest -q -x

Each mutant changes one operator or constant (< to <=, + to -, and to or, True to False,
n to n + 1, a returned value to None). The tests run once per mutant; a mutant is "caught"
when they fail. Prints every surviving mutant so the test author can close the gap.
Exit 0 when the catch rate is at least --min (default 0.8), 1 otherwise.
"""
import argparse
import ast
import copy
import subprocess
import sys
from pathlib import Path

SWAP_CMP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
            ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
SWAP_BIN = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult, ast.FloorDiv: ast.Mult, ast.Mod: ast.Mult}


def sites(tree):
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for i, op in enumerate(node.ops):
                if type(op) in SWAP_CMP:
                    out.append((node, "cmp", i))
        elif isinstance(node, ast.BinOp) and type(node.op) in SWAP_BIN:
            out.append((node, "bin", None))
        elif isinstance(node, ast.BoolOp):
            out.append((node, "bool", None))
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            out.append((node, "boolconst", None))
        elif isinstance(node, ast.Constant) and type(node.value) is int:
            out.append((node, "int", None))
        elif isinstance(node, ast.Return) and node.value is not None and not (isinstance(node.value, ast.Constant) and node.value.value is None):
            out.append((node, "return", None))
    return out


def apply(node, kind, i):
    if kind == "cmp":
        old = node.ops[i]
        node.ops[i] = SWAP_CMP[type(old)]()
        return f"{type(old).__name__} -> {type(node.ops[i]).__name__}"
    if kind == "bin":
        old = node.op
        node.op = SWAP_BIN[type(old)]()
        return f"{type(old).__name__} -> {type(node.op).__name__}"
    if kind == "bool":
        old = node.op
        node.op = ast.Or() if isinstance(old, ast.And) else ast.And()
        return f"{type(old).__name__} -> {type(node.op).__name__}"
    if kind == "boolconst":
        node.value = not node.value
        return f"{not node.value} -> {node.value}"
    if kind == "int":
        node.value += 1
        return f"{node.value - 1} -> {node.value}"
    node.value = ast.Constant(value=None)
    return "return value -> None"


def main(argv):
    if "--" not in argv:
        print(__doc__)
        return 2
    i = argv.index("--")
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", action="append", required=True)
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--min", type=float, default=0.8)
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args(argv[:i])
    test_cmd = argv[i + 1:]
    if test_cmd and test_cmd[0] in ("python", "python3"):
        test_cmd = [sys.executable] + test_cmd[1:]
    files = []
    for s in a.src:
        p = Path(s)
        files += sorted(p.rglob("*.py")) if p.is_dir() else [p]
    files = [f for f in files if "test" not in f.name]
    plan = []
    for f in files:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for n in range(len(sites(tree))):
            plan.append((f, n))
    if not plan:
        print("no mutation sites found")
        return 1
    step = max(1, len(plan) // a.limit)
    chosen = plan[::step][: a.limit]
    base = subprocess.run(test_cmd, capture_output=True, text=True, timeout=a.timeout * 3)
    if base.returncode != 0:
        print("the test suite fails before any mutation; fix it first")
        print(base.stdout[-2000:] + base.stderr[-2000:])
        return 1
    caught, survived = 0, []
    for f, n in chosen:
        original = f.read_text(encoding="utf-8")
        tree = ast.parse(original)
        node, kind, idx = sites(tree)[n]
        what = apply(node, kind, idx)
        line = getattr(node, "lineno", "?")
        try:
            f.write_text(ast.unparse(ast.fix_missing_locations(tree)), encoding="utf-8")
            try:
                r = subprocess.run(test_cmd, capture_output=True, text=True, timeout=a.timeout)
                killed = r.returncode != 0
            except subprocess.TimeoutExpired:
                killed = True
        finally:
            f.write_text(original, encoding="utf-8")
        if killed:
            caught += 1
        else:
            survived.append(f"{f.as_posix()}:{line} {what}")
    rate = caught / len(chosen)
    for s in survived:
        print(f"SURVIVED {s}")
    print(f"MUTATION: {caught} of {len(chosen)} planted faults caught ({rate:.0%}); {len(plan)} sites in {len(files)} files")
    return 0 if rate >= a.min else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
