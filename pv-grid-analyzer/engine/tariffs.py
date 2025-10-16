from datetime import time as dtime

class TariffResolver:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.summer_months = cfg.get("summer_months", {4,5,6,7,8,9})
        self.day_start = cfg["day_window"]["start"] or dtime(6,0)
        self.day_end   = cfg["day_window"]["end"] or dtime(21,59)
        self.tariffs   = cfg["tariffs"]
        self.grid_cost = cfg["grid_cost"]
        self.feed_in   = cfg["feed_in_tariff"]

    def is_summer(self, ts):
        return ts.month in self.summer_months

    def is_day(self, ts):
        t = ts.time()
        return self.day_start <= t <= self.day_end

    def pv_price(self, ts):
        season = "summer" if self.is_summer(ts) else "winter"
        period = "day" if self.is_day(ts) else "night"
        return self.tariffs[season][period]

    def grid_price(self, _ts=None):
        return self.grid_cost

    def feed_in_price(self, _ts=None):
        return self.feed_in
