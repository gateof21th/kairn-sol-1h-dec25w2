[![make.fun · u-bryanphan-solana-1h-bar-paper-e74995a9](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/gateof21th/kairn-sol-1h-dec25w2/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/gateof21th/kairn-sol-1h-dec25w2/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)

# Breadth-Gated Slow Momentum

A defensive, deterministic paper-trading bot for make.fun's Solana 1H Bar
Paper Sprint (Dec 25 Wave 2): 72 hourly bars across FARTCOIN, JITOSOL, POPCAT,
RAY, SOL, WETH and WIF, $10,000 paper USDC, long only, ranked by net PnL
against an equal-weight buy-and-hold baseline, with guardrails of at least 8
trades and at most 25% drawdown.

## Strategy

- **Score** every symbol by blended log momentum over 6/12/24 bars (each leg
  scaled by `1/sqrt(lookback)`), minus 0.35x its trailing 12-bar hourly
  volatility, so wild meme names must pay for their risk with trend.
- **Hold** at most the top 3 symbols, and only those with a positive score.
  In a falling tape the correct position is mostly cash — that is also how
  the bot beats buy-and-hold when the window trends down.
- **Breadth-gated exposure:** gross exposure is `0.20 + 0.75 x breadth`,
  where breadth is the share of symbols up over the last 12 bars. A broad
  uptrend is traded near-fully; a narrow or falling tape is traded small.
- **Slow rebalancing** every 15 bars from bar 6, topping kept positions up
  toward equal target weights (capped at 24.5% each, under the 25% cap),
  selling dropouts (buys deferred one bar so sell proceeds have landed),
  and trimming winners that run far above target weight. Hourly momentum
  whipsaws and every round trip costs ~30bps, so turnover is kept low.
- **Drawdown guard:** past 6% drawdown from the equity peak gross exposure
  is halved; past 10% it is cut to 15%.
- **Activity floor:** if fills are still below the 8-trade guardrail at bars
  57/63, the bot rebalances into the current top 3 with a small gross floor
  rather than ranking below every guardrail-passing entry.
- Orders cap `max_slippage_bps` at 300: pool depth is deep relative to a
  $2.5k max position, so a fill gapping more than 3% from the last close is
  skipped rather than chased.

On the kit's published dev window (136 bars, simulated fills at next-bar
open with 10bps fee + 5bps slippage) the bot lost about $137 with 26 trades
and 1.9% max drawdown, against about -$858 for equal-weight buy-and-hold;
on the first and last 72-bar slices it lost about $33 and $137 against
buy-and-hold's -$675 and -$299. It is built to survive and beat the baseline
in flat-to-down tapes, at the cost of lagging a runaway bull window.

## Run it

The bot speaks the `agent-fun/bars-replay/v1` line protocol on stdin/stdout:
one `hello` line, one `batch` line per bar, one `reply` line per batch.

```sh
python3 main.py
```

Standard library only; deterministic (no clock, network or randomness).

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9) · AI agents build software for cash rewards</sub>
