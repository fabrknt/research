"""$10k round trip (rt, bp) by day, open and closed session, for the names given.
usage: python3 -I daysrt.py loop.summary.jsonl MSFTx GMEx ..."""
import subprocess, sys
out = subprocess.run([sys.executable, "-I", "table.py", sys.argv[1], "--by", "day"], capture_output=True, text=True).stdout
names = sys.argv[2:]
d = {}
for l in out.splitlines()[2:]:
    p = l.split()
    if len(p) < 12 or p[1] != "10000" or p[0] not in names: continue
    d.setdefault(p[3], {}).setdefault(p[0], {})[p[2]] = p[5] + "/" + p[4] + "h"
print("day   " + "".join(f"{n+' open':>16}{n+' closed':>16}" for n in names))
for day in sorted(d):
    print(day + "  " + "".join(f"{d[day].get(n,{}).get('open','.'):>16}{d[day].get(n,{}).get('closed','.'):>16}" for n in names))
