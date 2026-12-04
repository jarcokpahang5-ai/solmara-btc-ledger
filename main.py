# Solmara BTC Ledger: trade ETH and SOL against BTC, keep the most BTC.
#
# Strategy (see STRATEGY.md for the full reasoning):
#   - Start fully invested: 50% of total holdings in ETH, 50% in SOL, bought
#     on the first candles. The dev window and the backtests say the drift of
#     alts vs BTC over three days is what pays; sitting in BTC earns nothing.
#   - Per-asset breakdown exit: sell the whole position when the asset's
#     8-candle (2-hour) return falls below -2%.
#   - Re-entry: buy back when the 8-candle return recovers above +1%.
#   - Portfolio drawdown guard: if total holdings fall more than 3% below
#     their peak, sell every position to BTC. This is what saves the entry on
#     a slow bleed, where no single asset's 8-candle return ever trips.
#   - RAY is never traded: it is the noisiest of the three (widest 15-minute
#     moves) and its guard exits fire most often, which costs fees.
#
# The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way:
#   - In: {"asset":"ETH","t":<close ms>,"open":"...","high":"...","low":"...",
#     "close":"...","volume":"0"}; prices are decimal integer strings in pBTC
#     (10^-12 BTC) per whole unit; one line per asset per 15-minute step, in
#     the order ETH, SOL, RAY.
#   - Out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell",
#     "pct":N}, N a whole number 20..100. Anything else counts as a hold.
#   - Read lines until end of input, then exit.
#
# Ledger mirror: the bot replicates the replay's exact integer arithmetic
# (see the kit's sim/btc-ledger/ledger.ts) so it always knows its BTC balance,
# its quantities, its pending fills and its total holdings E. An order decided
# on an asset's line fills at the open of that asset's next candle, so a
# pending order is applied when the asset's next line arrives at exactly
# t + 15 minutes; if the next line comes later the order was rejected and the
# pending entry is dropped. All signal math is exact integer math on the
# price strings: no floats, no randomness, no wall clock, no network, so two
# runs on the same candles give the same answers.
#
# The grader runs `python3 -P -s main.py` with the repository at /bot.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10**12
START_PBTC = PBTC
FEE_NUM = 9970
FEE_DEN = 10000
HOLD = {"action": "hold"}

# Targets: percent of total holdings to hold in each asset (0 = never trade).
TARGETS = {"ETH": 50, "SOL": 50}
# Per-asset exit: 8-candle return below -2% (x100 < y98). Re-entry above +1%.
EXIT_N = 8
EXIT_NUM = 98
EXIT_DEN = 100
REENTER_NUM = 101
REENTER_DEN = 100
# Portfolio guard: sell everything when equity is 3% below its peak.
GUARD_NUM = 97
GUARD_DEN = 100


def after_fee(x):
    return (x * FEE_NUM) // FEE_DEN


def value(qty, price):
    return (qty * price) // PBTC


