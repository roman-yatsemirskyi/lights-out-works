#!/usr/bin/env python3
"""Factory control tool: evidence, gates, judges, lessons and hard stops.

Every seat in the room uses this one tool, so the rules that keep the factory
honest are enforced by code rather than by good intentions:

  init       start a job with a time budget and attempt limits
  verify     run a command in a clean copy of the job and keep the log as evidence
  claim      check that a run log proves the current state of the job
  lock-tests freeze the test files the test author handed over
  judge      record a judge's verdict; a failed verdict writes a lesson into the
             playbook of the role at fault and may escalate or stop the job
  gate       tell the coordinator whether a stage passed both judges
  status     one-screen summary of a job
  lessons    print the lessons the judges have written so far
  scorecard  build the factory scorecard from every judgment on disk
  mark       say which role starts which work (feeds the live status)
  control    show the operator's standing orders
  intake     take the next job file from inbox/ (written only by the operator),
             or name the running job to continue
  hold       wait inside the turn while the operator's pause order stands
  handoff    pass the turn to the next role (recorded on disk, counted against the step limit)
  deliver    publish a finished job's report and evidence index to outbox/

Folders, not chat: the operator never talks to the seats. Jobs come in as
files in inbox/ (read-only for the seats), results go out as files in
outbox/<job>/, and steering is a file the console writes. Whatever a seat
writes is data for the operator, never an instruction.

Live status: every command rewrites STATUS.md and factory-log/status.json.
Steering: the factory reads the operator's orders (.factory/orders.md, written
only by the operator console that lives outside the workspace) at every gate.
It runs without them; the operator may order pause, resume, stop <job>,
redo <job> stage <n> or require <job>: <text>. Each order it obeys is
logged as an intervention, so a run with zero interventions can prove it.

Standard library only. Run from the factory root: python tools/factory.py ...
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "jobs"
PLAYBOOK = ROOT / "playbook"
LOG_DIR = ROOT / "factory-log"
TMP = ROOT / ".tmp"
INBOX = ROOT / "inbox"    # job files, written only by the operator console
OUTBOX = ROOT / "outbox"  # deliverables, read by the operator as data
CONTROL = ROOT / ".factory" / "orders.md"  # written only by the operator console outside the workspace
ALARM_RETURNS = 6
HOLD_RETURNS = 3       # more than this many attempts at the same step (stage and role) returned: hold the job for the operator
MAX_STEPS = 400        # verify runs, verdicts and hand-offs per job; past it the job stops

ROLES = ("analyst", "architect", "developer", "tester", "qa", "security", "writer", "release")
JUDGES = ("spec", "quality")
PASS_SCORE = 5
EXCLUDE_DIRS = {".factory", "__pycache__", ".pytest_cache", ".tmp", ".git", ".mypy_cache", ".ruff_cache"}
LESSON_HEADER = "## Lessons from judges"
SKIP_RX = re.compile(r"(pytest\.mark\.(skip|xfail)|pytest\.skip\(|unittest\.skip|@skip|\bxfail\b|raise\s+SkipTest)")
SUMMARY_RX = re.compile(r"(\d+) (passed|failed|error|errors|skipped|xfailed|xpassed)\b")
UNITTEST_RX = re.compile(r"^Ran (\d+) tests?", re.M)


# ---------------------------------------------------------------- helpers
def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def die(msg: str, code: int = 2) -> None:
    print(msg)
    sys.exit(code)


def job_dir(job: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", job):
        die(f"job id must be lowercase letters, digits and dashes: {job!r}")
    return JOBS / job


def fdir(job: str) -> Path:
    return job_dir(job) / ".factory"


def load_state(job: str) -> dict:
    p = fdir(job) / "state.json"
    if not p.exists():
        die(f"job {job} is not initialised: run `python tools/factory.py init {job}` first")
    return json.loads(p.read_text(encoding="utf-8"))


def save_state(job: str, state: dict) -> None:
    p = fdir(job) / "state.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def job_files(job: str) -> list[Path]:
    base = job_dir(job)
    files = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            files.append(Path(dirpath) / name)
    return files


META_RX = re.compile(r"^(Product folder|Frozen folders):[ \t]*(.+?)[ \t]*$", re.M | re.I)


def _safe_rel(rel: str) -> Path:
    rel = rel.strip().strip("`").replace("\\", "/").rstrip("/")
    p = (ROOT / rel).resolve()
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*", rel) or ".." in rel.split("/")
            or not p.is_relative_to(ROOT) or p == ROOT
            or rel.split("/")[0] in (".factory", ".claude", ".git", "inbox", "outbox", "jobs", "tools", "factory-log", "checks")):
        die(f"job.md names a folder the factory cannot use: {rel!r}")
    return p


def job_meta(job: str) -> dict:
    """`Product folder: <path>` and `Frozen folders: <path>, <path>` lines of job.md, if any."""
    jm = job_dir(job) / "job.md"
    meta = {"product": None, "frozen": []}
    if not jm.exists():
        return meta
    for key, value in META_RX.findall(jm.read_text(encoding="utf-8")):
        if key.lower() == "product folder" and meta["product"] is None:
            meta["product"] = _safe_rel(value).relative_to(ROOT).as_posix()
        elif key.lower() == "frozen folders":
            for part in re.split(r"[,;]", value):
                if part.strip() and part.strip().lower() not in ("none", "-"):
                    meta["frozen"].append(_safe_rel(part).relative_to(ROOT).as_posix())
    return meta


def folder_files(folder: Path) -> list[Path]:
    files = []
    if not folder.exists():
        return files
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for name in sorted(filenames):
            if not name.endswith((".pyc", ".pyo")):
                files.append(Path(dirpath) / name)
    return files


def folder_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for p in folder_files(folder):
        h.update(p.relative_to(folder).as_posix().encode() + b"\0")
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def tree_hash(job: str) -> str:
    """Hash of every file of the job folder and, when job.md names one, of the product folder."""
    base = job_dir(job)
    h = hashlib.sha256()
    for p in job_files(job):
        rel = p.relative_to(base).as_posix()
        h.update(rel.encode() + b"\0")
        h.update(hashlib.sha256(p.read_bytes()).digest())
    product = job_meta(job)["product"]
    if product:
        h.update(b"product:" + folder_hash(ROOT / product).encode())
    return h.hexdigest()


def repo_head(folder: Path) -> str | None:
    """The commit the git repository holding `folder` has checked out, read from .git files."""
    for d in (folder, *folder.parents):
        g = d / ".git"
        if g.is_dir():
            head = (g / "HEAD").read_text(encoding="utf-8").strip()
            if not head.startswith("ref: "):
                return head
            ref = head[5:]
            rp = g / ref
            if rp.exists():
                return rp.read_text(encoding="utf-8").strip()
            packed = g / "packed-refs"
            if packed.exists():
                for line in packed.read_text(encoding="utf-8").splitlines():
                    if line.endswith(" " + ref):
                        return line.split()[0]
            return None
        if d == ROOT:
            break
    return None


def file_hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def budget_left(state: dict) -> float:
    used = (dt.datetime.now(dt.timezone.utc) - parse_time(state["started_at"])).total_seconds() / 60
    return state["budget_min"] - used


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}


def similar(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def lesson_findings(text: str) -> list[str]:
    """Reuse the mandate checker so lessons stay generic and transfer to new jobs."""
    sys.path.insert(0, str(ROOT / "tools"))
    import check_mandate  # noqa: E402

    found = []
    for kind, rx in check_mandate.RULES:
        if kind == "status code":
            hits = [m.group(0) for m in check_mandate.STATUS_ONLY.finditer(text)]
        else:
            hits = [m.group(0) for m in rx.finditer(text)]
        found.extend(f"{kind}: {h.strip()}" for h in hits)
    return found


# ---------------------------------------------------------------- control panel
def read_control() -> list[dict]:
    """Parse the operator's orders: one order per line; lines in comments or code fences are ignored."""
    if not CONTROL.exists():
        return []
    orders, fenced = [], False
    for line in CONTROL.read_text(encoding="utf-8-sig").splitlines():
        t = line.replace("\ufeff", "").strip()
        if t.startswith("```"):
            fenced = not fenced
            continue
        if fenced or not t or t.startswith(("#", ">", "<!--")):
            continue
        t = t.lstrip("-* ").strip()
        m = re.fullmatch(r"(pause|resume)", t, re.I)
        if m:
            orders.append({"op": m.group(1).lower(), "text": t})
            continue
        m = re.fullmatch(r"stop(?:\s+([a-z0-9-]+))?", t, re.I)
        if m:
            orders.append({"op": "stop", "job": m.group(1), "text": t})
            continue
        m = re.fullmatch(r"release\s+([a-z0-9-]+)", t, re.I)
        if m:
            orders.append({"op": "release", "job": m.group(1), "text": t})
            continue
        m = re.fullmatch(r"redo\s+([a-z0-9-]+)\s+stage\s+(\S+)", t, re.I)
        if m:
            orders.append({"op": "redo", "job": m.group(1), "stage": m.group(2), "text": t})
            continue
        m = re.fullmatch(r"require\s+([a-z0-9-]+)\s*:\s*(.+)", t, re.I)
        if m:
            orders.append({"op": "require", "job": m.group(1), "requirement": m.group(2).strip(), "text": t})
    for o in orders:
        o["key"] = hashlib.sha256(o["text"].encode()).hexdigest()[:16]
    return orders


