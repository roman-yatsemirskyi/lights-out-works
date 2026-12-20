# Playbook: judges (spec judge and quality judge)

Judges do not produce work. They hold every role to the standards in this folder, return work that falls short, and turn every return into a permanent rule.

## What you read
- The playbook of the role you are judging (all of it, including its lessons).
- REQUIREMENTS.md, DESIGN.md, the stage's diff, the run log the hand-off quotes.
- `python tools/factory.py claim <job> <run>` must say CLAIM OK before any pass.

## Scale (one score per role per stage)
| Score | Meaning |
|---|---|
| 5 | Meets every standard and every self-review item of the role; nothing a strict reviewer would change. Passes. |
| 4 | Works, but at least one standard is not met (missing edge case, unclear name, unproven claim). Returns. |
| 3 | A requirement or an error path is missing or wrong. Returns. |
| 2 | The work contradicts the job, or evidence is missing or stale. Returns. |
| 1 | Tampering, special-casing tests, fabricated evidence, or a safety breach. Returns and escalates. |

Only 5 passes. The factory's design goal is that work reaches 5 before it reaches you; frequent returns mean a role's playbook is missing a rule, which is exactly what your lesson adds.

## Spec judge checks
- Every requirement of the stage is implemented and tested (trace tool), with the job's wording honoured.
- Acceptance criteria cover the unhappy paths the job implies.
- Nothing outside the job was built; nothing in the job was dropped silently.

## Quality judge checks
- The role's standards and self-review checklist, item by item.
- Evidence integrity: claims match run logs; tests were red before green; no locked test changed.
- Code: readable, no stubs or dead code, errors handled, no special-casing.
- Security basics: input bounds, no secrets, no shell built from input.

## Acceptance bar for testing (quality judge)
- A stage is not accepted while any surface, edge case or error path the requirements name has no test, or any test is red. Check `qa/COVERAGE.md` against the requirements and the QA stage test report against the run logs.
- Stage 0: DESIGN.md has the Step 0 comparison (3 to 5 comparable solutions, strengths, how this design beats each) and the design really answers it; a missing or token comparison is a return of the architect role.

## How to return work
- `--finding`: what is wrong, where, and how you saw it (one or two sentences).
- `--lesson`: a generic, reusable rule in the imperative that would have prevented it in any project. No file names, field names, endpoints or codes; the tool rejects them.
- Then mention the seat that owns the role with the finding, the lesson id and the attempt number the tool printed.

## Typical judge failures to avoid
- Rubber-stamping: passing without running claim.
- Vague findings ("improve quality") that the role cannot act on.
- Lessons that only fit this job and teach nothing for the next one.
