# NIFTY Short Straddle / Iron Condor — Paper Trading Playbook

Generated from `straddle_pnl_multiyear.csv` (70,763 rows, 2023-12-15 to 2026-07-10, lot size 75).
Backtest is **in-sample** — see Overfitting section before sizing real capital.

---

## 1. Strategy Overview

Two variants, run off the **same VIX-regime router**:

- **STRADDLE** — naked short straddle (sell ATM CE + PE), raw PnL.
- **IRON CONDOR (IC)** — same short straddle + long OTM wings. Loss capped at `3 × SL × lot_size`. Hedge cost = `5% × SL × lot_size` deducted every trade. Modeled approximation (no real option-chain wing premiums used) — treat as directional guidance, not exact fill.

Router logic: each trading day, read prior-day India VIX close → classify regime → trade that regime's fixed (Entry Time, Stop-Loss) config → skip the day entirely if it's a Wednesday.

---

## 2. Regime Config Table

| Regime | VIX (prior-day close) | Entry Time | Stop-Loss | Skip |
|---|---|---|---|---|
| LOW | < 12 | 10:45 | 20 pts | — |
| MID | 12 – 16 | 11:45 | 60 pts | — |
| HIGH | ≥ 16 | 12:45 | 60 pts | — |
| any | any | — | — | **Wednesday: no trade** |

Regime is read off **yesterday's** VIX close (no lookahead) before market open.

---

## 3. Expected Performance (backtest, 475 trading days)

### 3a. Per-regime, per-strategy

| Regime | Days | % of sample | Straddle mean/day | Straddle σ | IC mean/day | IC σ |
|---|---|---|---|---|---|---|
| LOW | 97 | 20% | ₹816 | 1964 | ₹741 | 1964 |
| MID | 274 | 58% | ₹325 | 1282 | ₹100 | 1282 |
| HIGH | 104 | 22% | ₹553 | 2093 | ₹328 | 2093 |

σ = std dev of daily PnL (bumpiness, not just downside).

### 3b. Full router, combined

| Metric | STRADDLE | IRON CONDOR | AGGREGATE (both, parallel capital) |
|---|---|---|---|
| n (days) | 475 | 475 | 475 |
| Mean/day | ₹475 | ₹281 | ₹756 |
| Total PnL | ₹225,683 | ₹133,358 | ₹359,041 |
| Win rate | 71.8% | 63.2% | 68.4% |
| Best day | ₹8,726 | ₹8,501 | ₹17,228 |
| Worst day | -₹7,868 | -₹8,092 | -₹15,960 |
| Max drawdown | -₹11,171 | -₹11,846 | -₹23,018 |
| Longest underwater | 28 days | 177 days | 53 days |
| Daily Sharpe | 0.288 | 0.170 | 0.229 |
| **Annualized Sharpe** | **4.58** | **2.69** | **3.63** |
| Calmar (return/maxDD) | 10.7 | 6.0 | 8.3 |

Annualized Sharpe = daily Sharpe × √252. IC's 177-day underwater streak is the standout risk — capped upside, same downside frequency, slow to recover.

---

## 4. Capital & Margin (lot size 75)

| Item | Straddle | Iron Condor |
|---|---|---|
| Margin type | Naked (SPAN + exposure) | Defined-risk (cap + buffer) |
| LOW regime (SL=20) | ~₹1.3–1.6L/lot | Cap = 3×20×75 = ₹4,500 → margin ~₹10–15k/lot |
| MID/HIGH regime (SL=60) | ~₹1.5–1.8L/lot | Cap = 3×60×75 = ₹13,500 → margin ~₹20–30k/lot |

Straddle margin figures are rough NSE SPAN+exposure ballparks — **confirm exact number with your broker**, moves with live VIX. IC margin is why it exists for you given capital constraints — trade-off is real: mean drops ₹475→₹281/day for far less capital locked and a hard loss ceiling.

**Sizing rule of thumb**: hold capital ≥ 3–5× max historical drawdown as buffer, on top of margin, since live drawdown can exceed backtest max. For straddle-only that's ~₹35–56k buffer above margin; for aggregate (both running) ~₹70–115k buffer.

---

## 5. Overfitting — Read Before Sizing Real Money

**This backtest is in-sample.** The regime config (which Time/SL per VIX bucket) and the Wednesday exclusion were both selected by scanning the *same* 475 days used to report the Sharpe/win-rate above. That inflates the numbers vs what live trading will show.

