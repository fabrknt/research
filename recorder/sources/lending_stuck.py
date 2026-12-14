"""When lenders cannot get out: what Aave v3 (Ethereum and Base), the largest Morpho vaults and Jupiter Lend can
pay out right now against what is lent in them.

The question (2026-12-13, stuck-lender market): a lender in a fully borrowed reserve cannot withdraw, and in the
first hours it sells its position at a discount (2026-04-18, the rsETH incident: Aave WETH at 100% utilization in
about 1.4 h and for about 12 days, USDC and USDT at 99-100% for five; aWETH traded 1-3% under par on Uniswap v3
and up to 6.5% on CoW for about the first two days only; 2026-12-05, 0-1 WETH payable for about 70 min, priced no
discount). Such days come about once a year and the first hours are the market, so the time to know is the hour it
starts. Hourly Morpho history exists (its API) but not across venues at once, and Aave's daily history misses
episodes inside a day.

- Aave v3: Pool.getVirtualUnderlyingBalance(asset) (what the reserve can pay out) and the aToken's totalSupply
  (what is lent), for USDC, USDT and WETH on Ethereum and USDC and WETH on Base, by eth_call.
- Morpho: the 20 largest listed vaults on Ethereum and Base by assets, V1 (MetaMorpho) and V2 each, with what they
  can pay out (api.morpho.org/graphql; that endpoint is to be retired on 2027-01-31, so move to its REST API before
  then).
- Jupiter Lend (Solana): each earn token's supply and withdrawable now (lite-api.jup.ag/lend/v1/earn/tokens).
- Aave v3: each reserve's deficit (Pool.getReserveDeficit), bad debt booked but not shown in the aToken's rate;
  a push when it grows by 0.1% of what is lent, and when it falls by as much (covered: the credit haircut can drop).

A push (NTFY_TOPIC) goes out once per crossing when an Aave reserve can pay out under 0.5% of what is lent, a
Morpho vault of $50M+ under 1% of its assets, or a Jupiter Lend USDC, USDT or SOL vault under 1% of its supply;
the flag is kept in state so a reserve that stays stuck pushes once. A V2 vault under the line by the API is
checked again on chain (idle plus what forceDeallocate can pull from its Blue markets) and alerts only if that
is under the line too; if that check fails, the vault counts as unreadable for the run (flag kept, run incomplete).
"""

import math
import time

from common import fetch, notify

