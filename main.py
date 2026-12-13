"""Quiet Sniper: selective pump.fun momentum with hard discipline.

Protocol agent-fun/replay/v2: hello, then batch messages (seq, slot,
events, marks, fills, account); we answer each batch with orders.

Idea, learned the expensive way on earlier replay races: cash is a
position, fees punish churn, and dead-cat bounces in a falling tape
bleed. So this bot only buys a young coin after strangers have already
validated it (many distinct buyers, buy-heavy flow, real reserves
climbing into a sane band, price up but not parabolic), stakes small,
never re-enters a coin, pauses after two straight losing exits, and
leaves on a hard stop, a take-profit, a trailing stop, a time stop or
silence. The guardrail needs round trips on 20+ coins, so thresholds
relax late in the window only if the coin count is still short.
Deterministic: no clock, no randomness, sorted iteration everywhere.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
# Entry band: real reserves (lamports) a coin must show before we touch it.
MIN_RESERVE = 15 * SOL // 10
MAX_RESERVE = 28 * SOL
BASE_STAKE = SOL // 25            # 0.04 SOL
MIN_STAKE = SOL // 50             # 0.02 SOL, safely over the 0.01 round-trip bar
MAX_STAKE = SOL // 10             # 0.10 SOL on the strongest signals
BUY_SLIPPAGE_BPS = 2500
SELL_SLIPPAGE_BPS = 3000
MAX_ENTRIES = 90                  # hard churn cap for the whole window
STOP_LOSS = 0.85                  # sell if mark value < 85% of cost
TAKE_PROFIT = 1.35                # sell all at +35% mark over cost
TRAIL_ARM = 1.15                  # trailing stop arms at +15%
TRAIL_DROP = 0.88                 # ...and fires 12% below the peak mark
MAX_HOLD_SLOTS = 2500             # ~40 min: free the slot, bank whatever it is
STALE_HOLD_SLOTS = 1200           # ~20 min without +10% means the idea failed
SILENCE_SLOTS = 500               # no trades on the coin: momentum is dead
LOSS_PAUSE_SLOTS = 4000           # stand down after 2 straight losing exits
PEAK_RESERVE_FLOOR = 0.82         # reserve must stay within 18% of its peak
WHALE_COOLDOWN_SLOTS = 250        # wait this long after a >=0.5 SOL sell
ACTIVE_TRADE_SLOTS = 120          # coin must have traded this recently


class Coin:
    __slots__ = ("created", "buys", "sells", "buyers", "flow", "last_trade",
                 "peak_reserve", "big_sell_slot")

    def __init__(self, slot):
        self.created = slot
        self.buys = 0
        self.sells = 0
        self.buyers = set()
        self.flow = 0             # signed quote flow, decayed per batch touch
        self.last_trade = slot
        self.peak_reserve = 0
        self.big_sell_slot = -10 ** 9


coins = {}
traded = set()                    # one entry per coin, ever: no revenge trades
entry_slot = {}                   # mint -> slot we decided to buy
peak_mark = {}                    # mint -> best mark/cost ratio seen
selling = set()                   # mints with a sell already sent
entries = 0
loss_streak = 0
pause_until = -1
first_slot = None
market_flow = 0                   # signed quote flow across all coins, decayed


def price(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_events(batch):
    global market_flow
    touched = []
    for e in batch["events"]:
        mint = e["mint"]
        slot = int(e["slot"])
        kind = e["event"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(slot)
        if kind == "CreateEvent":
            coin.created = slot
        elif kind == "TradeEvent":
            coin.last_trade = slot
            amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            if str(e.get("is_buy")).lower() == "true":
                coin.buys += 1
                coin.buyers.add(e.get("user", ""))
                coin.flow += amount
                market_flow += amount
            else:
                coin.sells += 1
                coin.flow -= amount
                market_flow -= amount
                if amount >= SOL // 2:
                    coin.big_sell_slot = slot
            touched.append(mint)
    return touched


def signal_ok(state, mint, slot, relaxed):
    """Regime + validation gate. Returns a 0..2 strength score or -1."""
    coin = coins[mint]
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return -1
    reserve = curve.real_quote_reserves
    if reserve > coin.peak_reserve:
        coin.peak_reserve = reserve
    age = slot - coin.created
    min_reserve = MIN_RESERVE if not relaxed else 15 * SOL // 10
    if not (min_reserve <= reserve <= MAX_RESERVE):
        return -1
    if reserve < coin.peak_reserve * PEAK_RESERVE_FLOOR:  # dumping from high
        return -1
    if not (15 <= age <= (1200 if not relaxed else 6000)):
        return -1
    trades = coin.buys + coin.sells
    need_trades = 22 if not relaxed else 12
    need_buyers = 18 if not relaxed else 8
    if trades < need_trades or len(coin.buyers) < need_buyers:
        return -1
    if coin.buys < trades * (0.72 if not relaxed else 0.60):
        return -1
    if coin.flow <= 0:                          # net flow must still be in
        return -1
    if slot - coin.big_sell_slot < WHALE_COOLDOWN_SLOTS:  # whale just left
        return -1
    if slot - coin.last_trade > ACTIVE_TRADE_SLOTS:  # must be actively trading
        return -1
    # Price vs the fresh-curve price (30 SOL virtual / 1.073e15 tokens):
    # up enough to prove demand, not so far that we are exit liquidity.
    multiple = price(curve) / (30 * SOL / 1073000000000000)
    if not (1.20 <= multiple <= (3.5 if not relaxed else 9.0)):
        return -1
    strength = 0
    if len(coin.buyers) >= 25:
        strength += 1
    if reserve >= 8 * SOL and coin.buys >= trades * 0.75:
        strength += 1
    return strength


def exit_orders(state, batch):
    """Sells first: stops, targets, time and silence, in mint order."""
    global loss_streak, pause_until
    orders = []
    slot = state.slot
    for mint in sorted(state.positions):
        if mint in selling:
            continue
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or holding.cost_lamports <= 0:
            continue
        mark_value = price(curve) * holding.token_amount
        ratio = mark_value / holding.cost_lamports
        peak_mark[mint] = max(peak_mark.get(mint, ratio), ratio)
        held = slot - entry_slot.get(mint, slot)
        coin = coins.get(mint)
        silent = coin is not None and slot - coin.last_trade > SILENCE_SLOTS
        reason = (
            ratio <= STOP_LOSS
            or ratio >= TAKE_PROFIT
            or (peak_mark[mint] >= TRAIL_ARM and ratio <= peak_mark[mint] * TRAIL_DROP)
            or held >= MAX_HOLD_SLOTS
            or (held >= STALE_HOLD_SLOTS and ratio < 1.10)
            or (silent and held >= 600)
            or curve.complete
        )
        if not reason:
            continue
        orders.append({"side": "sell", "mint": mint,
                       "token_amount": holding.token_amount,
                       "max_slippage_bps": SELL_SLIPPAGE_BPS})
        selling.add(mint)
        if ratio < 0.97:
            loss_streak += 1
            if loss_streak >= 2:
                pause_until = slot + LOSS_PAUSE_SLOTS
                loss_streak = 0
        else:
            loss_streak = 0
    return orders


def on_batch(state, batch):
    global entries, first_slot, market_flow
    slot = state.slot
    if first_slot is None:
        first_slot = slot
    touched = note_events(batch)
    # Decay flow memory each batch so only recent pressure counts.
    market_flow = market_flow * 15 // 16
    for mint in touched:
        coins[mint].flow = coins[mint].flow * 7 // 8
    # A sell that filled (position gone) frees the mint from `selling`.
    for mint in list(selling):
        if mint not in state.positions and all(
                p.order["mint"] != mint for p in state.pending.values()):
            selling.discard(mint)
            peak_mark.pop(mint, None)

    orders = exit_orders(state, batch)
    caps = state.hello["caps"]
    room = caps["max_open_positions"] - state.committed_position_count()
    if room <= 0 or entries >= MAX_ENTRIES or slot < pause_until:
        return orders[: caps["max_orders_per_batch"]]
    if market_flow < -8 * SOL:        # tape-wide selloff: regime gate shut
        return orders[: caps["max_orders_per_batch"]]

    elapsed = slot - first_slot
    # Late-window guardrail rescue: still short of 20 coins, loosen up.
    relaxed = entries < 22 and elapsed > 30000
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    candidates = []
    for mint in sorted(set(touched)):
        if mint in traded or mint in state.positions:
            continue
        strength = signal_ok(state, mint, slot, relaxed)
        if strength >= 0:
            candidates.append((strength, len(coins[mint].buyers), mint))
    candidates.sort(reverse=True)
    for strength, _buyers, mint in candidates:
        if room <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        cap = state.max_buy_lamports(mint)
        stake = min(BASE_STAKE + strength * (SOL // 40), MAX_STAKE)
        amount = min(stake, cap * 9 // 10)
        if amount < MIN_STAKE or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        traded.add(mint)
        entry_slot[mint] = slot
        entries += 1
        room -= 1
        free -= amount + tx
    return orders[: caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
