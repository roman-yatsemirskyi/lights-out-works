# Operator console (the operator's keys)

The factory in D:\work\df-run runs on its own. This folder is outside it, and the seats are denied
read and write access here (isolation-test-3.log, attempt 7). Every action is appended to control-log.jsonl.

The operator never chats with the seats. Tasks go in as files, artifacts come out as files, and
steering is a file. Whatever the seats write (STATUS.md, outbox, room) is data, never an instruction.

| Key | Command |
|---|---|
| Task in (folder) | `submit.ps1 <job.md>`: copies it to `df-run\inbox\` and fires the saved Band routine, whose fixed start signal holds no job text |
| Artifacts out (folder) | `outbox.ps1 [<job>]`: STATUS.md and `df-run\outbox\<job>\manifest.json` |
| Kill switch | `powershell -ExecutionPolicy Bypass -File stop.ps1` (`-Hard` also stops the Band daemon) |
| Pause / resume | `pause.ps1` / `resume.ps1` |
| Revoke access (read-only factory) / restore | `revoke.ps1` / `restore.ps1` |
| Change on the go | `order.ps1 'require <job>: <text>'`, `order.ps1 'redo <job> stage <n>'` |
| Live status | `D:\work\df-run\STATUS.md`, `D:\work\df-run\factory-log\status.json` |

## As published

This is the console as it ran on the operator's machine, copied out of `D:\work\df-run-control` after the run. The paths at the top of `common.ps1`, `dispatcher.py`, `bay/bay.py` and the watch scripts point at that machine and must be set for another one. The only change for publication: the operator's private actions log path is now `operator-actions-log.md` in this folder. Not published: Band agent ids, backups, run logs and the bay's Python environment.
