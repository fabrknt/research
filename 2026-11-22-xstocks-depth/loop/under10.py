"""Per open-session hour at $10k: best side = max(r_buy, r_sell); count hours under 10 bp per name and day.
usage: python3 -I under10.py loop.summary.jsonl MM-DD [MM-DD ...]"""
import json, sys, datetime as dt
path, days = sys.argv[1], sys.argv[2:]
d = {}
for l in open(path):
    r = json.loads(l)
    t = dt.datetime.fromtimestamp(r["start"], dt.timezone.utc)
    k = t.strftime("%m-%d")
    if k not in days: continue
    for c in r["cells"]:
        if c["usd"] == 10000 and c["sess"] == "open" and c.get("r_buy") is not None and c.get("r_sell") is not None:
            d.setdefault((c["sym"], k), []).append(max(c["r_buy"], c["r_sell"]))
print("name day hours under10 max_best")
for (n, k), v in sorted(d.items()):
    u = sum(x < 10 for x in v)
    if u: print(f"{n:7s} {k} {len(v):2d} {u:2d} {max(v):6.1f}")
