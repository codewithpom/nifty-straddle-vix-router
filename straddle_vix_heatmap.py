"""AlgoTest straddle-mtm sweep x India VIX -> 3D/4D PnL heatmap dataset."""
from __future__ import annotations

import argparse
import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

API_URL = "https://prices.algotest.in/straddle-mtm"
HEADERS = {"accept": "application/json, text/plain, */*", "content-type": "application/json"}

DEFAULT_TIMES = [
    "09:16", "09:45", "10:15", "10:45", "11:15", "11:45",
    "12:15", "12:45", "13:15", "13:45", "14:15", "14:45",
]
DEFAULT_STOP_LOSSES = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]

# Response row = [ticker, date, time_min, sl, val_a, val_b]. val_a/val_b are the
# CE-leg and PE-leg PnL respectively -- best-guess from field position, flip if
# a live call proves it's reversed.
CE_FIELD_INDEX = 4
PE_FIELD_INDEX = 5

DEFAULT_VIX_CSV = r"C:\Users\Mr\Downloads\_INDIAVIX_5y_1d.csv"

DEFAULT_VIX_MIN = 0.0
DEFAULT_VIX_MAX = 30.0
DEFAULT_VIX_BIN_WIDTH = 2.0  # -> 15 bins by default

# ---------------------------------------------------------------------------
# Cyberpunk / JARVIS theme
# ---------------------------------------------------------------------------
CYBER_BG = "#05060a"
CYBER_GRID = "#12233a"
CYBER_CYAN = "#00fff9"
CYBER_MAGENTA = "#ff00c8"
CYBER_YELLOW = "#faff00"
# red (loss) -> near-black (flat) -> cyan (profit), readable on dark bg
CYBER_COLORSCALE = [[0.0, "#ff003c"], [0.5, "#0a0e17"], [1.0, "#00fff9"]]

CYBERPUNK_TEMPLATE = go.layout.Template(layout=go.Layout(
    paper_bgcolor=CYBER_BG, plot_bgcolor=CYBER_BG,
    font=dict(family="Consolas, 'Courier New', monospace", color=CYBER_CYAN, size=13),
    title=dict(font=dict(color=CYBER_MAGENTA, size=22)),
    colorway=[CYBER_CYAN, CYBER_MAGENTA, CYBER_YELLOW],
    scene=dict(
        xaxis=dict(backgroundcolor=CYBER_BG, gridcolor=CYBER_GRID, color=CYBER_CYAN, zerolinecolor=CYBER_GRID),
        yaxis=dict(backgroundcolor=CYBER_BG, gridcolor=CYBER_GRID, color=CYBER_CYAN, zerolinecolor=CYBER_GRID),
        zaxis=dict(backgroundcolor=CYBER_BG, gridcolor=CYBER_GRID, color=CYBER_CYAN, zerolinecolor=CYBER_GRID),
    ),
))


@dataclass
class FetchConfig:
    ticker: str = "NIFTY"
    start_date: str = "2025-07-10"
    end_date: str = "2026-07-10"
    times: list[str] = field(default_factory=lambda: list(DEFAULT_TIMES))
    stop_losses: list[int] = field(default_factory=lambda: list(DEFAULT_STOP_LOSSES))
    mock: bool = True
    timeout: int = 15
    max_retries: int = 3


# --------------------------------------------------------------------------
# Payload builders
# --------------------------------------------------------------------------

def build_time_payload(ticker: str, time_: str, start_date: str, end_date: str) -> dict:
    return {"ticker": ticker, "time": str(time_), "start_date": start_date, "end_date": end_date}


def build_sl_payload(ticker: str, sl: int, start_date: str, end_date: str) -> dict:
    """Alternate payload shape (date x time grid for a fixed SL). Not used by
    the default sweep -- kept for completeness."""
    return {"ticker": ticker, "stoploss": str(sl), "start_date": start_date, "end_date": end_date}


# API rejects (422) any single request spanning more than ~60 days -- verified empirically.
MAX_LIVE_SPAN_DAYS = 60


