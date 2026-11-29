"""Books at high frequency, but only around events: a big move or a new listing on Hyperliquid.

Every run (10 s) reads allMids for the main dex's perps and every HIP-3 dex. A name becomes "hot" for HOT_S
(72 h) when its mid is MOVE (1.5%) or more from the highest or lowest mid of the last minute and its 24h
volume is at least MIN_VLM, or when it appears for the first time (a new listing). A HIP-3 name is registered
halted (isDelisted) before it trades; every PENDING_EVERY runs the dexes holding such names are re-read, so
the run that sees one open marks it "new" within about a minute instead of at the next 10-minute refresh, and a
name that appears halted and was never seen trading gets a "registered" trigger row. For each hot name (at
most MAX_HOT moves and MAX_NEW listings, newest kept in each, so a burst of moves never pushes a listing's
first 72 h out) a run saves the Hyperliquid l2Book, and every third run the Lighter book if
Lighter lists the same symbol. Book failures are counted in the public status, and a run where half or
more of the wanted books failed, or with hot names but no Lighter market list, is incomplete, so the health
check sees it.

A registered name's deployer settings (perpDexs: open-interest cap, funding multiplier, interest rate, clamp)
are read with the pending check; a change while it is still halted is the deployer preparing the opening and
gives a "prep" trigger row. If NTFY_TOPIC is set, "registered", "prep" and "new" rows are also pushed to
https://ntfy.sh/<topic> (a secret; the only place names leave the encrypted rows). Pushes go through an
in-memory queue sent by a background thread, so a slow ntfy never stalls the 10 s sampling; a push is retried
for up to PUSH_TRY_S, then dropped and counted (status push_failed, push_queued). The row is the durable record:
a push still queued when the process ends is lost, and the next process does not resend it.
A name's settings are compared only against a baseline from a settings read made after this process first
saw the name halted, so settings that were already there at registration are not announced as a change. The
baseline is kept in state across processes on purpose: settings that changed between two processes, while the
name stayed halted, are a real change and are announced at the first read of the new process.

Every trade of the hot names on Hyperliquid also comes from the WebSocket "trades" feed, and every change of
their best bid and ask from the "bbo" feed (class Trades below, both from 2026-11-29), so a replay can tell what
traded between two 10 s books and where the top of the book was at any instant. Hyperliquid's l2Book feed
was measured at one message per 10 s a name (2026-11-29), no finer than the poll, so it is not used; bbo came
2-5 times a second a name.

Rows: {"kind": "trigger", "name", "why": "move" | "new" | "registered" | "prep", "move", "oracle"?, "prep"?},
{"kind": "book", "name", "hl", "lighter"} and {"kind": "trades", "name", "hl": [[time ms, px, sz, side, tid], ...]}
(side "B" when the taker bought, "A" when it sold; the trade's users are not kept),
{"kind": "bbo", "name", "hl": [[time ms, bid px, bid sz, bid orders, ask px, ask sz, ask orders], ...]} (None for
an empty side), {"kind": "cover", "name", "from": s, "to": s} for a piece of time the feeds certainly
delivered that name, and {"kind": "loss", "from": s, "to": s} when the buffer dropped some of them: a replay
counts a window as complete only if cover rows span it and no loss row touches it (see class Trades).
The state is published unencrypted, so it holds names only as hashes (they come from the venues' APIs):
state["known"] the names seen so far, state["hot"] hash -> expiry for moves, state["new"] the same for
listings, state["registered"] halted names seen,
state["prep"] hash -> hash of its deployer settings.
"""

import hashlib
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
from collections import deque

from common import fetch, hl, hl_dexes, notify
from ws import WS

