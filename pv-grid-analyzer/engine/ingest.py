import io
import re
import pandas as pd

# ---------- Header normalization / mapping ----------

def _norm(s: str) -> str:
    """
    Normalize header: strip BOM/zero-width/nbsp/CR, lowercase, collapse spaces,
    remove punctuation, unify 'kw' tokens, convert spaces->underscores.
    """
    import re
    if s is None:
        return ""
    s = str(s)

    # Strip BOM/zero-width/nbsp and carriage returns
    s = (s.replace("\ufeff", "")
           .replace("\u200b", "")
           .replace("\u200c", "")
           .replace("\u200d", "")
           .replace("\xa0", "")
           .replace("\r", ""))

    s = s.strip().lower()
    s = s.replace("\n", " ").replace("\t", " ")
    s = re.sub(r"\s+", " ", s)

    # unify unit tokens
    s = s.replace("[kw]", "kw").replace("(kw)", "kw")

    # drop punctuation except underscores and spaces
    s = re.sub(r"[^\w\s]", "", s)

    # collapse to underscores
    s = s.replace(" ", "_")
    return s


# Accept multiple synonyms (German + English)
DATE_COLS = {"datum", "date", "tag", "datum_zeit_datum"}
TIME_COLS = {"zeit", "time", "uhrzeit", "datum_zeit_zeit"}
TS_COLS   = {"timestamp", "zeitstempel", "datetime", "datum_zeit"}  # if already combined

# Value synonyms -> prefer "power_kw"
VALUE_COLS_KW = {
    "wirkleistung_kw", "wirkleistung", "leistung_kw", "power_kw", "power", "kw",
    "wirkleistung__kw", "wirkleistung_kw_kw"
}
# If the dataset already provides energy per step kWh
VALUE_COLS_KWH = {
    "energy_kwh", "verbrauch_kwh", "erzeugung_kwh", "verbrauch", "erzeugung"
}

def _detect_columns(df: pd.DataFrame):
    cols = {_norm(c): c for c in df.columns}

    ts = next((cols[c] for c in cols if c in TS_COLS), None)
    date = next((cols[c] for c in cols if c in DATE_COLS), None)
    time = next((cols[c] for c in cols if c in TIME_COLS), None)

    val_src = None
    val_is_kw = None
    for keyset, is_kw in [(VALUE_COLS_KW, True), (VALUE_COLS_KWH, False)]:
        for k in cols:
            if k in keyset:
                val_src = cols[k]
                val_is_kw = is_kw
                break
        if val_src:
            break

    # ---- Fallback: positional mapping for German 4-column CSV ----
    if (ts is None) and (date is None or time is None):
        if df.shape[1] >= 3:
            # index-based columns
            c0 = df.columns[0]  # Datum
            c1 = df.columns[1]  # Zeit
            c2 = df.columns[2]  # Wirkleistung, [kW]
            date = c0
            time = c1
            if val_src is None:
                val_src = c2
                val_is_kw = True

    return ts, date, time, val_src, bool(val_is_kw)

# ---------- Number parsing / cleaning ----------

def _parse_number_series(s: pd.Series) -> pd.Series:
    """
    Convert '---' to NaN, strip units like 'kW', handle decimal comma "5,76",
    handle German thousands '1.234,56' -> '1234.56', and generic strings.
    """
    s = s.astype("string").str.strip()

    # set explicit missing markers to NaN
    s = s.replace({"---": None, "--": None, "-": None, "": None})

    def fix_token(x: str):
        if x is None:
            return None
        x = x.strip()
        # remove typical trailing unit tokens
        x = re.sub(r"\s*kwh?\s*$", "", x)
        x = re.sub(r"\s*kw\s*$", "", x)

        # German format: "1.234,56" -> "1234.56"
        if "," in x and "." in x:
            x = x.replace(".", "").replace(",", ".")
        # Decimal comma: "5,76" -> "5.76"
        elif "," in x and "." not in x:
            x = x.replace(",", ".")
        # else keep as is

        # remove any remaining spaces
        x = x.replace(" ", "")
        return x

    s = s.map(fix_token)
    return pd.to_numeric(s, errors="coerce")

# ---------- Readers (CSV/XLSX) ----------