def split_date_range(start_date: str, end_date: str, max_days: int = MAX_LIVE_SPAN_DAYS) -> list[tuple[str, str]]:
    start = pd.Timestamp(start_date)
    end = pd.Timestamp(end_date)
    chunks = []
    cur = start
    while cur <= end:
        chunk_end = min(cur + pd.Timedelta(days=max_days - 1), end)
        chunks.append((cur.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")))
        cur = chunk_end + pd.Timedelta(days=1)
    return chunks


# --------------------------------------------------------------------------
# HTTP + parsing
# --------------------------------------------------------------------------

def post_with_retry(payload: dict, timeout: int, max_retries: int) -> dict:
    last_err: Optional[Exception] = None
    for attempt in range(max_retries):
        try:
            resp = requests.post(API_URL, json=payload, headers=HEADERS, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                requests.exceptions.HTTPError, ValueError) as exc:
            last_err = exc
            sleep_s = (2 ** attempt) + random.uniform(0, 1)
            log.warning("POST failed (attempt %d/%d) payload=%s err=%s -- retrying in %.1fs",
                        attempt + 1, max_retries, payload, exc, sleep_s)
            time.sleep(sleep_s)
    raise RuntimeError(f"Failed to fetch {payload} after {max_retries} attempts: {last_err}")


def minutes_to_hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def parse_response(raw: dict) -> pd.DataFrame:
    if not isinstance(raw, dict) or "data" not in raw:
        raise ValueError(f"Unrecognized API response shape: keys={list(raw)[:5] if isinstance(raw, dict) else type(raw)}")

    rows = raw["data"]
    records = []
    for row in rows:
        try:
            _ticker, date_str, time_min, sl, val_a, val_b = row
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Unrecognized row shape in API response: {row!r}") from exc
        records.append({
            "Date": date_str,
            "Time": minutes_to_hhmm(int(time_min)),
            "SL": int(sl),
            "PnL_CE": float(row[CE_FIELD_INDEX]),
            "PnL_PE": float(row[PE_FIELD_INDEX]),
        })

    df = pd.DataFrame.from_records(records, columns=["Date", "Time", "SL", "PnL_CE", "PnL_PE"])
    df["PnL"] = df["PnL_CE"] + df["PnL_PE"]
    return df


# --------------------------------------------------------------------------
# Mock data (offline, instant-run)
# --------------------------------------------------------------------------

def generate_mock_response(time_str: str, cfg: FetchConfig) -> dict:
    dates = pd.bdate_range(cfg.start_date, cfg.end_date)
    hh, mm = time_str.split(":")
    time_min = int(hh) * 60 + int(mm)
    rng = np.random.default_rng(abs(hash(time_str)) % (2**32))

    data = []
    for d in dates:
        date_str = d.strftime("%Y-%m-%d")
        for sl in cfg.stop_losses:
            base = -sl * rng.uniform(30, 90) + rng.normal(0, 400)
            pnl_ce = base * rng.uniform(0.4, 0.6)
            pnl_pe = base - pnl_ce
            data.append([cfg.ticker, date_str, time_min, sl, round(pnl_ce, 2), round(pnl_pe, 2)])
    return {"data": data}


def fetch_one_time(time_str: str, cfg: FetchConfig) -> pd.DataFrame:
    if cfg.mock:
        return parse_response(generate_mock_response(time_str, cfg))

    frames = []
    for chunk_start, chunk_end in split_date_range(cfg.start_date, cfg.end_date):
        payload = build_time_payload(cfg.ticker, time_str, chunk_start, chunk_end)
        raw = post_with_retry(payload, cfg.timeout, cfg.max_retries)
        frames.append(parse_response(raw))
    return pd.concat(frames, ignore_index=True)


# --------------------------------------------------------------------------
# Parallel orchestration
# --------------------------------------------------------------------------

def fetch_all(cfg: FetchConfig) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(cfg.times)))) as ex:
        futures = {ex.submit(fetch_one_time, t, cfg): t for t in cfg.times}
        for fut in as_completed(futures):
            t = futures[fut]
            try:
                frames.append(fut.result())
            except Exception as exc:
                log.error("time=%s fetch failed, skipping: %s", t, exc)

    if not frames:
        return pd.DataFrame(columns=["Date", "Time", "SL", "PnL_CE", "PnL_PE", "PnL"])
    return pd.concat(frames, ignore_index=True)