Specific weak points:
1. No train/test split — config chosen and evaluated on identical data.
2. LOW (97 days) and HIGH (104 days) regimes are thin samples — wide σ relative to n means the true mean could be 40–50% off from what's shown.
3. IC hedge cost (5%) and loss cap (3×) are assumptions, not fit to real wing premiums.
4. Zero slippage/spread modeled on either strategy — live fills will be worse than backtest.

What's likely genuine (not numerology):
- VIX regime mattering — tighter SL working better in low-vol, wider needed in high-vol — matches known options behavior structurally.
- Wednesday underperformance — plausible microstructure (expiry-day dynamics), not random noise, but still just one dataset's read.

**Do not deploy full size on this alone.** Paper trade first (Section 6), compare live Sharpe to backtest Sharpe, only scale if they're in the same ballpark.

---

## 6. Paper Trading Plan

1. **Duration**: minimum 4–6 weeks live paper trading before any real capital.
2. **Execution**: each trading day —
   - Pull prior-day India VIX close pre-market.
   - Classify regime (LOW <12, MID 12–16, HIGH ≥16).
   - If today is Wednesday → skip, no trade.
   - Else enter short straddle at the regime's Entry Time, apply regime's SL.
   - Log: Date, VIX, Regime, Entry Time, SL, Exit PnL (CE leg, PE leg, total).
3. **Track both variants in parallel** (straddle and IC) even though only one may go live first — lets you compare capped vs naked live, not just in backtest.
4. **Compare weekly**: rolling win-rate, mean/day, drawdown vs the backtest numbers in Section 3. Red flags: win-rate drops >10pts below backtest, or a drawdown exceeds backtest max drawdown before day 100.
5. **Decision gate after 4–6 weeks**: if live Sharpe is within ~30% of backtest annualized Sharpe (i.e., straddle ≥ ~3.2, IC ≥ ~1.9), move to small real size. If materially worse, re-fit regime config on the paper-trade data as a genuine out-of-sample check before trusting the original numbers.

---

## 7. Quick Reference Card

```
IF today == Wednesday: SKIP
ELSE:
  VIX = yesterday's India VIX close
  IF VIX < 12:      regime=LOW,  time=10:45, SL=20
  ELIF VIX < 16:     regime=MID,  time=11:45, SL=60
  ELSE:              regime=HIGH, time=12:45, SL=60
  Enter short straddle (or IC) per regime config.
```

Data & code: `D:\straddle heatmap\straddle_vix_heatmap.py`, dataset `straddle_pnl_multiyear.csv`, router outputs `router_daily_pnl.csv` / `router_daily_pnl_ironcondor.csv`, dashboard `index.html`.

---

## 8. Extension: BANKNIFTY & SENSEX

Same methodology, **fit independently per index** (no NIFTY numbers reused) via `multi_index_analysis.py`. One important difference from the NIFTY work: this time each fit includes a real chronological **70/30 train/test split**, so the overfitting caveat below has an actual out-of-sample number instead of just a written warning.

### 8a. A real regime change, not just a data quirk

NSE discontinued **BANKNIFTY's weekly expiry on 2024-11-20** (SEBI's single-weekly-index-per-exchange rule — NSE kept NIFTY weekly, BSE kept SENSEX weekly). BANKNIFTY is now **monthly-only** (last Tuesday). Pre/post are genuinely different products and are **not pooled**:

| Segment | Days | Status |
|---|---|---|
| Pre-2024-11-20 (weekly BANKNIFTY) | 215 | Legacy, discontinued — descriptive only (mean ₹181/day across all configs pooled), not fit into the router |
| Post-2024-11-20 (monthly-only, current) | 374 | The segment actually tradeable today — regime router fit on this only |

SENSEX stayed weekly throughout, but its expiry **day** moved three times — Friday (launch, May 2023) → Tuesday (Jan 2025) → Thursday (Sep 2025) — handled in the DTE calendar, not treated as a single constant like NIFTY's schedule.

