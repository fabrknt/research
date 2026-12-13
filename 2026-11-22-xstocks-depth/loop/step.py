"""Open session, $10k: for every name, median over session-days of the day-median buy and sell (bp vs xyz mid), for days before 12-04 and from 12-04 on.
Shows whether the SPCXx sell-side step on 12-04 is shared by other names. usage: python3 -I step.py loop.summary.jsonl"""
import subprocess, sys, statistics as st
out = subprocess.run([sys.executable, "-I", "table.py", sys.argv[1], "--by", "day"], capture_output=True, text=True).stdout
d = {}
for l in out.splitlines()[2:]:
    p = l.split()
    if len(p) < 12 or p[1] != "10000" or p[2] != "open" or "-" in (p[6], p[7]): continue
    d.setdefault(p[0], []).append((p[3], float(p[6]), float(p[7])))
print("name   n_pre n_post  buy_pre buy_post  sell_pre sell_post  dsell(post-pre; negative = sell worse for dealer? sell is negative)")
for n, r in sorted(d.items()):
    pre = [x for x in r if x[0] < "12-04"]; post = [x for x in r if x[0] >= "12-04"]
    if not pre or not post: continue
    f = lambda v: st.median(v)
    bp, bq = f([x[1] for x in pre]), f([x[1] for x in post])
    sp, sq = f([x[2] for x in pre]), f([x[2] for x in post])
    print(f"{n:7}{len(pre):4}{len(post):6} {bp:8.1f}{bq:8.1f} {sp:9.1f}{sq:8.1f} {sq-sp:8.1f}")