# --------------------------------------------------------------------------
# VIX join
# --------------------------------------------------------------------------

def load_vix_lookup(csv_path: str | Path, mock_df: Optional[pd.DataFrame] = None) -> pd.Series:
    df = mock_df if mock_df is not None else pd.read_csv(csv_path)
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.dropna(subset=["open", "high", "low", "close"])
    df = df.sort_values("date")
    df["prior_vix"] = df["close"].shift(1)
    df = df.dropna(subset=["prior_vix"])
    return df.set_index("date")["prior_vix"]


def make_vix_bins(vix_min: float, vix_max: float, bin_width: float) -> np.ndarray:
    return np.arange(vix_min, vix_max + bin_width, bin_width)


def assign_vix_bin(df: pd.DataFrame, edges: np.ndarray) -> pd.DataFrame:
    labels = [f"{edges[i]:.0f}-{edges[i + 1]:.0f}" for i in range(len(edges) - 1)]
    df["VIX_Bin"] = pd.cut(df["VIX"], bins=edges, labels=labels, include_lowest=True)
    return df


EXPIRY_WEEKDAY_SCHEDULE = [
    # (effective_from, expiry_weekday) -- 0=Mon..6=Sun. Ordered; each rule applies until
    # the next rule's start date. Sourced from real NIFTY weekly-expiry history:
    #   pre-2019: monthly, last Thursday (not modeled here -- dataset starts 2023-12-15)
    #   2019 - Sep 2023: weekly, Thursday
    #   Sep 2023 - Apr 2025: NSE staggered weekly expiries across the week (Bank Nifty->Wed);
    #     NIFTY itself stayed on Thursday through this window
    #   Apr 2025 - Sep 2025: NSE temporarily moved index expiries to Monday
    #   Sep 2025 onward: SEBI-mandated standardization -- NSE index expiries moved to Tuesday
    (pd.Timestamp("2000-01-01"), 3),  # Thursday
    (pd.Timestamp("2025-04-01"), 0),  # Monday
    (pd.Timestamp("2025-09-01"), 1),  # Tuesday
]


def expiry_weekday_for_date(d: pd.Timestamp) -> int:
    wd = EXPIRY_WEEKDAY_SCHEDULE[0][1]
    for eff_date, weekday in EXPIRY_WEEKDAY_SCHEDULE:
        if d >= eff_date:
            wd = weekday
        else:
            break
    return wd


def add_calendar_features(df: pd.DataFrame) -> pd.DataFrame:
    """Weekday + days-to-expiry, using the real date-conditional NIFTY weekly-expiry
    calendar (see EXPIRY_WEEKDAY_SCHEDULE) instead of a flat Thursday assumption."""
    df = df.copy()
    df["Weekday"] = df["Date"].dt.day_name()
    expiry_wd = df["Date"].apply(expiry_weekday_for_date)
    df["DTE"] = (expiry_wd - df["Date"].dt.weekday) % 7
    return df


def simulate_iron_condor(df: pd.DataFrame, cap_multiplier: float = 3.0,
                          hedge_cost_frac: float = 0.05, lot_size: int = 75) -> pd.DataFrame:
    """Approximate an iron condor (short straddle + far-OTM long wings) from the short
    straddle's realized PnL. We don't have actual wing strike premiums (no option-chain
    data), so this is a modeled approximation, not an exact reprice:
      - loss is capped at cap_multiplier x (SL x lot_size) -- the wings stop the bleed
        beyond that point, same idea as the SL but as a hard structural floor
      - hedge_cost_frac is subtracted from every trade's PnL -- the wings cost premium,
        so every trade (win or lose) gives up a slice of credit to buy them
    Flag this to the user as an approximation; a real IC price needs live strike premiums.
    """
    df = df.copy()
    cap = cap_multiplier * df["SL"] * lot_size
    hedge_cost = hedge_cost_frac * df["SL"] * lot_size
    df["IronCondor_PnL"] = np.maximum(df["PnL"], -cap) - hedge_cost
    return df


