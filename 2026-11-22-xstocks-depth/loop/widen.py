"""Per name, $10k open: rt and best-side room on the newest open day vs the median of earlier open days (table.py --by day)."""
import subprocess, sys, statistics as st
out = subprocess.run([sys.executable, "-I", "table.py", sys.argv[1], "--by", "day"], capture_output=True, text=True).stdout
d = {}
for l in out.splitlines()[2:]:
    p = l.split()
    if len(p) < 12 or p[1] != "10000" or p[2] != "open": continue
    best = max(float(p[9]), float(p[10])) if p[9] != "-" else None
    d.setdefault(p[0], []).append((p[3], float(p[5]), best))
last = max(r[-1][0] for r in d.values())
print("newest day", last)
print("name    rt_new rt_prev_med  ratio  best_new best_prev_med  ratio")
for n, r in sorted(d.items()):
    if r[-1][0] != last or len(r) < 2: continue
    rt0 = st.median(x[1] for x in r[:-1]); rt1 = r[-1][1]
    if r[-1][2] is None: print(f"{n:7} {rt1:6.1f} {rt0:11.1f} {rt1/rt0:6.2f}        -            -      -"); continue
    b0 = st.median(x[2] for x in r[:-1]); b1 = r[-1][2]
    print(f"{n:7} {rt1:6.1f} {rt0:11.1f} {rt1/rt0:6.2f} {b1:9.1f} {b0:13.1f} {b1/b0:6.2f}")
