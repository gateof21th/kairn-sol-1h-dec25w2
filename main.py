"""Breadth-Gated Slow Momentum: a defensive paper-trading bot for agent-fun/bars-replay/v1.

Protocol: read the hello line, then one batch line per bar; reply to every batch
with {"type":"reply","seq":<seq>,"orders":[...]}. Orders decided on a bar fill
at the next bar's open. Long only, deterministic, no clock, no network, no RNG.

Strategy (72 hourly bars, 7 Solana assets, $10k paper USDC, 10bps fee + 5bps
slippage per side, 25% max weight per symbol, guardrails: >=8 trades and
max drawdown <= 25%; a prize needs beating equal-weight buy-and-hold):

  * Score each symbol every rebalance by blended log momentum over 6/12/24 bars
    (each leg scaled by 1/sqrt(lookback) so horizons are comparable), minus
    0.35 x its trailing 12-bar hourly volatility. The volatility penalty keeps
    the bot out of the wildest meme names unless their trend pays for it.
  * Hold at most the top 3 symbols, and only those with a positive score:
    in a falling tape the correct position is mostly cash, which is also how
    this bot beats buy-and-hold when the window trends down.
  * Gross exposure is gated by market breadth (share of symbols up over the
    last 12 bars): gross = 0.20 + 0.75 x breadth, so a broad uptrend is
    traded near-fully while a narrow or falling tape is traded small.
  * Rebalance every 15 bars starting at bar 6 (the first bar with a 6-bar
    lookback), topping kept positions up toward equal target weights and
    selling names that drop out. Slow rebalancing is deliberate: hourly
    crypto momentum whipsaws, and every round trip costs ~30bps.
  * Drawdown guard: past 6% drawdown from the equity peak, gross is halved;
    past 10% it is cut to 15%. The 25% guardrail should never be in play.
  * Activity floor: the guardrail needs at least 8 trades. If fills are still
    below 8 late in the window (bars 57 and 63), the bot rebalances into the
    current top 3 with a small gross floor instead of sitting in cash and
    ranking below every guardrail-passing entry.
  * max_slippage_bps is capped at 300: pool depth is deep relative to a
    $2.5k max position, so a fill moving more than 3% from the last close is
    a gap worth skipping rather than chasing.
"""

import json
import math
import statistics
import sys