RPC = {"ethereum": "https://ethereum-rpc.publicnode.com", "base": "https://base-rpc.publicnode.com"}
POOL = {"ethereum": "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2", "base": "0xA238Dd80C259a72e81d7e4664a9801593F98d1c5"}
# (chain, symbol, asset, aToken) — aTokens from Pool.getReserveAToken, 2026-12-13
AAVE = (
    ("ethereum", "USDC", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", "0x98C23E9d8f34FEFb1B7BD6a91B7FF122F4e16F5c"),
    ("ethereum", "USDT", "0xdAC17F958D2ee523a2206206994597C13D831ec7", "0x23878914EFE38d27C4D67Ab83ed1b93A74D4086a"),
    ("ethereum", "WETH", "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2", "0x4d5F47FA6A74757f35C14fD3a6Ef8E3C9BC514E8"),
    ("base", "USDC", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "0x4e65fE4DbA92790696d040ac24Aa414708F5c0AB"),
    ("base", "WETH", "0x4200000000000000000000000000000000000006", "0xD4a0e0b9149BCee3C920d2E00b5dE09138fd8bb7"),
)
SEL_VIRTUAL = "0x6fb07f96"  # getVirtualUnderlyingBalance(address), cast sig 2026-12-13
SEL_SUPPLY = "0x18160ddd"  # totalSupply()
SEL_DEFICIT = "0xc952485d"  # getReserveDeficit(address), Aave v3.3+
DEFICIT_JUMP = 0.001  # push when a reserve's booked bad debt grows by 0.1% of what is lent since the last reading
MORPHO_Q = ("{ vaults(first: 20, orderBy: TotalAssetsUsd, orderDirection: Desc, "
            "where: {chainId_in: [1, 8453], listed: true}) { items { address name chain { id } asset { symbol } "
            "state { totalAssets totalAssetsUsd } liquidity { underlying usd } } } }")
MORPHO_V2_Q = ("{ vaultV2s(first: 20, orderBy: TotalAssetsUsd, orderDirection: Desc, "
               "where: {chainId_in: [1, 8453], listed: true}) { items { address name chain { id } asset { symbol address } "
               "totalAssets totalAssetsUsd liquidity } } }")
JUP_WATCH = {"jlUSDC", "jlUSDT", "jlWSOL"}
LIMITS = {"aave": 0.005, "morpho": 0.01, "morpho2": 0.01, "jup": 0.01}
MORPHO_MIN_USD = 50e6


def _call(chain: str, to: str, data: str) -> int:
    d = fetch(RPC[chain], {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                           "params": [{"to": to, "data": data}, "latest"]})
    if "result" not in d:
        raise RuntimeError("eth_call")
    return int(d["result"], 16)


MORPHO_BLUE = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"  # same address on Ethereum and Base
CHAIN_NAME = {1: "ethereum", 8453: "base"}


def _word(n: int) -> str:
    return hex(n)[2:].rjust(64, "0")


def _addr(a: str) -> str:
    return a[2:].lower().rjust(64, "0")


def _call_raw(chain: str, to: str, data: str) -> str:
    d = fetch(RPC[chain], {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                           "params": [{"to": to, "data": data}, "latest"]})
    if "result" not in d:
        raise RuntimeError("eth_call")
    return d["result"][2:]


def _v2_reachable(chain: str, vault: str, asset: str) -> int:
    """What a Vault V2 can pay out now if forced: its idle assets plus, per Morpho Blue market it lends to through
    market adapters, the lesser of the market's free liquidity and what the adapters hold there (forceDeallocate,
    at the vault's penalty). The API's liquidity counts idle assets and the liquidity adapter only, so a vault with
    no liquidity adapter reads 2-5% by design (Sentora PRIME and Huma PST, 12-13).

    Positions are the adapter's own tracked shares (supplyShares(id); Blue's position can hold more, e.g. donated
    shares the adapter cannot withdraw), valued with Blue's virtual balances, and summed per market before the
    market's free liquidity caps them once. An adapter that is not a Blue market adapter raises; the caller then
    treats the vault as unreadable."""
    reach = _call(chain, asset, "0x70a08231" + _addr(vault))
    mine, free = {}, {}
    for i in range(_call(chain, vault, "0x5aa22bc8")):
        adapter = "0x" + _call_raw(chain, vault, "0x4ef501ac" + _word(i))[-40:]
        for j in range(_call(chain, adapter, "0xace48b45")):
            mid = _call_raw(chain, adapter, "0x779a9683" + _word(j))[:64]
            if mid not in free:
                m = _call_raw(chain, MORPHO_BLUE, "0x5c60e39a" + mid)
                supply_a, supply_s, borrow_a = int(m[0:64], 16), int(m[64:128], 16), int(m[128:192], 16)
                free[mid] = (max(supply_a - borrow_a, 0), supply_a, supply_s)
            _, supply_a, supply_s = free[mid]
            shares = _call(chain, adapter, "0x6ead54d8" + mid)  # the adapter's tracked supplyShares(id)
            mine[mid] = mine.get(mid, 0) + shares * (supply_a + 1) // (supply_s + 10**6)
    for mid, held in mine.items():
        reach += min(free[mid][0], held)
    return reach


def _int(v) -> int:
    """A non-negative integer from an API field (int or decimal string), else ValueError."""
    if isinstance(v, bool):
        raise ValueError("bool")
    if isinstance(v, float):
        if not math.isfinite(v) or v < 0:
            raise ValueError("float")
        return int(v)
    n = int(v)
    if n < 0:
        raise ValueError("negative")
    return n


def run(state: dict) -> list[dict]:
    rows, failed, asked, bad_items = [], 0, 0, 0
    seen = {}  # alert key -> (kind, share that can be paid out now 0..1, big enough to alert on)
    deficits = {}  # aave key -> (booked bad debt, lent), both in the asset's units

    for chain, sym, asset, atoken in AAVE:
        asked += 1  # one reserve: two eth_calls, usable only together
        row = {"t": time.time(), "kind": "aave", "chain": chain, "asset": sym}
        try:
            avail = _call(chain, POOL[chain], SEL_VIRTUAL + asset[2:].lower().rjust(64, "0"))
            lent = _call(chain, atoken, SEL_SUPPLY)
            if lent <= 0:
                raise ValueError("supply")
            row |= {"available": str(avail), "lent": str(lent)}
            seen[f"aave:{chain}:{sym}"] = ("aave", avail / lent, True)
            try:
                deficit = _call(chain, POOL[chain], SEL_DEFICIT + asset[2:].lower().rjust(64, "0"))
                row["deficit"] = str(deficit)
                deficits[f"aave:{chain}:{sym}"] = (deficit, lent)
            except Exception as e:
                row["deficit_err"] = type(e).__name__
                bad_items += 1
        except Exception as e:
            row["err"] = type(e).__name__
            failed += 1
        rows.append(row)

    # Morpho: vaults V1 (MetaMorpho) and V2; the largest are V2 now (12-13: $500M against V1's $68M)
    for kind, query, path in (("morpho", MORPHO_Q, "vaults"), ("morpho2", MORPHO_V2_Q, "vaultV2s")):
        asked += 1
        try:
            items = fetch("https://api.morpho.org/graphql", {"query": query})["data"][path]["items"]
            usable = 0
            for v in items:
                row = {"t": time.time(), "kind": kind}
                try:
                    row |= {"chain": v["chain"]["id"], "vault": v["address"], "name": v.get("name"),
                            "asset": (v.get("asset") or {}).get("symbol")}
                    if kind == "morpho":
                        total = _int(v["state"]["totalAssets"])
                        liq = _int(v["liquidity"]["underlying"])
                        usd = float(v["state"]["totalAssetsUsd"] or 0)
                    else:
                        total = _int(v["totalAssets"])
                        liq = _int(v["liquidity"])
                        usd = float(v["totalAssetsUsd"] or 0)
                    row |= {"total": str(total), "liquid": str(liq), "total_usd": round(usd)}
                    if total > 0:
                        share = liq / total
                        if kind == "morpho2" and share < LIMITS[kind]:
                            # under the line by the API: count what forceDeallocate can still pull from Blue
                            # if that check fails the vault is unreadable this run: not seen, so its flag stays
                            # as it was, and the run is marked incomplete
                            reach = _v2_reachable(CHAIN_NAME[v["chain"]["id"]], v["address"], v["asset"]["address"])
                            row["reachable"] = str(reach)
                            share = max(share, reach / total)
                        # every readable vault is seen (so a recovery clears its flag); only $50M+ ones alert
                        key = f"{kind}:{v['chain']['id']}:{v['address'].lower()}"
                        seen[key] = (kind, share, usd >= MORPHO_MIN_USD)
                        usable += 1
                except Exception as e:
                    row["err"] = type(e).__name__
                    bad_items += 1
                rows.append(row)
            if not usable:
                raise ValueError("no usable vault")
        except Exception as e:
            rows.append({"t": time.time(), "kind": kind, "err": type(e).__name__})
            failed += 1

    asked += 1
    try:
        usable = 0
        for x in fetch("https://lite-api.jup.ag/lend/v1/earn/tokens"):
            row = {"t": time.time(), "kind": "jup"}
            try:
                row["symbol"] = x.get("symbol")
                lsd = x["liquiditySupplyData"]
                supply = _int(lsd["supply"])
                wd = _int(lsd["withdrawable"])
                row |= {"supply": str(supply), "withdrawable": str(wd), "decimals": x.get("decimals")}
                if x.get("symbol") in JUP_WATCH and supply > 0:
                    seen[f"jup:{x['symbol']}"] = ("jup", wd / supply, True)
                    usable += 1
            except Exception as e:
                row["err"] = type(e).__name__
                bad_items += 1
            rows.append(row)
        if not usable:
            raise ValueError("no watched vault")
    except Exception as e:
        rows.append({"t": time.time(), "kind": "jup", "err": type(e).__name__})
        failed += 1

    if asked and failed == asked:
        raise RuntimeError("every call failed")

    # pushes, once per crossing; a reserve that could not be read this run keeps its flag
    flags = state.setdefault("stuck", {})
    for key, (kind, share, big) in seen.items():
        stuck = share < LIMITS[kind]
        if stuck and big and not flags.get(key):
            flags[key] = notify("lenders stuck", f"{key}: {share * 100:.2f}% can be paid out (limit {LIMITS[kind] * 100:g}%)")
        elif not stuck:
            flags[key] = False
    # Aave's booked bad debt (reserve deficit): the aToken's rate does not show it, so it is the credit part of a
    # stuck lender's discount (2026-12-14: WETH 52,964 against 2.25M aWETH, left from April). Push once when it
    # grows by DEFICIT_JUMP of what is lent since the last reading; the reading moves on only once the push went
    # out (or when it falls: coverage). A reserve not read this run keeps its last reading.
    # Coverage is watched the same way from the other side: push once when it falls by DEFICIT_JUMP of what is lent
    # under the level the LPs last heard of (the highest reading since the last push either way; a fall moves it only
    # once its push went out), since a covered deficit is the LPs' cue to lower the credit haircut.
    last = state.setdefault("deficit", {})
    low = state.setdefault("deficit_low", {})
    for key, (deficit, lent) in deficits.items():
        prev = last.get(key)
        low.setdefault(key, deficit if prev is None else prev)  # first run of this rule: start from the saved reading
        if prev is None or deficit <= prev:
            last[key] = deficit
        elif (deficit - prev) / lent >= DEFICIT_JUMP:
            if notify("bad debt booked", f"{key}: deficit {prev} -> {deficit} ({deficit / lent * 100:.2f}% of what is lent)"):
                last[key] = deficit
                low[key] = deficit
                continue
        top = low[key]
        if deficit >= top:
            low[key] = deficit
        elif (top - deficit) / lent >= DEFICIT_JUMP:
            if notify("bad debt covered", f"{key}: deficit {top} -> {deficit} ({deficit / lent * 100:.2f}% of what is lent)"):
                low[key] = deficit
                last[key] = deficit
    lowest = sorted(seen.items(), key=lambda kv: kv[1][1])[:3]
    state["status"] = {"incomplete": failed > asked / 4 or bad_items > 0, "failed": failed, "bad_items": bad_items,
                       "lowest": {k: round(v[1] * 100, 2) for k, v in lowest},
                       "deficit_pct": {k: round(d / n * 100, 3) for k, (d, n) in deficits.items() if d}}
    return rows