LIGHTER = "https://mainnet.zklighter.elliot.ai/api/v1"
MOVE = 0.015
WINDOW_S = 60
MIN_VLM = 2_000_000
HOT_S = 72 * 3600
MAX_HOT = 8   # names hot from a move
MAX_NEW = 6   # names hot from a listing, kept apart: 11-24 a listing's books were cut at 30 min by moves
REFRESH_S = 600  # names, volumes and Lighter's markets
PENDING_EVERY = 6  # runs: re-read the dexes holding never-traded halted names (about a minute; 20-weight calls)

LIGHTER_EVERY = 3  # runs: about 18 Lighter calls a minute at most, beside one_quote's 40 every 5 minutes
START_DELAY = 20   # s: the first run waits, so this cold start doesn't stack on the other sources'
HL_WS = "wss://api.hyperliquid.xyz/ws"
WS_PING_S = 30     # Hyperliquid drops a connection that is quiet for 60 s
WS_DOWN_S = 60     # hot names but no trade feed for this long: the run is incomplete
WS_QUIET_S = 70    # nothing received for this long (pongs included): the connection is taken as dead
SHARE_S = 120     # how often the two recorder lines exchange their hot names (HotShare)
REPO_SHARE = os.environ.get("GITHUB_REPOSITORY", "fabrknt/research")
SEEN_MAX = 200_000  # trade keys kept to drop the ones a resubscription sends again
BUF_MAX = 300_000   # trades held between two runs; more are dropped and counted

_cache = {"at": 0.0, "vlm": {}, "dexes": [], "halted": {}, "oracle": {}, "prep": {}, "lighter": {}, "lighter_ok": True,
          "runs": 0, "prep_t": 0.0, "seen_halted": {}, "push_failed": 0}
PUSH_TRY_S = 600
_outbox: queue.Queue = queue.Queue()


def _sender() -> None:
    while True:
        title, body, t0 = _outbox.get()
        while not notify(title, body):
            if time.time() - t0 > PUSH_TRY_S:
                _cache["push_failed"] += 1
                break
            time.sleep(20)
        _outbox.task_done()


def push(title: str, body: str) -> None:
    if not _cache.get("sender"):
        _cache["sender"] = threading.Thread(target=_sender, daemon=True)
        _cache["sender"].start()
    _outbox.put((title, body, time.time()))


