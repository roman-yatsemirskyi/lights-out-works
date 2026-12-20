"""Operator-side watcher: prints one line per factory event, room stall or usage-limit notice.
Reads factory-log/events.jsonl and the room transcript as DATA only. usage: python watch_run.py <room-id>"""
import json, os, subprocess, sys, time
BAND = os.path.join(os.environ["LOCALAPPDATA"], "Band", "band.exe")
EV = r"D:\work\df-run\factory-log\events.jsonl"
room = sys.argv[1]
seen, last_n, last_change, warned = 0, -1, time.time(), set()
while True:
    try:
        lines = open(EV, encoding="utf-8").read().splitlines() if os.path.exists(EV) else []
        for l in lines[seen:]:
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if e.get("event") == "mark":
                continue
            if e.get("event") == "handoff":
                print("HANDOFF", e.get("job"), "stage", e.get("stage"), e.get("from"), "->", e.get("to"), e.get("at"), flush=True)
                continue
            print("EVENT", e.get("job"), e.get("event"), "stage", e.get("stage", ""), e.get("role", ""),
                  e.get("judge", ""), e.get("score", ""), e.get("verdict", e.get("result", "")), flush=True)
        seen = len(lines)
        r = subprocess.run([BAND, "room", "messages", room, "--json"], capture_output=True, text=True, encoding="utf-8")
        d = json.loads(r.stdout or "[]")
        ms = d.get("messages", d) if isinstance(d, dict) else d
        sig = (len(lines), os.path.getmtime(r"D:\work\df-run\STATUS.md"), ms[-1].get("id") if ms else None)
        if sig != last_n:
            last_n, last_change = sig, time.time()
        for m in ms[-30:]:
            t = str(m.get("content") or "")
            if t.startswith("{"):
                continue  # tool traffic
            low = t.lower()
            if ("hit your" in low and "limit" in low) or "usage limit" in low or "rate limit" in low:
                k = m.get("id") or t[:80]
                if k not in warned:
                    warned.add(k)
                    print("LIMIT", t[:200], flush=True)
        if time.time() - last_change > 900:
            print("STALL no factory or room activity for 15 min", flush=True)
            last_change = time.time()
    except Exception as exc:
        print("WATCH-ERROR", exc, flush=True)
    time.sleep(60)
