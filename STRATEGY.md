# Solstice Tide — strategy notes

## Signal: the returning tide

Chasing a newborn coin's first blaze fills two slots later near
the crest, where curve impact and both legs' fees consume the
remaining move. Solstice Tide waits for demand shown twice:

1. **Blaze** — price reaches a multiple of launch (1.55x / 2.10x /
   1.45x depending on rule).
2. **Sag** — price falls back below the rule's middle line
   (1.32x / 1.55x / 1.22x) as the first crowd leaves.
3. **Return** — a second crowd buys it back through the return
   line (1.50x / 1.80x / 1.45x) within 3,200 slots of the blaze.

Filters at entry: at least 5 prints, at least 5 distinct
non-creator buyers, at least 1.6 SOL real quote reserves,
non-negative recent signed flow, creator has not sold. One
attempt per mint, spent even if a filter rejects. Stake asked
0.22 SOL; the harness 1%-of-real-reserves cap sizes real entries.

## Exits

- Trailing stop at 71% of peak value (vs realised cost).
- Hard stop at 81% of cost.
- Creator sale, 1,100 silent slots, or 5,200-slot hold limit.
- Sells sized so curve output stays under 90% of real reserves,
  so a partial exit always beats a rejected one.

## Soundings (guardrail insurance)

0.012 SOL fresh-launch entries (age ≤ 24 slots, creator launch
buy ≤ 8 SOL, ≤ 10 wallets) run only while boardings lag 85% of
a 62-per-100k-slots pace, keeping the twenty-coin / 0.01 SOL
guardrail minimum reachable in a six-hour window. Take +13%,
stop −9.5%, 13-slot clock.

## Determinism

No clock, randomness, sockets or environment. Coins scanned in
first-seen order; orders are a pure function of the tape.