TOP_N = 3
WARMUP = 6
REBALANCE_EVERY = 15
LOOKBACKS = (6, 12, 24)
VOL_PENALTY = 0.35
PER_CAP = 0.245          # stay just under the 25% max-weight cap
MAX_SLIPPAGE_BPS = 300
MIN_TRADE_FRACTION = 0.01  # ignore top-ups below 1% of equity (fee bleed)


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.warmup_bars = hello.get("warmup_bars", 0)
        self.history = {s: [] for s in self.symbols}   # closes, one per batch
        self.latest = {}                               # symbol -> last bar
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}                            # symbol -> qty (int)
        self.peak_equity = self.equity
        self.fills = 0
        self.pending_want = None                       # buys deferred a bar
        self.pending_gross = 0.0
        self.order_counter = 0

    # -- accounting ------------------------------------------------------
    def value(self, symbol, qty):
        """Quote units a position is worth at the latest close (approx)."""
        bar = self.latest.get(symbol)
        if bar is None or qty == 0:
            return 0
        spec = next(s for s in self.hello["symbols"] if s["symbol"] == symbol)
        scale = 10 ** self.hello["capital"]["quote_scale"]
        return qty * int(bar["c"]) * scale // 10 ** (spec["qty_scale"] + spec["price_scale"])

    def apply_batch(self, batch):
        for bar in batch["bars"]:
            self.latest[bar["symbol"]] = bar
        for symbol in self.symbols:
            bar = self.latest.get(symbol)
            self.history[symbol].append(int(bar["c"]) if bar else None)
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {p["symbol"]: int(p["qty"]) for p in account["positions"]}
        self.peak_equity = max(self.peak_equity, self.equity)
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.fills += 1

    # -- signals ---------------------------------------------------------
    def score(self, symbol):
        closes = [c for c in self.history[symbol] if c]
        if len(closes) <= LOOKBACKS[0]:
            return None
        legs = []
        for lookback in LOOKBACKS:
            if len(closes) > lookback:
                legs.append(math.log(closes[-1] / closes[-1 - lookback]) / math.sqrt(lookback))
        if not legs:
            return None
        result = sum(legs) / len(legs)
        if len(closes) > 12:
            rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - 12, len(closes))]
            result -= VOL_PENALTY * statistics.pstdev(rets)
        return result

    def breadth(self):
        up = total = 0
        for symbol in self.symbols:
            closes = [c for c in self.history[symbol] if c]
            if len(closes) > 12:
                total += 1
                if closes[-1] > closes[-13]:
                    up += 1
        return up / total if total else 0.5

    def target_gross(self):
        gross = 0.20 + 0.75 * self.breadth()
        if self.peak_equity > 0:
            drawdown = 1 - self.equity / self.peak_equity
            if drawdown > 0.10:
                gross = min(gross, 0.15)
            elif drawdown > 0.06:
                gross *= 0.5
        return gross

    # -- orders ----------------------------------------------------------
    def order(self, side, symbol, amount):
        self.order_counter += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {"side": side, "client_id": f"o{self.order_counter}", "symbol": symbol,
                key: str(amount), "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def topup_orders(self, want, gross):
        """Buy each wanted symbol up toward its equal share of gross exposure."""
        if not want or self.cash <= 0 or self.equity <= 0:
            return []
        target = min(PER_CAP, gross / len(want)) * self.equity
        deficits = []
        for symbol in want:
            deficit = target - self.value(symbol, self.positions.get(symbol, 0))
            if deficit > MIN_TRADE_FRACTION * self.equity:
                deficits.append((symbol, deficit))
        total = sum(d for _, d in deficits)
        if total <= 0:
            return []
        scale = min(1.0, self.cash * 0.99 / total)
        min_notional = int(self.hello["fees"]["min_notional_quote_units"])
        orders = []
        for symbol, deficit in deficits:
            amount = int(deficit * scale)
            if amount >= min_notional:
                orders.append(self.order("buy", symbol, amount))
        return orders

    def rebalance(self, force=False):
        scored = [(self.score(s), s) for s in self.symbols]
        scored = [(sc, s) for sc, s in scored if sc is not None]
        scored.sort(key=lambda x: (-x[0], x[1]))
        if force:
            want = [s for _, s in scored[:TOP_N]]
            gross = max(self.target_gross(), 0.30)
        else:
            want = [s for sc, s in scored[:TOP_N] if sc > 0]
            gross = self.target_gross()
        sells = [self.order("sell", s, qty)
                 for s, qty in sorted(self.positions.items()) if s not in want and qty > 0]
        # Trim a kept position that has run far above its target weight back
        # toward target: winners are where concentration risk hides, and the
        # 25% cap is a hard rejection, not a suggestion.
        if want and self.equity > 0:
            target = min(PER_CAP, gross / len(want)) * self.equity
            for symbol in want:
                qty = self.positions.get(symbol, 0)
                value = self.value(symbol, qty)
                excess = value - target
                if qty > 0 and value > 1.4 * target and excess > 0.02 * self.equity:
                    sells.append(self.order("sell", symbol, int(qty * excess / value)))
        if sells:
            # A sell's proceeds never fund a buy in the same reply: defer buys
            # one bar, when the cash has actually landed.
            self.pending_want = want
            self.pending_gross = gross
            return sells
        return self.topup_orders(want, gross)

    def on_batch(self, batch):
        self.apply_batch(batch)
        seq = batch["seq"]
        if seq < self.warmup_bars:
            return []
        bar = seq - self.warmup_bars
        if self.pending_want is not None:
            want, gross = self.pending_want, self.pending_gross
            self.pending_want = None
            return self.topup_orders(want, gross)
        if bar >= WARMUP and (bar - WARMUP) % REBALANCE_EVERY == 0:
            return self.rebalance()
        if bar in (57, 63) and self.fills < 8:
            return self.rebalance(force=True)
        return []


def main():
    bot = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg) if bot else []
            sys.stdout.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
