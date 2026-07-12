"""Stress-test the VIX-regime straddle/IC router beyond the original backtest:

  1. Walk-forward re-fit: replace the single static 70/30 train/test split with a
     rolling expanding-window re-fit (refit every N trading days on trailing data
     only, evaluate the next block out-of-sample, stitch all OOS blocks into one
     continuous series). This is a much harder bar than one lucky/unlucky split.
  2. Slippage-adjusted PnL: subtract a ticker-specific per-leg point cost (flagged
     assumption, no real bid-ask data pulled) from straddle (2 legs) and IC (4 legs,
     wings on a wider/thinner book) daily PnL.
  3. Real-data wing pricing: replace the flat 5% x SL x lot hedge-cost approximation
     with a Black-Scholes OTM wing premium computed from real daily index spot close
     (pulled from Yahoo Finance ^NSEI / ^NSEBANK / ^BSESN, full backtest coverage)
     and VIX-as-ATM-IV. Wing strike placed cap_multiplier x SL away (same distance as
     the structural loss cap), so wings start paying out right as the cap would bite.

None of this touches the existing regime_fit / dashboard / playbook numbers -- it's
an additive validation layer answering "how much of the backtest edge survives
harder, more realistic assumptions."
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

import straddle_vix_heatmap as svh
import multi_index_analysis as mia

RAW_DIR = Path(".")
LOT_SIZES = {"NIFTY": 75, "BANKNIFTY": 30, "SENSEX": 20}

# Per-leg round-trip slippage assumption, in underlying points. Not fit to real
# bid-ask data -- ballpark by liquidity tier (weekly ATM NIFTY tightest, monthly
# BANKNIFTY / newer SENSEX wider). Confirm against your own fills before trusting.
STRADDLE_SLIPPAGE_PTS = {"NIFTY": 1.0, "BANKNIFTY": 1.5, "SENSEX": 2.0}
WING_SLIPPAGE_MULT = 1.5  # far-OTM wing legs sit on a thinner book than ATM legs

RISK_FREE_RATE = 0.065

# Wing OTM distance as a fraction of spot -- NOT derived from the straddle's own
# premium stop-loss (SL is a points-of-premium exit trigger, not an underlying
# spot distance; conflating the two prices wings a fraction of a percent OTM,
# i.e. near-ATM, and wildly overstates hedge cost). This is the standard retail
# convention: wings bought a modest % away from spot for weekly/monthly index
# straddles. Flagged assumption -- no real option-chain strike data used.
WING_OTM_PCT = {"NIFTY": 0.02, "BANKNIFTY": 0.025, "SENSEX": 0.02}

SOURCE_FILES = {
    "NIFTY": "router_daily_pnl.csv",
    "BANKNIFTY": "router_daily_pnl_BANKNIFTY.csv",
    "SENSEX": "router_daily_pnl_SENSEX.csv",
}
CHART_DF_FILES = {
    "NIFTY": "straddle_pnl_multiyear.csv",
    "BANKNIFTY": "straddle_pnl_final_BANKNIFTY.csv",
    "SENSEX": "straddle_pnl_final_SENSEX.csv",
}


# ---------------------------------------------------------------------------
# 1. Walk-forward re-fit
# ---------------------------------------------------------------------------

WALK_FORWARD_PARAMS = {
    "NIFTY": dict(initial_train_days=250, step_days=60),
    "BANKNIFTY": dict(initial_train_days=150, step_days=45),
    "SENSEX": dict(initial_train_days=250, step_days=60),
}


def walk_forward_eval(df: pd.DataFrame, ticker: str, initial_train_days: int, step_days: int) -> dict:
    dates = sorted(df["Date"].unique())
    n = len(dates)

    straddle_frames, ic_frames, windows = [], [], []
    boundary = initial_train_days
    while boundary < n:
        train_end_date = dates[boundary]
        test_end_idx = min(boundary + step_days, n)
        test_end_date = dates[test_end_idx - 1]

        train = df[df["Date"] < train_end_date]
        test = df[(df["Date"] >= train_end_date) & (df["Date"] <= test_end_date)]
        if test["Date"].nunique() == 0:
            boundary = test_end_idx
            continue

        cfg = mia.fit_regime_config(train, "PnL")
        if cfg is None:
            boundary = test_end_idx
            continue

        routed_straddle = mia.route_with_config(test, cfg["cutoffs"], cfg["per_bucket"],
                                                 cfg["exclude_weekdays"], "PnL")
        routed_ic = mia.route_with_config(test, cfg["cutoffs"], cfg["per_bucket"],
                                           cfg["exclude_weekdays"], "IronCondor_PnL")
        if len(routed_straddle):
            straddle_frames.append(routed_straddle)
            ic_frames.append(routed_ic)
            windows.append({
                "train_end": str(pd.Timestamp(train_end_date).date()),
                "test_end": str(pd.Timestamp(test_end_date).date()),
                "n_test_days": int(routed_straddle["Date"].nunique()),
                "cutoffs": cfg["cutoffs"], "per_bucket": cfg["per_bucket"],
            })
        boundary = test_end_idx

    if not straddle_frames:
        return {"ticker": ticker, "error": "no walk-forward windows produced"}

    stitched_straddle = pd.concat(straddle_frames, ignore_index=True)
    stitched_ic = pd.concat(ic_frames, ignore_index=True)

    return {
        "ticker": ticker,
        "n_windows": len(windows),
        "n_oos_days": int(stitched_straddle["Date"].nunique()),
        "windows": windows,
        "straddle_stats": svh.sharpe_stats(stitched_straddle["PnL"]),
        "ic_stats": svh.sharpe_stats(stitched_ic["PnL"]),
    }


# ---------------------------------------------------------------------------
# 2. Slippage-adjusted PnL
# ---------------------------------------------------------------------------

def apply_slippage(router_df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    lot = LOT_SIZES[ticker]
    straddle_pts = STRADDLE_SLIPPAGE_PTS[ticker]
    straddle_cost = 2 * straddle_pts * lot
    ic_cost = straddle_cost + 2 * (WING_SLIPPAGE_MULT * straddle_pts) * lot

    df = router_df.copy()
    df["PnL_slip"] = df["PnL"] - straddle_cost
    return df, straddle_cost, ic_cost


def slippage_report(ticker: str) -> dict:
    straddle_router = pd.read_csv(RAW_DIR / SOURCE_FILES[ticker], parse_dates=["Date"])
    ic_router = pd.read_csv(RAW_DIR / f"router_daily_pnl_ironcondor_{ticker}.csv"
                             if ticker != "NIFTY" else RAW_DIR / "router_daily_pnl_ironcondor.csv",
                             parse_dates=["Date"])

    straddle_slip, straddle_cost, ic_cost = apply_slippage(straddle_router, ticker)
    ic_slip = ic_router.copy()
    ic_slip["PnL_slip"] = ic_slip["PnL"] - ic_cost

    return {
        "ticker": ticker,
        "straddle_slippage_per_trade": straddle_cost,
        "ic_slippage_per_trade": ic_cost,
        "straddle_before": svh.sharpe_stats(straddle_router["PnL"]),
        "straddle_after": svh.sharpe_stats(straddle_slip["PnL_slip"]),
        "ic_before": svh.sharpe_stats(ic_router["PnL"]),
        "ic_after": svh.sharpe_stats(ic_slip["PnL_slip"]),
    }


# ---------------------------------------------------------------------------
# 3. Real-data (spot + VIX) Black-Scholes wing pricing
# ---------------------------------------------------------------------------

def load_spot_lookup(ticker: str) -> pd.Series:
    df = pd.read_csv(RAW_DIR / f"spot_close_{ticker}.csv", parse_dates=["Date"])
    return df.set_index("Date")["Close"]


def bs_otm_premium(S: np.ndarray, K: np.ndarray, sigma: np.ndarray, T: np.ndarray,
                    option_type: np.ndarray) -> np.ndarray:
    """Vectorized Black-Scholes premium. option_type: 'C' or 'P' per row."""
    T = np.maximum(T, 0.5 / 365)
    sigma = np.maximum(sigma, 0.01)
    d1 = (np.log(S / K) + (RISK_FREE_RATE + sigma ** 2 / 2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    call = S * norm.cdf(d1) - K * np.exp(-RISK_FREE_RATE * T) * norm.cdf(d2)
    put = K * np.exp(-RISK_FREE_RATE * T) * norm.cdf(-d2) - S * norm.cdf(-d1)
    return np.where(option_type == "C", call, put)


def bs_wing_report(ticker: str, cap_multiplier: float = 3.0) -> dict:
    router_df = pd.read_csv(RAW_DIR / SOURCE_FILES[ticker], parse_dates=["Date"])
    lot = LOT_SIZES[ticker]

    chart_df = pd.read_csv(RAW_DIR / CHART_DF_FILES[ticker], parse_dates=["Date"])
    dte_lookup = chart_df.groupby("Date")["DTE"].first()
    spot_lookup = load_spot_lookup(ticker)

    df = router_df.copy()
    df["Spot"] = df["Date"].map(spot_lookup)
    df["DTE"] = df["Date"].map(dte_lookup)
    n_before = len(df)
    df = df.dropna(subset=["Spot", "DTE"])
    coverage = len(df) / n_before if n_before else 0.0

    S = df["Spot"].to_numpy()
    wing_dist = WING_OTM_PCT[ticker] * S
    K_call = S + wing_dist
    K_put = np.maximum(S - wing_dist, 1.0)
    sigma = (df["VIX"] / 100).to_numpy()
    T = (df["DTE"] / 365).to_numpy()

    call_prem = bs_otm_premium(S, K_call, sigma, T, np.full(len(df), "C"))
    put_prem = bs_otm_premium(S, K_put, sigma, T, np.full(len(df), "P"))
    hedge_cost_bs = (call_prem + put_prem) * lot
    flat_hedge_cost = 0.05 * df["SL"] * lot

    cap = cap_multiplier * df["SL"] * lot
    df["IronCondor_PnL_bs"] = np.maximum(df["PnL"], -cap) - hedge_cost_bs

    old_ic = pd.read_csv(
        RAW_DIR / (f"router_daily_pnl_ironcondor_{ticker}.csv" if ticker != "NIFTY"
                   else "router_daily_pnl_ironcondor.csv"),
        parse_dates=["Date"])

    return {
        "ticker": ticker,
        "spot_coverage_frac": coverage,
        "n_days_priced": len(df),
        "mean_flat_hedge_cost": float(flat_hedge_cost.mean()),
        "mean_bs_hedge_cost": float(hedge_cost_bs.mean()),
        "ic_stats_flat_model": svh.sharpe_stats(old_ic["PnL"]),
        "ic_stats_bs_model": svh.sharpe_stats(df["IronCondor_PnL_bs"]),
    }


# ---------------------------------------------------------------------------
def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, pd.Timestamp):
        return o.strftime("%Y-%m-%d")
    return str(o)


if __name__ == "__main__":
    results = {}
    for ticker in ["NIFTY", "BANKNIFTY", "SENSEX"]:
        svh.log.info("Stress-testing %s...", ticker)
        chart_df = pd.read_csv(CHART_DF_FILES[ticker], parse_dates=["Date"])
        wf_params = WALK_FORWARD_PARAMS[ticker]

        results[ticker] = {
            "walk_forward": walk_forward_eval(chart_df, ticker, **wf_params),
            "slippage": slippage_report(ticker),
            "bs_wing_pricing": bs_wing_report(ticker),
        }

    Path("stress_test_results.json").write_text(json.dumps(results, indent=2, default=_json_default))
    svh.log.info("Wrote stress_test_results.json")
