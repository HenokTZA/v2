import pandas as pd

def run_engine(cons_df: pd.DataFrame, pv_df: pd.DataFrame, cfg: dict, tr) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    cons_df: index datetime, column 'power_usage' in kWh per step
    pv_df:   index datetime, column 'power_production' in kWh per step
    """
    L = cons_df["power_usage"].astype(float)
    PV = pv_df["power_production"].astype(float) * cfg["pv_multiplier"]
    idx = L.index

    cap  = cfg["battery"]["capacity_kwh"] * cfg["battery_multiplier"]
    cmax = cfg["battery"]["charge_rate_kwh_step"]
    dmax = cfg["battery"]["discharge_rate_kwh_step"]
    free_night = cfg["battery"]["free_night_grid_charge"]

    transport = cfg["transport_cost_per_kwh"]
    batt_to_grid_price = cfg.get("battery_discharge_to_grid_price", 0.08)

    # outputs per step
    out = pd.DataFrame(index=idx)
    cols = [
        "pv_to_load_kwh","charge_from_pv_kwh","grid_to_batt_kwh","pv_to_grid_kwh",
        "batt_to_load_kwh","grid_to_load_kwh","soc_kwh",
        "consumer_cost_chf","baseline_grid_cost_chf","savings_chf",
        "rev_to_consumers_chf","rev_feed_in_chf","transport_cost_chf","profit_chf"
    ]
    for c in cols: out[c] = 0.0

    soc = 0.0

    for ts in idx:
        load = float(L.loc[ts])
        pvgen = float(PV.loc[ts])
        room  = max(0.0, cap - soc)

        # 1 PV → load
        pv_to_load = min(load, pvgen)
        pv_surplus = pvgen - pv_to_load

        # 2 PV → battery
        charge_from_pv = min(pv_surplus, room, cmax)

        # 3 Grid → battery (free at configured day/night)
        grid_to_batt = 0.0
        is_day = tr.is_day(ts)
        free_day  = cfg["battery"].get("free_day_grid_charge", False)
        free_night = cfg["battery"].get("free_night_grid_charge", True)
        free_now = (is_day and free_day) or ((not is_day) and free_night)
        if free_now:
            grid_to_batt = min(max(0.0, room - charge_from_pv), max(0.0, cmax - charge_from_pv))


        # 4 PV → grid
        pv_to_grid = max(0.0, pv_surplus - charge_from_pv)

        # 5 Battery → load
        deficit_after_pv = load - pv_to_load
        batt_available = min(soc + charge_from_pv + grid_to_batt, dmax)
        batt_to_load = min(deficit_after_pv, batt_available)

        # 6 Grid → load
        grid_to_load = max(0.0, deficit_after_pv - batt_to_load)

        # 7 Update SOC
        soc = min(cap, max(0.0, soc + charge_from_pv + grid_to_batt - batt_to_load))

        # Prices
        pv_tariff   = tr.pv_price(ts)
        grid_tariff = tr.grid_price(ts)
        feed_in     = tr.feed_in_price(ts)

        consumer_cost = pv_tariff * (pv_to_load + batt_to_load) + grid_tariff * grid_to_load
        baseline     = grid_tariff * load
        savings      = baseline - consumer_cost

        rev_consumer    = pv_tariff * (pv_to_load + batt_to_load)
        rev_feed_in     = feed_in * pv_to_grid
        transport_cost  = transport * (pv_to_load + batt_to_load)
        profit          = rev_consumer + rev_feed_in - transport_cost

        out.loc[ts, :] = [
            pv_to_load, charge_from_pv, grid_to_batt, pv_to_grid,
            batt_to_load, grid_to_load, soc,
            consumer_cost, baseline, savings,
            rev_consumer, rev_feed_in, transport_cost, profit
        ]

    # Build reports
    consumer_report = out[[
        "pv_to_load_kwh","batt_to_load_kwh","grid_to_load_kwh",
        "consumer_cost_chf","baseline_grid_cost_chf","savings_chf"
    ]].copy()

    pv_report = out[[
        "pv_to_load_kwh","charge_from_pv_kwh","grid_to_batt_kwh","batt_to_load_kwh","pv_to_grid_kwh","soc_kwh",
        "rev_to_consumers_chf","rev_feed_in_chf","transport_cost_chf","profit_chf"
    ]].copy()
    pv_report.insert(0, "pv_gen_kwh", PV.values)

    combined = pd.DataFrame({
        "metric": [
            "total_load_kwh","total_pv_gen_kwh","total_pv_to_load_kwh","total_batt_to_load_kwh","total_grid_to_load_kwh",
            "total_pv_to_grid_kwh","consumer_total_cost_chf","consumer_baseline_cost_chf","consumer_total_savings_chf",
            "pv_total_revenue_consumers_chf","pv_total_revenue_feed_in_chf","pv_total_transport_cost_chf","pv_total_profit_chf"
        ],
        "value": [
            float(L.sum()), float(PV.sum()), float(out["pv_to_load_kwh"].sum()), float(out["batt_to_load_kwh"].sum()),
            float(out["grid_to_load_kwh"].sum()), float(out["pv_to_grid_kwh"].sum()),
            float(out["consumer_cost_chf"].sum()), float(out["baseline_grid_cost_chf"].sum()), float(out["savings_chf"].sum()),
            float(out["rev_to_consumers_chf"].sum()), float(out["rev_feed_in_chf"].sum()), float(out["transport_cost_chf"].sum()),
            float(out["profit_chf"].sum())
        ]
    })

    return consumer_report, pv_report, combined
