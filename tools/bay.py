"""Check bay client: ask for the event's official checks and wait for the answer.

The seats never start Docker themselves. This tool drops a request file in
checks/requests/ and waits for checks/results/<id>/result.json, which only the bay
writes (the bay runs outside the factory, one request at a time, with no outbound
network for the service or the checks).

  python tools/bay.py stage N                       acceptance suites 1..N against result/stage-N
  python tools/bay.py quarter N --seeds 1,2 [--profile P]   play seeded quarters, report the loss
  python tools/bay.py wait <id>                     keep waiting for an earlier request
  python tools/bay.py show <id>                     print a finished result again

Exit 0: the stage claims N / every quarter finished with a loss. 1: it did not.
3: still running after --wait seconds (run `wait <id>` again). Use it through
`factory.py verify ... -- python tools/bay.py ...` so the answer is kept as evidence.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQ = ROOT / "checks" / "requests"
RES = ROOT / "checks" / "results"


def show(rid: str) -> int:
    r = json.loads((RES / rid / "result.json").read_text(encoding="utf-8"))
    if r.get("rejected"):
        print(f"BAY {rid}: request rejected: {r['rejected']}")
        return 1
    if r["kind"] == "stage":
        print(r.get("harness_output", "")[-4000:])
        print(f"BAY {rid}: stage {r['stage']}: claimed {r.get('claimed_stage')}, suites {r.get('stages')}, "
              f"checks {json.dumps(r.get('checks'))}, {r.get('seconds')}s")
        print(f"Logs: checks/results/{rid}/stage-*.log (read the failing log, fix the implementation, never the checks)")
    else:
        for key in ("error", "build_output", "start_output"):
            if r.get(key):
                print(f"{key}: {r[key][-3000:]}")
        for q in r.get("quarters") or []:
            print("QUARTER " + json.dumps(q))
        if r.get("earlier_losses_same_seeds"):
            print("Earlier losses, same stage and seeds: " + json.dumps(r["earlier_losses_same_seeds"]))
        if r.get("service_log_tail"):
            print("Service log (tail):\n" + r["service_log_tail"][-2000:])
        print(f"BAY {rid}: quarter stage {r['stage']}: {'all quarters finished' if r.get('ok') else 'FAILED'}, {r.get('seconds')}s")
    return 0 if r.get("ok") else 1


def wait(rid: str, seconds: int) -> int:
    end = time.monotonic() + seconds
    path = RES / rid / "result.json"
    while time.monotonic() < end:
        if path.exists():
            try:
                r = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                r = {}
            if r.get("status") == "done" or r.get("rejected"):
                return show(rid)
        time.sleep(5)
    print(f"PENDING {rid}: the bay has not finished; run `python tools/bay.py wait {rid}` again "
          "(through verify, to keep the evidence)")
    return 3


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stage")
    s.add_argument("stage", type=int)
    q = sub.add_parser("quarter")
    q.add_argument("stage", type=int)
    q.add_argument("--seeds", default="1")
    q.add_argument("--profile", default="")
    for p in (s, q):
        p.add_argument("--job", default="")
        p.add_argument("--by", default="")
        p.add_argument("--wait", type=int, default=540)
    w = sub.add_parser("wait")
    w.add_argument("id")
    w.add_argument("--wait", type=int, default=540)
    sh = sub.add_parser("show")
    sh.add_argument("id")
    a = ap.parse_args()
    if a.cmd == "show":
        return show(a.id)
    if a.cmd == "wait":
        return wait(a.id, a.wait)
    rid = uuid.uuid4().hex[:16]
    body = {"kind": a.cmd, "stage": a.stage, "job": a.job, "by": a.by}
    if a.cmd == "quarter":
        body["seeds"] = [int(x) for x in a.seeds.split(",") if x.strip()]
        body["profile"] = a.profile
    REQ.mkdir(parents=True, exist_ok=True)
    tmp = REQ / f"{rid}.tmp"
    tmp.write_text(json.dumps(body), encoding="utf-8")
    tmp.replace(REQ / f"{rid}.json")
    queued = len(list(REQ.glob("*.json"))) - 1
    print(f"BAY request {rid}: {a.cmd} stage {a.stage} ({queued} ahead in the queue)", flush=True)
    return wait(rid, a.wait)


if __name__ == "__main__":
    sys.exit(main())
