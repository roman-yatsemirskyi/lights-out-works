"""Console dispatcher and watchdog for a multi-stage run. Runs outside the factory.

  python dispatcher.py <sequence.json>

sequence.json: {"jobs": ["D:/.../stage-1.md", ...], "stages": [1, 2, ...]} - the dispatches,
fixed before the run. The first one is placed by submit.ps1; this program places each next one
only after the previous job is in the outbox AND the check bay's latest acceptance run for
that stage claimed it. A stage that did not claim ends the chain: nothing is re-dispatched
(a second dispatch of a stage would be a rerun).

Watchdog: when a job is open (started, not delivered, not held) and the factory has been
quiet for QUIET_MIN minutes, it fires the run's fixed wake-up routine once (wake_routine.py
kick), at most once per QUIET_MIN. It never writes in the room otherwise and never sends text.
Stops when STOP-DISPATCHER exists in the console folder, or after the last job is delivered.
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FACTORY = Path("D:/work/df-run")
INBOX, OUTBOX, JOBS = FACTORY / "inbox", FACTORY / "outbox", FACTORY / "jobs"
EVENTS = FACTORY / "factory-log" / "events.jsonl"
JUDG = FACTORY / "factory-log" / "judgments.jsonl"
BAY_LEDGER = HERE / "bay" / "ledger.jsonl"
STOP = HERE / "STOP-DISPATCHER"
STATE = HERE / "dispatcher-state.json"
ACTIONS = HERE / "operator-actions-log.md"
QUIET_MIN = 30
POLL = 20


def now():
    return dt.datetime.now(dt.timezone.utc)


def stamp():
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")


def log(command, result, detail=None):
    with open(HERE / "control-log.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": stamp(), "command": command, "result": result, "detail": detail}, ensure_ascii=False) + "\n")
    print(f"[{stamp()}] {command} -> {result}", flush=True)


def jsonl(path):
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def job_id(path):
    return Path(path).stem.lower()


def last_activity(job):
    stamps = [e["at"] for e in jsonl(EVENTS) if e.get("job") == job]
    stamps += [j["at"] for j in jsonl(JUDG) if j.get("job") == job]
    if not stamps:
        return None
    return dt.datetime.fromisoformat(max(stamps).replace("Z", "+00:00"))


def stage_claimed(stage, since):
    done = [r for r in jsonl(BAY_LEDGER) if r.get("event") == "done" and r.get("kind") == "stage"
            and r.get("stage") == stage and r.get("at", "") >= since]
    return bool(done) and bool(done[-1].get("ok")), (done[-1].get("id") if done else None)


def kick(reason):
    r = subprocess.run([sys.executable, str(HERE / "wake_routine.py"), "kick", reason],
                       capture_output=True, text=True, encoding="utf-8")
    log("watchdog-kick", ("OK " if r.returncode == 0 else f"FAILED {r.returncode} ") + reason,
        {"out": (r.stdout + r.stderr).strip()[-300:]})


def place(path):
    jid = job_id(path)
    dest = INBOX / f"{jid}.md"
    shutil.copyfile(path, dest)
    digest = hashlib.sha256(dest.read_bytes()).hexdigest()
    log("dispatch", f"job file placed: inbox\\{jid}.md", {"job": jid, "sha256": digest})
    with open(ACTIONS, "a", encoding="utf-8") as fh:
        fh.write(f"{dt.datetime.now().strftime('%Y-%m-%d %H:%M')} | Band (Dark Factory) | dispatch {jid} to inbox (sha256 {digest[:12]}) | dispatcher.py | Claude, contest run plan fixed before the run\n")


def main(seq_path):
    seq = json.loads(Path(seq_path).read_text(encoding="utf-8"))
    jobs, stages = seq["jobs"], seq["stages"]
    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"last_kick": None, "ended": None}
    st["last_kick"] = st.get("last_kick") or stamp()  # submit.ps1 has just fired the first signal
    STATE.write_text(json.dumps(st), encoding="utf-8")
    log("dispatcher", f"up, pid {os.getpid()}, {len(jobs)} dispatches")
    while not STOP.exists():
        time.sleep(POLL)
        # which dispatch is current: the first one whose job has no outbox manifest
        cur = None
        for i, path in enumerate(jobs):
            if not (OUTBOX / job_id(path) / "manifest.json").exists():
                cur = i
                break
        if cur is None:
            log("dispatcher", "all dispatches delivered; stopping")
            break
        jid = job_id(jobs[cur])
        placed = (INBOX / f"{jid}.md").exists()
        if not placed:
            if cur == 0:
                continue  # the first dispatch is submit.ps1's
            prev = job_id(jobs[cur - 1])
            manifest = json.loads((OUTBOX / prev / "manifest.json").read_text(encoding="utf-8"))
            started = json.loads((JOBS / prev / ".factory" / "state.json").read_text(encoding="utf-8"))["started_at"]
            ok, rid = stage_claimed(stages[cur - 1], started)
            if not ok:
                if st.get("ended") != prev:
                    log("dispatcher", f"chain ends: {prev} delivered ({manifest.get('status')}) but the bay's last "
                                      f"acceptance run (id {rid}) did not claim stage {stages[cur - 1]}; nothing more is dispatched")
                    st["ended"] = prev
                    STATE.write_text(json.dumps(st), encoding="utf-8")
                break
            place(jobs[cur])
            kick(f"job {jid} placed in the inbox")
            st["last_kick"] = stamp()
            STATE.write_text(json.dumps(st), encoding="utf-8")
            continue
        state_file = JOBS / jid / ".factory" / "state.json"
        if not state_file.exists():
            # placed but not taken yet: wake the coordinator if nobody did for QUIET_MIN
            last = st.get("last_kick")
            if not last or (now() - dt.datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() > QUIET_MIN * 60:
                kick(f"job {jid} waiting in the inbox")
                st["last_kick"] = stamp()
                STATE.write_text(json.dumps(st), encoding="utf-8")
            continue
        status = json.loads(state_file.read_text(encoding="utf-8")).get("status")
        if status != "running":
            continue  # held or stopped: the operator decides, the watchdog stays quiet
        act = last_activity(jid)
        last = st.get("last_kick")
        last_k = dt.datetime.fromisoformat(last.replace("Z", "+00:00")) if last else None
        quiet = (now() - act).total_seconds() / 60 if act else 1e9
        since_kick = (now() - last_k).total_seconds() / 60 if last_k else 1e9
        if quiet >= QUIET_MIN and since_kick >= QUIET_MIN:
            kick(f"job {jid} quiet for {quiet:.0f} min")
            st["last_kick"] = stamp()
            STATE.write_text(json.dumps(st), encoding="utf-8")
    log("dispatcher", "down")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