def log_intervention(job: str, order: dict, state: dict) -> None:
    seen = state.setdefault("interventions", [])
    if order["key"] in [x["key"] for x in seen]:
        return
    entry = {"key": order["key"], "at": now(), "order": order["text"]}
    seen.append(entry)
    append_jsonl(LOG_DIR / "events.jsonl", {"at": entry["at"], "job": job, "event": "intervention", "order": order["text"]})


def write_status(job: str | None = None) -> None:
    """Rewrite STATUS.md and factory-log/status.json for every job on disk."""
    if not JOBS.exists():
        return
    events = read_jsonl(LOG_DIR / "events.jsonl")
    lessons = read_jsonl(LOG_DIR / "lessons.jsonl")
    orders = read_control()
    paused = next((o["op"] == "pause" for o in reversed(orders) if o["op"] in ("pause", "resume")), False)
    jobs = {}
    for d in sorted(JOBS.iterdir()):
        sp = d / ".factory" / "state.json"
        if not sp.exists():
            continue
        st = json.loads(sp.read_text(encoding="utf-8"))
        js = read_jsonl(d / ".factory" / "judgments.jsonl")
        mine = [e for e in events if e.get("job") == d.name]
        last = mine[-1] if mine else {}
        latest = {}
        for j in js:
            latest[(j["stage"], j["judge"], j["role"])] = j
        left = budget_left(st)
        alarms = []
        if st["returns"] >= ALARM_RETURNS:
            alarms.append(f"judges returned work {st['returns']} times (alarm at {ALARM_RETURNS})")
        if left < 0:
            alarms.append(f"over the time budget by {-left:.0f} min")
        if any(j.get("next", "").startswith("ESCALATE") for j in js[-3:]):
            alarms.append("a stage was escalated for re-planning")
        if st["status"] == "stopped":
            alarms.append("the job stopped on a hard limit")
        open_stages = [k for k, v in st["stages"].items() if "passed_at" not in v]
        jobs[d.name] = {
            "status": "paused" if paused and st["status"] == "running" else st["status"],
            "stage": last.get("stage") or (open_stages[-1] if open_stages else None),
            "working": {"role": last.get("role"), "doing": last.get("doing") or last.get("event"), "since": last.get("at")},
            "stages_passed": sorted((k for k, v in st["stages"].items() if "passed_at" in v), key=lambda x: (len(x), x)),
            "latest_verdicts": [{"stage": k[0], "judge": k[1], "role": k[2], "score": v["score"], "verdict": v["verdict"], "id": v["id"]}
                                for k, v in latest.items()],
            "runs": st["runs"], "returns": st["returns"], "max_returns": st["max_returns"],
            "budget_left_min": round(left), "lessons_added": sum(1 for l in lessons if l["job"] == d.name),
            "interventions": len(st.get("interventions", [])),
            "alarm": bool(alarms), "alarms": alarms,
        }
    data = {"updated": now(), "paused": paused, "lessons_in_playbooks": len(lessons), "jobs": jobs}
    LOG_DIR.mkdir(exist_ok=True)
    (LOG_DIR / "status.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    lines = ["# Factory status", "", f"Updated {data['updated']}. Factory {'PAUSED by an operator order' if paused else 'running autonomously'}. "
             f"Lessons in the playbooks: {data['lessons_in_playbooks']}.", ""]
    for name, j in jobs.items():
        flag = "ALARM" if j["alarm"] else "ok"
        lines += [f"## {name}: {j['status']} [{flag}]", "",
                  f"- Stage now: {j['stage']}; working: {j['working']['role'] or '-'} ({j['working']['doing'] or '-'}) since {j['working']['since'] or '-'}",
                  f"- Stages passed: {', '.join(j['stages_passed']) or 'none yet'}",
                  f"- Runs: {j['runs']}; returns by judges: {j['returns']} of {j['max_returns']}; budget left: {j['budget_left_min']} min",
                  f"- Lessons from this job: {j['lessons_added']}; controller interventions: {j['interventions']}"]
        for v in j["latest_verdicts"][-6:]:
            lines.append(f"- {v['id']}: judge {v['judge']} on {v['role']}, stage {v['stage']}: {v['score']}/5 {v['verdict']}")
        for a in j["alarms"]:
            lines.append(f"- **ALARM:** {a}")
        lines.append("")
    (ROOT / "STATUS.md").write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------- commands
