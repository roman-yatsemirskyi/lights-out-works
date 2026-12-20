"""Check bay: runs the event's official checks for the factory, one request at a time.

The seats cannot start Docker or other programs (the factory guard allows only Python),
so they drop a request file and read the answer, like everything else in the factory:

  D:/work/df-run/checks/requests/<id>.json   written by the seats (tools/bay.py)
  D:/work/df-run/checks/results/<id>/        written only here; read-only for the seats

Kinds:
  stage    harness run --track exposure --repo <result> --stage N --mode isolated
  quarter  build stage-N, start it on an internal Docker network (no outbound), and play
           seeded quarters of the stage's simulator against it from the harness runner
           image (the simulator is challenge code: it only ever runs inside Docker)

Requests are data: every field is validated, nothing from a request reaches a shell.
Run: .venv/Scripts/python.exe bay.py   (stops when bay/STOP exists)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
FACTORY = Path("D:/work/df-run")
RESULT_REPO = FACTORY / "result"
REQ = FACTORY / "checks" / "requests"
RES = FACTORY / "checks" / "results"
KICKOFF = Path("D:/work/df-kickoff/repo")
TESTS = KICKOFF / "challenges" / "exposure" / "test"
RUNS = HERE / "runs"
LEDGER = HERE / "ledger.jsonl"
STOP = HERE / "STOP"
PY = HERE / ".venv" / "Scripts" / "python.exe"
DOCKER_DIR = r"C:\Program Files\Docker\Docker\resources\bin"
RUNNER_IMAGE = "df-harness-runner"
NET = "bay-internal"
ID_RX = re.compile(r"^[a-z0-9]{8,32}$")
PROFILE_RX = re.compile(r"^[a-z]{1,20}$")
ENV = dict(os.environ, PATH=DOCKER_DIR + os.pathsep + os.environ.get("PATH", ""), PYTHONUTF8="1")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def log(rec: dict) -> None:
    with open(LEDGER, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": now(), **rec}, ensure_ascii=False) + "\n")


DOCKER = str(Path(DOCKER_DIR) / "docker.exe")


def run(cmd: list[str], timeout: int) -> tuple[int, str]:
    if cmd and cmd[0] == "docker":
        cmd = [DOCKER, *cmd[1:]]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=ENV)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired as exc:
        return 124, f"TIMEOUT after {timeout}s\n{exc.stdout or ''}{exc.stderr or ''}"


def validate(raw: dict) -> dict:
    kind = raw.get("kind")
    if kind not in ("stage", "quarter"):
        raise ValueError("kind must be stage or quarter")
    stage = raw.get("stage")
    if not isinstance(stage, int) or not 1 <= stage <= 4:
        raise ValueError("stage must be 1..4")
    out = {"kind": kind, "stage": stage, "by": str(raw.get("by", ""))[:40], "job": str(raw.get("job", ""))[:64]}
    if kind == "quarter":
        seeds = raw.get("seeds") or [1]
        if not (isinstance(seeds, list) and 1 <= len(seeds) <= 2 and all(isinstance(s, int) and 0 <= s <= 999999 for s in seeds)):
            raise ValueError("seeds: a list of 1 or 2 integers 0..999999")
        profile = raw.get("profile") or ""
        if profile and not PROFILE_RX.match(profile):
            raise ValueError("profile: lowercase letters only")
        out.update(seeds=seeds, profile=profile)
    if not (RESULT_REPO / f"stage-{stage}" / "Dockerfile").exists():
        raise ValueError(f"result/stage-{stage}/Dockerfile does not exist")
    return out


def write_result(rid: str, data: dict) -> None:
    d = RES / rid
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "result.json.tmp"
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, d / "result.json")


def tail(text: str, limit: int = 120_000) -> str:
    return text if len(text) <= limit else "...(earlier output cut)...\n" + text[-limit:]


def do_stage(rid: str, req: dict) -> dict:
    out = RUNS / rid
    code, text = run([str(PY), str(HERE / "run_harness.py"), str(KICKOFF), "run", "--track", "exposure",
                      "--repo", str(RESULT_REPO), "--stage", str(req["stage"]), "--mode", "isolated",
                      "--out", str(out)], 3000)
    res = {"harness_exit": code, "harness_output": tail(text, 8000)}
    rep = out / "report.json"
    if rep.exists():
        r = json.loads(rep.read_text(encoding="utf-8"))
        res.update(stages=r.get("stages"), claimed_stage=r.get("claimed_stage"),
                   highest_contiguous=r.get("highest_contiguous"), share=r.get("share"),
                   checks={k: {x: v.get(x) for x in ("collected", "passed", "failed", "errors", "skipped")}
                           for k, v in (r.get("checks") or {}).items()})
    dest = RES / rid
    dest.mkdir(parents=True, exist_ok=True)
    for f in sorted(out.glob("*.log")):
        (dest / f.name).write_text(tail(f.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
    if rep.exists():
        shutil.copy2(rep, dest / "report.json")
    res["ok"] = str(res.get("claimed_stage")) == str(req["stage"])
    return res


def do_quarter(rid: str, req: dict) -> dict:
    tag = f"bay-svc-{rid}"
    res: dict = {"ok": False}
    code, text = run(["docker", "build", "-t", tag, str(RESULT_REPO / f"stage-{req['stage']}")], 1200)
    if code != 0:
        res["error"] = "docker build failed"
        res["build_output"] = tail(text, 8000)
        return res
    try:
        if run(["docker", "network", "inspect", NET], 30)[0] != 0:
            run(["docker", "network", "create", "--internal", NET], 60)
        code, text = run(["docker", "run", "-d", "--name", tag, "--network", NET, "--cpus", "2", "--memory", "3g",
                          "-e", "PORT=8080", tag], 120)
        if code != 0:
            res["error"] = "service did not start"
            res["start_output"] = tail(text, 4000)
            return res
        args = ["docker", "run", "--rm", "--name", f"bay-play-{rid}", "--network", NET,
                "-v", f"{TESTS}:/t:ro", "-v", f"{HERE / 'play.py'}:/play.py:ro",
                "-e", "PYTHONDONTWRITEBYTECODE=1", RUNNER_IMAGE, "python", "/play.py", str(req["stage"]),
                f"http://{tag}:8080", ",".join(map(str, req["seeds"])), req.get("profile") or "-"]
        code, text = run(args, 2400)
        res["play_exit"] = code
        quarters = []
        for line in text.splitlines():
            if line.startswith("QUARTER "):
                quarters.append(json.loads(line[8:]))
        res["quarters"] = quarters
        res["play_output"] = tail(text, 6000)
        _, slog = run(["docker", "logs", "--tail", "60", tag], 60)
        res["service_log_tail"] = tail(slog, 6000)
        res["ok"] = bool(quarters) and all(q.get("loss") is not None for q in quarters)
        # history of earlier quarters with the same stage, seed and profile, for comparison
        hist = []
        if LEDGER.exists():
            for l in LEDGER.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(l)
                except ValueError:
                    continue
                if rec.get("event") == "done" and rec.get("kind") == "quarter" and rec.get("stage") == req["stage"]:
                    for q in rec.get("quarters") or []:
                        if q.get("profile", "-") == (req.get("profile") or "-") and q.get("seed") in req["seeds"]:
                            hist.append({"id": rec.get("id"), "seed": q.get("seed"), "loss": q.get("loss")})
        res["earlier_losses_same_seeds"] = hist[-10:]
        return res
    finally:
        run(["docker", "rm", "-f", tag], 120)
        run(["docker", "rmi", "-f", tag], 120)


def handle(path: Path) -> None:
    rid = path.stem
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    path.unlink(missing_ok=True)
    if not ID_RX.match(rid):
        log({"event": "rejected", "file": rid[:40], "why": "bad id"})
        return
    started = now()
    try:
        if not isinstance(raw, dict):
            raise ValueError("request is not a JSON object")
        req = validate(raw)
    except ValueError as exc:
        write_result(rid, {"id": rid, "ok": False, "rejected": str(exc), "finished_at": now()})
        log({"event": "rejected", "id": rid, "why": str(exc)})
        return
    write_result(rid, {"id": rid, "status": "running", "started_at": started, **req})
    log({"event": "start", "id": rid, **req})
    t0 = time.monotonic()
    try:
        res = do_stage(rid, req) if req["kind"] == "stage" else do_quarter(rid, req)
    except Exception as exc:  # the bay keeps serving; the request gets the error as its answer
        res = {"ok": False, "error": f"bay error: {type(exc).__name__}: {exc}"[:500]}
    data = {"id": rid, "status": "done", **req, "started_at": started, "finished_at": now(),
            "seconds": round(time.monotonic() - t0, 1), **res}
    write_result(rid, data)
    log({"event": "done", "id": rid, **req, "ok": data["ok"], "seconds": data["seconds"],
         "claimed_stage": data.get("claimed_stage"), "quarters": data.get("quarters")})


def main() -> int:
    REQ.mkdir(parents=True, exist_ok=True)
    RES.mkdir(parents=True, exist_ok=True)
    RUNS.mkdir(exist_ok=True)
    log({"event": "bay up", "pid": os.getpid()})
    while not STOP.exists():
        pending = sorted(REQ.glob("*.json"), key=lambda p: p.stat().st_mtime)
        if pending:
            handle(pending[0])
            continue
        time.sleep(5)
    log({"event": "bay down", "pid": os.getpid()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
