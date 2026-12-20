# Lights-Out Works

**Team:** Lights-Out Works RY (Roman Yatsemirskyi). **Event:** Starfield x BAND: Dark Factory hackathon, 14–21 Dec 2026. **Track:** Exposure.

Seven Claude Code seats in one Band Desktop room turn a written job into a tested, documented project with a report. The operator does not chat with the seats: jobs go in as files (`inbox/`) and results come out as files (`outbox/`). The only messages that enter the room from outside are a fixed wake-up signal with no job content, sent by a timer when a job lands or a job has been quiet for 30 minutes. Five seats are experts that do the work; two judges only check and teach. Every returned piece of work becomes a lesson in the playbook of the role at fault.

## How to read this repository

1. [FACTORY.md](FACTORY.md): the seats, how to stand them up, the loop, how it catches a bad result, the submitted run, every input from outside the seats, what failed, cost and time, and the defects we found after the run.
2. [room.json](room.json): the Band room of the submitted run, unchanged.
3. [stage-1/](stage-1/) and [stage-2/](stage-2/): the Exposure service the room built for event stages 1 and 2. `stage-2/` also holds plan-stage-3 work the factory's judges never ruled on (FACTORY.md, section 5).
4. [mandates/](mandates/), [PROTOCOL.md](PROTOCOL.md), [playbook/](playbook/): what each seat is told, how work moves, and the lessons the judges wrote.
5. [tools/](tools/), [.factory/guard/](.factory/guard/), [operator/](operator/): the factory tool, the seats' sandbox, and the operator console.
6. [factory-log/](factory-log/), [SCORECARD.md](SCORECARD.md), [usage.json](usage.json): the raw judgment, event and lesson logs, numbers per job, and token use.
7. [docs/BENCHMARK.md](docs/BENCHMARK.md): why this design.

## Check it yourself

```bash
python tools/check_mandate.py mandates/*.md     # mandates stay generic: 0 findings
python tools/factory.py scorecard               # rebuild SCORECARD.md from factory-log/
```

`tools/factory.py` needs Python 3.12 or later and only the standard library.

## Reused and third-party

Band Desktop for the room; Claude Code as the runtime of every seat; the event's harness in the check bay. The mandate format follows the Starfield "Write a mandate" tutorial. Everything else in this repository was written for this event.

License: MIT, see [LICENSE](LICENSE).