Lot sizes also changed and are now ticker-correct in the IC cap/hedge math (previously all defaulted to NIFTY's 75): **BANKNIFTY = 30** (Jan-2026 revision, was 35), **SENSEX = 20** (2025 revision, was 10). Confirm both against your broker's current contract note before sizing — these get revised periodically by exchange circular.

### 8b. Regime config found (independently fit, not copied from NIFTY)

| Ticker | Segment | VIX cutoffs | LOW (Time/SL) | MID (Time/SL) | HIGH (Time/SL) | Weak weekday found |
|---|---|---|---|---|---|---|
| BANKNIFTY | post-cutover | 13.5 / 15.7 | 10:15 / 60 | 10:45 / 70 | 09:16 / 10 | none |
| SENSEX | full history | 14.5 / 16.0 | 09:16 / 20 | 09:45 / 90 | 09:16 / 100 | none |

Notably **neither index showed a NIFTY-style weak weekday** (no Wednesday-equivalent) — that Wednesday effect looks NIFTY-specific, not a general index-options phenomenon. Don't assume it transfers.

### 8c. Performance (full sample, config applied across whole segment)

| Metric | BANKNIFTY Straddle | BANKNIFTY IC (lot=30) | SENSEX Straddle | SENSEX IC (lot=20) |
|---|---|---|---|---|
| n (days) | 374 | 374 | 587 | 587 |
| Mean/day | ₹574 | ₹914 | ₹799 | ₹1,092 |
| Win rate | 68.4% | 66.6% | 61.2% | 60.8% |
| Annualized Sharpe | 2.94 | 5.77 | 3.79 | 5.89 |

### 8d. Overfitting check — this is the headline finding

<strong>Train (first 70% of days, chronological) vs held-out test (last 30%), same fixed config:</strong>

| Ticker | Train ann. Sharpe | Test ann. Sharpe | Train win rate | Test win rate |
|---|---|---|---|---|
| BANKNIFTY (post-cutover) | 5.20 | **0.95** | 72.9% | 58.0% |
| SENSEX | 4.87 | **1.16** | 63.4% | 55.9% |

Both collapse hard out-of-sample — roughly an 80% haircut on annualized Sharpe. This is a much starker in-sample/out-of-sample gap than anything shown in the NIFTY playbook (which never actually tested this). Two honest reads:
1. The grid-search-per-VIX-bucket method (same one used for NIFTY) is picking up noise as much as signal when the sample is this thin — BANKNIFTY's post-cutover segment is only 374 days, SENSEX's test slice is just 177.
2. **Do not size real capital, or even compute Kelly/ROC, off the full-sample numbers in 8c** — they're the same kind of in-sample-inflated numbers Section 5 already warned about for NIFTY, and here we have direct proof of the inflation rather than just a theoretical caveat. Treat 8c as "this is what a naive fit finds," not "this is the edge."

**Recommendation**: paper-trade both on the post-cutover/current-regime data only, track live Sharpe against the *test-segment* numbers (0.95 / 1.16), not the full-sample ones — that's the more honest bar to clear.

---

## 9. Stress Test: Walk-Forward Re-fit, Slippage, and Real Wing Pricing

Section 5/8d's caveats were correct to raise but were tested with only a single static 70/30 split (and NIFTY never even got that — its 4.58 Sharpe headline was **never out-of-sample tested at all** until now). This section replaces that with three harder, more realistic checks, run identically across all three indices via `stress_test.py`.

### 9a. Walk-forward re-fit (rolling, not a single split)

Expanding-window re-fit: refit the regime config on all trailing data, evaluate the next block (60 trading days for NIFTY/SENSEX, 45 for BANKNIFTY's thinner post-cutover sample) strictly out-of-sample, roll forward, stitch every OOS block into one continuous series.

| Ticker | Full-sample headline Sharpe | Prior single-split test Sharpe | **Walk-forward OOS Sharpe** | Walk-forward OOS win rate | Windows / OOS days |
|---|---|---|---|---|---|
| NIFTY | 4.58 | *(never tested — new finding)* | **1.06** | **45.1%** | 6 / 339 |
| BANKNIFTY | 2.94 | 0.95 | **2.30** | 69.4% | 5 / 206 |
| SENSEX | 3.79 | 1.16 | **2.49** | 59.6% | 6 / 337 |

Two things stand out:
1. **NIFTY — the flagship strategy — collapses hardest of all three, and this is the first time it's ever been checked out-of-sample.** Win rate drops from 71.8% to 45.1%, barely better than a coin flip for a premium-selling strategy that needs a real edge to justify tail risk. Sharpe 4.58 → 1.06 is a bigger haircut than either BANKNIFTY or SENSEX showed even in their original single-split test.
2. BANKNIFTY and SENSEX actually *recover* under continuous re-fitting versus their earlier single-split numbers (0.95→2.30, 1.16→2.49) — suggesting that one static 70/30 split may have landed on an unusually bad test window, and rolling re-fitting captures adaptability a single split can't. Don't over-read this as "problem solved": both are still well below their full-sample headline Sharpe.

### 9b. Slippage-adjusted PnL

Per-leg round-trip point cost (assumption, not fit to real bid-ask data — confirm against your own fills): NIFTY 1.0 pt/leg, BANKNIFTY 1.5 pt/leg, SENSEX 2.0 pt/leg for the 2 straddle legs; IC's 2 extra wing legs charged 1.5× that (thinner OTM book).

| Ticker | Straddle Sharpe before → after | Straddle mean before → after | IC Sharpe before → after | IC mean before → after |
|---|---|---|---|---|
| NIFTY | 4.58 → 3.13 | ₹475 → ₹325 | 2.69 → **-0.90** | ₹281 → **-₹94** |
| BANKNIFTY | 2.94 → 2.48 | ₹574 → ₹484 | 5.77 → 4.35 | ₹914 → ₹689 |
| SENSEX | 3.79 → 3.41 | ₹799 → ₹719 | 5.89 → 4.81 | ₹1,092 → ₹892 |

Straddle survives slippage fine everywhere. **NIFTY's iron condor flips to a net loser from slippage alone** — before any wing-repricing is even applied (next section).

### 9c. Real Black-Scholes wing pricing (replaces the flat 5%×SL×lot hedge cost used everywhere else in this document)

Real daily index spot close (Yahoo Finance `^NSEI` / `^NSEBANK` / `^BSESN`, confirmed 100% date coverage across each ticker's full backtest window) + VIX as an ATM-IV proxy, wings priced at a realistic 2%/2.5%/2% OTM via Black-Scholes — replacing the flat-percentage guess.

| Ticker | Mean flat hedge cost | Mean BS-priced hedge cost | IC Sharpe (flat → BS) | IC mean (flat → BS) |
|---|---|---|---|---|
| NIFTY | ₹194 | ₹1,765 | 2.69 → **-6.71** | ₹281 → **-₹1,290** |
| BANKNIFTY | ₹73 | ₹10,703 | 5.77 → **-16.79** | ₹914 → **-₹9,716** |
| SENSEX | ₹49 | ₹1,341 | 5.89 → **-0.89** | ₹1,092 → **-₹200** |

**This is the headline finding of the whole stress test.** The flat 5% hedge-cost model used everywhere else in this playbook massively understates real wing cost. Correctly priced, **iron condor loses money on all three indices** — catastrophically on BANKNIFTY, where monthly-expiry options (Section 8a) carry far more time value, and therefore far pricier OTM protection, than the weekly NIFTY/SENSEX options this style of approximation was implicitly tuned against. BANKNIFTY's SEBI-driven move to monthly-only expiry doesn't just change the calendar — it structurally makes hedging much more expensive, and the flat-percentage model completely missed that.

### 9d. Revised bottom line

- **Retire the iron condor as modeled here.** Its entire backtest edge, on all three indices, depended on underpriced wing cost. Correctly priced, it's a loser everywhere and a severe one on BANKNIFTY.
- **Straddle is the only version worth paper trading** — it survives slippage stress with Sharpe still 2.5–3.4 across all three indices.
- **Compare live paper-trading performance against the walk-forward numbers in 9a (NIFTY 1.06 Sharpe / 45% win, BANKNIFTY 2.30 / 69%, SENSEX 2.49 / 60%), not the original in-sample headline numbers in Sections 3 and 8c** — those are now confirmed optimistic across the board, most severely for NIFTY.
- NIFTY's 45.1% walk-forward win rate deserves real scrutiny before paper-trading real capital on its original regime config — for a premium-selling strategy that needs a genuine edge to justify tail risk, that number is uncomfortably close to a coin flip.

Code: `stress_test.py`. Outputs: `stress_test_results.json`, `spot_close_{NIFTY,BANKNIFTY,SENSEX}.csv` (Yahoo Finance daily close, 2024-01 to 2026-07, 100% coverage confirmed).

