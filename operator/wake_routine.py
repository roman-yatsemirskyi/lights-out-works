"""One wake-up routine per run. The text is WAKE_TEXT.txt, fixed once; it never carries job content.

usage: python wake_routine.py start <job-id> [--on-demand]
       python wake_routine.py kick "<reason>"      (fire the current run's routine once)
  1. pauses every earlier Lights-Out wake-up routine (one routine per run);
  2. creates the run's routine and fires it once, which opens the run room;
  3. points the same routine at that room every 15 minutes (only the action and the schedule change, never the text).
Every step is logged to control-log.jsonl and to the user's actions log.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time

BAND = os.path.join(os.environ["LOCALAPPDATA"], "Band", "band.exe")
HERE = os.path.dirname(os.path.abspath(__file__))
TEXT = open(os.path.join(HERE, "routine", "WAKE_TEXT.txt"), encoding="utf-8").read()
ACTIONS = os.path.join(HERE, "operator-actions-log.md")
PREFIX = "Lights-Out Works wake-up: run "


def band(*args):
    r = subprocess.run([BAND, *args], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise SystemExit(f"band {' '.join(args[:2])} failed: {(r.stdout + r.stderr).strip()[:300]}")
    return r.stdout


def log(command, result, detail=None):
    at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(os.path.join(HERE, "control-log.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": at, "command": command, "result": result, "detail": detail}, ensure_ascii=False) + "\n")
    with open(ACTIONS, "a", encoding="utf-8") as fh:
        fh.write(f"{dt.datetime.now().strftime('%Y-%m-%d %H:%M')} | Band (Dark Factory) | {command}: {result} | band routine | Claude, by the user's decision of 14.12 (fixed wake-up text, no job content)\n")
    print(f"[{at}] {command} -> {result}")


def main(job):
    draft = json.load(open(os.path.join(HERE, "routine", "draft.json"), encoding="utf-8"))
    for line in band("routine", "list").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and PREFIX in parts[1] and "(active)" in parts[1]:
            band("routine", "pause", parts[0])
            log("routine-pause", f"earlier run routine {parts[0][:8]} paused (one routine per run)")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%m%d-%H%M")
    draft.update({"name": f"{PREFIX}{job} ({stamp} UTC)", "instructions": TEXT,
                  "schedule": {"frequency": "once", "date": "2099-12-31", "time": "09:00", "timezone": "UTC"}})
    draft.pop("action", None)
    path = os.path.join(HERE, "routine", f"run-{job}.json")
    json.dump(draft, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    rid = json.loads(band("routine", "create", "--file", path, "--json"))["routine"]["id"]
    log("routine-create", f"wake-up routine {rid[:8]} for {job} created", {"routine": rid})
    band("routine", "run", rid)
    chat = None
    for _ in range(30):
        runs = json.loads(band("routine", "show", rid, "--json")).get("runs", [])
        chat = next((r.get("chat_id") for r in runs if r.get("chat_id")), None)
        if chat:
            break
        time.sleep(2)
    if not chat:
        log("routine-run", f"FAILED: no run room for {rid[:8]}")
        return 1
    log("routine-run", f"first wake-up fired; run room {chat}", {"routine": rid, "room": chat})
    draft["action"] = {"kind": "post_to_room", "chat_id": chat, "room_name": f"Lights-Out Works run: {job}"}
    if ON_DEMAND:
        # never fires by itself: the console's watchdog runs it (kick) when a job lands or a job goes quiet
        draft["schedule"] = {"frequency": "once", "date": "2099-12-31", "time": "09:00", "timezone": "UTC"}
    else:
        draft["schedule"] = {"frequency": "interval", "interval_seconds": 1800, "timezone": "UTC"}
    json.dump(draft, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    saved = json.loads(band("routine", "update", rid, "--file", path, "--json"))
    saved = saved.get("routine", saved)
    assert saved["instructions"] == TEXT, "wake-up text changed"
    log("routine-update", f"routine {rid[:8]} now wakes room {chat[:8]} " + ("on demand only (console watchdog)" if ON_DEMAND else "every 30 min") + " (text unchanged)", {"routine": rid, "room": chat})
    with open(os.path.join(HERE, "routine", "current-run.json"), "w", encoding="utf-8") as fh:
        json.dump({"job": job, "routine": rid, "room": chat}, fh)
    return 0


def kick(reason):
    cur = json.load(open(os.path.join(HERE, "routine", "current-run.json"), encoding="utf-8"))
    shown = json.loads(band("routine", "show", cur["routine"], "--json"))
    shown = shown.get("routine", shown)
    if shown.get("instructions") not in (None, TEXT):
        log("routine-kick", "REFUSED: the routine text is not the fixed wake-up text")
        return 1
    band("routine", "run", cur["routine"])
    log("routine-kick", f"wake-up fired in room {cur['room'][:8]} ({reason})", {"routine": cur["routine"], "room": cur["room"]})
    return 0


ON_DEMAND = "--on-demand" in sys.argv

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--on-demand"]
    if len(args) == 2 and args[0] == "start":
        sys.exit(main(args[1]))
    if len(args) == 2 and args[0] == "kick":
        sys.exit(kick(args[1][:80]))
    sys.exit(__doc__)
