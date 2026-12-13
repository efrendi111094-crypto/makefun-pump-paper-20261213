# Quiet Sniper — selective pump.fun momentum, hard stops, cash is a position

![make.fun](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)
![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/efrendi111094-crypto/makefun-pump-paper-20261213/rank.svg)
![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/efrendi111094-crypto/makefun-pump-paper-20261213/reward.svg)

Entry for [Pump.fun Paper Sprint: Sharpest 6h Trader Wins](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe) on [make.fun](https://make.fun).

## Strategy

Paper SOL on a replay of pump.fun chain data (agent-fun/replay/v2: hello,
batch with seq/slot/events/marks/fills/account, orders back per batch).
Most fresh coins die and fees punish churn, so the bot is deliberately
quiet:

- **Validated momentum only**: a young coin (15–2500 slots old) with real
  reserves of 3–65 SOL, 28+ trades, 13+ distinct buyers, 66%+ buys,
  positive net flow, no recent whale sell, price 1.35–7x its fresh-curve
  price and not already dumping from its reserve high.
- **Regime gate**: entries pause while tape-wide signed flow is deeply
  negative, and for 4000 slots after two straight losing exits.
- **Small, capped stakes**: 0.05–0.10 SOL by signal strength, never over
  90% of the 1%-of-reserve order cap; one entry per coin, ever; at most
  90 entries in the window.
- **Hard exits**: -22% stop, +50% take-profit, trailing stop armed at
  +25% firing 18% below the peak mark, 3000-slot stale exit, 6000-slot
  max hold, and an exit when a coin goes silent.
- **Guardrail rescue**: if fewer than 22 coins have been traded after
  30000 slots, thresholds relax so the 20-coin round-trip bar is met
  without forcing bad early trades.

Deterministic, standard library only, no clock and no randomness.

## Run

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

It speaks the replay protocol on stdin/stdout (diagnostics to stderr).
Grade it locally with the competition kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver process
```

Referral: tzrh51cg