def join_vix(pnl_df: pd.DataFrame, vix_lookup: pd.Series, vix_edges: np.ndarray) -> pd.DataFrame:
    df = pnl_df.copy()
    df["Date"] = pd.to_datetime(df["Date"])
    df["VIX"] = df["Date"].map(vix_lookup)

    n_before = len(df)
    df = df.dropna(subset=["VIX"])
    dropped = n_before - len(df)
    if n_before:
        log.warning("Dropped %d/%d rows (%.1f%%) missing VIX join", dropped, n_before,
                    100 * dropped / n_before)

    df["Vol_Adjusted_SL"] = df["SL"] / df["VIX"]
    df = assign_vix_bin(df, vix_edges)
    df = add_calendar_features(df)
    df = simulate_iron_condor(df)
    return df


# --------------------------------------------------------------------------
# Visualization
# --------------------------------------------------------------------------

def plot_4d_scatter(df: pd.DataFrame, pnl_col: str = "PnL") -> go.Figure:
    pnl_cols = ["PnL", "PnL_CE", "PnL_PE"]
    y_axis_options = ["SL", "Vol_Adjusted_SL"]

    fig = go.Figure(go.Scatter3d(
        x=df["Time"], y=df["SL"], z=df["VIX"],
        mode="markers",
        marker=dict(
            size=4,
            color=df[pnl_col],
            colorscale=CYBER_COLORSCALE,
            colorbar=dict(title=pnl_col, tickfont=dict(color=CYBER_CYAN)),
            line=dict(width=0),
        ),
        text=[f"Date={d.date()}" for d in df["Date"]],
    ))

    color_buttons = [
        dict(
            label=f"COLOR: {col}",
            method="restyle",
            args=[{"marker.color": [df[col]], "marker.colorbar.title": col}],
        )
        for col in pnl_cols
    ]
    axis_buttons = [
        dict(
            label=f"Y-AXIS: {axis}",
            method="update",
            args=[{"y": [df[axis]]}, {"scene.yaxis.title": axis}],
        )
        for axis in y_axis_options
    ]
    fig.update_layout(
        template=CYBERPUNK_TEMPLATE,
        title=dict(text=f"◈ STRADDLE COMMAND GRID — 4D SCAN (color={pnl_col}) ◈"),
        scene=dict(xaxis_title="Time", yaxis_title="SL", zaxis_title="VIX"),
        updatemenus=[
            dict(buttons=color_buttons, direction="right", x=0.1, y=1.12,
                 bgcolor=CYBER_BG, bordercolor=CYBER_CYAN, font=dict(color=CYBER_CYAN)),
            dict(buttons=axis_buttons, direction="right", x=0.6, y=1.12,
                 bgcolor=CYBER_BG, bordercolor=CYBER_MAGENTA, font=dict(color=CYBER_MAGENTA)),
        ],
    )
    return fig


def _interpolate_pivots(p_a: pd.DataFrame, p_b: pd.DataFrame, n_steps: int) -> list[np.ndarray]:
    """Linearly interpolate between two aligned (SL x Time) pivot grids for smooth
    in-between animation frames, instead of hard-cutting from one VIX bin to the next."""
    idx = p_a.index.union(p_b.index)
    cols = p_a.columns.union(p_b.columns)
    a = p_a.reindex(index=idx, columns=cols)
    b = p_b.reindex(index=idx, columns=cols)
    a_filled = a.fillna(b).ffill().bfill()
    b_filled = b.fillna(a).ffill().bfill()
    return [
        (a_filled.values * (1 - t) + b_filled.values * t)
        for t in np.linspace(0, 1, n_steps + 2)[1:-1]
    ], idx, cols