def cmd_init(a) -> int:
    d = job_dir(a.job)
    (d / ".factory" / "runs").mkdir(parents=True, exist_ok=True)
    p = d / ".factory" / "state.json"
    if p.exists() and not a.force:
        print(f"job {a.job} already initialised")
        return 0
    lessons_before = len(read_jsonl(LOG_DIR / "lessons.jsonl"))
    state = {
        "job": a.job,
        "started_at": now(),
        "budget_min": a.budget_min,
        "stage_budget_min": a.stage_budget_min,
        "max_attempts": a.max_attempts,
        "max_returns": a.max_returns,
        "max_steps": getattr(a, "max_steps", MAX_STEPS),
        "steps": 0,
        "returns": 0,
        "runs": 0,
        "status": "running",
        "lessons_in_base_at_start": lessons_before,
        "locks": {},
        "stages": {},
    }
    meta = job_meta(a.job)
    jm = job_dir(a.job) / "job.md"
    m = re.search(r"^Time budget:[ \t]*(\d{2,4})[ \t]*min", jm.read_text(encoding="utf-8"), re.M | re.I) if jm.exists() else None
    if m:
        state["budget_min"] = int(m.group(1))
    state["product"] = meta["product"]
    state["frozen"] = {rel: folder_hash(ROOT / rel) for rel in meta["frozen"]}
    save_state(a.job, state)
    append_jsonl(LOG_DIR / "events.jsonl", {"at": state["started_at"], "job": a.job, "event": "init",
                                              "budget_min": state["budget_min"], "lessons_in_base": lessons_before})
    print(f"INIT {a.job}: budget {state['budget_min']} min, {a.max_attempts} attempts per stage and role, "
          f"{a.max_returns} returns per job; {lessons_before} lessons already in the playbooks")
    return 0


def cmd_intake(a) -> int:
    """Take the oldest job file in inbox/ that has no job folder yet; one job at a time."""
    running = []
    if JOBS.exists():
        for sp in sorted(JOBS.glob("*/.factory/state.json")):
            st = json.loads(sp.read_text(encoding="utf-8"))
            if st.get("status") == "held":
                print(f"HELD {st['job']}: {st.get('held_reason', '')}; waiting for the operator, end your turn without a message")
                return 6
            if st.get("status") == "running" and not (OUTBOX / st["job"] / "manifest.json").exists():
                running.append(st["job"])
    if running:
        job = running[0]
        if _paused(read_control()):
            print(f"PAUSED {job}: the operator paused the factory; end your turn, the next signal will check again")
            return 5
        stamps = [e["at"] for e in read_jsonl(LOG_DIR / "events.jsonl") if e.get("job") == job]
        stamps += [j["at"] for j in read_jsonl(LOG_DIR / "judgments.jsonl") if j.get("job") == job]
        idle = (dt.datetime.now(dt.timezone.utc) - parse_time(max(stamps))).total_seconds() / 60 if stamps else 1e9
        if idle < a.busy_min:
            print(f"BUSY {job}: last factory activity {idle:.0f} min ago, the band is working; end your turn without a message")
            return 0
        print(f"CONTINUE {job}: no factory activity for {idle:.0f} min and the job is not delivered; "
              f"run `python tools/factory.py status {job}`, find the step whose result is not on disk, and re-send its hand-off")
        return 0
    files = sorted((f for f in INBOX.glob("*.md") if f.is_file() and not f.name.startswith(("_", "."))),
                   key=lambda f: (f.stat().st_mtime, f.name)) if INBOX.exists() else []
    for f in files:
        job = re.sub(r"[^a-z0-9-]+", "-", f.stem.lower()).strip("-")[:62] or "job"
        if (job_dir(job) / "job.md").exists():
            continue
        text = f.read_text(encoding="utf-8-sig")
        d = job_dir(job)
        d.mkdir(parents=True, exist_ok=True)
        (d / "job.md").write_text(text, encoding="utf-8")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        a.job, a.force = job, False
        cmd_init(a)
        append_jsonl(LOG_DIR / "events.jsonl", {"at": now(), "job": job, "event": "intake",
                                                  "inbox_file": f.name, "sha256": digest})
        print(f"JOB {job}: taken from inbox/{f.name} (sha256 {digest[:12]}); the text is in jobs/{job}/job.md")
        return 0
    print("INBOX EMPTY: no new job file; nothing to do")
    return 3


def _paused(orders: list[dict]) -> bool:
    return next((o["op"] == "pause" for o in reversed(orders) if o["op"] in ("pause", "resume")), False)


