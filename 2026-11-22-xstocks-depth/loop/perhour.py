"""Per-hour min(r_buy, r_sell) at $10k for the given names, closed-labelled hours from 27 Nov 21:00 UTC on, with hedge bp.
Shows which hour a dip came from. usage: python3 -I perhour.py loop.summary.jsonl MSTRx COINx STRCx"""
import json, sys, datetime as d
hs = {}
for l in open(sys.argv[1]):
    if l.strip():
        h = json.loads(l)
        if h.get("start") is not None:
            hs.setdefault(h["start"], h)
names = sys.argv[2:]
t0 = d.datetime(2026, 11, 27, 21, tzinfo=d.timezone.utc).timestamp()
print("hour(UTC)   " + "  ".join(f"{n:>13}" for n in names), "  (min-side/hedge)")
for k in sorted(hs):
    if k < t0:
        continue
    row = []
    for n in names:
        c = [x for x in hs[k]["cells"] if x["sym"] == n and x["usd"] == 10000]
        c = c[0] if c else None
        if not c or c.get("r_buy") is None or c.get("r_sell") is None:
            row.append(f"{'-':>13}")
        else:
            hd = c.get("hedge")
            row.append(f"{min(c['r_buy'], c['r_sell']):7.1f}/{hd if hd is not None else float('nan'):5.1f}")
    print(d.datetime.fromtimestamp(k, d.timezone.utc).strftime("%d %H:%M"), "  ", "  ".join(row))