def plot_vix_grid_surface(df: pd.DataFrame, pnl_col: str = "PnL", min_cells: int = 4,
                           smooth_steps: int = 6) -> go.Figure:
    bins = [b for b in df["VIX_Bin"].cat.categories if (df["VIX_Bin"] == b).any()]

    pivots: list[tuple[str, pd.DataFrame]] = []
    for b in bins:
        g = df[df["VIX_Bin"] == b]
        pivot = g.pivot_table(index="SL", columns="Time", values=pnl_col, aggfunc="mean")
        if pivot.shape[0] < 2 or pivot.shape[1] < 2 or pivot.notna().sum().sum() < min_cells:
            log.info("Skipping VIX bin %s: insufficient grid coverage", b)
            continue
        pivots.append((str(b), pivot))

    if not pivots:
        log.warning("No VIX bins had sufficient grid coverage for surface plot")
        fig = go.Figure(go.Surface(z=[[0]], colorscale=CYBER_COLORSCALE))
        fig.update_layout(template=CYBERPUNK_TEMPLATE, title=dict(text="◈ VIX GRID SCAN — no data ◈"))
        return fig

    frames = []
    slider_steps = []
    for i, (label, pivot) in enumerate(pivots):
        frame_name = f"{label}"
        frames.append(go.Frame(
            name=frame_name,
            data=[go.Surface(z=pivot.values, x=pivot.columns, y=pivot.index, colorscale=CYBER_COLORSCALE)],
        ))
        slider_steps.append(dict(
            method="animate", label=label,
            args=[[frame_name], dict(mode="immediate", frame=dict(duration=250, redraw=True),
                                      transition=dict(duration=200, easing="cubic-in-out"))],
        ))

        if i < len(pivots) - 1:
            interp_vals, idx, cols = _interpolate_pivots(pivot, pivots[i + 1][1], smooth_steps)
            for j, z in enumerate(interp_vals):
                sub_name = f"{label}~{j}"
                frames.append(go.Frame(
                    name=sub_name,
                    data=[go.Surface(z=z, x=cols, y=idx, colorscale=CYBER_COLORSCALE)],
                ))

    first_pivot = pivots[0][1]
    fig = go.Figure(
        data=[go.Surface(z=first_pivot.values, x=first_pivot.columns, y=first_pivot.index,
                          colorscale=CYBER_COLORSCALE)],
        frames=frames,
    )
    fig.update_layout(
        template=CYBERPUNK_TEMPLATE,
        title=dict(text=f"◈ VIX GRID SCAN 0-30 ({pnl_col}) ◈"),
        scene=dict(xaxis_title="Time", yaxis_title="SL", zaxis_title=pnl_col),
        updatemenus=[dict(
            type="buttons", direction="left", x=0.05, y=1.12,
            bgcolor=CYBER_BG, bordercolor=CYBER_CYAN, font=dict(color=CYBER_CYAN),
            buttons=[
                dict(label="PLAY", method="animate",
                     args=[None, dict(frame=dict(duration=80, redraw=True),
                                       transition=dict(duration=80, easing="linear"), fromcurrent=True)]),
                dict(label="PAUSE", method="animate",
                     args=[[None], dict(mode="immediate", frame=dict(duration=0, redraw=False))]),
            ],
        )],
        sliders=[dict(
            active=0, x=0.1, y=-0.02, len=0.85,
            currentvalue=dict(prefix="VIX BIN: ", font=dict(color=CYBER_MAGENTA)),
            bgcolor=CYBER_BG, bordercolor=CYBER_CYAN, font=dict(color=CYBER_CYAN),
            steps=slider_steps,
        )],
    )
    return fig


