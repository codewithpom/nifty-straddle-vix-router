# NIFTY / BANKNIFTY / SENSEX Options-Selling Research: VIX-Regime Routing, Walk-Forward Validation, and Why the Backtest Lied to Me

A systematic research pipeline for short-straddle / iron-condor options selling on Indian index options — VIX-regime-conditioned entry rules, a full Time × Stop-Loss grid search, and (the actual point of this repo) a walk-forward + realistic-cost stress test that shows how badly a naive in-sample backtest overstates edge.

If you only read one section, read **[Out-of-Sample Reality Check](#out-of-sample-reality-check)** below. The headline Sharpe numbers in Section 1 are the *bug*, not the *feature*, of this repo.

> ⚠️ **Not financial advice.** This is a research/education project. Nothing here is a recommendation to trade. See [Limitations](#limitations--honest-caveats).

**🔴 Live interactive dashboard**: [codewithpom.github.io/nifty-straddle-vix-router](https://codewithpom.github.io/nifty-straddle-vix-router/) — click-through Plotly dashboards (heatmaps, 3D scatter, VIX-grid slider), not just static images.

---

## Dashboard Screenshots

| Command deck (regime router + ticker switch) | Time × SL heatmap (click a cell → equity curve) |
|---|---|
| ![Straddle command deck](docs/images/dashboard_index.png) | ![Time x SL heatmap](docs/images/dashboard_heatmap.png) |

| 4D scatter (Time × SL × VIX × PnL) | VIX-grid animated surface (slider scans VIX 0→30) |
|---|---|
| ![4D scatter](docs/images/dashboard_scatter3d.png) | ![VIX grid surface](docs/images/dashboard_vixgrid.png) |

All four are live and clickable at the [hosted dashboard](https://codewithpom.github.io/nifty-straddle-vix-router/) — these screenshots are just a static preview.

---

## TL;DR Results (in-sample, 475 trading days, NIFTY unless noted)

| Metric | Straddle | Iron Condor (flat hedge-cost model) |
|---|---|---|
| Mean PnL/day | ₹475 | ₹281 |
| Win rate | 71.8% | 63.2% |
| Annualized Sharpe | **4.58** | 2.69 |
| Max drawdown | -₹11,171 | -₹11,846 |
| Longest underwater streak | 28 days | 177 days |

BANKNIFTY and SENSEX show similar or better in-sample headline Sharpe (2.94 and 3.79 respectively, independently fit — see [PAPER_TRADING_PLAYBOOK.md](PAPER_TRADING_PLAYBOOK.md) §8).

These numbers look great. They are also, as shown below, mostly an artifact of fitting the strategy config on the same data used to evaluate it.

---

## Out-of-Sample Reality Check

This is the part most backtests skip. The regime config (which entry time / stop-loss per VIX bucket) was originally selected by scanning the *same* days used to report the Sharpe above — classic look-ahead-free-but-still-overfit methodology. Three separate, harder tests were run to check whether the edge survives contact with reality:

### 1. Walk-forward re-fit (expanding window, never seen before evaluation)

Refit the regime config on all trailing data, evaluate the next block strictly out-of-sample, roll forward, stitch every OOS block together. NIFTY's flagship 4.58 Sharpe headline **had never actually been tested out-of-sample until this repo's stress test** — the result was not good:

| Ticker | Full-sample headline Sharpe | **Walk-forward OOS Sharpe** | Walk-forward OOS win rate |
|---|---|---|---|
| NIFTY | 4.58 | **1.06** | **45.1%** (near coin-flip) |
| BANKNIFTY | 2.94 | 2.30 | 69.4% |
| SENSEX | 3.79 | 2.49 | 59.6% |

NIFTY — the strategy with the best-looking headline number — collapses the hardest once genuinely walked forward.

### 2. Slippage-adjusted PnL

Flat per-leg round-trip point cost (assumption, tiered by liquidity — NIFTY 1.0pt, BANKNIFTY 1.5pt, SENSEX 2.0pt per straddle leg, IC wings 1.5× that):

| Ticker | Straddle Sharpe (before → after) | IC Sharpe (before → after) |
|---|---|---|
| NIFTY | 4.58 → 3.13 | 2.69 → **-0.90** |
| BANKNIFTY | 2.94 → 2.48 | 5.77 → 4.35 |
| SENSEX | 3.79 → 3.41 | 5.89 → 4.81 |

Straddle survives slippage everywhere. **NIFTY's iron condor flips to a net loser from slippage alone.**

### 3. Real Black-Scholes wing pricing (replacing a flat 5%×SL×lot hedge-cost guess)

Using real daily spot close (Yahoo Finance) + VIX as an ATM-IV proxy, wings priced via Black-Scholes at realistic OTM distances instead of a flat percentage assumption:

| Ticker | Flat hedge cost (assumed) | Real BS-priced hedge cost | IC Sharpe (flat → real) |
|---|---|---|---|
| NIFTY | ₹194 | ₹1,765 | 2.69 → **-6.71** |
| BANKNIFTY | ₹73 | ₹10,703 | 5.77 → **-16.79** |
| SENSEX | ₹49 | ₹1,341 | 5.89 → **-0.89** |

**This is the headline finding of the whole project: correctly priced, the iron condor loses money on all three indices.** The flat-percentage hedge-cost model everywhere else in this document (and in most backtests I've seen) massively understates real wing cost — catastrophically so for BANKNIFTY, where SEBI's 2024 move to monthly-only expiry means far more time value baked into OTM options than a weekly-expiry approximation accounts for.

**Bottom line: iron condor is retired as modeled. Straddle survives every stress test applied (Sharpe still 2.5–3.4 across all three indices after slippage) and is the only version actually worth paper trading.** Compare any live results against the *walk-forward* numbers above (NIFTY 1.06 / 45%, BANKNIFTY 2.30 / 69%, SENSEX 2.49 / 60%), not the Section 1 in-sample headlines.

---

## Methodology

1. **Data**: AlgoTest's `straddle-mtm` backend API — a Time × Stop-Loss sweep of short-straddle intraday MTM PnL, joined with prior-day India VIX close (no lookahead: today's regime is always classified off *yesterday's* VIX).
2. **VIX-regime router**: classify each trading day LOW (VIX<12) / MID (12–16) / HIGH (≥16) off yesterday's close, trade that regime's fixed (entry time, stop-loss) config, skip Wednesdays (NIFTY-specific weak-day effect found in-sample — did **not** replicate on BANKNIFTY or SENSEX, flagged as possibly ticker-specific noise, not assumed to transfer).
3. **Grid search**: full Time (12 slots, 09:16–14:45) × Stop-Loss (10–100 pts, step 10) sweep per ticker, per VIX regime.
4. **Walk-forward validation**: expanding-window re-fit, refit on all trailing data, evaluate strictly the next out-of-sample block, roll forward, stitch OOS blocks into one continuous series — not a single static train/test split.
5. **Slippage model**: flat per-leg point cost, tiered by index liquidity (explicit assumption, not fit to real bid-ask data).
6. **Realistic hedge pricing**: real Black-Scholes wing pricing off actual daily spot close + VIX-as-IV, replacing a flat hedge-cost-percentage guess used in earlier iterations. Caught and fixed a real bug mid-build here — an early version placed wing strikes at a *stop-loss-point* distance from spot instead of a *spot-percentage* distance, which silently produced near-ATM strikes and absurd 40x-inflated costs; re-derived correctly and hand-verified against one manual Black-Scholes calc.
7. **Kelly / capital sizing**: empirical Kelly fraction (f\* = p − q/b) computed from realized win-rate and avg win/loss, quarter-Kelly recommended given in-sample overfitting risk; Return-on-Capital used (not raw Sharpe) as the comparison lens between naked straddle (high margin, high ROC ceiling) and iron condor (low margin, capped upside) since capital efficiency — not just risk-adjusted return — is the actual constraint for a retail account.

Full detail, regime tables, and the paper-trading rollout plan: **[PAPER_TRADING_PLAYBOOK.md](PAPER_TRADING_PLAYBOOK.md)**.

---

## Architecture

| File | What it does | What it outputs |
|---|---|---|
| `straddle_vix_heatmap.py` | Fetches (or mocks) the AlgoTest Time×SL sweep, joins prior-day India VIX, builds the regime router, runs the 475-day NIFTY backtest, generates interactive Plotly dashboards | `straddle_pnl_multiyear.csv`, `router_daily_pnl*.csv`, `plot_*.html` dashboards, `index.html` |
| `multi_index_analysis.py` | Extends the same methodology independently to BANKNIFTY and SENSEX (own VIX cutoffs, own regime config, own 70/30 train/test split) — no NIFTY numbers copied across | `straddle_pnl_final_{TICKER}.csv`, `router_daily_pnl_{TICKER}.csv`, `multi_index_results.json` |
| `stress_test.py` | Walk-forward re-fit, slippage model, and real Black-Scholes wing pricing across all three tickers | `stress_test_results.json`, `spot_close_{TICKER}.csv` |

**Run offline (mocked data, no API calls):**
```bash
pip install -r requirements.txt
python straddle_vix_heatmap.py --mock --show-plots
```

**Run live** (requires network access to AlgoTest's public pricing endpoint):
```bash
python straddle_vix_heatmap.py --live --start-date 2024-01-01 --end-date 2026-07-10
```

Small curated result CSVs (`router_daily_pnl*.csv`, `robust_combo_daily_pnl.csv`, `walk_forward_robustness_grid.csv`, `spot_close_*.csv`) are committed directly so the numbers above are reproducible without re-running the full sweep. The large raw sweep outputs and BANKNIFTY/SENSEX dashboard variants (5–11MB each) are `.gitignore`'d on `main` — regenerate them by running the scripts above. The NIFTY dashboard set is separately deployed to the `gh-pages` branch and served live at the link above.

---

## Key Findings

- **VIX regime genuinely matters structurally**: tighter stop-losses perform better in low-vol regimes, wider stops are needed in high-vol regimes — consistent with known options behavior (implied-vol-scaled risk), not just numerology from a grid search.
- **`Vol_Adjusted_SL = SL / VIX`** — a volatility-normalized risk unit (the options-selling analogue of an ATR-multiple stop) — surfaces whether a stable *ratio* generalizes better than any single fixed SL value across regimes.
- **Walk-forward robustness grid search**: scanning the full 120-config Time×SL grid for configs that stay positive across every chronological fold (not just the single best average) found 3 configs positive in **8/8 folds** — see `walk_forward_robustness_grid.csv`. Combining 3 low-correlation configs (pairwise correlation 0.14 / 0.18 / -0.03) pushes combined Sharpe (3.40) above any single config alone (2.68) — a real diversification effect, not cherry-picking.
- **BANKNIFTY's SEBI-driven 2024-11-20 move to monthly-only expiry** is a genuine structural break, not a data artifact — pre/post segments are kept separate and never pooled.
- **SENSEX's expiry weekday moved three times** (Friday → Tuesday → Thursday) — handled via a ticker-specific DTE calendar rather than a hardcoded constant.

---

## Limitations / Honest Caveats

- **In-sample overfitting**: the original regime config (Time/SL per VIX bucket) was chosen and evaluated on the same 475 days for NIFTY — walk-forward testing above is the correction, but even that used a limited number of expanding-window folds (6 for NIFTY, 5–6 for the others).
- **Thin regime samples**: NIFTY's LOW (97 days) and HIGH (104 days) regimes have wide standard deviation relative to sample size — true means could plausibly be 40–50% off from what's reported.
- **No real slippage/liquidity modeling for BANKNIFTY monthly options** beyond the flat per-leg point assumption — monthly options have materially different liquidity profiles than weekly.
- **Single-ticker correlation not accounted for** — running NIFTY + BANKNIFTY + SENSEX "in parallel" for diversification assumes independence that hasn't been directly measured across tickers (only across time-configs within NIFTY).
- **Margin figures are ballpark SPAN+exposure estimates**, not broker-confirmed — actual margin moves with live VIX and varies by broker.
- **Iron condor's hedge-cost model evolved twice** during this project (flat 5% → real Black-Scholes) and the final numbers reverse the strategy's conclusion entirely — a reminder that a backtest's "edge" can be entirely an artifact of a cost assumption, not the strategy logic itself.

---

## Paper Trading Plan

Full step-by-step paper-trading gate (minimum 4–6 weeks live-paper before real capital, explicit decision criteria comparing live Sharpe/win-rate against the *walk-forward* numbers, not the in-sample headline) is in **[PAPER_TRADING_PLAYBOOK.md](PAPER_TRADING_PLAYBOOK.md)**.

---

## License

Code: [MIT](LICENSE).

**Disclaimer**: This project is for research and educational purposes only. It does not constitute financial advice, and nothing in this repository should be construed as a recommendation to buy, sell, or hold any security or derivative instrument. Trading options carries substantial risk of loss. Past backtest performance — especially in-sample performance — is not indicative of future results, as demonstrated at length in this very repo.