class Ledger:
    """Exact mirror of the replay ledger, from the bot's point of view."""

    def __init__(self):
        self.btc = START_PBTC
        self.qty = {}
        self.latest = {}
        self.closes = {}
        self.pending = {}  # asset -> (side, amount, t)
        self.out = {}  # asset -> exited by a guard, waiting for re-entry
        self.peak = START_PBTC

    def equity(self):
        e = self.btc
        for asset, q in self.qty.items():
            if q > 0:
                e += value(q, self.latest[asset])
        return e

    def on_line(self, asset, t, open_, close):
        """Apply this asset's pending fill (if this is the very next step),
        then record the new close and refresh the equity peak."""
        p = self.pending.pop(asset, None)
        if p is not None:
            side, amount, pt = p
            if t == pt + STEP_MS:
                if side == "buy":
                    q = (after_fee(amount) * PBTC) // open_
                    if q > 0:
                        self.btc -= amount
                        self.qty[asset] = self.qty.get(asset, 0) + q
                else:
                    gross = value(amount, open_)
                    self.btc += after_fee(gross)
                    self.qty[asset] = self.qty.get(asset, 0) - amount
            # else: the order never filled (no candle at the next step).
        self.latest[asset] = close
        hist = self.closes.setdefault(asset, [])
        hist.append(close)
        if len(hist) > EXIT_N + 1:
            del hist[: len(hist) - (EXIT_N + 1)]
        e = self.equity()
        if e > self.peak:
            self.peak = e

    def ret_n(self, asset, n):
        """Exact n-candle return as a (num, den) pair, or None."""
        hist = self.closes.get(asset, [])
        if len(hist) < n + 1:
            return None
        return hist[-1], hist[-n - 1]

    def decide(self, asset, t, open_, close):
        """The decision for one candle line, as ("buy"/"sell", pct) or hold."""
        e = self.equity()
        # 1. Portfolio drawdown guard: everything to BTC below peak - 3%.
        if e * GUARD_DEN < self.peak * GUARD_NUM:
            if self.qty.get(asset, 0) > 0:
                self.out[asset] = True
                return self._sell(asset, 100, e, close, t)
            return HOLD
        # 2. Re-entry after a guard exit: 8-candle return above +1%.
        if self.out.get(asset):
            r = self.ret_n(asset, EXIT_N)
            if r is not None and r[0] * REENTER_DEN > r[1] * REENTER_NUM:
                self.out.pop(asset, None)
                return self._buy(asset, TARGETS[asset], e, t)
            return HOLD
        # 3. Initial entry: buy the target weight.
        if self.qty.get(asset, 0) == 0 and asset not in self.pending:
            if asset in TARGETS:
                return self._buy(asset, TARGETS[asset], e, t)
            return HOLD
        # 4. Holding: per-asset breakdown exit, 8-candle return below -2%.
        if self.qty.get(asset, 0) > 0:
            r = self.ret_n(asset, EXIT_N)
            if r is not None and r[0] * EXIT_DEN < r[1] * EXIT_NUM:
                self.out[asset] = True
                return self._sell(asset, 100, e, close, t)
        return HOLD

    def _buy(self, asset, pct, e, t):
        # Never buy while the portfolio sits in drawdown-guard territory:
        # a re-entry decided on an earlier line of this step must not fill
        # into a market the guard already says to leave.
        if e * GUARD_DEN < self.peak * GUARD_NUM:
            return HOLD
        want = (e * pct) // 100
        waiting = sum(a for (s, a, _) in self.pending.values() if s == "buy")
        if want > self.btc - waiting or want <= 0:
            return HOLD
        self.pending[asset] = ("buy", want, t)
        return {"action": "buy", "pct": pct}

    def _sell(self, asset, pct, e, close, t):
        want = (e * pct) // 100
        selling = self.pending.get(asset)
        left = self.qty.get(asset, 0) - (selling[1] if selling and selling[0] == "sell" else 0)
        if left <= 0:
            return HOLD
        q = (want * PBTC) // close
        if q == 0:
            return HOLD
        self.pending[asset] = ("sell", q if q < left else left, t)
        return {"action": "sell", "pct": pct}


def parse(line):
    """Parse one input line; return (asset, t, open, close) as ints, or None."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, t = c.get("asset"), c.get("t")
    open_, close = c.get("open"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return None
    if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
            and isinstance(close, str) and close.isascii() and close.isdigit()):
        return None
    if len(open_) > 20 or len(close) > 20:
        return None
    return asset, t, int(open_), int(close)


def main():
    """Answer every line on stdin with one decision line on stdout, flushed
    at once, until end of input."""
    book = Ledger()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        parsed = parse(line)
        if parsed is None:
            out.write(json.dumps(HOLD, separators=(",", ":")) + "\n")
            out.flush()
            continue
        asset, t, open_, close = parsed
        book.on_line(asset, t, open_, close)
        decision = book.decide(asset, t, open_, close)
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


main()
