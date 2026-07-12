"""Per-index (BANKNIFTY, SENSEX) extension of the NIFTY straddle/VIX regime research.

Reuses straddle_vix_heatmap.py's fetch/plot/IC-modeling functions. Adds:
  - ticker-specific expiry calendars (BANKNIFTY weekly->monthly cutover 2024-11-20,
    SENSEX's Friday->Tuesday->Thursday weekly expiry history) instead of NIFTY's schedule
  - correct per-ticker lot size for iron-condor cap/hedge modeling
  - an actual regime-config FIT routine (grid-search VIX cutoffs + best Time/SL per
    bucket + weakest weekday), done independently per ticker/segment
  - a chronological 70/30 train/test split so the overfitting caveat has a real
    out-of-sample number instead of just a written warning
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd

import straddle_vix_heatmap as svh

RAW_DIR = Path(".")
LOT_SIZES = {"BANKNIFTY": 30, "SENSEX": 20, "NIFTY": 75}
BANKNIFTY_CUTOVER = pd.Timestamp("2024-11-20")  # SEBI single-weekly-index rule takes effect


# ---------------------------------------------------------------------------
# Ticker-specific expiry calendars (recomputes DTE; raw CSV's DTE column used
# NIFTY's schedule for every ticker, which is wrong for BANKNIFTY/SENSEX)
# ---------------------------------------------------------------------------

def banknifty_expiry(d: pd.Timestamp) -> pd.Timestamp:
    if d < BANKNIFTY_CUTOVER:
        # Sep 2023 - Nov 2024: NSE staggered weekly cycle, Bank Nifty -> Wednesday
        days_ahead = (2 - d.weekday()) % 7  # 2 = Wednesday
        return d + pd.Timedelta(days=days_ahead)
    # Nov 2024 onward: weekly discontinued, monthly only, last Tuesday of month
    month_end = d + pd.offsets.MonthEnd(0)
    last_tue = month_end
    while last_tue.weekday() != 1:  # 1 = Tuesday
        last_tue -= pd.Timedelta(days=1)
    if d > last_tue:
        nxt_month_end = (d + pd.offsets.MonthBegin(1)) + pd.offsets.MonthEnd(0)
        last_tue = nxt_month_end
        while last_tue.weekday() != 1:
            last_tue -= pd.Timedelta(days=1)
    return last_tue


SENSEX_SCHEDULE = [
    # (effective_from, expiry_weekday) 0=Mon..6=Sun
    (pd.Timestamp("2000-01-01"), 4),  # Friday, from May-2023 weekly launch
    (pd.Timestamp("2025-01-01"), 1),  # Tuesday
    (pd.Timestamp("2025-09-04"), 3),  # Thursday
]


def sensex_expiry(d: pd.Timestamp) -> pd.Timestamp:
    wd = SENSEX_SCHEDULE[0][1]
    for eff_date, weekday in SENSEX_SCHEDULE:
        if d >= eff_date:
            wd = weekday
        else:
            break
    days_ahead = (wd - d.weekday()) % 7
    return d + pd.Timedelta(days=days_ahead)


EXPIRY_FN = {"BANKNIFTY": banknifty_expiry, "SENSEX": sensex_expiry}


def recompute_calendar(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"])
    fn = EXPIRY_FN[ticker]
    expiry = df["Date"].apply(fn)
    df["DTE"] = (expiry - df["Date"]).dt.days
    df["Weekday"] = df["Date"].dt.day_name()
    return df


def recompute_iron_condor(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    return svh.simulate_iron_condor(df, lot_size=LOT_SIZES[ticker])


# ---------------------------------------------------------------------------
# Regime-config fitting (grid search), done independently per index/segment
# ---------------------------------------------------------------------------

def best_time_sl_for_subset(g: pd.DataFrame, pnl_col: str = "PnL") -> tuple[str, int, float, int]:
    piv = g.groupby(["Time", "SL"])[pnl_col].agg(["mean", "count"])
    piv = piv[piv["count"] >= 5]
    if piv.empty:
        piv = g.groupby(["Time", "SL"])[pnl_col].agg(["mean", "count"])
    best = piv["mean"].idxmax()
    row = piv.loc[best]
    return best[0], int(best[1]), float(row["mean"]), int(row["count"])


def route_with_config(df: pd.DataFrame, cutoffs: tuple[float, float],
                       per_bucket: dict[str, tuple[str, int]],
                       exclude_weekdays: list[str], pnl_col: str = "PnL") -> pd.DataFrame:
    c1, c2 = cutoffs
    d = df[~df["Weekday"].isin(exclude_weekdays)]
    rows = []
    for date, day in d.groupby("Date"):
        vix = day["VIX"].iloc[0]
        regime = "LOW" if vix < c1 else ("MID" if vix < c2 else "HIGH")
        time_, sl_ = per_bucket[regime]
        match = day[(day["Time"] == time_) & (day["SL"] == sl_)]
        if len(match):
            r = match.iloc[0]
            rows.append({"Date": date, "Regime": regime, "Time": time_, "SL": sl_,
                         "VIX": vix, "Weekday": day["Weekday"].iloc[0], "PnL": r[pnl_col]})
    return pd.DataFrame(rows)


def fit_regime_config(train_df: pd.DataFrame, pnl_col: str = "PnL") -> dict:
    """Grid-search VIX cutoffs (deciles of train VIX) x best Time/SL per resulting
    bucket x weakest weekday, maximizing train-set daily Sharpe. Same greedy method
    NIFTY's config was fit with -- kept per-index independent, not copied."""
    vix_vals = train_df.groupby("Date")["VIX"].first()
    candidates = sorted(set(np.percentile(vix_vals, p) for p in [20, 30, 40, 50, 60, 70, 80]))

    best_score = -np.inf
    best_cfg = None
    for c1, c2 in itertools.combinations(candidates, 2):
        if c1 >= c2:
            continue
        bucket_masks = {
            "LOW": train_df["VIX"] < c1,
            "MID": (train_df["VIX"] >= c1) & (train_df["VIX"] < c2),
            "HIGH": train_df["VIX"] >= c2,
        }
        per_bucket = {}
        skip = False
        for name, mask in bucket_masks.items():
            g = train_df[mask]
            if g["Date"].nunique() < 15:
                skip = True
                break
            t, sl, _, _ = best_time_sl_for_subset(g, pnl_col)
            per_bucket[name] = (t, sl)
        if skip:
            continue

        routed = route_with_config(train_df, (c1, c2), per_bucket, [], pnl_col)
        if routed.empty:
            continue
        wd_means = routed.groupby("Weekday")["PnL"].mean()
        exclude = [w for w in wd_means.index if wd_means[w] < 0]
        routed_excl = route_with_config(train_df, (c1, c2), per_bucket, exclude, pnl_col)
        if len(routed_excl) < 20:
            continue
        stats = svh.sharpe_stats(routed_excl["PnL"])
        score = stats["annualized_sharpe"] if not np.isnan(stats["annualized_sharpe"]) else -np.inf
        if score > best_score:
            best_score = score
            best_cfg = {"cutoffs": (c1, c2), "per_bucket": per_bucket, "exclude_weekdays": exclude,
                        "train_stats": stats}
    return best_cfg


