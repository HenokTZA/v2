# engine/methodology.py
from datetime import time as _time

def _time_str(t, fallback="not set"):
    """Return HH:MM if t is a datetime.time, else a fallback string."""
    try:
        if isinstance(t, _time):
            return t.strftime("%H:%M")
    except Exception:
        pass
    return fallback

def glossary_markdown(cfg: dict) -> str:
    """Plain Markdown glossary of active parameters (safe with None times)."""
    day_start = cfg["day_window"]["start"]
    day_end   = cfg["day_window"]["end"]
    summer    = sorted(list(cfg.get("summer_months", {4,5,6,7,8,9})))
    t = cfg["tariffs"]
    free_day   = cfg["battery"].get("free_day_grid_charge", True)
    free_night = cfg["battery"].get("free_night_grid_charge", True)

    day_start_str = _time_str(day_start, fallback="06:00")
    day_end_str   = _time_str(day_end,   fallback="21:59")

    return f"""
**Parameters in use**

- Grid tariff: `p_grid = {cfg['grid_cost']:.4f} CHF/kWh`
- PV tariffs (CHF/kWh):
  - Summer (months {summer}): day = {t['summer']['day']:.4f}, night = {t['summer']['night']:.4f}
  - Winter (other months): day = {t['winter']['day']:.4f}, night = {t['winter']['night']:.4f}
- Day window: `{day_start_str}–{day_end_str}`
- Feed-in tariff: `p_feed = {cfg['feed_in_tariff']:.4f} CHF/kWh`
- Transport cost: `{cfg['transport_cost_per_kwh']:.4f} CHF/kWh`
- Battery:
  - Capacity `Cap = {cfg['battery']['capacity_kwh']:.3f} kWh`
  - Charge limit `Cmax = {cfg['battery']['charge_rate_kwh_step']:.3f} kWh/step`
  - Discharge limit `Dmax = {cfg['battery']['discharge_rate_kwh_step']:.3f} kWh/step`
- Free grid charging: **day** = `{free_day}`, **night** = `{free_night}`
""".strip()


def formula_blocks() -> list[tuple[str, str]]:
    """
    Return a sequence of (title, LaTeX) blocks to render with st.latex.
    Keep LaTeX pure; add short titles in Markdown separately.
    """
    blocks = []

    # Section: Energy flow
    blocks.append(("Energy flow per interval t (definitions)",
r"""
\textbf{Definitions:}\quad
L_t=\text{load (kWh)},\;
PV_t=\text{PV generation (kWh)},\;
SOC_t=\text{state of charge (kWh)},\;
Cap=\text{battery capacity (kWh)},\;
C_{\max},D_{\max}=\text{charge/discharge limits (kWh/step)}.
"""))

    blocks.append(("PV to load",
r"""PV2L_t = \min(L_t,\;PV_t)"""))

    blocks.append(("PV surplus",
r"""PV^{sur}_t = PV_t - PV2L_t"""))

    blocks.append(("PV to battery",
r"""CH^{pv}_t = \min\!\Big(PV^{sur}_t,\; Cap - SOC_t,\; C_{\max}\Big)"""))

    blocks.append(("Free grid-charging condition",
r"""\text{free}(t) = \big(is\_day(t)\land free\_day\big)\;\lor\;\big(\neg is\_day(t)\land free\_night\big)"""))

    blocks.append(("Grid to battery (only if free)",
r"""
CH^{grid}_t =
\begin{cases}
\min\!\Big(\max(0,\,Cap - SOC_t - CH^{pv}_t),\; \max(0,\,C_{\max} - CH^{pv}_t)\Big), & \text{if free}(t)\\
0, & \text{otherwise}
\end{cases}
"""))

    blocks.append(("PV feed-in",
r"""PV2G_t = \max\!\Big(0,\; PV^{sur}_t - CH^{pv}_t\Big)"""))

    blocks.append(("Battery to load",
r"""
DEF_t = L_t - PV2L_t,\qquad
B2L_t = \min\!\Big(DEF_t,\; \min(SOC_t + CH^{pv}_t + CH^{grid}_t,\; D_{\max})\Big)
"""))

    blocks.append(("Grid to load",
r"""G2L_t = \max\!\Big(0,\; DEF_t - B2L_t\Big)"""))

    blocks.append(("SOC update",
r"""SOC_{t+1} = \text{clip}_{[0,\,Cap]}\!\Big(SOC_t + CH^{pv}_t + CH^{grid}_t - B2L_t\Big)"""))

    # Section: Pricing
    blocks.append(("Consumer cost",
r"""Cost^{cons}_t = p_{pv}(t)\cdot\big(PV2L_t + B2L_t\big) + p_{grid}\cdot G2L_t"""))

    blocks.append(("Consumer baseline (all grid)",
r"""Base^{cons}_t = p_{grid}\cdot L_t"""))

    blocks.append(("Consumer savings",
r"""Save_t = Base^{cons}_t - Cost^{cons}_t"""))

    blocks.append(("PV revenues",
r"""Rev^{cons}_t = p_{pv}(t)\cdot\big(PV2L_t + B2L_t\big),\qquad Rev^{feed}_t = p_{feed}\cdot PV2G_t"""))

    blocks.append(("Transport cost",
r"""Cost^{trans}_t = c_{trans}\cdot\big(PV2L_t + B2L_t\big)"""))

    blocks.append(("PV profit (MVP)",
r"""Profit_t = Rev^{cons}_t + Rev^{feed}_t - Cost^{trans}_t"""))

    # Section: Multi-consumer allocation
    blocks.append(("Total load & shares (multi-consumer, shared plant)",
r"""
L^{tot}_t = \sum_i L^i_t,\qquad
s^i_t =
\begin{cases}
0, & L^{tot}_t=0\\
\frac{L^i_t}{L^{tot}_t}, & \text{otherwise}
\end{cases}
"""))

    blocks.append(("Allocated flows per consumer i",
r"""
PV2L^i_t = s^i_t\cdot PV2L_t,\qquad
B2L^i_t  = s^i_t\cdot B2L_t,\qquad
G2L^i_t  = s^i_t\cdot G2L_t
"""))

    blocks.append(("Per-consumer cost & savings",
r"""
Cost^{cons,i}_t = p_{pv}(t)\cdot\big(PV2L^i_t + B2L^i_t\big) + p_{grid}\cdot G2L^i_t,\qquad
Base^{cons,i}_t = p_{grid}\cdot L^i_t,\qquad
Save^i_t = Base^{cons,i}_t - Cost^{cons,i}_t
"""))

    return blocks


def methodology_markdown_for_download(cfg: dict) -> str:
    """
    Produce a single Markdown document (glossary + LaTeX blocks fenced)
    for download. Viewers can render math in a Markdown app that supports LaTeX.
    """
    gl = glossary_markdown(cfg)
    # Wrap the LaTeX in $$ $$ so most MD renderers with MathJax can display it.
    lines = [gl, "", "## Formulas"]
    for title, latex in formula_blocks():
        lines.append(f"**{title}**")
        lines.append("")
        lines.append("$$")
        lines.append(latex.strip())
        lines.append("$$")
        lines.append("")
    return "\n".join(lines)
