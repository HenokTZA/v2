def default_config():
    return {
        "currency": "CHF",
        "grid_cost": 0.0938,
        "feed_in_tariff": 0.03,
        "battery_discharge_to_grid_price": 0.08,
        "summer_months": {4,5,6,7,8,9},
        "day_window": {"start": None, "end": None},
        "tariffs": {
            "summer": {"day": 0.0845, "night": 0.0845},
            "winter": {"day": 0.1285, "night": 0.1055}
        },
        "battery": {
            "capacity_kwh": 50.0,
            "charge_rate_kwh_step": 5.0,
            "discharge_rate_kwh_step": 5.0,
            # NEW: daytime free toggle (default True)
            "free_day_grid_charge": True,
            # Existing: nighttime free toggle (default True)
            "free_night_grid_charge": True
        },
        "pv_multiplier": 1.0,
        "battery_multiplier": 1.0,
        # Default transport cost now 0.0938
        "transport_cost_per_kwh": 0.0938,
        "interval_hours": 0.25
    }
