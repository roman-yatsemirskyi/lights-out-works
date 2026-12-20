"""Runs inside the harness runner container, on an internal network with no outbound access.
Plays seeded quarters of a stage's simulator against the service and prints one
`QUARTER {json}` line per quarter. Usage: play.py <stage> <base url> <seeds,csv> <profile or ->"""
import importlib
import json
import sys
import time

import httpx

sys.path.insert(0, "/t")
stage, url, seeds, profile = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
world = importlib.import_module(f"world_{stage}")

deadline = time.monotonic() + 60
while True:
    try:
        if httpx.get(f"{url}/health", timeout=2).status_code == 200:
            break
    except httpx.HTTPError:
        pass
    if time.monotonic() > deadline:
        print("QUARTER " + json.dumps({"seed": None, "loss": None, "broke": "no healthy /health within 60 s"}))
        sys.exit(1)
    time.sleep(1)

for seed in (int(s) for s in seeds.split(",")):
    kwargs = {"profile": profile} if profile != "-" else {}
    entry = {"seed": seed, "profile": profile}
    service = world.Http(url)
    t0 = time.monotonic()
    try:
        played = world.World(world.make_quarter(seed, **kwargs), service, stage)
        played.play()
        world.audit(played)
        entry["loss"] = played.result.loss
    except Exception as error:  # noqa: BLE001 - any failure is the quarter's result
        entry.update(loss=None, broke=f"{type(error).__name__}: {error}"[:600])
    entry.update(calls=getattr(service, "calls", None), slowest_seconds=round(getattr(service, "slowest", 0) or 0, 3),
                 seconds=round(time.monotonic() - t0, 1))
    try:
        service.close()
    except Exception:  # noqa: BLE001
        pass
    print("QUARTER " + json.dumps(entry), flush=True)
