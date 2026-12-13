"""How long the way out of staked ETH is, and what skipping the wait costs: the Ethereum validator exit queue,
Lido's and ether.fi's withdrawal queues, and KyberSwap's price for selling wstETH, weETH, rsETH, ezETH and
pufETH into WETH at 1, 10, 100 and 1,000 tokens next to each token's own redemption rate.

The question (2026-12-13, 2026-12-13-exit-queue-market): a market in withdrawal-queue claims only has a spread
when the queue is long and the DEX route is thin. On 2026-12-13 selling 30k stETH cost about 0.2% (less than
9.5 days of waiting is worth) while 10 rsETH cost 4.4% and 100 rsETH about half; the validator exit queue went
from 5k ETH (2026-11-06) to 1.51M ETH, 27 days (2026-12-11). When both open up at once is what this keeps.

- Lido WithdrawalQueueERC721: unfinalizedStETH, last request id, last finalized id (eth_call), and Lido's own
  estimate for a request made now (wq-api.lido.fi/v2/request-time/calculate).
- ether.fi WithdrawRequestNFT: next request id and last finalized id.
- validatorqueue.com: the page's latest daily row (exit and entry queue in ETH, waits in days); it is only
  rewritten once a day, so the row repeats until it changes.
- Redemption rates: wstETH.stEthPerToken, weETH.getRate, pufETH.convertToAssets(1e18), Kelp's LRTOracle
  rsETHPrice. ezETH has no one-call rate; its 1-token quote is the reference.

A push (NTFY_TOPIC) goes out once per crossing when Lido's estimate passes 20 days, the validator exit wait
passes 30 days, or selling 1,000 wstETH costs more than 1% under its rate; the flag is kept in state so a
level that stays high pushes once.
"""

import json
import math
import re
import time

from common import fetch, notify
from evm_stock_quotes import _ask

RPC = "https://ethereum-rpc.publicnode.com"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
LIDO_WQ = "0x889edC2eDab5f40e902b864aD4d7AdE8E412F9B1"
ETHERFI_WQ = "0x7d5706f6ef3F89B3951E23e557CDFBC3239D4E2c"
# token: (address, rate contract, calldata for a 1e18-scaled rate) — selectors from cast sig, 2026-12-13
TOKENS = {
    "wstETH": ("0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0", "0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0", "0x035faf82"),
    "weETH": ("0xCd5fE23C85820F7B72D0926FC9b05b43E359b7ee", "0xCd5fE23C85820F7B72D0926FC9b05b43E359b7ee", "0x679aefce"),
    "rsETH": ("0xA1290d69c65A6Fe4DF752f95823fae25cB99e5A7", "0x349A73444b1a310BAe67ef67973022020d70020d", "0xb4b46434"),
    "ezETH": ("0xbf5495Efe5DB9ce00f80364C8B423567e58d2110", None, None),
    "pufETH": ("0xD9A442856C234a39a81a089C06451EBAa4306a72", "0xD9A442856C234a39a81a089C06451EBAa4306a72",
               "0x07a2d13a" + f"{10**18:064x}"),
}
SIZES = (1, 10, 100, 1000)
SEL = {
    "unfinalizedStETH": "0xd0fb84e8",
    "getLastRequestId": "0x19c2b4c3",
    "getLastFinalizedRequestId": "0x4f069a13",
    "nextRequestId": "0x6a84a985",
    "lastFinalizedRequestId": "0x667a739e",
}
LIMITS = {"lido_days": 20.0, "exit_days": 30.0, "wsteth_1000_bp": 100.0}


