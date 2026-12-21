"""Solstice Tide — board only on the returning tide.

21 December is the shortest day: the light goes, and then, almost
imperceptibly, it starts coming back.  A newborn pump.fun coin
behaves the same way in miniature.  Its first crowd arrives like
noon sun — price shoots near-vertical — and anyone chasing that
first blaze fills two slots later up at the crest, where bonding
curve impact plus fees on both legs eat whatever move is left.
This bot stays on the shore through the blaze.  It boards only
when the tide has gone out and come back: the coin first climbs
far above its launch price, sags as the first crowd drifts off,
and then a second, separate crowd buys it back through a return
line anyway.  Demand shown twice, by two crowds, is the whole
signal; everything else is dark water and the cash stays ashore.

The one exception is ballast, never profit: tiny fresh-launch
soundings that run only while the entry pace would otherwise miss
the twenty-coin guardrail minimum of a six-hour final window.

Determinism is absolute: no clock, no dice, no sockets, no
environment.  Coins are scanned in first-seen order, every batch
of orders is a pure function of the tape up to that slot, and
replaying one tape twice emits byte-identical orders.  The hello
handshake, the batch stream and the slot counter all come from
the vendored SDK; this file only decides.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL

# ----------------------------------------------------------- tide settings
# A tide rule is three launch-price multiples read as a day: the
# noon blaze past the top line, the dusk sag below the middle
# line, then the returning light through the third line, all
# inside TIDE_WINDOW slots.  The three rules cover a moderate
# blaze, a violent one and a shallow one.  One boarding attempt
# per mint, ever — a missed tide stays missed, because a coin
# that already turned once rarely offers a better second chance
# at the same level.
TIDE_STAKE_ASKED = 220_000_000     # 0.22 SOL asked; the harness
                                   # caps an order at 1% of real
                                   # reserves and that cap sizes
                                   # nearly every real entry
MIN_STAKE = 10_000_000             # round trips under 0.01 SOL do
                                   # not count toward the guardrail
MAX_OPEN = 5                       # harness open-position limit
BUYS_PER_BATCH = 3
TIDE_RULES = ((1.55, 1.32, 1.50), (2.10, 1.55, 1.80), (1.45, 1.22, 1.45))
TIDE_WINDOW = 3200                 # blaze-to-return budget, slots
TIDE_MIN_PRINTS = 5                # trades seen before trusting
TIDE_MIN_WALLETS = 5               # distinct non-creator buyers:
                                   # a crowd, not one wallet
TIDE_MIN_REAL_SOL = 1.6            # real quote reserves required,
                                   # so the exit has somewhere to go
BUY_SLIP_BPS = 300
SELL_SLIP_BPS = 3000
TRAIL_KEEP = 0.71                  # leave when value falls to 71%
                                   # of peak — wide enough for a
                                   # runner to breathe, tight
                                   # enough to bank the return
HARD_STOP_KEEP = 0.81              # cut a boarding down 19% on cost
QUIET_LIMIT = 1100                 # slots with no print: ashore
TIDE_HOLD_LIMIT = 5200             # returning tides resolve fast

# Soundings: guardrail insurance, nothing more.
SOUNDING_STAKE = 12_000_000        # 0.012 SOL, just over the floor
SOUNDING_MAX_AGE = 24              # slots since the create event
SOUNDING_MIN_REAL_SOL = 0.2
SOUNDING_MAX_CREATOR_BUY_SOL = 8.0
SOUNDING_MAX_WALLETS = 10
SOUNDING_TAKE = 1.13
SOUNDING_STOP = 0.905
SOUNDING_HOLD_LIMIT = 13
SOUNDING_MAX_OPEN = 3
PACE_GOAL = 62                     # entries aimed for per PACE_SPAN
PACE_SPAN = 100_000
PACE_FLOOR = 0.85                  # soundings run under 85% pace

# --------------------------------------------------------------- the shore
_ledger = {}     # mint -> ledger summary, first-seen order
_aboard = {}     # mint -> {"leg", "peak", "boarded_at"}
_boardings = 0   # buy decisions so far, both legs together
_first_slot = None


def _spot(curve):
    """Spot price in lamports per token, or None when unusable."""
    if curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _new_ledger(slot, launch, creator):
    """A fresh ledger entry on one mint, before any print lands."""
    return {
        "born": slot,
        "launch": launch,
        "creator": creator,
        "prints": 0,
        "wallets": set(),
        "flow": [],                # signed lamports, last ten prints
        "creator_launch_buy": 0,
        "creator_sold": False,
        "blazed": {},              # rule index -> first-blaze slot
        "sagged": set(),           # rules that sagged after blazing
        "tried": False,            # the one attempt is spent
        "last_print": slot,
        "graduated": False,
    }


def _watch_tape(state, batch):
    """Fold one batch of raw events into the per-coin ledgers."""
    global _first_slot
    if _first_slot is None:
        _first_slot = state.slot
    for event in batch.get("events") or []:
        mint = event.get("mint")
        if mint is None:
            continue
        kind = event.get("event")
        slot = int(event.get("slot") or state.slot)
        entry = _ledger.get(mint)
        if kind == "CreateEvent":
            if entry is None:
                quote = int(event["virtual_quote_reserves"])
                tokens = int(event["virtual_token_reserves"])
                launch = (quote / tokens) if tokens > 0 else None
                _ledger[mint] = _new_ledger(slot, launch,
                                            event.get("creator"))
            continue
        if entry is None:
            # First sighting is a trade: no launch price exists, so
            # the coin gets a ledger entry but can never satisfy a
            # tide rule.
            entry = _new_ledger(slot, None, event.get("creator"))
            _ledger[mint] = entry
        if kind == "TradeEvent":
            entry["prints"] += 1
            entry["last_print"] = slot
            user = event.get("user")
            is_buy = bool(event.get("is_buy"))
            amount = int(event.get("sol_amount") or 0)
            if user is not None and user == entry["creator"]:
                if is_buy:
                    if slot == entry["born"]:
                        entry["creator_launch_buy"] += amount
                else:
                    entry["creator_sold"] = True
            elif is_buy and user is not None:
                entry["wallets"].add(user)
            entry["flow"].append(amount if is_buy else -amount)
            if len(entry["flow"]) > 10:
                del entry["flow"][0]
        elif kind == "CompleteEvent":
            entry["graduated"] = True


def _mark_tides(state):
    """Record first blazes and sags from current prices."""
    for mint, curve in state.curves.items():
        entry = _ledger.get(mint)
        if entry is None or entry["launch"] is None or entry["tried"]:
            continue
        if curve.complete:
            continue
        price = _spot(curve)
        if price is None:
            continue
        multiple = price / entry["launch"]
        for index, (top, sag, _return) in enumerate(TIDE_RULES):
            if index not in entry["blazed"]:
                if multiple >= top:
                    entry["blazed"][index] = state.slot
            elif index not in entry["sagged"] and multiple < sag:
                entry["sagged"].add(index)


def _tide_returned(entry, multiple, slot):
    """True when a rule blazed, sagged, and has now returned."""
    for index, (_top, _sag, ret) in enumerate(TIDE_RULES):
        if index in entry["sagged"] and multiple >= ret:
            if slot - entry["blazed"][index] <= TIDE_WINDOW:
                return True
    return False


def _step_ashore_size(state, mint, holding):
    """Largest sell whose curve output stays under real reserves.

    A sell whose gross curve output q = t*vq/(vt+t) exceeds the
    real quote reserves is rejected by the harness, and retrying
    it forever would strand us aboard a dead coin.  Sizing every
    sell to q <= 90% of real reserves (t = q*vt/(vq-q)) means a
    partial exit now always beats no exit at all.
    """
    curve = state.curves.get(mint)
    if curve is None:
        return holding.token_amount
    vt = curve.virtual_token_reserves
    vq = curve.virtual_quote_reserves
    real = curve.real_quote_reserves
    if vt <= 0 or vq <= 0 or real <= 0:
        return holding.token_amount
    q = int(real * 0.9)
    if q >= vq:
        return holding.token_amount
    t = int(q * vt / (vq - q))
    return max(1, min(holding.token_amount, t))


def _plan_sales(state, orders):
    """Sell every boarding whose exit rule fires.

    Value is measured against realised cost — the fill two slots
    after the decision — never against the decision price, so
    every stop tracks true profit and loss, fees included.
    """
    slot = state.slot
    selling = {
        pending.order["mint"]
        for pending in state.pending.values()
        if pending.order["side"] == "sell"
    }
    for mint, holding in list(state.positions.items()):
        if mint in selling:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        price = _spot(curve)
        if price is None or holding.cost_lamports <= 0:
            continue
        ratio = (holding.token_amount * price) / holding.cost_lamports
        track = _aboard.get(mint)
        if track is None:
            track = {"leg": "tide", "peak": ratio, "boarded_at": slot}
            _aboard[mint] = track
        if ratio > track["peak"]:
            track["peak"] = ratio
        entry = _ledger.get(mint)
        creator_sold = bool(entry and entry["creator_sold"])
        reason = None
        if track["leg"] == "sounding":
            if ratio >= SOUNDING_TAKE:
                reason = "sounding-take"
            elif ratio <= SOUNDING_STOP:
                reason = "sounding-stop"
            elif slot - track["boarded_at"] >= SOUNDING_HOLD_LIMIT:
                reason = "sounding-clock"
            elif creator_sold:
                reason = "creator-sold"
        else:
            # Winners run: the wide trail does most of the work,
            # the hard stop only cuts immediate failures, and a
            # creator sale or a silent tape ends the story early.
            if ratio <= track["peak"] * TRAIL_KEEP:
                reason = "trailing"
            elif ratio <= HARD_STOP_KEEP:
                reason = "hard-stop"
            elif creator_sold:
                reason = "creator-sold"
            elif entry is not None and slot - entry["last_print"] >= QUIET_LIMIT:
                reason = "silent"
            elif slot - track["boarded_at"] >= TIDE_HOLD_LIMIT:
                reason = "hold-limit"
        if reason is not None:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": _step_ashore_size(state, mint, holding),
                "max_slippage_bps": SELL_SLIP_BPS,
            })
            _aboard.pop(mint, None)


def _lagging_pace(state):
    """True while boardings lag the guardrail pace yardstick."""
    if _first_slot is None:
        return False
    elapsed = state.slot - _first_slot
    if elapsed <= 0:
        return False
    expected = elapsed * PACE_GOAL / PACE_SPAN
    return _boardings < expected * PACE_FLOOR


def _board(state, orders, mint, stake, leg):
    """Queue one buy if the cash covers stake plus the tx fee."""
    global _boardings
    if state.free_cash_lamports() < stake + state.tx_fee_lamports():
        return False
    orders.append({
        "side": "buy",
        "mint": mint,
        "quote_lamports": stake,
        "max_slippage_bps": BUY_SLIP_BPS,
    })
    _aboard[mint] = {"leg": leg, "peak": 1.0, "boarded_at": state.slot}
    _boardings += 1
    return True


def _capped_stake(state, mint, wanted):
    """Clamp a stake to the per-order cap; 0 when under the floor."""
    stake = wanted
    cap = state.max_buy_lamports(mint)
    if cap > 0:
        stake = min(stake, cap)
    return stake if stake >= MIN_STAKE else 0


def _plan_buys(state, orders):
    """Queue tide boardings first, then soundings if pace lags."""
    slot = state.slot
    buying = {
        pending.order["mint"]
        for pending in state.pending.values()
        if pending.order["side"] == "buy"
    }
    placed = 0

    # Tide leg: blaze, sag, return.  Two of the five position
    # slots stay free for soundings, because a tide boarding can
    # sit for thousands of slots and would otherwise starve the
    # guardrail insurance exactly when it is needed.
    for mint, curve in state.curves.items():
        if placed >= BUYS_PER_BATCH:
            break
        if state.committed_position_count() >= MAX_OPEN - 2:
            break
        if mint in state.positions or mint in buying or curve.complete:
            continue
        entry = _ledger.get(mint)
        if entry is None or entry["launch"] is None or entry["tried"]:
            continue
        price = _spot(curve)
        if price is None:
            continue
        if not _tide_returned(entry, price / entry["launch"], slot):
            continue
        # The attempt is spent even when a filter below rejects:
        # a coin whose tide already turned once rarely offers a
        # better chance at the same level.
        entry["tried"] = True
        if entry["prints"] < TIDE_MIN_PRINTS:
            continue
        if len(entry["wallets"]) < TIDE_MIN_WALLETS:
            continue
        if curve.real_quote_reserves < int(TIDE_MIN_REAL_SOL * LAMPORTS):
            continue
        if sum(entry["flow"]) < 0:
            continue
        if entry["creator_sold"]:
            continue
        stake = _capped_stake(state, mint, TIDE_STAKE_ASKED)
        if stake and _board(state, orders, mint, stake, "tide"):
            placed += 1

    # Sounding leg: fresh-launch insurance, only while pace lags.
    if not _lagging_pace(state):
        return
    soundings = sum(1 for t in _aboard.values() if t["leg"] == "sounding")
    for mint, curve in state.curves.items():
        if placed >= BUYS_PER_BATCH:
            break
        if state.committed_position_count() >= MAX_OPEN:
            break
        if soundings >= SOUNDING_MAX_OPEN:
            break
        if mint in state.positions or mint in buying or curve.complete:
            continue
        entry = _ledger.get(mint)
        if entry is None or entry["tried"]:
            continue
        if slot - entry["born"] > SOUNDING_MAX_AGE:
            continue
        if curve.real_quote_reserves < int(SOUNDING_MIN_REAL_SOL * LAMPORTS):
            continue
        if entry["creator_sold"]:
            continue
        if entry["creator_launch_buy"] > int(SOUNDING_MAX_CREATOR_BUY_SOL * LAMPORTS):
            continue
        if len(entry["wallets"]) > SOUNDING_MAX_WALLETS:
            continue
        stake = _capped_stake(state, mint, SOUNDING_STAKE)
        if not stake:
            continue
        entry["tried"] = True
        if _board(state, orders, mint, stake, "sounding"):
            placed += 1
            soundings += 1


def on_batch(state, batch):
    """One harness batch: watch, mark tides, sell, then buy."""
    _watch_tape(state, batch)
    _mark_tides(state)
    orders = []
    _plan_sales(state, orders)
    _plan_buys(state, orders)
    return orders


def on_done(state, done):
    sys.stderr.write("solstice tide: %d coins charted\n" % len(_ledger))


makefun_bot.run(on_batch, on_done=on_done)
