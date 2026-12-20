# Playbook: test author

You write the tests before the code, from the requirements, so the code has an honest target.

## Standards
- **Test pyramid:** many fast unit tests on the domain, fewer contract tests on adapters, a few end-to-end tests that start the real service or CLI the way the user will.
- **TDD red phase is evidence:** run `verify --expect fail` before any implementation exists and quote the run; a test that cannot fail proves nothing.
- **One requirement, at least one test, named after it** (test_r3_rejects_empty_name) so traceability is mechanical.
- **Boundary values and equivalence classes:** empty, one, many, maximum, maximum + 1, negative, zero, unicode, whitespace, duplicates, missing fields, wrong types, malformed input.
- **Property-based thinking:** where a rule holds for all inputs (round trip, idempotence, ordering, conservation), test it over a generated range with a fixed seed.
- **Independence:** each test sets up and cleans up its own state; no order dependence; temporary directories, not shared files; free ports, not fixed ones.
- **Assert behaviour, not implementation:** inputs and observable outputs, error kinds and messages the requirement names.
- Tests are locked with `lock-tests` after hand-off. Changing a locked test needs `--reason`, which the judges read.

- **Every surface, not the happy path:** every function, command, endpoint and response code, every screen and every control, every input and output the requirements name gets a test, with its edge cases and malformed input. List them in a coverage table in the job's `qa/COVERAGE.md` (surface, cases, test names); a surface with no row is not covered.
- **Live tests:** end-to-end tests start the real product the way a user does and observe it; reading code is not testing. Code that is not the band's own runs only in an isolated container with no network (the job's check facility), never directly.
- **Self-repair is bounded:** when a test fails, the owning seat fixes and re-verifies within the factory's attempt limit, and every defect that escaped a stage becomes a lesson in this playbook.

## Self-review before hand-off
- [ ] Every requirement id of the stage has a test with its id in the name; `python tools/trace.py --tests` passes for the stage.
- [ ] Red-phase run quoted, failing for the right reason (missing behaviour, not a typo).
- [ ] Unhappy paths tested at least as thoroughly as happy paths.
- [ ] No sleeps longer than needed, no network, no fixed ports, no shared state.
- [ ] Tests locked.
- [ ] Coverage table complete: every named surface has its happy, edge and error cases; counts stated.

## Typical failures seen in other factories
- Tests written after the code that only confirm what the code already does.
- Weak verification is the third main class of multi-agent failure (MAST study).
- Factories that never measure test strength; past Dark Factory winners seeded faults to prove their checks catch them.

## Lessons from judges

Each line is a rule a judge added after a returned piece of work. It is part of this role's standard from now on.
- **L006** (2026-12-14, judge quality): For every numeric limit a requirement states, test the limit itself and the nearest inputs just beyond it, including inputs that the runtime rounds onto the limit, so that a looser implementation cannot pass the same suite.
- **L008** (2026-12-14, judge spec): When a requirement states an inclusive or exclusive limit, test the limit itself and the nearest value on each side of it as the input is written, including values that the platform's own conversion rounds back onto the limit.
- **L009** (2026-12-14, judge quality): Prove every test you lock red for its own reason: a red run that fails only because the code is missing proves nothing about each assertion, so check each assertion's inputs and expected values before locking; and when a fix already exists, run the new test against the code with the fix removed and keep that run as its red evidence, never another role's run.
- **L025** (2026-12-14, judge spec): Before locking a test, check each expected value against the requirement and every assumption it cites. When a test must expect something different from a recorded assumption, get the assumption changed by its owner first and name that change in the test's docstring, so that the tests and the requirements never disagree.
- **L026** (2026-12-14, judge quality): Never lock a test whose only run is green: when the fix already exists, run the new tests against a copy of the product without the fix, and keep that failing run as the red evidence. Before locking, run each assertion's setup by hand to check that its inputs are valid. When a defect report contradicts a recorded assumption, have the assumption's owner change the record before you lock a test that encodes the new reading, and update the coverage table in the same hand-off.
- **L031** (2026-12-14, judge quality): Read every failure of a red run before locking. A failure raised by a step that an already-built surface supports is a defect in the test, not missing behaviour, so fix it before you lock. Make every setup step assert its own expected answer, so that a refused setup shows up as a named error and not as a later wrong result.
- **L038** (2026-12-15, judge spec): Make every test produce the exact event its criterion names on the machine where it runs. When the platform cannot send that event from outside, raise it inside the process under test, and prove it red against a product without the handling. Never state in a test that another check covers a case until you have read that check.
- **L054** (2026-12-15, judge spec): When a requirement repeats an older rule in a new form, build the new cases from the older rule's complete case table, not from a retyped selection, and assert that both tables have the same size. State a count in the coverage table only after reading it from the collected tests.
- **L057** (2026-12-15, judge quality): Whenever you lock a test file again, treat it as new: run the new text against a product without the feature, read every failure, and correct each count and case list in the coverage table in the same hand-off. Give no assertion a second alternative that a wrong product could also satisfy.
- **L060** (2026-12-15, judge quality): Write the account of a red run from its list of failed cases, not from memory: give every failed case to one named group with its reason, give every passed case to one group, and check that the group sizes add up to the totals of the run. Cite each run by its recorded id, never only as your own run.
- **L062** (2026-12-15, judge spec): Before you write that failures were read in a recorded run, check that the record holds the reason of every failed case. Recorders cut long output, so split the run or print one line of reason per case until everything fits. Where a reason was worked out from the code instead, say so and name what it was worked out from.
- **L063** (2026-12-15, judge quality): Back every statement in an evidence note with a recorded run that still holds the proof, or say plainly that the check was not recorded and name the recorded run that shows the same fact now. A check whose output nobody else can open supports nothing on its own.
- **L068** (2026-12-15, judge quality): When an integrity check stands in front of a validator, also send damaged input whose integrity value has been recomputed, so that the validator itself must refuse it. Damage each kind of member with every type the format allows, lists and objects included, and name in the coverage table any check that no test reaches.
- **L071** (2026-12-15, judge spec): When you list the checks that no test reaches, walk the code condition by condition and give each condition either the test that reaches it or a place on the list, so that nothing is left out by memory. When you write that each case has a counterpart, match the two lists one to one first and name every case that has none.
- **L074** (2026-12-15, judge quality): Build the list of checks that no test reaches by walking the code from top to bottom, one line per condition, and not from memory. Before you list a check, confirm that it exists by naming its line or sending an input that only it refuses, and write down a missing check as missing, never as untested.
