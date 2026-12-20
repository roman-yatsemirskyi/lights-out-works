"""Return share per job from factory-log/judgments.jsonl (data only). Usage: python quality_watch.py [job-prefix]"""
import json, sys
from collections import Counter
pref = sys.argv[1] if len(sys.argv) > 1 else "exposure"
rows = [json.loads(l) for l in open("D:/work/df-run/factory-log/judgments.jsonl", encoding="utf-8") if l.strip()]
st = [json.load(open(p, encoding="utf-8")) for p in __import__("glob").glob("D:/work/df-run/jobs/*/.factory/state.json")]
for job in sorted({r["job"] for r in rows if r["job"].startswith(pref)} | {s["job"] for s in st if s["job"].startswith(pref)}):
    js = [r for r in rows if r["job"] == job]
    ret = [r for r in js if r.get("verdict") != "pass"]
    wk = [r for r in js if r.get("role") in ("tester", "developer", "qa", "writer", "security", "release")]
    wret = [r for r in wk if r.get("verdict") != "pass"]
    by = Counter(r.get("role") for r in ret)
    s = next((x for x in st if x["job"] == job), {})
    print(f"{job}: verdicts {len(js)}, returns {len(ret)} ({(len(ret)/len(js)*100 if js else 0):.0f}%), workers {len(wret)}/{len(wk)} ({(len(wret)/len(wk)*100 if wk else 0):.0f}%), by role {dict(by)}, status {s.get('status')}")
