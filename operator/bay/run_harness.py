"""Run the event harness on Windows unchanged, fixing one thing: in isolated mode it hands
the Linux runner container a test path built with Windows separators
(challenges\\<track>\\test\\stage_N), which pytest inside the container cannot find.
This wrapper rewrites only arguments that start with "challenges\\" to forward slashes.

Usage: run_harness.py <kickoff checkout> <harness args...>
"""
import os
import subprocess
import sys

kickoff = os.path.abspath(sys.argv[1])
os.chdir(kickoff)
sys.path.insert(0, kickoff)

_orig_run = subprocess.run


def _run(cmd, *args, **kwargs):
    if isinstance(cmd, (list, tuple)):
        cmd = [c.replace("\\", "/") if isinstance(c, str) and c.startswith("challenges\\") else c for c in cmd]
    return _orig_run(cmd, *args, **kwargs)


subprocess.run = _run

from harness.cli import main  # noqa: E402

sys.argv = ["harness", *sys.argv[2:]]
sys.exit(main())
