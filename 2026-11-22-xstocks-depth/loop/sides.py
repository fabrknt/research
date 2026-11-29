"""Per-hour r_buy / r_sell at $10k for one name, from 28 Nov 18:00 UTC. usage: python3 -I sides.py loop.summary.jsonl COINx"""
import json, sys, datetime as d
hs = {}
for l in open(sys.argv[1]):
    if l.strip():
        h = json.loads(l)
        if h.get("start") is not None:
            hs.setdefault(h["start"], h)
n = sys.argv[2]
t0 = d.datetime(2026, 11, 28, 18, tzinfo=d.timezone.utc).timestamp()
print("hour(UTC)   r_buy  r_sell  hedge")
for k in sorted(hs):
    if k < t0: continue
    c = [x for x in hs[k]["cells"] if x["sym"] == n and x["usd"] == 10000]
    if not c: continue
    c = c[0]
    f = lambda v: f"{v:7.1f}" if v is not None else "      -"
    print(d.datetime.fromtimestamp(k, d.timezone.utc).strftime("%d %H:%M"), f(c.get("r_buy")), f(c.get("r_sell")), f(c.get("hedge")))