def write_interactive_heatmap(df: pd.DataFrame, pnl_col: str, output_path: str | Path,
                               title: str) -> None:
    """A real 2D Time x SL heatmap (mean pnl_col, all history/VIX pooled) with a click
    handler: clicking a cell plots that (Time, SL) config's cumulative equity curve
    (chronological, actual daily PnL) below the heatmap. Plotly's fig.write_html() can't
    wire JS click events on its own, so this hand-assembles the page: heatmap div + empty
    equity div + a small script using Plotly's plotly_click event."""
    import json

    pivot = df.pivot_table(index="SL", columns="Time", values=pnl_col, aggfunc="mean")
    fig = go.Figure(go.Heatmap(
        z=pivot.values, x=list(pivot.columns), y=[str(v) for v in pivot.index],
        colorscale=CYBER_COLORSCALE, colorbar=dict(title=pnl_col, tickfont=dict(color=CYBER_CYAN)),
    ))
    fig.update_layout(
        template=CYBERPUNK_TEMPLATE,
        title=dict(text=f"◈ {title} ◈ (click a cell for its equity curve)"),
        xaxis_title="Time", yaxis_title="SL",
        height=520,
    )
    heatmap_div = fig.to_html(include_plotlyjs=True, full_html=False, div_id="heatmapDiv")

    equity: dict[str, list[dict]] = {}
    for (t, sl), g in df.groupby(["Time", "SL"]):
        g = g.sort_values("Date")
        cum = g[pnl_col].cumsum()
        key = f"{t}|{sl}"
        equity[key] = [{"d": d.strftime("%Y-%m-%d"), "c": round(float(c), 1)}
                        for d, c in zip(g["Date"], cum)]

    html = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>{title}</title>
<style>
  body {{ margin:0; background:{CYBER_BG}; color:{CYBER_CYAN}; font-family:Consolas,'Courier New',monospace; }}
  #equityDiv {{ height:380px; border-top:1px solid {CYBER_GRID}; }}
  #hint {{ padding:6px 20px; font-size:11px; color:{CYBER_YELLOW}; opacity:.8; }}
</style></head>
<body>
{heatmap_div}
<div id="hint">Click any heatmap cell to render its cumulative equity curve below.</div>
<div id="equityDiv"></div>
<script>
const equity = {json.dumps(equity)};
const gd = document.getElementById('heatmapDiv');
gd.on('plotly_click', function(data) {{
  const pt = data.points[0];
  const key = pt.x + '|' + pt.y;
  const series = equity[key];
  if (!series) return;
  const trace = {{
    x: series.map(p => p.d), y: series.map(p => p.c),
    mode: 'lines', line: {{ color: '{CYBER_MAGENTA}', width: 2 }},
    fill: 'tozeroy', fillcolor: 'rgba(255,0,200,0.08)',
  }};
  Plotly.newPlot('equityDiv', [trace], {{
    paper_bgcolor: '{CYBER_BG}', plot_bgcolor: '{CYBER_BG}',
    font: {{ color: '{CYBER_CYAN}' }},
    title: 'EQUITY CURVE — Time=' + pt.x + ' SL=' + pt.y,
    xaxis: {{ gridcolor: '{CYBER_GRID}' }}, yaxis: {{ gridcolor: '{CYBER_GRID}', title: 'Cumulative PnL' }},
  }}, {{ responsive: true }});
}});
</script>
</body></html>"""
    Path(output_path).write_text(html, encoding="utf-8")


# ---------------------------------------------------------------------------
# VIX regime router (picks best-known Time/SL per VIX band, backtested)
# ---------------------------------------------------------------------------

# Re-fit on the full multi-year (2024-2026) VIX-matched sample with the worst weekday
# (Wednesday, empirically near-zero/negative edge) excluded -- see EXCLUDE_WEEKDAYS.
REGIME_CONFIG = {
    "LOW": {"vix_max": 12, "time": "10:45", "sl": 20},
    "MID": {"vix_max": 16, "time": "11:45", "sl": 60},
    "HIGH": {"vix_max": float("inf"), "time": "12:45", "sl": 60},
}
EXCLUDE_WEEKDAYS = ["Wednesday"]


def classify_regime(vix: float) -> str:
    for name, cfg in REGIME_CONFIG.items():
        if vix < cfg["vix_max"]:
            return name
    return "HIGH"


def route_by_regime(df: pd.DataFrame, exclude_weekdays: Optional[list[str]] = EXCLUDE_WEEKDAYS,
                     pnl_col: str = "PnL") -> pd.DataFrame:
    """Simulate switching Time/SL daily based on that day's VIX regime. Returns
    one row per day: the PnL actually realized by the router's chosen config."""
    d = df if not exclude_weekdays else df[~df["Weekday"].isin(exclude_weekdays)]
    rows = []
    for date, day in d.groupby("Date"):
        regime = classify_regime(day["VIX"].iloc[0])
        cfg = REGIME_CONFIG[regime]
        match = day[(day["Time"] == cfg["time"]) & (day["SL"] == cfg["sl"])]
        if len(match):
            r = match.iloc[0]
            rows.append({"Date": date, "Regime": regime, "Time": cfg["time"], "SL": cfg["sl"],
                         "VIX": r["VIX"], "PnL": r[pnl_col]})
    return pd.DataFrame(rows)


