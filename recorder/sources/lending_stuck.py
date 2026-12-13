"""When lenders cannot get out: what Aave v3 (Ethereum and Base), the largest Morpho vaults and Jupiter Lend can
pay out right now against what is lent in them.

The question (2026-12-13, stuck-lender market): a lender in a fully borrowed reserve cannot withdraw, and in the
first hours it sells its position at a discount (2026-04-18, the rsETH incident: Aave WETH at 100% utilization in
about 1.4 h and for about 12 days, USDC and USDT at 99-100% for five; aWETH sold 4.5-11% under par in the first
48 h). Such days come about once a year and the first hours are the market, so the time to know is the hour it
starts. Hourly Morpho history exists (its API) but not across venues at once, and Aave's daily history misses
episodes inside a day.

- Aave v3: Pool.getVirtualUnderlyingBalance(asset) (what the reserve can pay out) and the aToken's totalSupply
  (what is lent), for USDC, USDT and WETH on Ethereum and USDC and WETH on Base, by eth_call.
- Morpho: the 20 largest listed vaults on Ethereum and Base by assets, V1 (MetaMorpho) and V2 each, with what they
  can pay out (api.morpho.org/graphql; that endpoint is to be retired on 2027-01-31, so move to its REST API before
  then).
- Jupiter Lend (Solana): each earn token's supply and withdrawable now (lite-api.jup.ag/lend/v1/earn/tokens).

A push (NTFY_TOPIC) goes out once per crossing when an Aave reserve can pay out under 0.5% of what is lent, a
Morpho vault of $50M+ under 1% of its assets, or a Jupiter Lend USDC, USDT or SOL vault under 1% of its supply;
the flag is kept in state so a reserve that stays stuck pushes once.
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
MORPHO_Q = ("{ vaults(first: 20, orderBy: TotalAssetsUsd, orderDirection: Desc, "
            "where: {chainId_in: [1, 8453], listed: true}) { items { address name chain { id } asset { symbol } "
            "state { totalAssets totalAssetsUsd } liquidity { underlying usd } } } }")
MORPHO_V2_Q = ("{ vaultV2s(first: 20, orderBy: TotalAssetsUsd, orderDirection: Desc, "
               "where: {chainId_in: [1, 8453], listed: true}) { items { address name chain { id } asset { symbol } "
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
                        # every readable vault is seen (so a recovery clears its flag); only $50M+ ones alert
                        key = f"{kind}:{v['chain']['id']}:{v['address'].lower()}"
                        seen[key] = (kind, liq / total, usd >= MORPHO_MIN_USD)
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
    lowest = sorted(seen.items(), key=lambda kv: kv[1][1])[:3]
    state["status"] = {"incomplete": failed > asked / 4 or bad_items > 0, "failed": failed, "bad_items": bad_items,
                       "lowest": {k: round(v[1] * 100, 2) for k, v in lowest}}
    return rows