def _read_csv_any(file, header_row=None) -> pd.DataFrame:
    """
    Robust CSV reader supporting multiple delimiters and encodings.
    Tries ',', ';', '\\t', '|' with 'utf-8-sig', 'utf-8', 'latin1',
    then falls back to the python sniffer.
    """
    import csv

    def _attempt(**kwargs):
        file.seek(0)
        df = pd.read_csv(file, **kwargs)
        # Normalize header whitespace (e.g., 'kW ' -> 'kW')
        df.rename(columns=lambda c: str(c).strip(), inplace=True)
        return df

    candidate_encodings = ("utf-8-sig", "utf-8", "latin1")
    candidate_seps = (",", ";", "\t", "|")

    # 1) Try explicit encodings + delimiters (most reliable)
    for enc in candidate_encodings:
        for sep in candidate_seps:
            try:
                return _attempt(
                    sep=sep,
                    quotechar='"',
                    engine="python",
                    encoding=enc,
                    header=header_row,
                    skipinitialspace=True,
                )
            except Exception:
                pass

    # 2) Try the csv.Sniffer with python engine
    try:
        file.seek(0)
        sample = file.read(4096)
        file.seek(0)
        sniffer = csv.Sniffer()
        dialect = sniffer.sniff(sample, delimiters=";,|\t")
        return _attempt(
            sep=dialect.delimiter,
            quotechar=dialect.quotechar or '"',
            engine="python",
            encoding="utf-8-sig",
            header=header_row,
            skipinitialspace=True,
        )
    except Exception:
        pass

    # 3) Final fallback (let pandas try)
    try:
        return _attempt(sep=None, engine="python", header=header_row)
    except Exception:
        file.seek(0)
        return pd.read_csv(file, header=header_row)


def _read_xlsx_any(file, sheet_name=None, header_row=None) -> pd.DataFrame:
    kw = {}
    if sheet_name:
        kw["sheet_name"] = sheet_name
    if header_row is not None:
        kw["header"] = header_row
    return pd.read_excel(file, **kw)

# ---------- Public API ----------

def load_power_file(
    file,
    filename: str | None = None,
    sheet_name: str | None = None,
    header_row: int | None = None,
    treat_missing_as: str = "zero",   # "zero" or "interpolate"
    interval_minutes: int = 15,
) -> tuple[pd.DataFrame, dict]:
    """
    Load CSV/XLSX with German/English headers, create timestamp, clean values.
    Returns (df, meta) where df has:
        index: timestamp
        column: 'value_kw' (power)   and 'energy_kwh' (computed)
    meta includes detection summary for UI.
    """
    # Read
    name = (filename or getattr(file, "name", "") or "").lower()
    if name.endswith(".xlsx") or name.endswith(".xls"):
        df = _read_xlsx_any(file, sheet_name=sheet_name, header_row=header_row)
    else:
        df = _read_csv_any(file, header_row=header_row)

    if df.empty:
        raise ValueError("File appears empty.")

    # Detect cols
    ts_col, date_col, time_col, val_col, val_is_kw = _detect_columns(df)
    meta = {
        "ts_col": ts_col,
        "date_col": date_col,
        "time_col": time_col,
        "value_col": val_col,
        "value_is_kw": val_is_kw,
        "rows_in": int(len(df))
    }

    # Build timestamp
    if ts_col:
        ts = pd.to_datetime(df[ts_col], dayfirst=True, errors="coerce")
    else:
        if not (date_col and time_col):
            raise ValueError("Could not detect timestamp or date+time columns.")
        ts = pd.to_datetime(df[date_col].astype(str).str.strip() + " " +
                            df[time_col].astype(str).str.strip(),
                            dayfirst=True, errors="coerce")

    # Clean values
    vals = _parse_number_series(df[val_col]) if val_col else pd.Series([None]*len(df))
    # Drop rows with null timestamp
    valid = ts.notna()
    ts = ts[valid]
    vals = vals[valid]

    # Create frame
    out = pd.DataFrame({"timestamp": ts, "value_kw": vals})
    out = out.sort_values("timestamp").set_index("timestamp")

    # Handle missing numeric values
    n_missing = int(out["value_kw"].isna().sum())

    if treat_missing_as == "interpolate":
        # Interpolate within each day; keep leading/trailing NaN as-is for that day
        out["value_kw"] = (
            out["value_kw"]
            .groupby(out.index.date, group_keys=False)
            .apply(lambda s: s.interpolate(limit_area="inside"))
        )

    # Remaining NaN -> zero (conservative)
    out["value_kw"] = out["value_kw"].fillna(0.0)

    # De-duplicate timestamps: average power over duplicates
    out = out.groupby(out.index).mean()

    # Resample to exact 15-min (or chosen) grid, average power within bin
    rule = f"{int(interval_minutes)}T"
    out = out.resample(rule).mean().fillna(0.0)

    # Convert kW -> kWh per interval
    hours = interval_minutes / 60.0
    out["energy_kwh"] = out["value_kw"] * hours

    meta.update({
        "rows_out": int(len(out)),
        "missing_values_seen": n_missing,
        "interval_minutes": interval_minutes
    })
    return out, meta