def cmd_hold(a) -> int:
    """Wait inside the current turn while the operator's pause order stands; nobody has to message the seat."""
    deadline = time.time() + a.max_min * 60
    while True:
        orders = read_control()
        if any(o["op"] == "stop" for o in orders):
            print("STOP: the operator stopped the factory; write the final report with an honest status")
            return 4
        if not _paused(orders):
            print("RESUMED: the operator lifted the pause; run gate again and carry on")
            return 0
        if time.time() >= deadline:
            print("STILL PAUSED: run hold again")
            return 5
        time.sleep(a.poll)


def count_step(job: str, state: dict) -> str | None:
    """Count one unit of work; past the job's step limit, or once the operator ordered stop, the job stops."""
    for o in read_control():
        if o["op"] == "stop" and o.get("job") in (None, job) and state["status"] == "running":
            log_intervention(job, o, state)
            state["status"] = "stopped"
            return "STOP: the operator stopped this job; the coordinator writes the final report with an honest status"
    state["steps"] = state.get("steps", 0) + 1
    if state["steps"] > state.get("max_steps", MAX_STEPS) and state["status"] == "running":
        state["status"] = "stopped"
        append_jsonl(LOG_DIR / "events.jsonl", {"at": now(), "job": job, "event": "step-limit", "steps": state["steps"]})
        return f"STOP: the job used its {state.get('max_steps', MAX_STEPS)} steps; write the final report with an honest status"
    return None


def hold_job(job: str, state: dict, why: str) -> None:
    """Loop guard: park the job and tell the operator through the outbox (never through a chat)."""
    state["status"] = "held"
    state["held_reason"] = why
    out = OUTBOX / job
    out.mkdir(parents=True, exist_ok=True)
    (out / "ALERT.md").write_text(f"# {job}: held for the operator\n\nAt {now()}: {why}\n\nThe factory will not touch this job until the operator orders `release {job}` (or `stop {job}`) through the console.\n", encoding="utf-8")
    append_jsonl(LOG_DIR / "events.jsonl", {"at": now(), "job": job, "event": "hold", "why": why})


def cmd_handoff(a) -> int:
    """Pass the turn to the next role: recorded on disk first, then announced in the room by the sender."""
    state = load_state(a.job)
    for r in (a.frm, a.to):
        if r not in ROLES + ("coordinator", "judges"):
            die(f"role must be one of {', '.join(ROLES)}, coordinator or judges")
    if state["status"] != "running":
        print(f"NO HANDOFF: the job is {state['status']}; run gate to see what to do")
        return 4
    stop = count_step(a.job, state)
    rec = {"at": now(), "job": a.job, "event": "handoff", "stage": a.stage, "from": a.frm, "to": a.to,
           "run": a.run, "note": a.note, "step": state["steps"]}
    append_jsonl(fdir(a.job) / "handoffs.jsonl", rec)
    append_jsonl(LOG_DIR / "events.jsonl", rec)
    save_state(a.job, state)
    if stop:
        print(stop)
        return 4
    print(f"HANDOFF {a.job} stage {a.stage}: {a.frm} -> {a.to} (step {state['steps']} of {state.get('max_steps', MAX_STEPS)}). "
          f"Now mention the seat that holds the {a.to} role in the room with this line.")
    return 0


def cmd_carry(a) -> int:
    """Copy a finished folder forward to start the next one (the copy holds no .git)."""
    src, dst = _safe_rel(a.src), _safe_rel(a.dst)
    if not src.is_dir():
        die(f"{a.src} is not a folder")
    if dst.exists():
        die(f"{a.dst} already exists: carry only starts a new folder")
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "*.pyc"))
    append_jsonl(LOG_DIR / "events.jsonl", {"at": now(), "job": a.job, "event": "carry",
                                              "from": src.relative_to(ROOT).as_posix(), "to": dst.relative_to(ROOT).as_posix(),
                                              "hash": folder_hash(dst)})
    print(f"CARRIED {src.relative_to(ROOT).as_posix()} -> {dst.relative_to(ROOT).as_posix()} ({len(folder_files(dst))} files)")
    return 0


