"""Open-session $100k cells with buy and sell quoted but no r_buy/r_sell: list them by UTC day and hour, per name; then per day
the number of open hours at $10k with the better side < 10 bp for NVDAx, SPCXx, ANTx, TSLAx (hours with a hedge value) over the hours of that day.
usage: python3 -I nohedge.py loop.summary.jsonl"""
import json, sys, datetime as D
hs = {}
for l in open(sys.argv[1]):
    if l.strip():
        h = json.loads(l)
        if h.get("start") is not None:
            hs.setdefault(h["start"], h)
def ts(h):
    return D.datetime.fromtimestamp(h["start"], D.timezone.utc)
print("no-hedge open $100k cells (quoted, r_buy/r_sell missing): day hour name")
byday = {}
for k in sorted(hs):
    h = hs[k]; t = ts(h)
    for c in h["cells"]:
        if c["usd"] == 100000 and c["sess"] == "open" and c.get("buy") is not None and c.get("sell") is not None \
           and (c.get("r_buy") is None or c.get("r_sell") is None):
            print(t.strftime("%m-%d %H"), c["sym"])
            byday.setdefault(t.strftime("%m-%d"), set()).add(t.strftime("%H"))
print("distinct (day) -> hours with at least one name:", {d: sorted(v) for d, v in byday.items()})
print("\n$10k open, thin names: day  name  hours  best<10")
st = {}
for k in sorted(hs):
    h = hs[k]; t = ts(h)
    for c in h["cells"]:
        if c["usd"] == 10000 and c["sess"] == "open" and c["sym"] in ("NVDAx", "SPCXx", "ANTx", "TSLAx") \
           and c.get("r_buy") is not None and c.get("r_sell") is not None:
            s = st.setdefault((t.strftime("%m-%d"), c["sym"]), [0, 0])
            s[0] += 1; s[1] += max(c["r_buy"], c["r_sell"]) < 10
for (d, n), s in sorted(st.items()):
    print(d, n, s[0], s[1])