def train_test_eval(df: pd.DataFrame, ticker: str, label: str, pnl_col: str = "PnL",
                     split_frac: float = 0.7) -> dict:
    dates = sorted(df["Date"].unique())
    cut = dates[int(len(dates) * split_frac)]
    train = df[df["Date"] < cut]
    test = df[df["Date"] >= cut]

    cfg = fit_regime_config(train, pnl_col)
    if cfg is None:
        return {"ticker": ticker, "label": label, "error": "insufficient data to fit regime config",
                "n_train_days": train["Date"].nunique(), "n_test_days": test["Date"].nunique()}

    test_routed = route_with_config(test, cfg["cutoffs"], cfg["per_bucket"], cfg["exclude_weekdays"], pnl_col)
    test_stats = svh.sharpe_stats(test_routed["PnL"]) if len(test_routed) else None

    return {
        "ticker": ticker, "label": label,
        "cutoffs": cfg["cutoffs"], "per_bucket": cfg["per_bucket"],
        "exclude_weekdays": cfg["exclude_weekdays"],
        "n_train_days": train["Date"].nunique(), "n_test_days": test["Date"].nunique(),
        "train_stats": cfg["train_stats"], "test_stats": test_stats,
    }


# ---------------------------------------------------------------------------
# Per-ticker pipeline
# ---------------------------------------------------------------------------

