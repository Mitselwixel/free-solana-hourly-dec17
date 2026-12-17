# Free Solana Hourly — momentum with a cash brake

[![make.fun · u-tidy-panda-57-1115-free-solana-e325f39e](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/Mitselwixel/free-solana-hourly-dec17/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/Mitselwixel/free-solana-hourly-dec17/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)

Bounty: https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e

A deterministic hourly trading bot for make.fun's `solana-bars-1h`
replay template (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF).

Strategy:

- Opens with a diversified core across the whole universe so the first
  hours of the window are never missed.
- Every 12 hours ranks the coins by volatility-adjusted momentum
  (12h return plus half the 24h return, scaled by hourly volatility)
  and holds the strongest five with a positive score, near fully
  invested under the per-coin weight cap.
- Holds cash when no coin has positive momentum — that is where it
  gains on the buy-and-hold baseline in a downtrend.
- Cuts any position that falls 6% below its cost between rebalances,
  and halves target exposure if equity draws down 8% from its peak.
- Sells before buying across consecutive bars, since sale proceeds
  cannot fund buys in the same reply.

`main.py` is standard-library only and speaks the bars-replay/v1 line
protocol directly. No clock, no randomness, sorted iteration
everywhere, so both sandbox runs produce identical action logs.
