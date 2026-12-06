"""Per name at $10k, closed hours: rt of the newest full closed day (12-05) and of 12-06 (partial)
vs the median of rt over closed days before 12-05. Reads table.py --by day output.
Usage: python3 -I closed5.py loop.summary.jsonl"""
import subprocess, sys, statistics as st

out = subprocess.run([sys.executable, "-I", "table.py", sys.argv[1], "--by", "day"],
                     capture_output=True, text=True, check=True).stdout
days = {}
for ln in out.splitlines():
    p = ln.split()
    if len(p) < 7 or p[1] != "10000" or p[2] != "closed" or "-" not in p[3] or p[3].count("-") != 1:
        continue
    try:
        days.setdefault(p[0], {})[p[3]] = (int(p[4]), float(p[5]), p[8])
    except ValueError:
        pass
print("name     n_prev prev_med  rt_1205 ratio  hours  rt_1206 ratio  hours  hedge_1205")
twice = 0; tot = 0
for n, d in sorted(days.items()):
    prev = [v[1] for k, v in d.items() if k < "12-05" and k >= "11-22" and k.startswith("1")
            and (k >= "11-22" and k <= "12-04")]
    if "12-05" not in d or len(prev) < 3:
        continue
    m = st.median(prev)
    a = d["12-05"]; b = d.get("12-06")
    tot += 1
    if a[1] > 2 * m:
        twice += 1
    bs = f"{b[1]:7.1f} {b[1]/m:5.2f} {b[0]:5d}" if b else "      -     -     -"
    print(f"{n:8s} {len(prev):5d} {m:8.1f} {a[1]:8.1f} {a[1]/m:5.2f} {a[0]:5d}  {bs}  {a[2]}")
print(f"names with 12-05 rt > 2x prior median: {twice} of {tot}")
