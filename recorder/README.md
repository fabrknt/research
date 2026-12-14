# The recorder: what busy new markets show only once (from 2026-11-21)

Some of what venues show is gone a moment later and no one sells it: a dealer's quote that is in no
order book, open interest and oracle prices the API keeps no history of, blobs Ethereum drops after
18 days, the rules a venue ran under on a given day. The recorder keeps these, with free APIs only,
in one place: one job chain, one list of what is kept, one storage format, one reader, one daily check.

| source | every | what | why it is kept |
|---|---|---|---|
| `hl_ctx` | 1 min | Hyperliquid `metaAndAssetCtxs` for the main dex and every HIP-3 dex | open interest and oracle prices have no history in the API; candles reach back 5,000 bars |
| `one_quote` | 5 min | Variational's listing rows (quotes, funding, open interest, volume) with the Lighter and Hyperliquid books for the same 40 markets ([one quote vs books](../2026-11-16-one-quote-vs-books/)) | Variational keeps no public history of its quotes |
| `lighter_blobs` | 10 min | every Lighter batch blob committed to Ethereum | rebuilding Lighter's state ([state replay](../2026-11-18-lighter-state-replay/)) needs every blob; Ethereum drops them after about 18 days |
| `solana_quotes` | 1 min | Jupiter's free quote (api.jup.ag, lite-api as fallback; no key) for SOL/USDC at 10, 1,000 and 10,000 SOL and $1k, $100k and $1M, from each Solana prop AMM alone (BisonFi, GoonFi V2, SolFi V2, ZeroFi, Kipseli, Scorch) and Jupiter's best route | prop AMM quotes are in no order book, and Solana keeps no past account state to price them against later; HumidiFi and TesseraV had no route through this API on 2026-11-21 and are asked once a run to see when that changes |
| `xstocks_quotes` | 5 min | for 12 xStocks (NVDAx, TSLAx, CRCLx, AAPLx, MSTRx, GOOGLx, MSFTx, METAx, COINx, GMEx, SPYx, QQQx), Jupiter's best route to buy $1k, $10k and $100k with USDC and to sell that back, and Hadron alone at $1k; from 2026-11-24 also ANTx, SPCXx, AMZNx, AVGOx, INTCx, STRCx, HOODx and PLTRx at $10k and $100k; each mint's scaledUiAmount multiplier and pause state; and the Hyperliquid xyz l2Book for the same share | quotes at size have no history on either side, and how far Solana's share tokens sit from the 24-hour xyz perps outside market hours shows only while it lasts |
| `evm_stock_quotes` | 30 min | KyberSwap's best route (free, no key) to buy $10k and $100k of 13 US shares and sell that back on BNB Chain, Ethereum, Arbitrum and Robinhood Chain, for each issuer that has them there (xStocks, Binance's bStocks, Ondo, Robinhood's own tokens; 97 tokens), with every leg's exchange and pool | the Solana side is `xstocks_quotes`; on 2026-11-23 a $100k round trip cost 11–123 bp on EVM prop AMMs and RFQ makers (bStocks, Ondo, Robinhood) and 142–8,713 bp for Solana xStocks, and how that holds in US hours shows only while it lasts |
| `events` | 10 s | Hyperliquid mids for every perp; for 72 h after a name (24h volume ≥ $2M) is 1.5% from its last-minute high or low, or first lists, its Hyperliquid l2Book every 10 s, every Hyperliquid trade and every change of its best bid and ask (WebSocket trades and bbo feeds, from 2026-11-29) and its Lighter book every 30 s (at most 8 names from moves and, kept apart, 6 from listings) ; a push to the private ntfy topic when a HIP-3 name is registered halted, when its deployer changes its open-interest cap or funding settings while halted, and when any name first trades | the book around a move or a listing is what is wanted afterwards, and nobody keeps it across venues at the same instant |
| `listing_watch` | 5 min | BitGoJS token definitions (every 6 h) and Transfer logs of tokens BitGo added in the last 30 days into labelled Wintermute wallets, on Ethereum, Base, Arbitrum and Robinhood Chain; a push to a private ntfy topic when one first arrives | in past Robinhood listings Wintermute first received the token hours before the listing (2026-11-22-listing-precursors) |
| `exit_queues` | 30 min | the Ethereum validator exit queue (validatorqueue.com's daily row), Lido's withdrawal queue (unfinalized stETH, request ids, Lido's own estimate for a request made now) and ether.fi's (request ids), and KyberSwap's price for selling wstETH, weETH, rsETH, ezETH and pufETH into WETH at 1, 10, 100 and 1,000 tokens next to each token's redemption rate; a push when Lido's estimate passes 20 days, the exit wait 30 days, or 1,000 wstETH sells more than 1% under its rate | a market in queue claims has a spread only when the queue is long and the DEX route thin together; on 2026-12-13 1,000 wstETH sold 6.5 bp under its rate while 100 rsETH fetched 51 WETH against 109 |
| `lending_stuck` | 10 min | what Aave v3 can pay out against what is lent (USDC, USDT, WETH on Ethereum; USDC, WETH on Base), the 20 largest listed Morpho vaults on Ethereum and Base, V1 and V2 each (assets and liquidity) and Jupiter Lend's earn tokens (supply and withdrawable); a push when an Aave reserve can pay out under 0.5%, a $50M+ Morpho vault under 1%, or Jupiter Lend USDC, USDT or SOL under 1%; Aave reserve deficits (bad debt booked but not in the aToken rate), a push when one grows or falls by 0.1% of what is lent | a stuck lender sells at a discount in the first hours (2026-04-18: Aave WETH at 100% in about 1.4 h and for about 12 days, aWETH 1-3% under par on Uniswap v3, up to 6.5% on CoW, for about the first two days only); the time to know is the hour it starts |
| `rules` | daily | Hyperliquid perpDexs, meta (margin tables) per dex, spotMeta; Lighter orderBookDetails; every page of the Hyperliquid, Lighter and Variational docs | what the rules were when something happened; each row says whether the item changed since the day before |

The list, with the question each source is kept for, is [`sources.toml`](sources.toml). A source is one
file in [`sources/`](sources/) with a `run(state) -> rows` function; adding one is that file and one
`[[source]]` entry. A source goes in only when the question it answers fits in that one line.

## How it runs

[`.github/workflows/recorder.yml`](../.github/workflows/recorder.yml) runs [`record.py`](record.py) for 55
minutes, each source in its own thread at its own interval, then starts the next job itself. Each hour:

- rows go to `<source>.jsonl.gz`, encrypted together (AES-256, key wrapped with RSA-OAEP to
  `.github/one-quote-data.pub.pem`; the private key is kept off GitHub), because they are third-party API
  data this repo doesn't publish;
- the hour goes into the month's release `recorder-YYYYMM` as `<run id>-<attempt>.tar`, next to an unencrypted
  `count.json` (per source: calls that worked, were complete or failed, by exception type only, rows, and a
  small status such as how far behind; no data). Error messages go into the encrypted hour, since they can
  quote a third party's response;
- each source's state (when it last ran; for blobs, the last L1 block kept) goes into the `recorder-state`
  release, and moves on only once the hour is kept.

**A second line for events** ([`recorder-b.yml`](../.github/workflows/recorder-b.yml), from 2026-11-30): each
job above leaves a 5-6 minute gap before the next (measured 2026-11-29: about :25 to :31 every hour), and the
books and trades around a move are wanted whole. The second line runs only `events` (`RECORDER_ONLY=events`),
started half an hour out of step, into its own releases (`recorder-b-YYYYMM`, `recorder-b-state`), without push
notifications. The two lines share their hot names (hashes and expiries only) while they run, through the release
`recorder-hot`, and at each job's start from the other's state, so both record the same names. `read.py --line b` reads it; a reader merges the two lines (fabrknt/makerpit does). Stop it with
`RECORDER_B_STOP=1`.

[`health.py`](health.py) runs daily ([`recorder-health.yml`](../.github/workflows/recorder-health.yml)):
from the last 24 hours' `count.json` it flags a source whose complete calls fall under 80% of what its
interval allows (counted from the source's first hour, so a new source or the first day isn't a gap), one
more than an hour behind (Lighter's blobs), rules items that failed all day, a chain that has stopped, or
storage past its limits (below), as a comment on the open issue "recorder: gaps".

Set the repo variable `RECORDER_STOP=1` to stop it.

## Reading it

```
python3 -I recorder/read.py hl_ctx --from 2026-11-21 --to 2026-11-22 > hl_ctx.jsonl
```

Downloads the hours that overlap the range (cached under `recorder/data/`, git-ignored), decrypts them with
`~/.config/fabrknt/research-data-key.pem` (or `--key`) and prints that source's rows. Lighter blobs come with
their batch number; a batch committed twice appears twice, and the last commit wins.

## Size and limits

A local 2-minute trial (2026-11-21) wrote, gzipped: `hl_ctx` about 28 KB a call (11 dexes, 568 markets),
`one_quote` 85 KB a round, `rules` 0.7 MB a day (567 items), and Lighter blobs about 18.5 KB each
(131,072 bytes raw; about 740 a day). On GitHub the first hours were 3.0–3.4 MB each (5.1 MB for the
first, which also caught up an hour of blobs and took the day's rules), so about 2.5 GB a month, more
while `events` has hot names.

- Storage: about 2.5 GB a month in GitHub releases. The daily check flags all months together past 20 GB
  (then older months move off GitHub, to S3 or similar) and a month's release past 900 of its 1,000 files.
- Between two jobs there is a gap of a few minutes; `hl_ctx` covers about 90% of the minutes.
- A Variational listing without quotes at that moment has `quotes: null` (6 of 40 in the trial).
- Lighter blobs come through Blobscan, the code of the state replay; a blob Blobscan doesn't have yet is
  tried again in the next run, from that commit on, so none is skipped or kept twice.
- `solana_quotes` is what Jupiter would route, not each venue's own quote: a venue Jupiter doesn't route
  through its free API (HumidiFi, TesseraV on 2026-11-21) is missing. One run takes about 15 s.
- `events` keeps only books while a name is hot, not the mids it watches; the minute before a trigger is in
  `hl_ctx`. A name that is hot when a job ends stays hot in the next job (its state holds hashed names).
- What the recorder doesn't keep: anything that has to be bought.
