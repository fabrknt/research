"""Per name, per open session-day, $10k: max(r_buy,r_sell) day median from table.py --by day.
Prints days with max>=10, days seen, min and median of the better side, and whether both sides >=10 each day."""
import subprocess, sys, statistics as st
out = subprocess.run([sys.executable, "-I", "table.py", sys.argv[1], "--by", "day"], capture_output=True, text=True).stdout
d = {}
for l in out.splitlines()[2:]:
    p = l.split()
    if len(p) < 12 or p[1] != "10000" or p[2] != "open" or p[9] == "-": continue
    d.setdefault(p[0], []).append((p[3], float(p[9]), float(p[10])))
print("name    days  best>=10  both>=10  min_best  med_best  days_list(best)")
for n, r in sorted(d.items()):
    b = [max(x[1], x[2]) for x in r]
    print(f"{n:7} {len(r):4} {sum(x>=10 for x in b):8} {sum(min(x[1],x[2])>=10 for x in r):9} {min(b):9.1f} {st.median(b):9.1f}  " + " ".join(f"{x[0]}:{m:.0f}" for x, m in zip(r, b)))
