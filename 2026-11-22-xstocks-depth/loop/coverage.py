"""Open-session coverage per name at one USD size (argv[2]): cells present, cells with buy and sell both measured,
cells with r_buy and r_sell (hedge exists), cells where buy/sell exist but a hedge-adjusted value is missing, and among those
the median of max(buy,-sell)... plus the hours-of-day (UTC) range with a 100k cell. usage: python3 -I coverage.py loop.summary.jsonl 100000"""
import json, sys, statistics as S
USD = int(sys.argv[2])
hs = {}
for l in open(sys.argv[1]):
    if l.strip():
        h = json.loads(l)
        if h.get("start") is not None:
            hs.setdefault(h["start"], h)
st = {}
for h in hs.values():
    for c in h["cells"]:
        if c["usd"] != USD or c["sess"] != "open":
            continue
        s = st.setdefault(c["sym"], dict(cells=0, quote=0, hedged=0, nohedge=0, nh_best=[]))
        s["cells"] += 1
        hasq = c.get("buy") is not None and c.get("sell") is not None
        s["quote"] += hasq
        hed = c.get("r_buy") is not None and c.get("r_sell") is not None
        s["hedged"] += hed
        if hasq and not hed:
            s["nohedge"] += 1
            s["nh_best"].append(max(c["buy"], -c["sell"]))
print(f"usd {USD} open")
print(f"{'name':7}{'cells':>6}{'quoted':>7}{'hedged':>7}{'quoted_nohedge':>15}{'med_best_nohedge':>17}")
for n in sorted(st):
    s = st[n]
    m = f"{S.median(s['nh_best']):.1f}" if s["nh_best"] else "-"
    print(f"{n:7}{s['cells']:6}{s['quote']:7}{s['hedged']:7}{s['nohedge']:15}{m:>17}")
