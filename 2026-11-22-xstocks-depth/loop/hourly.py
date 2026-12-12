"""Hour by hour (UTC hour of the record's start) for one name at $10k in open session, on the given MM-DD days: buy, sell, r_buy, r_sell.
usage: python3 -I hourly.py loop.summary.jsonl NAME MM-DD [MM-DD ...]"""
import json, sys, datetime as dt
path, name, days = sys.argv[1], sys.argv[2], sys.argv[3:]
rows = {}
for l in open(path):
    r = json.loads(l)
    t = dt.datetime.fromtimestamp(r["start"], dt.timezone.utc)
    for c in r["cells"]:
        if c["sym"] == name and c["usd"] == 10000 and c["sess"] == "open":
            rows.setdefault(t.strftime("%m-%d"), []).append((t.hour, c.get("buy"), c.get("sell"), c.get("r_buy"), c.get("r_sell")))
f = lambda x: "   -" if x is None else f"{x:6.1f}"
print(name, "day hr   buy   sell  r_buy r_sell")
for d in days:
    for h, b, s, rb, rs in rows.get(d, []):
        print(f"  {d} {h:02d} {f(b)} {f(s)} {f(rb)} {f(rs)}")
