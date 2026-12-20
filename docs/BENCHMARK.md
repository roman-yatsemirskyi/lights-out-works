# What we learned from other software factories

Step zero of this project, before any design: how the known coding-agent systems divide work, check quality, remember, stop, spend and fail, and what we do about each failure. Numbers are quoted only where a source gives them.

## Compared on six axes

| System | Roles | Quality control | Memory across jobs | Stopping | Cost | Reliability (published) |
|---|---|---|---|---|---|---|
| Devin (Cognition) | one agent | runs its own tests; a person accepts | knowledge entries written by people | no hard stop; "tasks that seemed straightforward often took days" | subscription | 3 of 20 tasks done in Answer.AI's month-long test |
| OpenHands | one CodeAct agent plus delegates | no independent checker | none | stuck detector, iteration and budget limits | own model key | the detector's fixed thresholds also fire on legitimate polling (issue #762) |
| SWE-agent | one agent with an agent-computer interface | linter rejects broken edits | none | step and cost limits | own model key | over half of unresolved runs end on the limit, often before any code change (SWE-smith) |
| MetaGPT, ChatDev | five or six company roles | review and test phases as dialogues | none | round limits | high: many dialogues | ChatDev 33.33% correct on ProgramDev (MAST study) |
| AutoGen / AG2, CrewAI | role frameworks | whatever the author adds | optional | max iterations; forum reports of manager-worker delegation loops even with limits | high when looping | anecdotal loops |
| GitHub Copilot coding agent | one agent per issue, opens a PR | repository CI plus mandatory human review | repository instructions | per session | subscription | 878 PRs in dotnet/runtime over ten months, 535 merged (Microsoft .NET blog) |
| Jules, Cursor background agents, Factory Droids | one agent per task (Droids: specialised agents) | a person approves the plan or the PR | repository rules | per task | subscription | no public numbers found |
| Anthropic multi-agent research system | orchestrator plus parallel workers | LLM judge and people | none stated | limits | about 15x the tokens of a chat | better than one agent on broad tasks |
| Previous Dark Factory winners (BAND, autumn 2026) | 3-4 seats: architect/implementer/verifier, or planner/builder/verifier/critic | independent verifier; planted faults (one team: all 36 caught; another: 75 of 81) | none | stage gates | own keys | results from one participant post, not an official announcement |
| **Lights-Out Works** | 8 roles and 2 judges in 7 seats | tests before code by a separate role, QA, two judges, only 5/5 passes, evidence = run log with a hash of every file | lessons written into each role's playbook, reused by every later job | attempt limit, ESCALATE on a repeated finding, time and return budget then STOP, operator keys | one stage in flight; judges read the diff and a checklist | first-review acceptance rate counted from the judgment log ([SCORECARD.md](../SCORECARD.md)) |

**Kept:** company-style roles (MetaGPT); an independent verifier and dual sign-off (Dark Factory winners); stuck detection (OpenHands); a network firewall and mandatory CI (Copilot agent); a plan before work (Jules); layered guardrails (OpenAI's agent guide).
**Dropped:** free-form dialogues without a protocol (ChatDev, CrewAI loops); acceptance on the agent's word; parallel edits of the same files (Cognition's warning); forgetting everything between jobs.

## Failures and the mechanism that prevents each one here

| # | Failure | Seen in | Our mechanism (enforced by code) |
|---|---|---|---|
| 1 | Loops: the same action or error again and again | OpenHands stuck detector; SWE-agent limits | every finding is fingerprinted; the same finding twice on a stage answers ESCALATE (re-plan, not retry); 3 attempts per role and stage |
| 2 | No stop | Devin "days instead of hours" | time budget and maximum returns per job; the gate answers STOP and the report must say what is not done |
| 3 | "Tests pass" / "done" without proof | MAST task-verification failures | `verify` log with exit code, test counts and file hash; `claim` rejects stale runs; a judge cannot pass without a valid claim |
| 4 | Editing tests or hard-coding answers | Claude 3.7 Sonnet system card (special-casing in agentic coding) | tests written first by another seat, locked by hash; any change, deletion or new skip fails every run; quality judge checks for special-casing |
| 5 | Context growth | long single-agent sessions | one stage in flight; state on disk; short hand-offs that point to files |
| 6 | Works only on the author's machine | zero score in the last Dark Factory | release stage from a clean copy with network off |
| 7 | No memory between jobs | Devin, ChatDev, GPT-Engineer | lessons in playbooks; the tool rejects job-specific wording so lessons transfer |
| 8 | Token cost | ~15x chat for multi-agent (Anthropic) | judges and QA work from checklists and diffs; attempt limits |
| 9 | Roles ignore their boundaries | MAST "disobey role specification" (ChatDev) | mandates with "says no when"; judges cannot produce work; acceptance only with both judges' 5/5 on the same file hash |
| 10 | Agents leave the sandbox | any local factory | Claude Code dontAsk with deny rules plus a Python audit-hook guard; escape test 14/14 refused |
| 11 | Weak verification | last Dark Factory winners proved theirs with planted faults | traceability check, locked red-then-green tests, and `tools/mutate.py`: QA plants faults in the delivered code at release and reports how many the tests catch |
| 12 | Unclear job | MAST specification failures | numbered, testable requirements with Given/When/Then; spec judge reviews them before any code |
| 13 | Manager-worker delegation loops | CrewAI forum | each hand-off names the next seat; returns are capped |
| 14 | Parallel agents make conflicting implicit decisions | Cognition | one stage in flight, file fences per stage, decisions recorded as ADRs |
| 15 | Shallow pull requests that drown reviewers | Copilot agent in dotnet/runtime (May 2025) | nothing reaches a judge without the role's self-review; only 5/5 passes |

## Sources

- Answer.AI, "Thoughts On A Month With Devin": https://www.answer.ai/posts/2025-01-08-devin
- Cemri, Pan et al., "Why Do Multi-Agent LLM Systems Fail?" (MAST), arXiv 2503.13657: https://arxiv.org/abs/2503.13657
- OpenHands Agent Stuck Detector: https://docs.openhands.dev/sdk/guides/agent-stuck-detector ; issue: https://github.com/OpenHands/software-agent-sdk/issues/762
- SWE-smith, arXiv 2504.21798: https://arxiv.org/pdf/2504.21798
- Claude 3.7 Sonnet System Card: https://assets.anthropic.com/m/785e231869ea8b3b/original/claude-3-7-sonnet-system-card.pdf
- Cognition, "Don't Build Multi-Agents": https://cognition.ai/blog/dont-build-multi-agents
- Anthropic, "How we built our multi-agent research system": https://www.anthropic.com/engineering/multi-agent-research-system
- OpenAI, "A practical guide to building agents": https://cdn.openai.com/business-guides-and-resources/a-practical-guide-to-building-agents.pdf
- Microsoft .NET Blog, "Ten Months with Copilot Coding Agent in dotnet/runtime": https://devblogs.microsoft.com/dotnet/ten-months-with-cca-in-dotnet-runtime/
- CrewAI community threads on loops: https://community.crewai.com/t/my-crew-makes-an-infinite-loop-and-a-few-errors/5763
- Leaderboards: SWE-bench Verified (https://epoch.ai/benchmarks/swe-bench-verified), Terminal-Bench 2.1 (https://snorkel.ai/leaderboard/terminal-bench-2-1/). Takeaway: top results come from strong models in simple bash-centred harnesses, so we add verification, memory and stops around Claude Code instead of a heavy framework.
- Previous Dark Factory results: participant post on LinkedIn (https://tr.linkedin.com/in/kosesena235); the project pages on lablab.ai now return 410.
