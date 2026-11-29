"""Take in the other recorder line's hot names before a job starts, so both lines record the same names.

usage: python3 -I recorder/merge_hot.py MY_STATE_JSON OTHER_STATE_JSON [OTHER_STATE_JSON ...]

The events source keeps its hot names (moves) and listing windows as hashes with expiry times (state["events"]
["hot"] and ["new"]). Each line reads the other's published state (recorder-state or recorder-b-state; both
copies, the newer is used) and adds any name the other has hot that this one doesn't, keeping the later expiry.
Nothing else is taken: each line keeps its own record of what it has seen. Writes MY_STATE_JSON in place.
"""

import json
import math
import os
import re
import sys
import time


def main() -> None:
    mine_p, others = sys.argv[1], sys.argv[2:]
    mine = json.load(open(mine_p))
    best = None
    for p in others:
        try:
            o = json.load(open(p)).get("events") or {}
        except Exception:
            continue
        if best is None or o.get("last", 0) > best.get("last", 0):
            best = o
    if not best:
        print("no state of the other line")
        return
    ev = mine.setdefault("events", {})
    now = time.time()
    added = 0
    for k in ("hot", "new"):
        cur = ev.setdefault(k, {})
        theirs = best.get(k) or {}
        if not isinstance(theirs, dict):
            continue
        for h, exp in theirs.items():
            # only what the events source writes: 16-hex-digit hashes and finite numeric expiries
            if not (isinstance(h, str) and re.fullmatch(r"[0-9a-f]{16}", h)) or isinstance(exp, bool) \
                    or not isinstance(exp, (int, float)) or not math.isfinite(exp):
                continue
            if exp > now and exp > cur.get(h, 0):
                added += h not in cur
                cur[h] = exp
    tmp = mine_p + ".tmp"  # written whole, then put in place: a failure never leaves a half-written state
    with open(tmp, "w") as f:
        json.dump(mine, f)
    os.replace(tmp, mine_p)
    print(f"took in {added} hot names from the other line")


if __name__ == "__main__":
    main()