class Trades:
    """Every Hyperliquid trade and best bid/ask change of the hot names, from the WebSocket "trades" and "bbo"
    feeds in a background thread.

    The info API's recentTrades gives only the last 10 trades (about 2 s of BTC), so a 10 s poll misses most;
    the feeds send all of them. run() sets the names wanted and takes what came since the last run. A
    (re)subscription first sends recent trades again, which are dropped by (time, coin, tid), the key
    Hyperliquid gives for a trade.

    Coverage, for a replay to know which windows are complete: a name is covered from the moment both of its
    subscriptions (trades and bbo) are acknowledged on this connection until the last message the connection
    received and fully processed before it failed, or until the name stopped being wanted. Each message is
    received, buffered and counted toward coverage under one lock, and take() reads under the same lock, so a
    cover row never runs past data that was not handed over with it. Each run takes the covered pieces so far
    as "cover" rows; anything not inside a cover row (a pending subscription, the time between the last message
    and noticing a dead connection, a job's end, a crash, the minutes between jobs) is not covered. Trades or
    bbo dropped because the buffer was full give a "loss" row spanning the receipt times of the dropped
    messages; a replay treats a window touching it as incomplete. Cover and loss times are this machine's clock
    at receipt; trades and bbo carry Hyperliquid's time, so a replay pads the comparison by a second.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.want: set = set()
        self.buf: dict = {}
        self.bbo: dict = {}
        self.last_bbo: dict = {}
        self.seen: set = set()
        self.order: deque = deque()
        self.up = False
        self.down_since = time.time()
        self.reconnects = 0
        self.held = 0
        self.dropped = 0
        self.heard = 0.0          # the connection's last fully processed message
        self.first_heard = None   # this process's first message (for the public status: when the feed ran)
        self.spans: list = []     # [from, to] of each connection's messages in this process, for the public status
        self.span_open = False
        self.acked: dict = {}     # name -> the feeds whose subscription this connection acknowledged
        self.cov: dict = {}       # name -> start of its open covered piece on this connection
        self.drop_span = None     # (first, last) receipt time of messages dropped since the last take
        self.closed: list = []    # (name, from, to) pieces that ended
        self.last_take = time.time()
        self.thread = None

    def wanted(self, want: set) -> None:
        with self.lock:
            for c in self.want - set(want):  # stops being kept now, so its piece ends at the last message kept
                self._close(c)
                self.acked.pop(c, None)
            self.want = set(want)
            if not self.thread:
                self.thread = threading.Thread(target=self.loop, daemon=True)
                self.thread.start()

    def take(self) -> tuple[dict, dict, list, list, int]:
        with self.lock:
            out, bbo, self.buf, self.bbo, self.held = self.buf, self.bbo, {}, {}, 0
            dropped, self.dropped = self.dropped, 0
            cover, self.closed = self.closed, []
            for c, start in self.cov.items():
                if self.heard > start:
                    cover.append((c, start, self.heard))
                    self.cov[c] = self.heard
            loss = [self.drop_span] if self.drop_span else []
            self.drop_span = None
        return out, bbo, cover, loss, dropped

    def _drop(self) -> None:  # under lock
        self.dropped += 1
        a = self.drop_span[0] if self.drop_span else self.heard
        self.drop_span = (a, self.heard)

    def on_message(self, m: dict, at: float) -> None:
        """One received message, handled whole under the lock: coverage, acknowledgements and the buffer move
        together."""
        with self.lock:
            self.heard = at
            if self.first_heard is None:
                self.first_heard = at
            if self.span_open:
                self.spans[-1][1] = at
            else:
                self.spans.append([at, at])
                self.span_open = True
            self.up = True
            ch = m.get("channel")
            if ch == "subscriptionResponse":
                d = m.get("data") or {}
                sub = d.get("subscription") or {}
                c, typ = sub.get("coin"), sub.get("type")
                if d.get("method") == "subscribe" and c in self.want and typ in ("trades", "bbo"):
                    self.acked.setdefault(c, set()).add(typ)
                    if self.acked[c] == {"trades", "bbo"} and c not in self.cov:
                        self.cov[c] = at
            elif ch == "trades":
                self._keep(m.get("data") or [])
            elif ch == "bbo":
                self._keep_bbo(m.get("data") or {})

    def _close(self, c: str) -> None:  # under lock
        start = self.cov.pop(c, None)
        if start is not None and self.heard > start:
            self.closed.append((c, start, self.heard))

    def _keep(self, data: list) -> None:  # under lock
        for x in data:
            k = (x["time"], x["coin"], x["tid"])
            if k in self.seen or x["coin"] not in self.want:
                continue
            if self.held >= BUF_MAX:
                self._drop()
                continue
            self.seen.add(k)
            self.order.append(k)
            if len(self.order) > SEEN_MAX:
                self.seen.discard(self.order.popleft())
            self.held += 1
            self.buf.setdefault(x["coin"], []).append((x["time"], x["px"], x["sz"], x["side"], x["tid"]))

    def _keep_bbo(self, d: dict) -> None:  # under lock
        c, t = d.get("coin"), d.get("time")
        if c not in self.want or self.last_bbo.get(c) == t:  # a resubscription repeats the current one
            return
        if self.held >= BUF_MAX:
            self._drop()
            return
        self.last_bbo[c] = t
        self.held += 1
        b, a = (d.get("bbo") or [None, None])[:2]
        row = [t] + ([b["px"], b["sz"], b["n"]] if b else [None] * 3) + ([a["px"], a["sz"], a["n"]] if a else [None] * 3)
        self.bbo.setdefault(c, []).append(row)

    def loop(self) -> None:
        while True:
            w = None
            try:
                w = WS(HL_WS, timeout=5)
                subbed: set = set()
                last_ping = quiet_from = time.time()
                while True:
                    with self.lock:
                        want = set(self.want)
                    for c in sorted(want - subbed):
                        for typ in ("trades", "bbo"):
                            w.send({"method": "subscribe", "subscription": {"type": typ, "coin": c}})
                    for c in sorted(subbed - want):
                        for typ in ("trades", "bbo"):
                            w.send({"method": "unsubscribe", "subscription": {"type": typ, "coin": c}})
                    subbed = want
                    if time.time() - last_ping > WS_PING_S:
                        w.send({"method": "ping"})
                        last_ping = time.time()
                    if time.time() - quiet_from > WS_QUIET_S:
                        raise TimeoutError("feed quiet")
                    try:
                        m = w.recv()
                    except TimeoutError:
                        continue
                    quiet_from = time.time()
                    self.on_message(m, quiet_from)
            except Exception:
                pass
            if w:
                try:
                    w.close()
                except Exception:
                    pass
            with self.lock:
                for c in list(self.cov):
                    self._close(c)
                self.acked = {}
                self.span_open = False
                if self.up:
                    self.down_since = time.time()
                    self.reconnects += 1
                self.up = False
                self.last_bbo = {}
            time.sleep(5)

    def status(self) -> dict:
        with self.lock:
            return {"up": self.up, "down_s": 0 if self.up else round(time.time() - self.down_since),
                    "reconnects": self.reconnects, "heard_from": self.first_heard, "heard_to": self.heard or None,
                    "spans": [[round(a, 1), round(b, 1)] for a, b in self.spans[-60:]]}


_trades = Trades()


class HotShare:
    """The two recorder lines (recorder.yml as "a", recorder-b.yml as "b") share their hot names while they run:
    every SHARE_S a background thread uploads this line's hot names and listing windows (hashes and expiries
    only, like the published state) as <line>.json to the release recorder-hot, and downloads the other line's.
    run() adds the other line's names it lacks, so a move one line saw while the other was between jobs is
    recorded by both within a couple of minutes. Off unless HOT_SHARE is set (a GitHub job with gh and a token).
    Failures are counted in the status and never stop the source."""

    def __init__(self) -> None:
        self.line = os.environ.get("HOT_SHARE", "")
        self.lock = threading.Lock()
        self.mine: dict = {}
        self.theirs: dict = {}
        self.failed = 0
        self.thread = None

    def offer(self, hot: dict, new: dict) -> dict:
        """Publish ours (latest), and return the other line's {"hot": ..., "new": ...} seen so far."""
        if not self.line:
            return {}
        with self.lock:
            self.mine = {"hot": dict(hot), "new": dict(new), "at": time.time()}
            if not self.thread:
                self.thread = threading.Thread(target=self.loop, daemon=True)
                self.thread.start()
            return dict(self.theirs)

    def loop(self) -> None:
        other = "b" if self.line == "a" else "a"
        d = tempfile.mkdtemp()
        while True:
            time.sleep(SHARE_S)
            with self.lock:
                mine = dict(self.mine)
            try:
                p = os.path.join(d, f"{self.line}.json")
                with open(p, "w") as f:
                    json.dump(mine, f)
                subprocess.run(["gh", "release", "upload", "recorder-hot", p, "-R", REPO_SHARE, "--clobber"],
                               check=True, capture_output=True, timeout=60)
                q = os.path.join(d, f"{other}.json")
                subprocess.run(["gh", "release", "download", "recorder-hot", "-p", f"{other}.json", "-R", REPO_SHARE,
                                "-O", q, "--clobber"], check=True, capture_output=True, timeout=60)
                with open(q) as f:
                    got = valid_share(json.load(f))
                if got is None:
                    raise ValueError("bad share payload")  # keep the last valid one
                with self.lock:
                    self.theirs = got
            except Exception:
                with self.lock:
                    self.failed += 1


