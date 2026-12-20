# Lights-Out Works: a self-improving expert factory

Seven Claude Code seats in one Band Desktop room take any written job and hand back a tested, documented project with a report. Five seats are experts that do the work; two are judges that only control and teach. Every time a judge returns work, the reason becomes a permanent rule in the playbook of the role at fault, so the next attempt, and the next job, starts with it.

**Autonomous by default, steerable when needed:** no person touches a run between the job file landing in the inbox and the hand-over in the outbox, and the operator still holds the keys to pause, stop or revoke it at any moment.

## Seats and roles

| Seat | Roles (playbooks) | Never does |
|---|---|---|
| `@lo-planner` | requirements analyst, architect, coordinator | write code or tests, judge |
| `@lo-tester` | test author | write product code, weaken a locked test |
| `@lo-builder` | developer | edit tests, accept its own work |
| `@lo-checker` | QA, release engineer | fix code, trust a summary |
| `@lo-scribe` | technical writer, security reviewer | change code |
| `@lo-judge-spec` | judge: does the work match the job? | produce work |
| `@lo-judge-quality` | judge: does the work meet its playbook? | produce work |

Eight factory roles plus two judges in seven seats: fewer processes and less token spend than one seat per role, while every hand-off that matters (tests before code, code before QA, QA before judges) still crosses a seat boundary. Why this split: [docs/BENCHMARK.md](docs/BENCHMARK.md).

## How the experts are trained before they start

1. **Mandate** (`mandates/`): who the seat is, what it owns, how it picks up and passes on work, when it says no. Generic by construction: `tools/check_mandate.py` finds no task detail in any of them.
2. **Playbook** (`playbook/`): the professional standard of each role, condensed: INVEST and Given/When/Then for the analyst; twelve-factor, hexagonal boundaries and ADRs for the architect; language standards and no-stub rules for the developer; the test pyramid, TDD, boundary values and property-based thinking for the tester; exploratory charters for QA; OWASP Top 10, secrets and dependencies for security; "run it in 60 seconds" for the writer; semantic versioning, change log and reproducible builds for release. Each ends with a self-review checklist and the typical failures we found in other factories.
3. **Self-review**: every hand-off states that the role's checklist is all true. Work should reach 5 of 5 before a judge sees it.
4. **Judges**: only a 5 passes. A return carries a finding and a generic lesson. `tools/factory.py judge` refuses a lesson that names a file, field or endpoint, so lessons transfer to any job.
5. **Lessons**: appended to `playbook/<role>.md` under "Lessons from judges" and to `factory-log/lessons.jsonl`. Seats reread their playbooks before every attempt, so the base grows and stays.

## The loop

```
job --> @lo-planner: requirements + design --> judges --> gate 0
for each stage:
  @lo-planner --> @lo-tester (tests first, red, locked) --> @lo-builder (green in a clean copy)
              --> @lo-checker (claim check, own rerun, exploratory charter)
              --> @lo-judge-spec + @lo-judge-quality (one verdict per role)
                    |-- 5/5 from both --> gate PASS --> commit --> next stage
                    `-- below 5 --> lesson into the role's playbook --> back to that seat (attempt n+1)
release: @lo-scribe (README, SECURITY) + @lo-checker (clean-room start, version, CHANGELOG) --> judges --> gate R
@lo-planner: REPORT.md + scorecard --> person
```

## Guard rails enforced by code, not by prompts

| Failure seen in other factories | Mechanism here |
|---|---|
| "Tests pass" without running them | `verify` keeps a log with exit code, test counts and a hash of every file; `claim` rejects a run if any file changed since; a judge cannot record a pass without a valid claim |
| Editing tests to make them pass | `lock-tests` hashes the tester's files; any change, deletion or new skip fails every later run until the tester relocks with a written reason |
| Loops | the same finding twice, or a third failed attempt, answers `ESCALATE`: re-plan instead of retry |
| No stop | time budget and maximum returns per job; past either, the gate answers `STOP` and the report must say what is not done |
| No memory between jobs | lessons in the playbooks, reused by every later job |
| Works only on the author's machine | the release stage builds and starts from a clean copy with network off |
| Agents leaving the sandbox | Claude Code `dontAsk` mode with deny rules, plus a Python audit-hook guard on every program the seats run (files, network, processes) |

## Safety and control: the operator's keys

- **The operator never chats with agents; tasks in, artifacts out, via folders.** The console drops the job file into `inbox/` (seats can read it, never write it) and sets up the run's Band routine: **a fixed wake-up signal every 30 min, no task content; tasks only via inbox.** A signal that arrives while the band is working changes nothing (`intake` answers BUSY); one that finds the band quiet for 20 minutes makes the coordinator re-send the missing hand-off, so a lost turn never stalls a run. The coordinator takes the job with `factory.py intake` (sha256 logged) and hands the result out with `factory.py deliver` to `outbox/<job>/`. Steering is a file too. Nothing a seat writes is ever treated as an instruction, so a seat cannot talk the operator into anything, and no prompt reaches the seats through a chat.
- The seats work only in the factory folder. Reads of key folders, `.env` files and the user profile, writes outside the folder, network, `git push`, and any change to the seats' own settings, the guard or the operator's orders are refused. Verified by an escape test: 14 attempts, all refused, and two normal actions that still work ([docs/isolation-test-3.log](docs/isolation-test-3.log)).
- The operator console lives outside the factory folder, where seats can neither read nor write: kill switch (stops every seat and every test or build they started, then proves nothing is left), pause and resume, revoke access (read-only factory) and restore, and orders on the go (add a requirement, redo a stage). Each key press is logged.
- The factory reads orders at every gate and logs each one it obeys as an intervention. The scorecard shows the count; the submission run has to show zero.
- Live status: `STATUS.md` and `factory-log/status.json` (stage, who is working, latest verdicts, returns, lessons, alarms). An alarm is raised when judges return work six times in one job, when a stage is escalated, or when the time budget runs out.

## What is in this repository

- `README.md`, `FACTORY.md`: how to read the repository, and the factory's design.
- `mandates/`, `playbook/`, `PROTOCOL.md`: what the seats are and how they work.
- `tools/factory.py`: evidence, gates, judges, lessons, limits, status and scorecard. `tools/bay.py`: the clean-room check bay. `tools/trace.py`: requirement traceability. `tools/check_mandate.py`: genericity check.
- `.factory/guard/`: the Python audit-hook guard. `.claude/settings.json`: the seats' permissions.
- `docs/`: the benchmark behind the seat split, and the isolation and operator-key test logs.
- `SCORECARD.md`: the numbers for the submitted run.
- `room.json`: the Band Desktop room transcript of the submitted run (exposure-1), downloaded unchanged.
- `usage.json`: the tokens the seats used, per model.
- `stage-1/`, `stage-2/`: each a complete Exposure service for that stage — its Dockerfile, RUN.md and source.

The run's full job artifacts, per-job logs and the cross-job `factory-log/` live in the factory workspace and are kept out of this public repository for size; the submitted run is shown in full by `room.json` and `SCORECARD.md`.