def sharpe_stats(daily_pnl: pd.Series, periods_per_year: int = 252) -> dict:
    mean, std = daily_pnl.mean(), daily_pnl.std()
    downside = daily_pnl[daily_pnl < 0].std()
    daily_sharpe = mean / std if std else float("nan")
    daily_sortino = mean / downside if downside else float("nan")
    return {
        "n": len(daily_pnl), "mean": mean, "std": std, "win_rate": (daily_pnl > 0).mean(),
        "daily_sharpe": daily_sharpe, "annualized_sharpe": daily_sharpe * np.sqrt(periods_per_year),
        "daily_sortino": daily_sortino, "annualized_sortino": daily_sortino * np.sqrt(periods_per_year),
    }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AlgoTest straddle-mtm x VIX heatmap dataset builder")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mock", dest="mock", action="store_true", help="Use synthetic offline data (default)")
    mode.add_argument("--live", dest="mock", action="store_false", help="Hit the real AlgoTest endpoint")
    parser.set_defaults(mock=True)

    parser.add_argument("--vix-csv", default=DEFAULT_VIX_CSV)
    parser.add_argument("--ticker", default="NIFTY")
    parser.add_argument("--start-date", default="2025-07-10")
    parser.add_argument("--end-date", default="2026-07-10")
    parser.add_argument("--times", nargs="+", default=DEFAULT_TIMES)
    parser.add_argument("--stop-losses", nargs="+", type=int, default=DEFAULT_STOP_LOSSES)
    parser.add_argument("--pnl-field", choices=["total", "ce", "pe"], default="total")
    parser.add_argument("--output", default="straddle_pnl_long.csv")
    parser.add_argument("--show-plots", action="store_true")
    parser.add_argument("--vix-min", type=float, default=DEFAULT_VIX_MIN)
    parser.add_argument("--vix-max", type=float, default=DEFAULT_VIX_MAX)
    parser.add_argument("--vix-bin-width", type=float, default=DEFAULT_VIX_BIN_WIDTH)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    pnl_col = {"total": "PnL", "ce": "PnL_CE", "pe": "PnL_PE"}[args.pnl_field]

    cfg = FetchConfig(
        ticker=args.ticker,
        start_date=args.start_date,
        end_date=args.end_date,
        times=args.times,
        stop_losses=args.stop_losses,
        mock=args.mock,
    )

    log.info("Fetching data (%s mode) for %d time slots x %d stop-losses...",
              "MOCK" if cfg.mock else "LIVE", len(cfg.times), len(cfg.stop_losses))
    pnl_df = fetch_all(cfg)
    log.info("Fetched %d raw (date,time,sl) rows", len(pnl_df))

    vix_lookup = load_vix_lookup(args.vix_csv)
    vix_edges = make_vix_bins(args.vix_min, args.vix_max, args.vix_bin_width)
    final_df = join_vix(pnl_df, vix_lookup, vix_edges)
    log.info("Final dataset: %d rows after VIX join", len(final_df))

    final_df.to_csv(args.output, index=False)
    log.info("Wrote %s", args.output)

    if args.show_plots:
        plot_4d_scatter(final_df, pnl_col=pnl_col).show()
        plot_vix_grid_surface(final_df, pnl_col=pnl_col).show()


if __name__ == "__main__":
    main()
