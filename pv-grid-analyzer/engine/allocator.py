import pandas as pd
from typing import Dict, Tuple

def allocate_shared_consumer_reports(
    consumer_kwh: Dict[str, pd.DataFrame],  # each df: index datetime, column "energy_kwh"
    totals_consumer_report: pd.DataFrame,   # from run_engine on aggregated load; has pv_to_load_kwh, batt_to_load_kwh, grid_to_load_kwh, etc.
    grid_cost: float,
    pv_price_resolver,                      # function(ts)-> CHF/kWh
) -> Dict[str, pd.DataFrame]:
    """
    Proportionally allocates total pv_to_load, batt_to_load, grid_to_load to each consumer
    based on each consumer's share of total load at each interval.
    Returns dict: name -> consumer_report DataFrame with the same schema as single-consumer engine:
        ["pv_to_load_kwh","batt_to_load_kwh","grid_to_load_kwh",
         "consumer_cost_chf","baseline_grid_cost_chf","savings_chf"]
    """
    # Build total load time series from consumers
    # Ensure all aligned
    names = list(consumer_kwh.keys())
    if not names:
        return {}
    # Union index across all consumers
    idx = None
    for df in consumer_kwh.values():
        idx = df.index if idx is None else idx.union(df.index)
    idx = idx.sort_values()

    # Reindex and fill
    Ls = {}
    for n, df in consumer_kwh.items():
        df1 = df.reindex(idx).fillna(0.0)
        Ls[n] = df1["energy_kwh"].astype(float)

    # Total load per interval
    L_total = sum(Ls.values())

    # Totals from the engine (already at same index used in run)
    # Reindex totals to this idx to be safe
    Tot = totals_consumer_report.reindex(idx).fillna(0.0)

    pv_total = Tot["pv_to_load_kwh"]
    batt_total = Tot["batt_to_load_kwh"]
    grid_total = Tot["grid_to_load_kwh"]

    # Allocate
    per_consumer_reports: Dict[str, pd.DataFrame] = {}
    for name in names:
        Li = Ls[name]
        # shares: where L_total == 0, share = 0
        share = pd.Series(0.0, index=idx)
        nonzero = L_total > 0
        share.loc[nonzero] = (Li[nonzero] / L_total[nonzero]).astype(float)

        pv_i   = pv_total * share
        batt_i = batt_total * share
        grid_i = grid_total * share

        # Pricing
        # pv tariff varies by timestamp
        pv_tariffs = idx.to_series().apply(pv_price_resolver).astype(float)
        grid_tariffs = grid_cost  # flat

        consumer_cost = pv_tariffs.values * (pv_i + batt_i).values + grid_tariffs * grid_i.values
        baseline      = grid_tariffs * Li.values
        savings       = baseline - consumer_cost

        df_out = pd.DataFrame({
            "pv_to_load_kwh": pv_i,
            "batt_to_load_kwh": batt_i,
            "grid_to_load_kwh": grid_i,
            "consumer_cost_chf": consumer_cost,
            "baseline_grid_cost_chf": baseline,
            "savings_chf": savings
        }, index=idx)

        per_consumer_reports[name] = df_out

    return per_consumer_reports


def build_combined_summary_from_allocations(
    per_consumer_reports: Dict[str, pd.DataFrame],
    consumer_energy_kwh: Dict[str, pd.DataFrame]
) -> pd.DataFrame:
    """
    Build a combined summary with one row per consumer and a final TOTAL row.
    """
    rows = []
    for name, rep in per_consumer_reports.items():
        load_kwh = float(consumer_energy_kwh[name]["energy_kwh"].sum())
        row = {
            "consumer": name,
            "total_load_kwh": load_kwh,
            "pv_to_load_kwh": float(rep["pv_to_load_kwh"].sum()),
            "batt_to_load_kwh": float(rep["batt_to_load_kwh"].sum()),
            "grid_to_load_kwh": float(rep["grid_to_load_kwh"].sum()),
            "consumer_cost_chf": float(rep["consumer_cost_chf"].sum()),
            "baseline_grid_cost_chf": float(rep["baseline_grid_cost_chf"].sum()),
            "savings_chf": float(rep["savings_chf"].sum()),
        }
        rows.append(row)

    df = pd.DataFrame(rows).sort_values("consumer")
    if not df.empty:
        total = {
            "consumer": "TOTAL",
            "total_load_kwh": float(df["total_load_kwh"].sum()),
            "pv_to_load_kwh": float(df["pv_to_load_kwh"].sum()),
            "batt_to_load_kwh": float(df["batt_to_load_kwh"].sum()),
            "grid_to_load_kwh": float(df["grid_to_load_kwh"].sum()),
            "consumer_cost_chf": float(df["consumer_cost_chf"].sum()),
            "baseline_grid_cost_chf": float(df["baseline_grid_cost_chf"].sum()),
            "savings_chf": float(df["savings_chf"].sum()),
        }
        df = pd.concat([df, pd.DataFrame([total])], ignore_index=True)
    return df
