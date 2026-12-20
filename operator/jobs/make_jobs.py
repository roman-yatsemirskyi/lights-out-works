"""Writes the four stage dispatches of the contest run: the task, then the stage spec verbatim.
Fixed before the run starts; the dispatcher drops each one into the inbox in order."""
import hashlib
from pathlib import Path

SPEC = Path("D:/work/df-kickoff/repo/challenges/exposure/spec")
OUT = Path(__file__).resolve().parent

TASK = """# Job: exposure-{n}

Product folder: result/stage-{n}
Frozen folders: {frozen}
Time budget: 900 min

## Task

Build stage {n} of the service specified below, as a dark-factory run: this file is the only human input for the stage. No person reads the room or answers questions. Decide within the band, write assumptions down, and deliver.

- Product repository: `result` (a git repository inside the factory root). Every commit the band makes goes there, with the committing seat as author, and the full commit id is posted in the room. Never amend or rewrite its history.
- Product folder: `result/stage-{n}`. It must be a complete service on its own: source, a `Dockerfile`, and a `RUN.md` with a command that builds and starts the service with no manual setup. Any language or framework; everything the service needs is installed while the image is built; at run time it has no outbound network.
{start}- Build this stage from this specification only. Nothing from a later stage exists yet; do not design for one.
- Acceptance: `python tools/bay.py stage {n}` (through `verify`) runs the event's sample checks for stages 1 to {n} against `result/stage-{n}` in an isolated container and must answer `claimed {n}`. The sample is a small share of the checks the judges run, and every judged check is written in the specification: before accepting, re-read every section and cover what the sample never asks. Code written to the sample checks instead of the specification fails the job.
- Plan quality: `python tools/bay.py quarter {n} --seeds <a>,<b>{profile_hint}`{profile_note} plays seeded quarters of the event's simulator against the built service and reports the quarter's loss (lower is better), or the rule the service broke. A quarter that breaks a rule, answers a request after the time limit, or reports figures that differ from what it was told is worth nothing. The specification's starting policy is the zero mark; a better planner lowers the loss.
- Run one bay request at a time. Earlier stage folders are final and are never changed.
- Deliver: when the stage is accepted (or the budget ends), `REPORT.md` with the claimed stage, the bay result ids, the final commit id, the quarter losses and every open issue, then `deliver`.

## Specification (verbatim)

"""

for n in range(1, 5):
    frozen = ", ".join(f"result/stage-{k}" for k in range(1, n)) or "none"
    start = ("" if n == 1 else
             f"- Start from the previous stage's code: `python tools/factory.py carry exposure-{n} --from result/stage-{n-1} --to result/stage-{n}`, then widen the copy to this specification. `result/stage-{n}` must keep passing stages 1 to {n-1}. The earlier stages' specifications still apply; they are in " + ", ".join(f"`jobs/exposure-{k}/job.md`" for k in range(1, n)) + ".\n")
    profiles = {3: "standard, shared, staggered", 4: "standard, shared, staggered, interrupted"}
    profile_hint = " [--profile <p>]" if n >= 3 else ""
    profile_note = f" (this stage's simulator profiles: {profiles[n]}; the judges play several)" if n >= 3 else ""
    text = TASK.format(n=n, frozen=frozen, start=start, profile_hint=profile_hint, profile_note=profile_note) + (SPEC / f"stage-{n}.md").read_text(encoding="utf-8")
    p = OUT / f"exposure-{n}.md"
    p.write_text(text, encoding="utf-8")
    print(p.name, len(text), hashlib.sha256(text.encode()).hexdigest()[:12])
