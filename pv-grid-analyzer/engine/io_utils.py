import pandas as pd

def load_csv_required_cols(file, ts_col: str, val_col: str) -> pd.DataFrame:
    df = pd.read_csv(file)
    if ts_col not in df.columns or val_col not in df.columns:
        raise ValueError(f"CSV must have columns: {ts_col}, {val_col}")
    df = df[[ts_col, val_col]].copy()
    df[ts_col] = pd.to_datetime(df[ts_col])
    df = df.set_index(ts_col).sort_index()
    return df

def to_15min_kwh(df, val_col: str, interval_minutes=15, values_are_energy=True) -> pd.DataFrame:
    """Return energy per interval in kWh on a fixed grid."""
    rule = f"{interval_minutes}T"
    if values_are_energy:
        # Sum energy already recorded per interval windows
        out = df.resample(rule).sum().fillna(0.0)
    else:
        # Interpret as instantaneous power (kW) -> energy = kW * hours
        out = df.resample(rule).mean().fillna(0.0)
        out[val_col] = out[val_col] * (interval_minutes / 60.0)
    out.columns = [val_col]
    return out

def ensure_same_index(a: pd.DataFrame, b: pd.DataFrame, fill_value=0.0):
    idx = a.index.union(b.index).unique().sort_values()
    a = a.reindex(idx).fillna(fill_value)
    b = b.reindex(idx).fillna(fill_value)
    return a, b
