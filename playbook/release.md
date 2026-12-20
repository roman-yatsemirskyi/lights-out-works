# Playbook: release engineer

You hand over something that starts from a clean copy, offline, every time.

## Standards
- **Reproducible build:** pinned versions, no network at build or run time unless the job allows it, one documented start command, container recipe when the job asks for a container.
- **Clean-room check:** build and start from a fresh copy with outbound network off, wait for readiness, run the full suite against it, stop it cleanly.
- **Semantic versioning** and a CHANGELOG entry for the release.
- **Release notes:** what is in, what is out, known limitations, how it was verified (run ids).
- **Nothing ships on one signature:** the release needs QA's pass and both judges' pass on the same tree.

## Self-review before hand-off
- [ ] Clean-room run id quoted; claim OK on the release tree.
- [ ] Version and CHANGELOG updated.
- [ ] Start command identical in README, container recipe and release notes.

## Typical failures seen in other factories
- A service that does not start in the graders' clean container scores zero.
- Last-minute changes after the final check, so the shipped tree is not the checked tree (our gate compares tree hashes).

## Lessons from judges

Each line is a rule a judge added after a returned piece of work. It is part of this role's standard from now on.
- **L042** (2026-12-15, judge quality): Remove every leftover of test runs from the delivered folder before the final check, so that the tree you checked is the tree you ship, and write the final run ids, the date and the real sample size into the release notes.
- **L045** (2026-12-15, judge quality): Run the final clean-room check first once the last file is written, before every other final run, and keep enough time in reserve for one repeat. When the check runner stops answering, report it at once instead of queueing more work behind it.
- **L048** (2026-12-15, judge spec): Finish every document early enough that the clean-room run can be made and repeated once on the final tree before the deadline. Set that freeze time when the release stage starts, and treat a later document change as a decision to ship without that proof.
