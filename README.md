# Lights-Out Works

**A self-improving expert factory for the Starfield Labs Dark Factory Hackathon (14-21 Dec 2026).**
Seven Claude Code seats in one Band Desktop room turn any written job into a tested, documented project with a report, with no person steering the run. The operator never chats with the agents: tasks go in and artifacts come out through folders (`inbox/`, `outbox/`); the only thing that ever enters the room from outside is a fixed wake-up signal every 30 min, with no task content. Five seats are experts that do the work; two judges only control and teach. Every returned piece of work becomes a permanent lesson in the playbook of the role at fault.

- How it works: [FACTORY.md](FACTORY.md) and the seat protocol [PROTOCOL.md](PROTOCOL.md)
- Seat mandates: [mandates/](mandates/) · role playbooks with lessons: [playbook/](playbook/)
- Why this design (what we learned from Devin, OpenHands, SWE-agent, MetaGPT, ChatDev, CrewAI, Copilot agent and the last Dark Factory): [docs/BENCHMARK.md](docs/BENCHMARK.md)
- Live numbers: [SCORECARD.md](SCORECARD.md) · status: [STATUS.md](STATUS.md)

## Check the factory itself in 60 seconds

```bash
python -m pytest -q tests                       # the factory's own tests
python tools/check_mandate.py mandates/*.md     # mandates stay generic: 0 findings
python tools/factory.py scorecard               # rebuild the scorecard from the judgment log
```

Python 3.10+ and the standard library; pytest only for the test runner.

## Reused and third-party

Band Desktop (BAND) for the room; Claude Code as the runtime of every seat. The mandate format follows the Starfield "Write a mandate" tutorial. Everything in this repository was written for this hackathon.

License: MIT.
