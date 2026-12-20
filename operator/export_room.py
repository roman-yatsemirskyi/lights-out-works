"""Export a Band room's full transcript (every message type) to JSON, oldest first.

usage: python export_room.py <room-id> <out.json>
Uses `band room messages --json` page by page with the returned cursor, as the account owner.
Also writes <out>.md: a readable transcript of text messages (thoughts and tool calls left out).
"""
import json
import os
import subprocess
import sys

BAND = os.path.join(os.environ["LOCALAPPDATA"], "Band", "band.exe")


def page(room, cursor=None):
    cmd = [BAND, "room", "messages", room, "--json"]
    if cursor:
        cmd += ["--cursor", cursor]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return json.loads(out)


def main(room, out):
    seen, msgs, cursor = set(), [], None
    while True:
        d = page(room, cursor)
        for m in d["messages"]:
            if m["id"] not in seen:
                seen.add(m["id"])
                msgs.append(m)
        if not d.get("has_more") or not d.get("next_cursor"):
            break
        cursor = d["next_cursor"]
    msgs.sort(key=lambda m: m["inserted_at"])
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"room": room, "messages": msgs}, fh, ensure_ascii=False, indent=1)
    lines = [f"# Band room {room}", "", f"{len(msgs)} messages exported (all types); text messages below.", ""]
    for m in msgs:
        if m.get("message_type") == "text":
            lines.append(f"**{m['inserted_at'][:19]}Z {m.get('sender_name')}**: {m.get('content','').strip()}\n")
    with open(out[:-5] + ".md", "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    kinds = {}
    for m in msgs:
        kinds[m.get("message_type")] = kinds.get(m.get("message_type"), 0) + 1
    print(f"exported {len(msgs)} messages: {kinds}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