def valid_share(x):
    """The other line's payload, only if it is exactly what HotShare publishes: {"hot": {hash: expiry}, "new":
    {hash: expiry}} with 16-hex-digit hashes (key()) and finite numeric expiries. Anything else is dropped, so a
    bad file can neither break sampling nor bring a plain name into this line's published state."""
    import math
    import re
    if not isinstance(x, dict):
        return None
    out = {}
    for k in ("hot", "new"):
        d = x.get(k, {})
        if not isinstance(d, dict):
            return None
        for h, e in d.items():
            if not (isinstance(h, str) and re.fullmatch(r"[0-9a-f]{16}", h)) or isinstance(e, bool) \
                    or not isinstance(e, (int, float)) or not math.isfinite(e):
                return None
        out[k] = dict(d)
    return out


_share = HotShare()


PREP_FIELDS = {"assetToStreamingOiCap": "oi_cap", "assetToFundingMultiplier": "funding_mult",
               "assetToFundingInterestRate": "funding_rate", "assetToFundingClamp": "funding_clamp"}
_mids: deque = deque()  # (t, {name: mid}) over the last WINDOW_S + a little


def key(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def read_dex(dex: str, vlm: dict, halted: dict) -> None:
    meta, ctxs = hl({"type": "metaAndAssetCtxs", **({"dex": dex} if dex else {})})
    for u, c in zip(meta["universe"], ctxs):
        if u.get("isDelisted"):
            halted[u["name"]] = dex
            _cache["oracle"][u["name"]] = c.get("oraclePx")
        else:
            vlm[u["name"]] = float(c.get("dayNtlVlm") or 0)


def refresh() -> None:
    vlm, halted, dexes = {}, {}, hl_dexes()
    for dex in dexes:
        read_dex(dex, vlm, halted)
    _cache.update(at=time.time(), vlm=vlm, halted=halted, dexes=dexes)
    lighter_markets()


def check_pending(known: set) -> None:
    """Re-read only the HIP-3 dexes holding halted names that never traded, so an opening is seen within
    PENDING_EVERY runs. Names delisted after trading are left to the 10-minute refresh."""
    for dex in sorted({d for n, d in _cache["halted"].items() if d and key(n) not in known}):
        vlm, halted = {}, {}
        try:
            read_dex(dex, vlm, halted)
        except Exception:
            continue  # the next check or refresh tries again
        for name in [n for n, d in _cache["halted"].items() if d == dex and n not in halted]:
            del _cache["halted"][name]
        for name in halted:
            _cache["halted"].setdefault(name, dex)
            _cache["vlm"].pop(name, None)  # halted now: no move triggers or books until it trades again
        _cache["vlm"].update(vlm)


def read_prep() -> None:
    """Each HIP-3 name's deployer settings, from one perpDexs call (kept as they were if it fails)."""
    t0 = time.time()
    try:
        prep = {}
        for d in hl({"type": "perpDexs"}):
            for field, short in PREP_FIELDS.items():
                for item in (d or {}).get(field) or []:
                    if isinstance(item, list) and len(item) == 2 and isinstance(item[0], str):
                        prep.setdefault(item[0], {})[short] = item[1]
        _cache["prep"], _cache["prep_read"], _cache["prep_t"] = prep, True, t0
    except Exception:
        pass


def lighter_markets() -> None:
    _cache["lighter_try"] = time.time()
    try:
        _cache["lighter"] = {o["symbol"]: o["market_id"] for o in fetch(LIGHTER + "/orderBooks")["order_books"]
                             if o["status"] == "active" and o["market_type"] == "perp"}
        _cache["lighter_ok"] = True
    except Exception:
        _cache["lighter_ok"] = False


def run(state: dict) -> list[dict]:
    if _cache["at"] == 0:
        time.sleep(START_DELAY)
    now = time.time()
    if now - _cache["at"] > REFRESH_S:
        refresh()
        now = time.time()
    elif not _cache["lighter_ok"] and now - _cache.get("lighter_try", 0) > 60:  # try again each minute
        lighter_markets()
        now = time.time()
    _cache["runs"] += 1
    if _cache["runs"] % PENDING_EVERY == 0:
        check_pending(set(state.get("known", [])))
        if any(d for d in _cache["halted"].values()):
            read_prep()
    mids = {}
    for dex in _cache["dexes"]:
        for name, px in hl({"type": "allMids", **({"dex": dex} if dex else {})}).items():
            if name in _cache["vlm"]:
                mids[name] = float(px)
    _mids.append((now, mids))
    while _mids and _mids[0][0] < now - WINDOW_S:
        _mids.popleft()
    rows = []
    lo, hi = {}, {}  # lowest and highest mid of the last minute, this run included
    for _, m in _mids:
        for n, px in m.items():
            if px > 0:
                lo[n], hi[n] = min(lo.get(n, px), px), max(hi.get(n, px), px)

    known = set(state.get("known", []))
    hot = {k: e for k, e in state.get("hot", {}).items() if e > now}
    new = {k: e for k, e in state.get("new", {}).items() if e > now}
    if "new" not in state:  # state from before the split: a hot name once seen halted was hot from its listing
        was_halted = set(state.get("registered", []))
        new = {k: e for k, e in hot.items() if k in was_halted}
        hot = {k: e for k, e in hot.items() if k not in was_halted}
    first = not known
    first_reg = "registered" not in state  # names already halted when this check started are not news
    registered = set(state.get("registered", []))
    preps = dict(state.get("prep", {}))
    for name in _cache["halted"]:  # registered but not trading: a name that never traded is a coming listing
        k = key(name)
        if k in known:
            continue
        p = _cache["prep"].get(name, {})
        seen = _cache["seen_halted"].setdefault(name, now)
        fresh = _cache.get("prep_read") and _cache["prep_t"] > seen  # settings read after the name was seen
        ph = key(name + repr(sorted(p.items())))
        if k not in registered:
            registered.add(k)
            if not (first or first_reg):
                rows.append({"t": now, "kind": "trigger", "name": name, "why": "registered", "move": None,
                             "oracle": _cache["oracle"].get(name), "prep": p})
        elif fresh and k in preps and preps[k] != ph:
            rows.append({"t": now, "kind": "trigger", "name": name, "why": "prep", "move": None,
                         "oracle": _cache["oracle"].get(name), "prep": p})
        if fresh:
            preps[k] = ph
    pending = {key(n) for n in _cache["halted"]}  # the last successful read of each dex
    preps = {k: v for k, v in preps.items() if k in pending and k not in known}
    for name, px in mids.items():
        k = key(name)
        why, move = None, None
        if k not in known:
            known.add(k)
            why = None if first else "new"
        elif px > 0 and name in lo and _cache["vlm"].get(name, 0) >= MIN_VLM:
            up, down = px / lo[name] - 1, px / hi[name] - 1
            move = up if up >= -down else down
            if abs(move) >= MOVE:
                why = "move"
        if why == "new":
            rows.append({"t": now, "kind": "trigger", "name": name, "why": why, "move": move})
            new[k] = now + HOT_S
            hot.pop(k, None)
        elif why and k not in new:  # a listing's own moves stay inside its listing window
            if k not in hot:  # a name already hot only has its 72 h extended; the trigger row marks the start
                rows.append({"t": now, "kind": "trigger", "name": name, "why": why, "move": move})
            hot[k] = now + HOT_S
    theirs = _share.offer(hot, new)
    for k, dst in (("hot", hot), ("new", new)):  # the other recorder line's hot names, if it shares them
        for h, exp in (theirs.get(k) or {}).items():
            if isinstance(exp, (int, float)) and exp > now and exp > dst.get(h, 0):
                dst[h] = exp
    if len(hot) > MAX_HOT:  # keep the most recently triggered
        hot = dict(sorted(hot.items(), key=lambda x: -x[1])[:MAX_HOT])
    if len(new) > MAX_NEW:
        new = dict(sorted(new.items(), key=lambda x: -x[1])[:MAX_NEW])

    names = {key(n): n for n in mids}
    hot_names = {names[k] for k in [*new, *hot] if k in names}
    _trades.wanted(hot_names)  # before the books, so a new move's trades are not kept waiting on them
    with_lighter = _cache["runs"] % LIGHTER_EVERY == 0
    wanted = failed = 0
    for k in [*new, *hot]:
        name = names.get(k)
        if not name:
            continue
        row = {"t": now, "kind": "book", "name": name}
        wanted += 1
        try:
            d = hl({"type": "l2Book", "coin": name})
            row["hl"] = {"bids": [(x["px"], x["sz"]) for x in d["levels"][0]],
                         "asks": [(x["px"], x["sz"]) for x in d["levels"][1]], "t": d["time"] / 1000}
        except Exception as e:
            row["hl_err"] = type(e).__name__
            failed += 1
        base = name.split(":", 1)[-1]
        if with_lighter and base in _cache["lighter"]:
            wanted += 1
            try:
                d = fetch(f"{LIGHTER}/orderBookOrders?market_id={_cache['lighter'][base]}&limit=100")
                row["lighter"] = {"bids": [(o["price"], o["remaining_base_amount"]) for o in d["bids"]],
                                  "asks": [(o["price"], o["remaining_base_amount"]) for o in d["asks"]],
                                  "t": time.time()}
            except Exception as e:
                row["lighter_err"] = type(e).__name__
                failed += 1
        rows.append(row)

    got, bbo, cover, loss, dropped = _trades.take()
    for name, trades in got.items():
        rows.append({"t": now, "kind": "trades", "name": name, "hl": trades})
    for name, ticks in bbo.items():
        rows.append({"t": now, "kind": "bbo", "name": name, "hl": ticks})
    for name, a, b in cover:
        rows.append({"t": now, "kind": "cover", "name": name, "from": a, "to": b})
    for a, b in loss:
        rows.append({"t": now, "kind": "loss", "from": a, "to": b})
    feed = _trades.status()
    feed_down = (bool(hot_names) and not feed["up"] and feed["down_s"] > WS_DOWN_S) or dropped > 0

    for r in rows:
        if r["kind"] != "trigger" or r["why"] == "move":
            continue
        p = ", ".join(f"{a} {b}" for a, b in sorted((r.get("prep") or {}).items()))
        title, body = {
            "registered": ("HL registered " + r["name"], f"halted, oracle {r.get('oracle')}\n{p}"),
            "prep": ("HL opening prep " + r["name"], f"still halted, oracle {r.get('oracle')}\n{p}"),
            "new": ("HL trading open " + r["name"], f"mid {mids.get(r['name'])}"),
        }[r["why"]]
        push(title, body)

    state["known"], state["hot"], state["new"], state["registered"] = sorted(known), hot, new, sorted(registered)
    state["prep"] = preps
    state["status"] = {"hot": len(hot), "listing_hot": len(new), "books_wanted": wanted, "books_failed": failed,
                       "lighter_markets_ok": _cache["lighter_ok"], "push_failed": _cache["push_failed"],
                       "push_queued": _outbox.unfinished_tasks,  # waiting or being retried
                       "hot_share_failed": _share.failed,
                       "trades_up": feed["up"], "trades_down_s": feed["down_s"], "trades_reconnects": feed["reconnects"],
                       "feed_from": feed["heard_from"], "feed_to": feed["heard_to"], "feed_spans": feed["spans"],
                       "trades_dropped": dropped,
                       "incomplete": (wanted > 0 and failed * 2 >= wanted) or (bool(hot or new) and not _cache["lighter_ok"])
                       or feed_down}
    return rows