def load_and_prep(ticker: str) -> pd.DataFrame:
    df = pd.read_csv(RAW_DIR / f"straddle_pnl_raw_{ticker}.csv", parse_dates=["Date"])
    edges = svh.make_vix_bins(svh.DEFAULT_VIX_MIN, svh.DEFAULT_VIX_MAX, svh.DEFAULT_VIX_BIN_WIDTH)
    df = svh.assign_vix_bin(df, edges)  # CSV round-trip loses the category dtype -- reapply
    df = recompute_calendar(df, ticker)
    df = recompute_iron_condor(df, ticker)
    return df


def generate_charts(df: pd.DataFrame, ticker: str) -> None:
    for pnl_col, suffix in [("PnL", "total"), ("PnL_CE", "ce"), ("PnL_PE", "pe")]:
        svh.write_interactive_heatmap(df, pnl_col, f"plot_heatmap_{suffix}_{ticker}.html",
                                       title=f"{ticker} STRADDLE HEATMAP ({suffix.upper()})")
        svh.plot_4d_scatter(df, pnl_col=pnl_col).write_html(f"plot_4d_scatter_{suffix}_{ticker}.html")
        svh.plot_vix_grid_surface(df, pnl_col=pnl_col).write_html(f"plot_vix_grid_{suffix}_{ticker}.html")
    svh.write_interactive_heatmap(df, "IronCondor_PnL", f"plot_heatmap_ironcondor_{ticker}.html",
                                   title=f"{ticker} IRON CONDOR HEATMAP")


def run_ticker(ticker: str) -> dict:
    df = load_and_prep(ticker)
    results = {}

    if ticker == "BANKNIFTY":
        pre = df[df["Date"] < BANKNIFTY_CUTOVER]
        post = df[df["Date"] >= BANKNIFTY_CUTOVER]
        results["legacy_weekly_segment"] = {
            "n_days": pre["Date"].nunique(),
            "mean_pnl_all_configs": pre["PnL"].mean(),
            "note": "pre-2024-11-20 weekly-expiry product, discontinued -- descriptive only, not fit",
        }
        chart_df = post
        eval_label = "post-2024-11-20 (monthly-only, current product)"
    else:
        chart_df = df
        eval_label = "full history"

    generate_charts(chart_df, ticker)

    fit_result = train_test_eval(chart_df, ticker, eval_label)
    results["regime_fit"] = fit_result

    if "error" not in fit_result:
        full_routed = route_with_config(chart_df, fit_result["cutoffs"], fit_result["per_bucket"],
                                         fit_result["exclude_weekdays"], "PnL")
        full_routed.to_csv(f"router_daily_pnl_{ticker}.csv", index=False)
        ic_routed = route_with_config(chart_df, fit_result["cutoffs"], fit_result["per_bucket"],
                                       fit_result["exclude_weekdays"], "IronCondor_PnL")
        ic_routed.to_csv(f"router_daily_pnl_ironcondor_{ticker}.csv", index=False)
        results["full_sample_straddle_stats"] = svh.sharpe_stats(full_routed["PnL"])
        results["full_sample_ic_stats"] = svh.sharpe_stats(ic_routed["PnL"])

    chart_df.to_csv(f"straddle_pnl_final_{ticker}.csv", index=False)
    return results


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, pd.Timestamp):
        return o.strftime("%Y-%m-%d")
    return str(o)


if __name__ == "__main__":
    all_results = {}
    for tk in ["BANKNIFTY", "SENSEX"]:
        svh.log.info("Running %s...", tk)
        all_results[tk] = run_ticker(tk)

    Path("multi_index_results.json").write_text(json.dumps(all_results, indent=2, default=_json_default))
    svh.log.info("Wrote multi_index_results.json")