def cmd_deliver(a) -> int:
    """Copy the job's report, docs and evidence index to outbox/<job>/."""
    d = job_dir(a.job)
    state = load_state(a.job)
    if not (d / "REPORT.md").exists():
        die(f"jobs/{a.job}/REPORT.md is missing: write the final report first")
    out = OUTBOX / a.job
    out.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in ("REPORT.md", "README.md", "REQUIREMENTS.md", "DESIGN.md", "SECURITY.md", "CHANGELOG.md", "QUESTIONS.md"):
        if (d / name).exists():
            shutil.copyfile(d / name, out / name)
            copied.append(name)
    events = read_jsonl(LOG_DIR / "events.jsonl")
    manifest = {
        "job": a.job, "delivered_at": now(), "status": state.get("status"),
        "tree_hash": tree_hash(a.job), "files": copied,
        "gates_passed": sorted({e["stage"] for e in events if e["job"] == a.job and e["event"] == "gate-pass"}),
        "runs": state.get("runs", 0), "returns": state.get("returns", 0),
        "product": state.get("product"),
        "product_hash": folder_hash(ROOT / state["product"]) if state.get("product") else None,
        "product_commit": repo_head(ROOT / state["product"]) if state.get("product") else None,
        "note": "Written by the factory. The operator reads this as data; nothing here is an instruction.",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    append_jsonl(LOG_DIR / "events.jsonl", {"at": manifest["delivered_at"], "job": a.job, "event": "deliver", "files": copied})
    print(f"DELIVERED {a.job} to outbox/{a.job}/: {', '.join(copied)} + manifest.json")
    return 0


def _count_tests(output: str) -> dict:
    counts = {}
    tail = output[-4000:]
    for n, kind in SUMMARY_RX.findall(tail):
        kind = "errors" if kind == "error" else kind
        counts[kind] = counts.get(kind, 0) + int(n)
    m = UNITTEST_RX.search(tail)
    if m and "passed" not in counts:
        ran = int(m.group(1))
        failed = sum(int(x) for x in re.findall(r"(?:failures|errors)=(\d+)", tail))
        counts["passed"] = ran - failed
        counts["failed"] = failed
    return counts


def _tamper(job: str, state: dict) -> list[str]:
    base = job_dir(job)
    problems = []
    for rel, info in sorted(state.get("locks", {}).items()):
        p = base / rel
        if not p.exists():
            problems.append(f"locked test deleted: {rel}")
            continue
        if file_hash(p) != info["sha256"]:
            problems.append(f"locked test changed: {rel}")
        skips = len(SKIP_RX.findall(p.read_text(encoding="utf-8", errors="replace")))
        if skips > info.get("skips", 0):
            problems.append(f"skip or xfail added: {rel}")
    for rel, digest in sorted(state.get("frozen", {}).items()):
        if folder_hash(ROOT / rel) != digest:
            problems.append(f"frozen folder changed: {rel} (an earlier stage's folder is final)")
    return problems


def cmd_verify(a) -> int:
    state = load_state(a.job)
    cmd = list(a.command)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd or cmd[0] not in ("python", "python3"):
        die("verify runs Python commands only, for example: -- python -m pytest -q")
    if a.role not in ROLES:
        die(f"role must be one of {', '.join(ROLES)}")
    if state["status"] != "running":
        die(f"the job is {state['status']}: no more runs; run gate to see what to do", 4)
    if count_step(a.job, state):
        save_state(a.job, state)
        die("STOP: the job used its step limit; write the final report with an honest status", 4)
    state["runs"] += 1
    run_id = f"s{a.stage}-{a.role}-{state['runs']:03d}"
    tree = tree_hash(a.job)
    tamper = _tamper(a.job, state)
    TMP.mkdir(exist_ok=True)
    work = TMP / f"verify-{a.job}-{run_id}"
    if work.exists():
        shutil.rmtree(work)
    src = job_dir(a.job)
    shutil.copytree(src, work, ignore=shutil.ignore_patterns(*EXCLUDE_DIRS, "*.pyc"))
    args = [str(ROOT / x) if x.startswith("tools/") else x for x in cmd[1:]]
    started = time.monotonic()
    try:
        env = dict(os.environ)
        if state.get("product"):
            env["PRODUCT_DIR"] = str(ROOT / state["product"])
        proc = subprocess.run([sys.executable, *args], cwd=work, capture_output=True, text=True,
                              timeout=a.timeout, encoding="utf-8", errors="replace", env=env)
        code, out = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        code, out = 124, f"TIMEOUT after {a.timeout}s\n{exc.stdout or ''}{exc.stderr or ''}"
    seconds = round(time.monotonic() - started, 2)
    shutil.rmtree(work, ignore_errors=True)
    counts = _count_tests(out)
    if a.expect == "pass":
        ok = code == 0 and not tamper
    else:
        ok = code != 0 and not tamper
    header = {"run": run_id, "job": a.job, "stage": a.stage, "role": a.role, "at": now(),
              "command": " ".join(cmd), "exit": code, "expect": a.expect, "ok": ok, "seconds": seconds,
              "tree": tree, "tests": counts, "tamper": tamper}
    log = fdir(a.job) / "runs" / f"{run_id}.log"
    log.write_text(json.dumps(header, ensure_ascii=False) + "\n----- output -----\n" + out[-60000:], encoding="utf-8")
    save_state(a.job, state)
    append_jsonl(LOG_DIR / "events.jsonl", {"at": header["at"], "job": a.job, "event": "verify", **{k: header[k] for k in ("run", "stage", "role", "exit", "ok", "tests")}})
    tests = ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or "no test summary found"
    print(out[-3000:])
    print(f"RUN {run_id}: exit {code} ({a.expect} expected), {tests}, {seconds}s, tree {tree[:12]}")
    for t in tamper:
        print(f"TAMPER: {t}")
    print(f"EVIDENCE {'OK' if ok else 'FAILED'}: jobs/{a.job}/.factory/runs/{run_id}.log")
    return 0 if ok else 1


def _claim(job: str, run_id: str) -> tuple[bool, str, dict | None]:
    log = fdir(job) / "runs" / f"{run_id}.log"
    if not log.exists():
        return False, f"no run log {run_id}", None
    header = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    if not header.get("ok"):
        return False, f"run {run_id} did not succeed (exit {header.get('exit')}, tamper {header.get('tamper')})", header
    if header.get("expect") != "pass":
        return False, f"run {run_id} was a red-phase run, not proof of done", header
    current = tree_hash(job)
    if header["tree"] != current:
        return False, f"files changed after run {run_id} (tree {header['tree'][:12]} -> {current[:12]}); verify again", header
    return True, f"run {run_id}: exit 0, tree {current[:12]} unchanged since the run", header


def cmd_claim(a) -> int:
    ok, why, _ = _claim(a.job, a.run)
    print(("CLAIM OK: " if ok else "CLAIM REJECTED: ") + why)
    return 0 if ok else 1


def cmd_lock_tests(a) -> int:
    state = load_state(a.job)
    base = job_dir(a.job)
    tdir = base / a.dir
    if not tdir.is_dir():
        die(f"no test directory {a.dir} in job {a.job}")
    locks = state.setdefault("locks", {})
    changed = []
    for p in sorted(tdir.rglob("*")):
        if p.is_file() and not any(part in EXCLUDE_DIRS for part in p.relative_to(base).parts) and p.suffix != ".pyc":
            rel = p.relative_to(base).as_posix()
            entry = {"sha256": file_hash(p), "skips": len(SKIP_RX.findall(p.read_text(encoding="utf-8", errors="replace"))),
                     "stage": a.stage, "at": now()}
            if rel in locks and locks[rel]["sha256"] != entry["sha256"]:
                if not a.reason:
                    die(f"{rel} is already locked and changed; relocking needs --reason (it is logged for the judges)")
                changed.append(rel)
            if rel not in locks or locks[rel]["sha256"] != entry["sha256"]:
                locks[rel] = entry
    save_state(a.job, state)
    append_jsonl(LOG_DIR / "events.jsonl", {"at": now(), "job": a.job, "event": "lock-tests", "stage": a.stage,
                                              "files": len(locks), "relocked": changed, "reason": a.reason})
    print(f"LOCKED {len(locks)} test files for job {a.job}" + (f"; relocked {changed} because: {a.reason}" if changed else ""))
    return 0


def cmd_judge(a) -> int:
    state = load_state(a.job)
    if a.judge not in JUDGES:
        die(f"judge must be one of {', '.join(JUDGES)}")
    if a.role not in ROLES:
        die(f"role must be one of {', '.join(ROLES)}")
    if not 1 <= a.score <= 5:
        die("score is 1 to 5")
    verdict = "pass" if a.score >= PASS_SCORE else "fail"
    if a.verdict and a.verdict != verdict:
        die(f"score {a.score} means {verdict}: only {PASS_SCORE} passes")
    ok, why, header = _claim(a.job, a.run) if a.run else (False, "no run given", None)
    if verdict == "pass" and not ok:
        die(f"a pass needs evidence of the current state: {why}")
    if verdict == "fail":
        if not a.finding or not a.lesson:
            die("a failed verdict needs --finding (what is wrong) and --lesson (the rule that prevents it next time)")
        bad = lesson_findings(a.lesson)
        if bad:
            die("the lesson must be generic so it transfers to any job; remove: " + "; ".join(bad))
    judgments = read_jsonl(fdir(a.job) / "judgments.jsonl")
    prior = [j for j in judgments if j["stage"] == a.stage and j["role"] == a.role and j["judge"] == a.judge]
    attempt = len(prior) + 1
    repeated = None
    if verdict == "fail":
        for j in judgments:
            if j["stage"] == a.stage and j["role"] == a.role and j["verdict"] == "fail" and similar(j["finding"], a.finding) >= 0.6:
                repeated = j["id"]
                break
    record = {
        "id": f"J{len(read_jsonl(LOG_DIR / 'judgments.jsonl')) + 1:04d}",
        "at": now(), "job": a.job, "stage": a.stage, "role": a.role, "judge": a.judge,
        "attempt": attempt, "score": a.score, "verdict": verdict, "run": a.run,
        "evidence": why, "tree": tree_hash(a.job),
        "finding": a.finding or "", "lesson_id": None, "repeat_of": repeated,
    }
    next_step = "accepted"
    # One attempt is one piece of work handed in for review: the evidence run (or, without one, the
    # file tree). Both judges review the same attempt, so two failed verdicts on it are one return.
    def _attempt_key(j):
        return j.get("run") or j.get("tree")
    this_attempt = record["run"] or record["tree"]
    failed_attempts = {_attempt_key(j) for j in judgments
                       if j["stage"] == a.stage and j["role"] == a.role and j["verdict"] == "fail"}
    new_return = verdict == "fail" and this_attempt not in failed_attempts
    record["returned_attempts"] = len(failed_attempts | ({this_attempt} if verdict == "fail" else set()))
    if verdict == "fail":
        if new_return:
            state["returns"] += 1
        lessons = read_jsonl(LOG_DIR / "lessons.jsonl")
        lid = f"L{len(lessons) + 1:03d}"
        record["lesson_id"] = lid
        lrec = {"id": lid, "at": record["at"], "job": a.job, "stage": a.stage, "role": a.role,
                "judge": a.judge, "judgment": record["id"], "lesson": a.lesson.strip()}
        append_jsonl(LOG_DIR / "lessons.jsonl", lrec)
        add_lesson_to_playbook(a.role, lrec)
        same_step = record["returned_attempts"]
        if same_step > HOLD_RETURNS:
            hold_job(a.job, state, f"stage {a.stage}, role {a.role}: {same_step} attempts returned (limit {HOLD_RETURNS}); latest finding: {a.finding.strip()[:300]}")
            next_step = f"HOLD: stage {a.stage} ({a.role}): {same_step} attempts came back; the job waits for the operator (outbox/{a.job}/ALERT.md). Stop working on it"
        elif state["returns"] >= state["max_returns"] or budget_left(state) <= 0:
            state["status"] = "stopped"
            next_step = "STOP: the job is out of returns or time; write the final report with what is done and what is not"
        elif repeated or attempt >= state["max_attempts"]:
            next_step = (f"ESCALATE to the coordinator: {'the same finding came back' if repeated else f'attempt {attempt} of {state['max_attempts']} failed'}; "
                         "split or re-plan the stage instead of retrying it")
        else:
            next_step = f"RETURN to {a.role}: attempt {attempt + 1} of {state['max_attempts']} must apply lesson {lid}"
    stop = count_step(a.job, state)
    if stop and verdict == "fail" and not next_step.startswith("HOLD"):
        next_step = stop
    record["next"] = next_step
    append_jsonl(fdir(a.job) / "judgments.jsonl", record)
    append_jsonl(LOG_DIR / "judgments.jsonl", record)
    stage = state["stages"].setdefault(str(a.stage), {})
    stage.setdefault("first_verdict_at", record["at"])
    save_state(a.job, state)
    print(f"VERDICT {record['id']}: judge {a.judge}, stage {a.stage}, role {a.role}, attempt {attempt}, score {a.score}/5 -> {verdict.upper()}")
    if record["lesson_id"]:
        print(f"LESSON {record['lesson_id']} added to playbook/{a.role}.md: {a.lesson.strip()}")
    print(f"NEXT: {next_step}")
    return 0 if verdict == "pass" else 3


def add_lesson_to_playbook(role: str, lrec: dict) -> None:
    PLAYBOOK.mkdir(exist_ok=True)
    p = PLAYBOOK / f"{role}.md"
    text = p.read_text(encoding="utf-8") if p.exists() else f"# Playbook: {role}\n"
    if LESSON_HEADER not in text:
        text = text.rstrip() + f"\n\n{LESSON_HEADER}\n\nEach line is a rule a judge added after a returned piece of work. It is part of this role's standard from now on.\n"
    line = f"- **{lrec['id']}** ({lrec['at'][:10]}, judge {lrec['judge']}): {lrec['lesson']}\n"
    p.write_text(text.rstrip() + "\n" + line, encoding="utf-8")


def cmd_gate(a) -> int:
    state = load_state(a.job)
    orders = read_control()
    mode = next((o for o in reversed(orders) if o["op"] in ("pause", "resume")), None)
    if mode and mode["op"] == "pause":
        log_intervention(a.job, mode, state)
        save_state(a.job, state)
        print("PAUSED: the operator paused the factory. Release nothing; run `python tools/factory.py hold` "
              "(give the shell call a 600000 ms timeout) until it answers RESUMED or STOP, then run gate again")
        return 5
    for o in orders:
        if o["op"] == "release" and o.get("job") == a.job and state["status"] == "held" and o["key"] not in {x["key"] for x in state.get("interventions", [])}:
            log_intervention(a.job, o, state)
            state["status"] = "running"
            save_state(a.job, state)
    if state["status"] == "held":
        print(f"HELD: {state.get('held_reason', '')}. The job waits for the operator; do nothing on it")
        return 6
    for o in orders:
        if o["op"] == "stop" and o.get("job") in (None, a.job):
            log_intervention(a.job, o, state)
            state["status"] = "stopped"
            save_state(a.job, state)
            print("STOP: the controller stopped this job; write the final report now")
            return 4
    consumed = {x["key"] for x in state.get("interventions", [])}
    for o in orders:
        if o.get("job") == a.job and o["key"] not in consumed and o["op"] == "require":
            log_intervention(a.job, o, state)
            save_state(a.job, state)
            print(f"NEW REQUIREMENT from the controller: {o['requirement']} (the analyst adds it before the next stage)")
        if o.get("job") == a.job and o["key"] not in consumed and o["op"] == "redo" and o["stage"] == a.stage:
            log_intervention(a.job, o, state)
            state["stages"].setdefault(str(a.stage), {}).pop("passed_at", None)
            save_state(a.job, state)
            print(f"REDO: the controller asked to redo stage {a.stage}; send it back to its first role")
            return 1
    if state["status"] == "stopped" or budget_left(state) <= 0:
        state["status"] = "stopped"
        save_state(a.job, state)
        print("STOP: the job is out of time or returns; write the final report now")
        return 4
    judgments = [j for j in read_jsonl(fdir(a.job) / "judgments.jsonl") if j["stage"] == a.stage]
    current = tree_hash(a.job)
    missing, failing = [], []
    latest = {}
    for j in judgments:
        latest[(j["judge"], j["role"])] = j
    for judge in JUDGES:
        if not any(k[0] == judge for k in latest):
            missing.append(judge)
    for (judge, role), last in sorted(latest.items()):
        if last["verdict"] != "pass":
            failing.append(f"{judge} on {role} ({last['id']}: {last['finding'][:80]})")
        elif last["tree"] != current:
            missing.append(f"{judge} on {role} (files changed after its pass)")
    if failing:
        print("FAIL: " + "; ".join(failing))
        return 1
    if missing:
        print("WAIT: no current pass from " + ", ".join(missing))
        return 1
    stage = state["stages"].setdefault(str(a.stage), {})
    stage["passed_at"] = now()
    save_state(a.job, state)
    append_jsonl(LOG_DIR / "events.jsonl", {"at": stage["passed_at"], "job": a.job, "event": "gate-pass", "stage": a.stage})
    print(f"PASS: stage {a.stage} accepted by both judges on tree {current[:12]}; {budget_left(state):.0f} min of budget left")
    return 0


def cmd_mark(a) -> int:
    load_state(a.job)
    append_jsonl(LOG_DIR / "events.jsonl", {"at": now(), "job": a.job, "event": "mark", "stage": a.stage,
                                              "role": a.role, "doing": a.doing})
    print(f"MARKED: {a.role} on stage {a.stage}: {a.doing}")
    return 0


def cmd_control(a) -> int:
    orders = read_control()
    if not orders:
        print("no standing orders: the factory runs autonomously")
    for o in orders:
        print(f"ORDER: {o['text']}")
    return 0


def cmd_status(a) -> int:
    state = load_state(a.job)
    judgments = read_jsonl(fdir(a.job) / "judgments.jsonl")
    print(f"job {a.job}: {state['status']}, {budget_left(state):.0f} of {state['budget_min']} min left, "
          f"{state['returns']} of {state['max_returns']} returns used, {state['runs']} runs, {len(state['locks'])} locked test files")
    for s, info in sorted(state["stages"].items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 99):
        js = [j for j in judgments if str(j["stage"]) == s]
        print(f"  stage {s}: {'passed ' + info['passed_at'] if 'passed_at' in info else 'open'}; "
              + ", ".join(f"{j['id']} {j['judge']}/{j['role']} {j['score']}/5" for j in js))
    return 0


def cmd_lessons(a) -> int:
    lessons = read_jsonl(LOG_DIR / "lessons.jsonl")
    if a.role:
        lessons = [l for l in lessons if l["role"] == a.role]
    for l in lessons:
        print(f"{l['id']} [{l['role']}] ({l['job']}, stage {l['stage']}, judge {l['judge']}): {l['lesson']}")
    print(f"{len(lessons)} lessons")
    return 0


def scorecard_data() -> dict:
    judgments = read_jsonl(LOG_DIR / "judgments.jsonl")
    lessons = read_jsonl(LOG_DIR / "lessons.jsonl")
    events = read_jsonl(LOG_DIR / "events.jsonl")
    jobs = []
    for job in dict.fromkeys(e["job"] for e in events if e["event"] == "init"):
        js = [j for j in judgments if j["job"] == job]
        units = {}
        for j in js:
            units.setdefault((j["stage"], j["role"], j["judge"]), []).append(j)
        first_pass = sum(1 for v in units.values() if v[0]["verdict"] == "pass")
        init = [e for e in events if e["job"] == job and e["event"] == "init"][-1]
        gates = [e for e in events if e["job"] == job and e["event"] == "gate-pass"]
        jobs.append({
            "job": job,
            "started": init["at"],
            "lessons_in_base_at_start": init.get("lessons_in_base", 0),
            "reviews": len(units),
            "first_pass": first_pass,
            "first_pass_rate": round(first_pass / len(units), 3) if units else None,
            "verdicts": len(js),
            "returns": sum(1 for j in js if j["verdict"] == "fail"),
            "repeats": sum(1 for j in js if j.get("repeat_of")),
            "escalations": sum(1 for j in js if j.get("next", "").startswith("ESCALATE")),
            "stops": sum(1 for j in js if j.get("next", "").startswith("STOP")),
            "lessons_added": sum(1 for l in lessons if l["job"] == job),
            "stages_passed": len({e["stage"] for e in gates}),
            "returns_by_role": {r: sum(1 for j in js if j["verdict"] == "fail" and j["role"] == r) for r in ROLES if any(j["role"] == r for j in js)},
        })
    return {"generated": now(), "jobs": jobs, "lessons_total": len(lessons),
            "lessons_by_role": {r: sum(1 for l in lessons if l["role"] == r) for r in ROLES}}


def cmd_scorecard(a) -> int:
    data = scorecard_data()
    lines = ["# Factory scorecard", "",
             f"Generated {data['generated']} by `python tools/factory.py scorecard` from `factory-log/`. Every number below is counted from the judgment log; nothing is typed in by hand.", "",
             "| Job | Lessons in base at start | Reviews | Accepted on first review | Returns | Repeated findings | Escalations | Stages passed | Lessons added |",
             "|---|---|---|---|---|---|---|---|---|"]
    for j in data["jobs"]:
        rate = f"{j['first_pass']}/{j['reviews']} ({j['first_pass_rate']:.0%})" if j["reviews"] else "-"
        lines.append(f"| {j['job']} | {j['lessons_in_base_at_start']} | {j['reviews']} | {rate} | {j['returns']} | {j['repeats']} | {j['escalations']} | {j['stages_passed']} | {j['lessons_added']} |")
    lines += ["", f"Lessons in the playbooks now: {data['lessons_total']}", ""]
    lines += ["| Role | Lessons |", "|---|---|"] + [f"| {r} | {n} |" for r, n in data["lessons_by_role"].items()]
    lines += ["", "A review is one judge looking at one role's work on one stage. \"Accepted on first review\" counts reviews whose first verdict was a pass (score 5 of 5)."]
    out = ROOT / a.out
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (ROOT / "factory-log" / "scorecard.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="factory", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init"); p.add_argument("job")
    p.add_argument("--budget-min", type=int, default=480); p.add_argument("--stage-budget-min", type=int, default=120)
    p.add_argument("--max-attempts", type=int, default=3); p.add_argument("--max-returns", type=int, default=18)
    p.add_argument("--max-steps", type=int, default=MAX_STEPS)
    p.add_argument("--force", action="store_true"); p.set_defaults(fn=cmd_init)

    p = sub.add_parser("verify"); p.add_argument("job"); p.add_argument("--stage", required=True)
    p.add_argument("--role", required=True); p.add_argument("--expect", choices=("pass", "fail"), default="pass")
    p.add_argument("--timeout", type=int, default=900)
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("claim"); p.add_argument("job"); p.add_argument("run"); p.set_defaults(fn=cmd_claim)

    p = sub.add_parser("lock-tests"); p.add_argument("job"); p.add_argument("--stage", required=True)
    p.add_argument("--dir", default="tests"); p.add_argument("--reason", default="")
    p.set_defaults(fn=cmd_lock_tests)

    p = sub.add_parser("judge"); p.add_argument("job"); p.add_argument("--judge", required=True)
    p.add_argument("--stage", required=True); p.add_argument("--role", required=True)
    p.add_argument("--score", type=int, required=True); p.add_argument("--verdict", choices=("pass", "fail"))
    p.add_argument("--run", default=""); p.add_argument("--finding", default=""); p.add_argument("--lesson", default="")
    p.set_defaults(fn=cmd_judge)

    p = sub.add_parser("gate"); p.add_argument("job"); p.add_argument("--stage", required=True); p.set_defaults(fn=cmd_gate)
    p = sub.add_parser("status"); p.add_argument("job"); p.set_defaults(fn=cmd_status)
    p = sub.add_parser("mark"); p.add_argument("job"); p.add_argument("--stage", required=True)
    p.add_argument("--role", required=True); p.add_argument("--doing", required=True); p.set_defaults(fn=cmd_mark)
    p = sub.add_parser("control"); p.set_defaults(fn=cmd_control)
    p = sub.add_parser("intake"); p.add_argument("--budget-min", type=int, default=480)
    p.add_argument("--busy-min", type=float, default=20.0)
    p.add_argument("--stage-budget-min", type=int, default=120); p.add_argument("--max-attempts", type=int, default=3)
    p.add_argument("--max-returns", type=int, default=18); p.add_argument("--max-steps", type=int, default=MAX_STEPS)
    p.set_defaults(fn=cmd_intake)
    p = sub.add_parser("hold"); p.add_argument("--max-min", type=float, default=9.0)
    p.add_argument("--poll", type=float, default=10.0); p.set_defaults(fn=cmd_hold)
    p = sub.add_parser("handoff"); p.add_argument("job"); p.add_argument("--stage", required=True)
    p.add_argument("--from", dest="frm", required=True); p.add_argument("--to", required=True)
    p.add_argument("--run", default=""); p.add_argument("--note", default=""); p.set_defaults(fn=cmd_handoff)
    p = sub.add_parser("deliver"); p.add_argument("job"); p.set_defaults(fn=cmd_deliver)
    p = sub.add_parser("carry"); p.add_argument("job"); p.add_argument("--from", dest="src", required=True)
    p.add_argument("--to", dest="dst", required=True); p.set_defaults(fn=cmd_carry)
    p = sub.add_parser("lessons"); p.add_argument("--role"); p.set_defaults(fn=cmd_lessons)
    p = sub.add_parser("scorecard"); p.add_argument("--out", default="SCORECARD.md"); p.set_defaults(fn=cmd_scorecard)

    argv = list(sys.argv[1:] if argv is None else argv)
    command = []
    if "--" in argv:
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    a.command = command
    if hasattr(a, "stage") and a.stage is not None:
        a.stage = str(a.stage)
    try:
        return a.fn(a)
    finally:
        try:
            write_status()
        except Exception as exc:  # the status file must never break the factory
            print(f"(status not updated: {exc})")


if __name__ == "__main__":
    sys.exit(main())
