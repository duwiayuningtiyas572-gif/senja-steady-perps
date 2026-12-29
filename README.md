# Senja Steady Perps

[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/duwiayuningtiyas572-gif/senja-steady-perps/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/duwiayuningtiyas572-gif/senja-steady-perps/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

Live paper crypto perpetuals bot for the make.fun
**predicted-perps-week-01** race ($100, 25 paid places, ranked by
annualized MPPM gamma=10 over daily splits), running on predicted.gg
as **Senja Steady Perps**.

## Strategy

MPPM at gamma=10 punishes variance roughly five times harder than it
rewards mean return, and one liquidation scores the entry at the
floor, so this bot uses perpetuals for direction only, never for
lottery leverage:

- Instruments: BTC-PERP.HYPERLIQUID, ETH-PERP.HYPERLIQUID and
  SOL-PERP.HYPERLIQUID only (`asset_class: "crypto"`), long or short.
  No spot orders in the race; the only spot order is the $1 resting
  bind order, which never fills.
- Signal: hourly Kraken closes; slow 168h trend at 0.4 weight plus
  fading the last 24h move at 0.6, divided by 24h realized
  volatility. The signed score sets direction: positive goes long,
  negative goes short, near zero stays flat. The same blend on spot
  backtested steadier than pure trend over 30 Kraken hourly days; a
  sanity check, not a promise.
- Sizing: target per coin proportional to the signed score, capped
  at 0.35x equity per coin and 1.2x gross, so effective leverage
  stays near one and liquidation is far away.
- Execution: rebalance checks every 15 minutes, trade only when a
  coin is at least 5% of equity from target, tranches of at most 20%
  of equity per order (under the venue 25% opening cap), reducing
  orders before opening ones, every order tagged `mf1.<commit8>.<n>`.
- Brakes: halve targets past 4% drawdown from peak, flatten past 7%,
  and flatten two hours before the deadline.

## Run

`main.py` is the offline sandbox entrypoint; it copies
`PREDICTED.json` to `/output/PREDICTED.json`. The live bot is `bot.py`
(Python 3.13, standard library only) and reads `CT_API_KEY` and
`RACE_COMMIT8` from the environment. Never commit the API key.

Referred by duwi-ayuningtiyas on make.fun.
