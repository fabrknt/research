"""Open session, $10k, per UTC day for the names given (default NVDAx SPCXx): day medians of buy, sell, hedge, r_buy, r_sell
from table.py --by day, plus the midpoint (buy+sell)/2 = where Solana sits vs the xyz mid.
usage: python3 -I nvdaside.py loop.summary.jsonl [NAME ...]"""
import subprocess, sys
names = sys.argv[2:] or ["NVDAx", "SPCXx"]
out = subprocess.run([sys.executable, "-I", "table.py", sys.argv[1], "--by", "day"], capture_output=True, text=True).stdout
for n in names:
    print(n, "day   buy    sell   mid   hedge  r_buy r_sell")
    for l in out.splitlines()[2:]:
        p = l.split()
        if len(p) < 12 or p[0] != n or p[1] != "10000" or p[2] != "open" or p[9] == "-": continue
        b, s = float(p[6]), float(p[7])
        print(f"  {p[3]} {b:6.1f} {s:6.1f} {(b+s)/2:6.1f} {p[8]:>6} {p[9]:>6} {p[10]:>6}")
