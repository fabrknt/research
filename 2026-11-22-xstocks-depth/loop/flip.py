"""Per name, per open session-day at $10k: which side is better (B=r_buy, S=r_sell) by day median, from table.py --by day.
Prints the B/S string by day, number of flips between consecutive days, and share of days B is better."""
import subprocess, sys
out = subprocess.run([sys.executable, "-I", "table.py", sys.argv[1], "--by", "day"], capture_output=True, text=True).stdout
d = {}
for l in out.splitlines()[2:]:
    p = l.split()
    if len(p) < 12 or p[1] != "10000" or p[2] != "open" or p[9] == "-": continue
    d.setdefault(p[0], []).append((p[3], float(p[9]), float(p[10])))
print("name    days  B_days  flips  sides(by day, B/S)  last_day")
for n, r in sorted(d.items()):
    s = "".join("B" if x[1] >= x[2] else "S" for x in r)
    fl = sum(a != b for a, b in zip(s, s[1:]))
    print(f"{n:7} {len(r):4} {s.count('B'):6} {fl:6}  {s:10} {r[-1][0]}")
