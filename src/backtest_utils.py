"""Shared helpers for the copy-trading backtests (steps 11 to 12)."""

import numpy as np
import pandas as pd

STAKE = 100  # dollars per position


def open_positions(signals, price_col="follow_price"):
    """One position per market (first signal), held to resolution, fees ignored."""
    f = signals.sort_values("ts").drop_duplicates("market_id", keep="first").copy()
    f["entry_price"] = f[price_col]
    f["pnl"] = np.where(f["bet_won"], STAKE * (1 / f["entry_price"] - 1), -STAKE)
    return f


def summary(f):
    """Performance of a set of positions."""
    if len(f) == 0:
        return {"n_positions": 0}
    out = {"n_positions": len(f)}
    if "event_id" in f:
        out["n_events"] = f["event_id"].nunique()
    if "age_days" in f:
        out["median_age_days"] = round(f["age_days"].median(), 1)
    out.update({"win_rate": round(f["bet_won"].mean(), 3),
                "avg_price": round(f["entry_price"].mean(), 3),
                "excess": round((f["bet_won"] - f["entry_price"]).mean(), 4),
                "total_pnl": round(f["pnl"].sum()),
                "return_pct": round(100 * f["pnl"].sum() / (STAKE * len(f)), 1)})
    return out


def event_bootstrap(f, col, n_boot=5000, seed=42):
    """Mean of `col` per position, resampling events (positions on one event are not independent)."""
    rng = np.random.default_rng(seed)
    per_event = f.groupby("event_id")[col].agg(["sum", "count"]).to_numpy()
    draws = per_event[rng.integers(0, len(per_event), size=(n_boot, len(per_event)))].sum(axis=1)
    means = draws[:, 0] / draws[:, 1]
    return {"mean": f[col].mean(), "ci_low": np.percentile(means, 2.5),
            "ci_high": np.percentile(means, 97.5), "p_value": np.mean(means <= 0),
            "n_events": len(per_event)}


def table(rows):
    return pd.DataFrame(rows).to_string(index=False)
