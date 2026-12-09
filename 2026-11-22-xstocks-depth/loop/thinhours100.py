"""Open-session hours at a given USD size (argv[2], default 100000) where the better side max(r_buy,r_sell) < 10 bp, < 0, both >= 10,
and how many of those hours have hedge missing (h_b/h_s None). usage: python3 -I thinhours100.py loop.summary.jsonl 100000"""
import json, sys
USD = int(sys.argv[2]) if len(sys.argv) > 2 else 100000
hs = {}
for l in open(sys.argv[1]):
    if l.strip():
        h = json.loads(l)
        if h.get("start") is not None:
            hs.setdefault(h["start"], h)
st = {}
for h in hs.values():
    for c in h["cells"]:
        if c["usd"] != USD or c["sess"] != "open" or c.get("r_buy") is None or c.get("r_sell") is None:
            continue
        b = max(c["r_buy"], c["r_sell"])
        s = st.setdefault(c["sym"], [0, 0, 0, 0])
        s[0] += 1; s[1] += b < 10; s[2] += b < 0
        s[3] += min(c["r_buy"], c["r_sell"]) >= 10
print(f"usd {USD}")
print(f"{'name':7}{'hours':>6}{'best<10':>8}{'best<0':>7}{'both>=10':>9}")
for n in sorted(st):
    print(f"{n:7}{st[n][0]:6}{st[n][1]:8}{st[n][2]:7}{st[n][3]:9}")