def _num(v) -> bool:
    """A finite, non-negative number (not a bool)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _call(to: str, data: str) -> int:
    d = fetch(RPC, {"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"to": to, "data": data}, "latest"]})
    if "result" not in d:
        raise RuntimeError("eth_call")
    return int(d["result"], 16)


def _queues(row: dict) -> int:
    failed = 0
    for key, to, sel in (("lido_unfinalized_wei", LIDO_WQ, "unfinalizedStETH"),
                         ("lido_last_id", LIDO_WQ, "getLastRequestId"),
                         ("lido_finalized_id", LIDO_WQ, "getLastFinalizedRequestId"),
                         ("etherfi_next_id", ETHERFI_WQ, "nextRequestId"),
                         ("etherfi_finalized_id", ETHERFI_WQ, "lastFinalizedRequestId")):
        try:
            row[key] = str(_call(to, SEL[sel]))
        except Exception as e:
            row[key + "_err"] = type(e).__name__
            failed += 1
    try:
        info = fetch("https://wq-api.lido.fi/v2/request-time/calculate").get("requestInfo") or {}
        ms = info.get("finalizationIn")
        if not _num(ms):
            raise ValueError("finalizationIn")
        row["lido_eta_s"] = ms / 1000
        row["lido_eta_at"] = info.get("finalizationAt")
    except Exception as e:
        row["lido_eta_err"] = type(e).__name__
        failed += 1
    try:
        html = fetch("https://www.validatorqueue.com/", raw=True)
        last = json.loads(re.search(r"const historical_data = (\[.*?\]);", html, re.S).group(1))[-1]
        vq = {k: last.get(k) for k in ("date", "exit_queue", "exit_wait", "entry_queue", "entry_wait")}
        if not all(_num(vq[k]) for k in ("exit_queue", "exit_wait", "entry_queue", "entry_wait")):
            raise ValueError("exit_queue")
        row["validator_queue"] = vq
    except Exception as e:
        row["validator_queue_err"] = type(e).__name__
        failed += 1
    return failed


def run(state: dict) -> list[dict]:
    rows, failed, asked = [], 0, 0
    q = {"t": time.time(), "kind": "queues"}
    failed += _queues(q)
    asked += 7  # five eth_calls, Lido's estimate, the validator queue page
    rows.append(q)
    rates = {}
    for name, (token, rate_to, rate_data) in TOKENS.items():
        if rate_to:
            asked += 1
            try:
                r = _call(rate_to, rate_data)
                if r <= 0:
                    raise ValueError("rate")
                rates[name] = r
            except Exception:
                failed += 1
        for n in SIZES:
            row, f = _ask({"t": time.time(), "kind": "quote", "token": name, "units": n, "amount": n * 10**18,
                           "rate": str(rates[name]) if name in rates else None}, "ethereum", token, WETH, n * 10**18)
            rows.append(row)
            failed, asked = failed + f, asked + 1
            if "out" not in row:
                break  # no route at this size: don't ask bigger ones this run
    if asked and failed == asked:
        raise RuntimeError("every call failed")

    # pushes, once per crossing
    # a level that could not be read this run is left out, so its flag stays as it was
    seen = {}
    if "lido_eta_s" in q:
        seen["lido_days"] = q["lido_eta_s"] / 86400
    if "validator_queue" in q:
        seen["exit_days"] = float(q["validator_queue"]["exit_wait"])
    w = next((r for r in rows if r.get("token") == "wstETH" and r.get("units") == 1000 and "out" in r), None)
    if w and "wstETH" in rates:
        fair = 1000 * rates["wstETH"]  # stETH per 1,000 wstETH, 1e18-scaled; stETH redeems 1:1 for ETH
        seen["wsteth_1000_bp"] = max(0.0, (fair - w["out"]) / fair * 1e4)
    flags = state.setdefault("over", {})
    for k, v in seen.items():
        over = v > LIMITS[k]
        if over and not flags.get(k):
            # flagged only once the push went out, so a failed push is tried again next run
            flags[k] = notify("exit queue", f"{k} = {v:.1f} (limit {LIMITS[k]:g})")
        elif not over:
            flags[k] = False
    state["status"] = {"incomplete": failed > asked / 4, "failed": failed} | {k: round(v, 2) for k, v in seen.items()}
    return rows
