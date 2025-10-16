#!/usr/bin/env python3
import argparse, math, os, random
import numpy as np
import pandas as pd

# ---------- Utilities ----------

def ensure_outdir(path: str):
    os.makedirs(path, exist_ok=True)
    return path

def fmt_date(ts) -> str:
    # Portable month/day/year without %-codes (works on Windows/macOS/Linux)
    return f"{ts.month}/{ts.day}/{ts.year}"

def fmt_time(ts) -> str:
    # HH:MM:SS 24h
    return f"{ts.hour:02d}:{ts.minute:02d}:{ts.second:02d}"

def with_decimal_comma(x):
    if isinstance(x, (float, int)):
        s = f"{x}"
        return s.replace(".", ",")
    return x

def rand_names(n: int) -> list[str]:
    prefixes = ["Apt", "Villa", "Blk", "Unit", "Flat", "Suite"]
    suffixes = ["A", "B", "C", "North", "South", "East", "West"]
    out = set()
    while len(out) < n:
        p = random.choice(prefixes)
        num = random.randint(1, 60)
        suf = random.choice(suffixes) if random.random() < 0.35 else ""
        name = f"{p}{num}" + (f"-{suf}" if suf else "")
        out.add(name)
    return list(out)

def write_table(df: pd.DataFrame, path: str, fmt: str):
    if fmt == "csv":
        # Write UTF-8 with BOM to avoid header/encoding issues and keep commas/quotes intact
        df.to_csv(path, index=False, encoding="utf-8-sig")
    elif fmt == "xlsx":
        df.to_excel(path, index=False)
    else:
        raise ValueError("format must be csv or xlsx")

# ---------- Profiles (kW instantaneous) ----------

def pv_kw(ts: pd.Timestamp) -> float:
    hour = ts.hour + ts.minute/60.0
    # Bell around 13:00; zero at night
    if hour < 6.0 or hour > 20.5:
        return 0.0
    bell = math.exp(-((hour - 13)/2.8)**2) * 16.0
    month_scale = {1:0.25,2:0.35,3:0.55,4:0.75,5:0.95,6:1.0,7:1.0,8:0.9,9:0.7,10:0.5,11:0.35,12:0.25}[ts.month]
    return max(bell * month_scale, 0.0)

def consumer_kw(ts: pd.Timestamp, scale_kw: float) -> float:
    hour = ts.hour + ts.minute/60.0
    morning = math.exp(-((hour - 8)/2.5)**2) * (0.25 * scale_kw)
    evening = math.exp(-((hour - 20)/3.0)**2) * (0.35 * scale_kw)
    base = 0.08 * scale_kw
    return max(base + morning + evening, 0.02 * scale_kw)

# ---------- Builders (German layout) ----------

def build_german_table(idx: pd.DatetimeIndex, values_kw: np.ndarray, missing_prob: float, decimal_comma: bool) -> pd.DataFrame:
    # Column 1: Datum -> "M/D/YYYY" (string)
    # Column 2: Zeit  -> "HH:MM:SS" (string)
    # Column 3: Wirkleistung, [kW] -> numeric (kW)
    # Column 4: kW -> literal "kW"
    datum = [fmt_date(ts) for ts in idx]
    zeit  = [fmt_time(ts) for ts in idx]
    vals  = values_kw.astype(float).round(3)

    # Optional '---' gaps in the numeric column (kept as strings)
    if missing_prob > 0:
        mask = np.random.random(len(vals)) < missing_prob
        vals = vals.astype(object)
        for i, m in enumerate(mask):
            if m:
                vals[i] = "---"

    # Optional decimal comma
    if decimal_comma:
        # Only change numeric strings; leave '---' untouched
        vals = [with_decimal_comma(v) if not isinstance(v, str) else v for v in vals]

    df = pd.DataFrame({
        "Datum": datum,
        "Zeit": zeit,
        "Wirkleistung, [kW]": vals,   # exact header with comma
        "kW": ["kW"] * len(idx)
    })
    return df

# ---------- Main generation ----------

def parse_args():
    p = argparse.ArgumentParser(description="Generate PV and multi-consumer datasets (German 4-column layout).")
    p.add_argument("--start", type=str, default="2024-01-01 00:00:00")
    p.add_argument("--end",   type=str, default="2024-01-07 23:59:59")
    p.add_argument("--freq",  type=str, default="15T", help="Pandas frequency, default 15T")
    p.add_argument("--format", choices=["csv","xlsx"], default="csv")
    p.add_argument("--outdir", type=str, default="data")
    p.add_argument("--consumers", type=int, default=3)
    p.add_argument("--names", nargs="*", help="Explicit consumer names. If omitted, random names are used.")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--pv-noise", type=float, default=0.25)
    p.add_argument("--load-noise", type=float, default=0.20)
    p.add_argument("--missing-prob", type=float, default=0.0, help="Probability to write '---' in numeric column")
    p.add_argument("--decimal-comma", action="store_true")
    p.add_argument("--scale-min", type=float, default=30.0)
    p.add_argument("--scale-max", type=float, default=80.0)
    return p.parse_args()

def main():
    args = parse_args()
    np.random.seed(args.seed)
    random.seed(args.seed)

    ensure_outdir(args.outdir)
    idx = pd.date_range(start=args.start, end=args.end, freq=args.freq, inclusive="both")

    # PV series (kW)
    pv_vals = np.array([max(0.0, np.random.normal(pv_kw(ts), args.pv_noise)) for ts in idx])
    pv_df = build_german_table(idx, pv_vals, args.missing_prob, args.decimal_comma)
    pv_path = os.path.join(args.outdir, f"PV.{args.format}")
    write_table(pv_df, pv_path, args.format)

    # Consumers
    names = args.names if args.names else rand_names(args.consumers)
    for name in names:
        scale = np.random.uniform(args.scale_min, args.scale_max)
        cons_vals = np.array([max(0.0, np.random.normal(consumer_kw(ts, scale), args.load_noise)) for ts in idx])
        cons_df = build_german_table(idx, cons_vals, args.missing_prob, args.decimal_comma)
        cpath = os.path.join(args.outdir, f"Consumer_{name}.{args.format}")
        write_table(cons_df, cpath, args.format)

    print(f"[OK] Wrote PV -> {pv_path}")
    for name in names:
        print(f"[OK] Wrote Consumer -> {os.path.join(args.outdir, f'Consumer_{name}.{args.format}')}")

if __name__ == "__main__":
    main()
