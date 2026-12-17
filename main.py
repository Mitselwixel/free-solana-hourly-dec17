"""Hourly Solana momentum bot for the bars-replay/v1 protocol.

Idea, in plain terms: over a 72-hour forward window the surest way to
finish behind a plain buy-and-hold basket is to sit in cash during a
rally or to hold every coin through a slide. So this bot stays broadly
invested while the tape is rising and steps aside when it is not.

  * It opens with a diversified core across the whole universe, so the
    first hours are never missed entirely.
  * Every 12 hours it ranks the coins by volatility-adjusted momentum
    (12h return plus half the 24h return, divided by hourly volatility)
    and concentrates into the strongest names whose score is positive,
    up to five of them, near fully invested but never above the
    per-coin weight cap.
  * If no coin has positive momentum it holds cash instead of forcing
    exposure; that is where it gains on buy-and-hold in a downtrend.
  * A position that falls 6% below its cost is cut between rebalances,
    and if overall equity draws down 8% from its peak the target
    exposure is halved until the next ranking.
  * Rebalances sell first and buy on the following bar, because sale
    proceeds cannot fund buys in the same reply.

Everything is deterministic: fixed parameters, no clock, no randomness,
sorted iteration everywhere. Standard library only; the wire protocol
(one JSON line in, one reply line out) is implemented directly here.
"""

import json
import math
import sys

REBALANCE_EVERY = 12          # hours between rankings
TOP_K = 5                     # strongest coins held after a ranking
MOMENTUM_HOURS = 12
TREND_HOURS = 24
CORE_GROSS = 0.84             # initial diversified exposure
TARGET_GROSS = 0.95           # exposure when momentum is positive
MAX_WEIGHT = 0.24             # stay under the 25% cap with headroom
STOP_LOSS = 0.94              # cut a position 6% under its cost
DRAWDOWN_GUARD = 0.08         # halve exposure past 8% equity drawdown
MIN_TRADE_FRACTION = 0.02     # ignore rebalances smaller than 2% of equity;
                              # local grading showed fee churn from small
                              # rebalances eating into the hourly edge
MAX_SLIPPAGE_BPS = 800        # wide bound: fills matter more than gap risk here


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = sorted(s["symbol"] for s in hello["symbols"])
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = hello.get("warmup_bars", 0)
        self.history = {s: [] for s in self.symbols}   # closes, oldest first
        self.latest = {}                               # symbol -> last bar
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}                            # symbol -> (qty, cost)
        self.peak_equity = self.equity
        self.started = False
        self.pending_buys = None                       # target weights awaiting cash
        self.order_seq = 0

    # -- account helpers -------------------------------------------------
    def value_of(self, symbol, qty):
        bar = self.latest.get(symbol)
        if bar is None or qty == 0:
            return 0
        meta = self.meta[symbol]
        scale = 10 ** (meta["qty_scale"] + meta["price_scale"] - self.quote_scale)
        return qty * int(bar["c"]) // scale

    def position_value(self, symbol):
        held = self.positions.get(symbol)
        return self.value_of(symbol, held[0]) if held else 0

    def next_id(self):
        self.order_seq += 1
        return "o%d" % self.order_seq

    def buy_order(self, symbol, notional):
        return {"side": "buy", "client_id": self.next_id(), "symbol": symbol,
                "notional_quote_units": str(int(notional)),
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def sell_order(self, symbol, qty):
        return {"side": "sell", "client_id": self.next_id(), "symbol": symbol,
                "qty": str(int(qty)), "max_slippage_bps": MAX_SLIPPAGE_BPS}

    # -- signal ----------------------------------------------------------
    def score(self, symbol):
        closes = self.history[symbol]
        if len(closes) <= MOMENTUM_HOURS:
            return None
        momentum = closes[-1] / closes[-1 - MOMENTUM_HOURS] - 1.0
        lookback = min(TREND_HOURS, len(closes) - 1)
        trend = closes[-1] / closes[-1 - lookback] - 1.0
        recent = closes[-25:]
        squared = [math.log(recent[i] / recent[i - 1]) ** 2
                   for i in range(1, len(recent))]
        volatility = math.sqrt(sum(squared) / len(squared)) if squared else 0.01
        return (momentum + 0.5 * trend) / max(volatility, 0.002)

    def target_weights(self):
        scored = [(self.score(s), s) for s in self.symbols]
        ranked = sorted((pair for pair in scored if pair[0] is not None),
                        key=lambda pair: (-pair[0], pair[1]))
        chosen = [s for value, s in ranked[:TOP_K] if value > 0.0]
        if not chosen:
            return {}
        gross = TARGET_GROSS
        if self.peak_equity > 0 and self.equity < self.peak_equity * (1.0 - DRAWDOWN_GUARD):
            gross *= 0.5
        weight = min(gross / len(chosen), MAX_WEIGHT)
        return {s: weight for s in chosen}

    # -- order construction ----------------------------------------------
    def rebalance_orders(self, targets):
        """Sells for anything above target now; buys are queued for the
        next bar so sale proceeds have settled into cash."""
        orders = []
        min_trade = self.equity * MIN_TRADE_FRACTION
        for symbol in self.symbols:
            held = self.positions.get(symbol)
            if not held:
                continue
            current = self.position_value(symbol)
            wanted = targets.get(symbol, 0.0) * self.equity
            excess = current - wanted
            if excess > min_trade and current > 0:
                qty = held[0] if wanted <= 0 else int(held[0] * excess / current)
                if qty > 0:
                    orders.append(self.sell_order(symbol, qty))
        self.pending_buys = targets
        return orders

    def queued_buy_orders(self):
        targets, self.pending_buys = self.pending_buys, None
        if not targets:
            return []
        orders = []
        budget = self.cash
        min_trade = self.equity * MIN_TRADE_FRACTION
        for symbol in sorted(targets):
            wanted = targets[symbol] * self.equity
            shortfall = wanted - self.position_value(symbol)
            room = MAX_WEIGHT * self.equity - self.position_value(symbol)
            notional = int(min(shortfall, room, budget))
            if shortfall > min_trade and notional > 0:
                orders.append(self.buy_order(symbol, notional))
                budget -= notional
        return orders

    def stop_loss_orders(self):
        orders = []
        for symbol in self.symbols:
            held = self.positions.get(symbol)
            if held and held[1] > 0:
                if self.position_value(symbol) < held[1] * STOP_LOSS:
                    orders.append(self.sell_order(symbol, held[0]))
        return orders

    # -- main step ---------------------------------------------------------
    def on_batch(self, batch):
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol in self.history:
                self.history[symbol].append(int(bar["c"]))
                self.latest[symbol] = bar
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
                          for p in account["positions"]}
        self.peak_equity = max(self.peak_equity, self.equity)

        seq = batch["seq"]
        if seq < self.warmup:
            return []
        tradable = seq - self.warmup

        if not self.started:
            priced = [s for s in self.symbols if s in self.latest]
            if not priced:
                return []
            self.started = True
            slice_notional = int(self.equity * CORE_GROSS / len(priced))
            return [self.buy_order(s, slice_notional) for s in priced]

        if self.pending_buys is not None:
            return self.queued_buy_orders()

        if tradable % REBALANCE_EVERY == 0:
            return self.rebalance_orders(self.target_weights())

        return self.stop_loss_orders()


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch" and bot is not None:
            orders = bot.on_batch(message)
            reply = {"type": "reply", "seq": message["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
