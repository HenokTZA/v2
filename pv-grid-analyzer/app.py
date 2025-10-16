import io
import re
import zipfile
from datetime import time
import pandas as pd
import streamlit as st

from engine.config import default_config
from engine.io_utils import ensure_same_index
from engine.simulator import run_engine
from engine.tariffs import TariffResolver
from engine.ingest import load_power_file
from engine.allocator import allocate_shared_consumer_reports, build_combined_summary_from_allocations
from engine.methodology import glossary_markdown, formula_blocks, methodology_markdown_for_download
from datetime import time as dtime

st.set_page_config(page_title="PV vs Grid Analyzer", layout="wide")

st.title("PV vs Grid - Multi-Consumer Analyzer (CHF)")
st.caption("Upload one PV file and many consumer files (.csv/.xlsx). German/English headers, Date+Time, “---”, kW→kWh supported.")

# Methodology panel at the top
# --------------------- Methodology Panel --------------------
# Make wide formulas scroll instead of overflowing, and slightly shrink them
st.markdown("""
<style>
/* Make all display equations horizontally scrollable if they overflow */
div[data-testid="stMarkdownContainer"] .katex-display,
div[data-testid="stExpander"] .katex-display,
.katex-display {
  overflow-x: auto;
  overflow-y: hidden;
  -webkit-overflow-scrolling: touch;
  padding-bottom: 0.25rem; /* space for scrollbar */
  margin: 0.4em 0 !important; /* tighter vertical spacing */
}

/* Prevent awkward line breaks inside math; keep on one line */
.katex-display > .katex {
  white-space: nowrap;
}

/* Slightly reduce math size to decrease overflow likelihood */
.katex {
  font-size: 0.95em;
}
</style>
""", unsafe_allow_html=True)

with st.expander("Methodology & formulas (click to expand)", expanded=False):
    cfg = default_config()  # use defaults for this panel until user runs analysis

    
    # 1) Live glossary (Markdown)
    st.markdown(glossary_markdown(cfg))

    # 2) Equations rendered with st.latex (more reliable than Markdown math)
    st.markdown("### Formulas")
    for title, latex in formula_blocks():
        st.markdown(f"**{title}**")
        st.latex(latex)

    # 3) Downloadable Markdown doc
    st.download_button(
        "Download methodology (Markdown)",
        data=methodology_markdown_for_download(cfg).encode("utf-8"),
        file_name="Methodology_and_Formulas.md",
        mime="text/markdown"
    )
# --------------------- Sidebar UI ---------------------
with st.sidebar:
    st.header("PV data")
    pv_file = st.file_uploader("PV file (.csv/.xlsx)", type=["csv", "xlsx"])

    st.header("Consumers data (multiple)")
    consumer_files = st.file_uploader("Consumer files (.csv/.xlsx)", type=["csv", "xlsx"], accept_multiple_files=True)

    st.header("Filename → Consumer name")
    regex_help = r"Use (?P<name>...) to capture a name. Default: ^(?P<name>[^.]+)"
    regex_pattern = st.text_input("Regex pattern", value=r"^(?P<name>[^.]+)", help=regex_help)

    st.header("Excel options (optional)")
    sheet_name = st.text_input("Sheet name (blank = first sheet)", value="")
    header_row = st.number_input("Header row index (0-based; blank=auto)", value=0, min_value=0, step=1)
    use_header_row = st.checkbox("Use custom header row", value=False)

    st.header("Data cleaning")
    missing_policy = st.selectbox("Missing ‘---’ policy", ["zero (default)", "interpolate within day"])
    interval_minutes = st.number_input("Interval minutes", value=15, min_value=1, step=1)

    st.header("Tariffs (CHF/kWh)")
    grid_cost = st.number_input("Grid tariff", value=0.0938, step=0.0001, format="%.4f")
    t_su_day  = st.number_input("Summer day", value=0.0845, step=0.0001, format="%.4f")
    t_su_ngt  = st.number_input("Summer night", value=0.0845, step=0.0001, format="%.4f")
    t_wi_day  = st.number_input("Winter day", value=0.1285, step=0.0001, format="%.4f")
    t_wi_ngt  = st.number_input("Winter night", value=0.1055, step=0.0001, format="%.4f")
    feed_in   = st.number_input("Feed-in tariff (PV→grid)", value=0.03, step=0.001, format="%.3f")
    batt_to_grid_price = st.number_input("Battery discharge to grid price", value=0.08, step=0.001, format="%.3f")

    st.header("Seasons and day window")
    day_start = st.time_input("Day starts", value=time(6,0))
    day_end   = st.time_input("Day ends", value=time(21,59))
    summer_months = st.multiselect("Summer months", list(range(1,13)), default=[4,5,6,7,8,9])

    st.header("Battery")
    cap_kwh = st.number_input("Capacity (kWh)", value=50.0, min_value=0.0, step=1.0)
    cmax = st.number_input("Charge rate per step (kWh)", value=5.0, min_value=0.0, step=0.5)
    dmax = st.number_input("Discharge rate per step (kWh)", value=5.0, min_value=0.0, step=0.5)
    free_day = st.checkbox("Grid charge is free during DAY", value=True)
    free_night = st.checkbox("Grid charge is free during NIGHT", value=True)

    st.header("Scaling and costs")
    pv_mult = st.number_input("PV multiplier", value=1.0, min_value=0.0, step=0.1)
    bat_mult = st.number_input("Battery multiplier", value=1.0, min_value=0.0, step=0.1)
    transport = st.number_input("Transport cost per kWh", value=0.0938, step=0.001, format="%.3f")

    run_btn = st.button("Run analysis")


# --------------------- Helpers ---------------------
def parse_name_from_filename(filename: str, pattern: str) -> str:
    base = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    base = base.rsplit(".", 1)[0]
    try:
        m = re.match(pattern, base)
        if m and "name" in m.groupdict():
            name = m.group("name").strip()
            if name:
                return name
    except Exception:
        pass
    return base

def _load_any_power_file(file, label: str):
    if not file:
        return None, None
    try:
        df, meta = load_power_file(
            file=file,
            filename=file.name,
            sheet_name=(sheet_name or None),
            header_row=(header_row if use_header_row else None),
            treat_missing_as=("interpolate" if missing_policy.startswith("interpolate") else "zero"),
            interval_minutes=int(interval_minutes),
        )
    except Exception as e:
        st.error(f"{label}: {e}")
        return None, None
    return df, meta

# --------------------- Load PV ---------------------
pv15, pv_meta = _load_any_power_file(pv_file, "PV file")
if pv15 is not None:
    st.subheader("PV — parsed preview")
    with st.expander("PV detection summary", expanded=False):
        st.json(pv_meta)
    st.dataframe(pv15.head(12))

# --------------------- Load multiple consumers ---------------------
consumers_energy = {}   # name -> df(energy_kwh)
consumer_name_overrides = {}
if consumer_files:
    st.subheader("Consumers — detection & naming")
    for i, cfile in enumerate(consumer_files, start=1):
        df, meta = _load_any_power_file(cfile, f"Consumer file {cfile.name}")
        if df is None:
            continue
        detected = parse_name_from_filename(cfile.name, regex_pattern)
        # Override control (so user can fix duplicates/typos)
        override = st.text_input(f"Name for '{cfile.name}'", value=detected, key=f"name_{i}")
        consumers_energy[override] = df
        consumer_name_overrides[cfile.name] = override

    if consumers_energy:
        # Small preview
        names_preview = pd.DataFrame({
            "filename": [f.name for f in consumer_files],
            "consumer_name": [consumer_name_overrides[f.name] for f in consumer_files],
            "rows": [len(consumers_energy[consumer_name_overrides[f.name]]) for f in consumer_files]
        })
        st.dataframe(names_preview)

# --------------------- Run Analysis (Shared PV & Battery) ---------------------
if run_btn:
    if (pv15 is None) or (not consumers_energy):
        st.warning("Please upload one PV file and at least one consumer file.")
        st.stop()

    # Align all consumers to the union index of PV
    # First align each consumer with PV index; if different, union both
    union_idx = pv15.index
    for df in consumers_energy.values():
        union_idx = union_idx.union(df.index)
    union_idx = union_idx.sort_values()

    # Reindex PV to union and apply multiplier
    pv15 = pv15.reindex(union_idx).fillna(0.0)
    pv15_scaled = pv15.copy()
    pv15_scaled["energy_kwh"] = pv15_scaled["energy_kwh"] * pv_mult

    # Reindex consumers to union
    for n in list(consumers_energy.keys()):
        consumers_energy[n] = consumers_energy[n].reindex(union_idx).fillna(0.0)

    # Build aggregated load (kWh/step)
    cons_total = pd.DataFrame(index=union_idx)
    cons_total["energy_kwh"] = sum(df["energy_kwh"] for df in consumers_energy.values())

    # Prepare dataframes for engine
    cons_df = cons_total.rename(columns={"energy_kwh": "power_usage"})
    pv_df   = pv15_scaled.rename(columns={"energy_kwh": "power_production"})

    # Config
    cfg = default_config()
    cfg["grid_cost"] = grid_cost
    cfg["tariffs"]["summer"]["day"]   = t_su_day
    cfg["tariffs"]["summer"]["night"] = t_su_ngt
    cfg["tariffs"]["winter"]["day"]   = t_wi_day
    cfg["tariffs"]["winter"]["night"] = t_wi_ngt
    cfg["feed_in_tariff"] = feed_in
    cfg["battery_discharge_to_grid_price"] = batt_to_grid_price
    cfg["summer_months"] = set(summer_months)
    cfg["day_window"]["start"] = day_start
    cfg["day_window"]["end"]   = day_end
    cfg["battery"]["capacity_kwh"] = cap_kwh * bat_mult  # battery multiplier applied here (shared battery)
    cfg["battery"]["charge_rate_kwh_step"] = cmax
    cfg["battery"]["discharge_rate_kwh_step"] = dmax
    cfg["battery"]["free_day_grid_charge"] = free_day
    cfg["battery"]["free_night_grid_charge"] = free_night
    cfg["pv_multiplier"] = 1.0  # already applied
    cfg["battery_multiplier"] = 1.0
    cfg["transport_cost_per_kwh"] = transport
    cfg["interval_hours"] = float(interval_minutes) / 60.0

    tr = TariffResolver(cfg)

    # Run engine ONCE on aggregated load
    totals_consumer_report, plant_pv_report, combined_totals = run_engine(cons_df, pv_df, cfg, tr)

    # Allocate to each consumer
    per_consumer_reports = allocate_shared_consumer_reports(
        consumer_kwh=consumers_energy,
        totals_consumer_report=totals_consumer_report,
        grid_cost=grid_cost,
        pv_price_resolver=tr.pv_price
    )

    # Combined per-consumer summary
    combined_per_consumer = build_combined_summary_from_allocations(
        per_consumer_reports=per_consumer_reports,
        consumer_energy_kwh=consumers_energy
    )

    
    # --------------------- Display KPIs table ---------------------
    st.subheader("Per-consumer KPIs")
    kpi_view = combined_per_consumer.copy()
    st.dataframe(kpi_view)

    # --------------------- Downloads: per-consumer + plant + all.zip ---------------------
    st.subheader("Downloads")

    # Prepare an in-memory ZIP
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # PV plant report
        plant_csv = plant_pv_report.to_csv(index=True).encode("utf-8")
        zf.writestr("pv_report.csv", plant_csv)

        # Combined totals from engine (shared totals)
        combined_totals_csv = combined_totals.to_csv(index=False).encode("utf-8")
        zf.writestr("combined_summary_totals.csv", combined_totals_csv)

        # Combined per-consumer summary
        combined_pc_csv = combined_per_consumer.to_csv(index=False).encode("utf-8")
        zf.writestr("combined_summary_per_consumer.csv", combined_pc_csv)

        # Per-consumer detailed reports
        for name, df in per_consumer_reports.items():
            fname = f"consumer_report_{name}.csv"
            zf.writestr(fname, df.to_csv(index=True).encode("utf-8"))

    # Individual buttons
    st.download_button("Download PV plant report (csv)",
                       data=plant_csv, file_name="pv_report.csv", mime="text/csv")

    st.download_button("Download combined summary (per consumer, csv)",
                       data=combined_pc_csv, file_name="combined_summary_per_consumer.csv", mime="text/csv")

    # ZIP bundle
    st.download_button("Download ALL reports (zip)",
                       data=zip_buffer.getvalue(), file_name="reports_bundle.zip", mime="application/zip")

def _methodology_markdown(cfg):
    # Build a readable list of current parameters for quick cross-check
    day_start = cfg["day_window"]["start"]
    day_end   = cfg["day_window"]["end"]
    summer    = sorted(list(cfg.get("summer_months", {4,5,6,7,8,9})))
    t = cfg["tariffs"]
    free_day   = cfg["battery"].get("free_day_grid_charge", True)
    free_night = cfg["battery"].get("free_night_grid_charge", True)

    glossary = f"""
**Parameters in use**
- Grid tariff: `p_grid = {cfg['grid_cost']:.4f} CHF/kWh`
- PV tariffs (CHF/kWh):
  - Summer (months {summer}): day = {t['summer']['day']:.4f}, night = {t['summer']['night']:.4f}
  - Winter (other months): day = {t['winter']['day']:.4f}, night = {t['winter']['night']:.4f}
- Day window: `{day_start.strftime('%H:%M')}–{day_end.strftime('%H:%M')}`
- Feed-in tariff: `p_feed = {cfg['feed_in_tariff']:.4f} CHF/kWh`
- Transport cost: `{cfg['transport_cost_per_kwh']:.4f} CHF/kWh`
- Battery: `Cap = {cfg['battery']['capacity_kwh']:.3f} kWh`, `Cmax = {cfg['battery']['charge_rate_kwh_step']:.3f} kWh/step`, `Dmax = {cfg['battery']['discharge_rate_kwh_step']:.3f} kWh/step`
- Free grid charging: **day** = `{free_day}`, **night** = `{free_night}`
"""

    # Main methodology (LaTeX-friendly markdown)
    # Note: Streamlit supports standard Markdown with LaTeX blocks ($...$ or $$...$$)
    core = r"""
### Energy flow per interval \(t\)

Let:
- \(L_t\) = load (kWh),
- \(PV_t\) = PV generation (kWh),
- \(SOC_t\) = battery state of charge (kWh),
- \(Cap\) = battery capacity (kWh),
- \(C_{\max}, D_{\max}\) = per-step charge/discharge limits (kWh),
- `is_day(t)` from the configured day window,
- `free_day`, `free_night` = free grid-to-battery toggles.

1. **PV to load**
\[
PV2L_t = \min(L_t,\, PV_t)
\]

2. **PV surplus**
\[
PV^{sur}_t = PV_t - PV2L_t
\]

3. **PV to battery**
\[
CH^{pv}_t = \min\big(PV^{sur}_t,\, Cap - SOC_t,\, C_{\max}\big)
\]

4. **Grid to battery (free windows only)**
\[
\text{free}(t) = \big(is\_day(t)\land free\_day\big)\;\lor\;\big(\neg is\_day(t)\land free\_night\big)
\]
\[
CH^{grid}_t =
\begin{cases}
\min\big(\max(0,\, Cap - SOC_t - CH^{pv}_t),\, \max(0,\, C_{\max} - CH^{pv}_t)\big), & \text{if }\text{free}(t)\\
0, & \text{otherwise}
\end{cases}
\]

5. **PV feed-in**
\[
PV2G_t = \max\big(0,\, PV^{sur}_t - CH^{pv}_t\big)
\]

6. **Battery to load**
\[
DEF_t = L_t - PV2L_t
\]
\[
B2L_t = \min\big(DEF_t,\, \min(SOC_t + CH^{pv}_t + CH^{grid}_t,\, D_{\max})\big)
\]

7. **Grid to load**
\[
G2L_t = \max\big(0,\, DEF_t - B2L_t\big)
\]

8. **SOC update**
\[
SOC_{t+1} = \text{clip}_{[0,\,Cap]}\big(SOC_t + CH^{pv}_t + CH^{grid}_t - B2L_t\big)
\]

---

### Pricing

Let \(p_{pv}(t)\) be the PV sale tariff determined by season and day/night, \(p_{grid}\) the grid tariff, \(p_{feed}\) the feed-in price, and \(c_{trans}\) the transport cost per kWh.

- **Consumer cost**
\[
Cost^{cons}_t = p_{pv}(t)\cdot\big(PV2L_t + B2L_t\big) + p_{grid}\cdot G2L_t
\]

- **Consumer baseline (all-grid)**
\[
Base^{cons}_t = p_{grid}\cdot L_t
\]

- **Consumer savings**
\[
Save_t = Base^{cons}_t - Cost^{cons}_t
\]

- **PV revenues**
\[
Rev^{cons}_t = p_{pv}(t)\cdot\big(PV2L_t + B2L_t\big),\quad
Rev^{feed}_t = p_{feed}\cdot PV2G_t
\]

- **Transport cost (when energy goes PV/battery \(\rightarrow\) consumer)**
\[
Cost^{trans}_t = c_{trans}\cdot\big(PV2L_t + B2L_t\big)
\]

- **PV profit (MVP)**
\[
Profit_t = Rev^{cons}_t + Rev^{feed}_t - Cost^{trans}_t
\]

All totals shown in reports are sums over \(t\).

---

### Multi-consumer (shared PV + battery) allocation

For each interval \(t\):
- Total load \(L^{tot}_t = \sum_i L^i_t\).
- Consumer \(i\) share:
\[
s^i_t =
\begin{cases}
0, & L^{tot}_t = 0\\
\dfrac{L^i_t}{L^{tot}_t}, & \text{otherwise}
\end{cases}
\]
Allocate totals proportionally:
\[
PV2L^i_t = s^i_t\cdot PV2L_t,\quad
B2L^i_t = s^i_t\cdot B2L_t,\quad
G2L^i_t = s^i_t\cdot G2L_t
\]
Costs per consumer \(i\):
\[
Cost^{cons,i}_t = p_{pv}(t)\cdot\big(PV2L^i_t + B2L^i_t\big) + p_{grid}\cdot G2L^i_t
\]
\[
Base^{cons,i}_t = p_{grid}\cdot L^i_t,\quad
Save^i_t = Base^{cons,i}_t - Cost^{cons,i}_t
\]
"""

    return glossary + "\n\n" + core
