"""
Chart components for Alerts Dashboard.

Functions to create Plotly figures for alerts analytics.
"""

from src.i18n import t, t_or
import ast
import math
import re
import textwrap
import unicodedata

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from typing import Dict, Iterable, List, Optional
from datetime import datetime, timedelta
import dash_bootstrap_components as dbc
from dash import html

from dashboard.components.labels import light_tint
from src.utils.logger import get_logger
from src.utils.pareto import split_pareto, summary_text, with_others
from src.utils.date_utils import to_local_naive

logger = get_logger(__name__)

# Keep raw values for filtering, but use one client-facing label in every
# alert chart. Capstone publishes ``motor`` while the dashboard presents it
# as ``Motor``.
SYSTEM_TRANSLATION = {
    'Tren de Fuerza': 'Tren de fuerza',
    'Tren de fuerza': 'Tren de fuerza',
    'tren de fuerza': 'Tren de fuerza',
    'Motor': 'Motor',
    'motor': 'Motor',
    'Frenos': 'Frenos',
    'frenos': 'Frenos',
    'Direccion': 'Dirección',
    'Dirección': 'Dirección',
}


def translate_system_label(value) -> str:
    """Return the display label for a raw alert system value."""
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return t("labels.no_system")
    raw = str(value).strip()
    if not raw:
        return t("labels.no_system")
    translated = SYSTEM_TRANSLATION.get(raw)
    if translated is not None:
        return _localized_system(translated)
    folded = raw.casefold()
    for key, label in SYSTEM_TRANSLATION.items():
        if key.casefold() == folded:
            return _localized_system(label)
    return raw


# Catalog key per canonical (Spanish) system label in SYSTEM_TRANSLATION.
_SYSTEM_LABEL_KEYS = {
    'Tren de fuerza': 'alerts_charts.system_powertrain',
    'Motor': 'alerts_charts.system_engine',
    'Frenos': 'alerts_charts.system_brakes',
    'Dirección': 'alerts_charts.system_steering',
}


def _localized_system(canonical_label: str) -> str:
    key = _SYSTEM_LABEL_KEYS.get(canonical_label)
    return t(key) if key else canonical_label


# ── One fixed colour per system ──────────────────────────────────────────────
# Every chart that colours by system (the three Vista General charts, the weekly chart in
# Resumen > Unidad, the alert summary mail) reads this one table. A row is the system's
# name, its colour and the *stored* ``sistema`` values it covers. The row order is the
# order both bar charts stack the systems in (first = bottom of the stack).
#
# A value is matched on what the alert stores, ignoring case and accents - never on the
# translated label - so a colour is the same in every language, and no filter, selection
# or sort order can move it.
SYSTEM_COLOR_TABLE = (
    ('Motor', '#257de0', ('motor', 'Motor', 'Sistema de Motor')),
    ('Frenos', '#f47230', ('Frenos', 'Sistema de Frenado')),
    ('Tren de fuerza', '#00b894', ('Tren de Fuerza',)),
    ('Hidráulico', '#f2a600', ('Sistema Hidráulico',)),
    ('Electrónico y comunicaciones', '#ee7fac', ('Sistema Electrónico y Comunicaciones',)),
    ('Implemento / Herramienta de trabajo', '#008a17', ('Implemento / Herramienta de Trabajo',)),
    ('Dirección', '#6a4ce2', ('Direccion', 'Dirección')),
    ('Equipo', '#ec4647', ('Equipo',)),
    ('Estación del Operador - Cabina', '#a0527a', ('Estación del Operador - Cabina',)),
)
# Stored value -> colour, for every spelling the table lists.
SISTEMA_COLORS = {
    stored: color for _name, color, stored_values in SYSTEM_COLOR_TABLE for stored in stored_values
}
# A system that is not in the table. It replaces the old automatic palette, whose colours
# changed between charts: one neutral colour, and the system is logged so it gets a row.
UNMAPPED_SYSTEM_COLOR = '#d0d5db'


def _fold_system(value) -> str:
    """Case- and accent-insensitive form of a stored system value."""
    text = unicodedata.normalize('NFKD', str(value).strip().casefold())
    return ' '.join(''.join(char for char in text if not unicodedata.combining(char)).split())


_SYSTEM_SLOTS = {
    _fold_system(stored): (position, color)
    for position, (_name, color, stored_values) in enumerate(SYSTEM_COLOR_TABLE)
    for stored in stored_values
}
_UNMAPPED_SYSTEMS_LOGGED: set = set()


def _is_missing(value) -> bool:
    return value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)) or not str(value).strip()


def system_color(stored) -> str:
    """The fixed colour of a stored ``sistema`` value; light grey (and logged once) when the
    table does not list it."""
    slot = _SYSTEM_SLOTS.get(_fold_system(stored)) if not _is_missing(stored) else None
    if slot is not None:
        return slot[1]
    if not _is_missing(stored):
        key = _fold_system(stored)
        if key not in _UNMAPPED_SYSTEMS_LOGGED:
            _UNMAPPED_SYSTEMS_LOGGED.add(key)
            logger.warning(
                "alerts: system %r has no fixed colour in SYSTEM_COLOR_TABLE; drawn light grey", str(stored).strip()
            )
    return UNMAPPED_SYSTEM_COLOR


def system_position(stored) -> int:
    """Where a stored ``sistema`` value stacks: its row in the table; a system the table does
    not list goes after every listed one."""
    slot = _SYSTEM_SLOTS.get(_fold_system(stored)) if not _is_missing(stored) else None
    return slot[0] if slot is not None else len(SYSTEM_COLOR_TABLE)


def _stored_systems(frame: pd.DataFrame) -> pd.Series:
    """The stored ``sistema`` column of an alerts frame (all missing when it has none)."""
    if 'sistema' in frame.columns:
        return frame['sistema']
    return pd.Series(None, index=frame.index, dtype=object)


def system_display_colors(stored: Iterable) -> Dict[str, str]:
    """``{displayed label: fixed colour}`` for the systems in ``stored``. The charts name their
    series by the translated label, but the colour comes from the stored value."""
    colors: Dict[str, str] = {}
    for value in pd.unique(pd.Series(list(stored), dtype=object)):
        colors.setdefault(translate_system_label(value), system_color(value))
    return colors


def system_display_order(stored: Iterable) -> List[str]:
    """The displayed labels of the systems in ``stored``, in the order the bar charts stack
    them: the table's order, then the systems it does not list (by label)."""
    position: Dict[str, int] = {}
    for value in pd.unique(pd.Series(list(stored), dtype=object)):
        label = translate_system_label(value)
        position[label] = min(position.get(label, len(SYSTEM_COLOR_TABLE)), system_position(value))
    return sorted(position, key=lambda label: (position[label], label.casefold()))

# Operational state color mapping
STATE_COLORS = {
    'Operacional': '#2ecc71',  # Green
    'Ralenti': '#f39c12',      # Orange
    'Ralentí': '#f39c12',
    'IDLE': '#f39c12',
    'PREPARACION': '#f39c12',
    'PREPARACIÓN': '#f39c12',
    'Preparación': '#f39c12',
    'RPM_BAJA': '#f39c12',
    'HABILITADO': '#2ecc71',
    'Habilitado': '#2ecc71',
    'Potencia': '#2ecc71',
    'potencia': '#2ecc71',
    'Transicion': '#f39c12',
    'ND': '#95a5a6'            # Gray
}

STATE_LABELS = {
    'HABILITADO': 'Operacional',
    'Habilitado': 'Operacional',
    'Operacional': 'Operacional',
    'Potencia': 'Potencia',
    'potencia': 'Potencia',
    'PREPARACION': 'Preparación',
    'PREPARACIÓN': 'Preparación',
    'Preparación': 'Preparación',
    'Ralenti': 'Ralentí',
    'Ralentí': 'Ralentí',
    'IDLE': 'Ralentí',
    'RPM_BAJA': 'Ralentí / RPM baja',
}

# Capstone state labels may arrive with either UTF-8 or legacy decoded text.
# Normalize both forms for the legend without changing CDA's existing states.
STATE_COLORS.update({
    'Preparaci\u00f3n': '#f39c12',
    'PREPARACI\u00d3N': '#f39c12',
    'Transici\u00f3n': '#f39c12',
    'Transicion': '#f39c12',
})
STATE_LABELS.update({
    'Preparaci\u00f3n': 'Preparaci\u00f3n',
    'PREPARACI\u00d3N': 'Preparaci\u00f3n',
    'Preparación': 'Preparaci\u00f3n',
    'PREPARACION': 'Preparaci\u00f3n',
    'Transici\u00f3n': 'Transici\u00f3n',
    'Transicion': 'Transici\u00f3n',
})

# Explicit canonical aliases keep Capstone's accented state values in the
# same palette as their unaccented/legacy variants.
STATE_COLORS['Transición'] = '#f39c12'
STATE_LABELS['Transición'] = 'Transición'


def _state_lookup(value, mapping: Dict, default):
    """Resolve state aliases case-insensitively while preserving raw values."""
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return default
    raw = str(value).strip()
    if not raw:
        return default
    if raw in mapping:
        return mapping[raw]
    folded = raw.casefold()
    for key, mapped in mapping.items():
        if str(key).casefold() == folded:
            return mapped
    return default


def _state_color(value, default='#95a5a6'):
    return _state_lookup(value, STATE_COLORS, default)


_STATE_LABEL_KEYS = {
    'Operacional': 'alerts_charts.state_operational',
    'Potencia': 'alerts_charts.state_power',
    'Preparación': 'alerts_charts.state_preparation',
    'Ralentí': 'alerts_charts.state_idle',
    'Ralentí / RPM baja': 'alerts_charts.state_idle_low_rpm',
    'Transición': 'alerts_charts.state_transition',
}


def _state_label(value):
    fallback = str(value).strip() if value is not None else ''
    label = _state_lookup(value, STATE_LABELS, fallback)
    key = _STATE_LABEL_KEYS.get(label)
    return t(key) if key else label

# Spanish feature names mapping
# Signal labels live in src/charts/signals.py so the dashboard and Campbell AI use
# the same catalogue; re-exported here for existing importers. SIGNAL_LABELS is a
# read-only view (types.MappingProxyType) \u2014 see the W34-11 note in
# src/charts/signals.py. The Capstone canonical codes that used to be injected
# here via `FEATURE_NAMES_ES.update(...)` at import time now live in the
# catalogue itself, so there is exactly one definition instead of a static base
# plus a runtime patch whose effect depended on import order.
from src.charts.signals import OMITTED_SIGNALS, SIGNAL_LABELS

FEATURE_NAMES_ES = SIGNAL_LABELS

# Features to omit from dashboard
OMITTED_FEATURES = list(OMITTED_SIGNALS)

# Signals that ARE catalogued (they have a real label in SIGNAL_LABELS) but
# never get their own subplot in the sensor-trends chart because they are
# already shown as a dedicated KPI card in create_context_kpis_cards_golden:
# EngSpd -> "Velocidad Motor", Payload -> "Carga". This is a different concept
# from OMITTED_SIGNALS (signals absent from the catalogue entirely, e.g.
# GroundSpd/EngLoad) \u2014 collected here, not duplicated, so
# create_telemetry_evidence_section (alerts_callbacks.py, the only consumer)
# has one place to combine both exclusion reasons instead of a third
# independently hardcoded list.
KPI_ONLY_SIGNALS: tuple[str, ...] = ('Payload', 'EngSpd')


def select_plottable_signals(feature_names: List[str]) -> tuple[List[str], List[str]]:
    """Split candidate `_Value` feature names into (plottable, uncatalogued).

    A signal gets its own sensor-trends panel only when it is both present in
    the source (the caller already restricted `feature_names` to columns that
    exist) and permitted: catalogued in SIGNAL_LABELS, and not one of the
    signals shown elsewhere instead (KPI_ONLY_SIGNALS) or excluded from the
    catalogue entirely (OMITTED_SIGNALS). Pulled out as a pure function (W34-11)
    so the rule is unit-testable without building a full alert/telemetry
    fixture; the only caller is create_telemetry_evidence_section in
    alerts_callbacks.py.

    Returns:
        (plottable, uncatalogued) — `plottable` keeps the input order;
        `uncatalogued` lists source columns that exist but have no catalogue
        entry (worth a log line at the call site, not silence).
    """
    excluded = set(KPI_ONLY_SIGNALS) | set(OMITTED_SIGNALS)
    uncatalogued = [
        name for name in feature_names
        if name not in excluded and name not in FEATURE_NAMES_ES
    ]
    plottable = [
        name for name in feature_names
        if name not in excluded and name in FEATURE_NAMES_ES
    ]
    return plottable, uncatalogued


# Shared sizing for the three "Análisis semanal de alertas" charts so their
# cards render at the same height regardless of fleet size.
ALERTS_CHART_HEIGHT = 400

# Pareto chart (Distribución por unidad) styling: bars are colored per system (see
# SYSTEM_COLOR_TABLE); the cumulative-percentage line gets a contrasting color.
PARETO_LINE_COLOR = '#d08c60'
# The "Otras (n)" bar stands for several units, so it is drawn neutral instead of
# looking like one more unit.
PARETO_OTHERS_COLOR = '#9aa5b1'
# Outline drawn around the bars of the units currently filtered on.
PARETO_SELECTED_OUTLINE = '#1a252f'
# Weeks other than the filtered one fade to this opacity in the weekly chart.
WEEK_FADED_OPACITY = 0.3
# Distribución por unidad draws units individually until their running total reaches
# UNIT_CHART_TARGET_PCT of all alerts (at most UNIT_CHART_MAX_BARS bars) and folds the
# rest into "Otras (n)"; the live values come from Settings.alert_unit_chart_*. The
# rule itself is src/utils/pareto.py, shared with Informe de Confiabilidad.
UNIT_CHART_TARGET_PCT = 80.0
UNIT_CHART_MAX_BARS = 15


def create_alerts_per_unit_chart(
    alerts_df: pd.DataFrame,
    target_pct: float = UNIT_CHART_TARGET_PCT,
    max_bars: int = UNIT_CHART_MAX_BARS,
    selected_units: Iterable[str] = (),
) -> go.Figure:
    """
    Create a Pareto chart of alerts per unit: units on the X-axis sorted by
    descending alert count (bars, primary Y-axis) with a cumulative-percentage
    line (secondary Y-axis, fixed 0-100%). Each bar is stacked by system, colored
    with the fixed system colours (so its height is still the unit's alert count);
    the count above it is the unit's total. The chart has no legend: the treemap is
    the colour reference and the hover names the system and its count.

    Progressive disclosure: the busiest units get their own bar until their running
    total reaches ``target_pct`` of all alerts (never more than ``max_bars`` bars);
    the rest are summed into a single hatched, neutral "Otras (n)" bar so the axis
    stays legible on large fleets. The cumulative line still runs across every bar,
    "Otras" included, ending at 100%. A sentence above the plot states how many
    units concentrate that share (the share actually reached when the cap, not the
    target, stopped the bars). Bars carry the unit id in ``customdata`` (None for
    "Otras") so clicks can filter by unit.

    The two Y-axes scale independently: the primary axis fits the largest
    unit's count (not the total alert count), so bars stay readable instead
    of being compressed near the bottom for fleets with many total alerts.

    Renders responsively (no fixed pixel width) so the whole Pareto - every
    bar plus the secondary axis - fits inside the fixed-height card without
    horizontal scrolling; tick/label density and on-bar text shrink or drop
    as the bar count grows (only reachable with a large ``max_bars``) so labels
    stay readable instead of overlapping - full per-unit detail (count +
    cumulative %) is always available on hover.

    Args:
        alerts_df: DataFrame with columns ['UnitId', 'sistema']
        target_pct: Share of all alerts the individual bars should reach.
        max_bars: Most individual bars, whether or not ``target_pct`` was reached.
        selected_units: Units currently filtered on. They always get their own bar and
            are drawn at full strength while the other bars fade back.

    Returns:
        Plotly Figure with a bar + line combo chart
    """
    if alerts_df.empty:
        logger.warning("Cannot create alerts per unit chart: empty dataframe")
        return go.Figure().add_annotation(
            text=t("alerts_callbacks.no_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )

    try:
        counts = alerts_df.groupby('UnitId').size().reset_index(name='Count')
        # UnitId as tie-break so equal counts keep a stable order between renders.
        present_units = set(counts['UnitId'])
        selected_units = [unit for unit in selected_units if unit in present_units]
        split = split_pareto(counts, 'Count', 'UnitId', target_pct=target_pct, max_bars=max_bars, keep=selected_units)
        counts = with_others(split, 'Count', 'UnitId', t("alerts_charts.otras_unidades", count=split.others_count))
        counts['Count'] = counts['Count'].astype(int)
        # ``Unit`` is None on the aggregate: it stands for several units, so a click on
        # it must not resolve to any one of them.
        counts['Unit'] = counts['UnitId']
        has_others = split.has_others
        if has_others:
            counts.loc[counts.index[-1], 'Unit'] = None

        total = int(counts['Count'].sum())
        counts['CumulativePct'] = (counts['Count'].cumsum() / total * 100) if total else 0.0
        # Guard against float drift so the last point always reads exactly 100%.
        if len(counts):
            counts.loc[counts.index[-1], 'CumulativePct'] = 100.0
        # One unit id per bar for click-to-filter; None (JSON null) on "Otras".
        unit_customdata = [[unit if pd.notna(unit) else None] for unit in counts['Unit']]

        unit_count = len(counts)
        max_count = int(counts['Count'].max()) if unit_count else 0
        # Shrink tick/value fonts (and rotate on-bar values) as the fleet
        # grows, so labels keep fitting the fixed card width without
        # overlapping - unit-level detail is still always available on hover.
        if unit_count <= 12:
            tick_font_size, value_font_size = 11, 11
        elif unit_count <= 25:
            tick_font_size, value_font_size = 10, 9
        elif unit_count <= 45:
            tick_font_size, value_font_size = 8, 8
        else:
            tick_font_size, value_font_size = 7, 7

        # Above this many units, on-bar count labels start to overlap - drop
        # them and lean on hover instead of forcing every label into view.
        show_bar_text = unit_count <= 25
        bar_text = counts['Count'].map(lambda value: f'{int(value)}') if show_bar_text else None

        # Cumulative-% labels are shown for at most ~12 points, evenly spaced,
        # always including the last (100%) point - the rest stay hover-only
        # so dense fleets don't stack overlapping percentage labels.
        label_step = max(1, math.ceil(unit_count / 12)) if unit_count else 1
        cumulative_text = [
            f'{value:.0f}%' if (index % label_step == 0 or index == unit_count - 1) else ''
            for index, value in enumerate(counts['CumulativePct'])
        ]

        # Primary axis is independent of the secondary (0-100%) axis: it
        # fits the largest bar with headroom, so bars stay legible instead
        # of compressing toward the bottom as total alert count grows.
        axis_max = (max_count * 1.15) if max_count else 1

        # Each unit's bar is stacked by system, in the fixed colours every system chart
        # uses, so a unit's total height is still its alert count. The "Otras (n)"
        # aggregate spans several units and stays one neutral, hatched bar.
        unit_labels = counts['UnitId'].tolist()
        drawn_units = unit_labels[:-1] if has_others else unit_labels
        by_system = alerts_df[alerts_df['UnitId'].isin(drawn_units)]
        stored_systems = _stored_systems(by_system)
        per_system = (
            by_system.assign(_system_display=stored_systems.map(translate_system_label))
            .groupby(['UnitId', '_system_display']).size().unstack(fill_value=0)
            .reindex(drawn_units, fill_value=0)
        )
        # Stacked in the colour table's order, each in its fixed colour (see SYSTEM_COLOR_TABLE).
        systems = [label for label in system_display_order(stored_systems) if label in per_system.columns]
        system_colors = system_display_colors(stored_systems)
        drawn_customdata = unit_customdata[:len(drawn_units)]
        selected = set(selected_units)

        fig = make_subplots(specs=[[{"secondary_y": True}]])
        for system in systems:
            base_color = system_colors[system]
            if selected:
                # Selected bars keep the full color and an outline; the rest fade back.
                faded = light_tint(base_color, 0.6)
                marker_color = [base_color if unit in selected else faded for unit in drawn_units]
                marker_line = dict(width=[2.5 if unit in selected else 0 for unit in drawn_units], color=PARETO_SELECTED_OUTLINE)
            else:
                marker_color, marker_line = base_color, None
            fig.add_trace(
                go.Bar(
                    x=drawn_units,
                    y=per_system[system].astype(int),
                    name=system,
                    legendgroup=system,
                    marker_color=marker_color,
                    marker_line=marker_line,
                    customdata=drawn_customdata,
                    cliponaxis=False,
                    hovertemplate=t("alerts_charts.unit_system_hover"),
                ),
                secondary_y=False,
            )
        if has_others:
            # Hatched and outlined so it cannot pass for one more unit (Plotly bars
            # cannot take a dashed border).
            fig.add_trace(
                go.Bar(
                    x=[unit_labels[-1]],
                    y=[int(counts['Count'].iloc[-1])],
                    name=unit_labels[-1],
                    showlegend=False,
                    marker_color=PARETO_OTHERS_COLOR,
                    marker_line=dict(width=1.5, color=PARETO_SELECTED_OUTLINE),
                    marker_pattern=dict(shape='/', fgcolor=PARETO_OTHERS_COLOR, bgcolor='white', size=7, solidity=0.4),
                    customdata=[[None]],
                    cliponaxis=False,
                    hovertemplate=t("alerts_charts.alertas_extra_extra"),
                ),
                secondary_y=False,
            )
        # Stacked segments cannot carry an outside label, so each bar's total is a
        # text-only trace sitting on top of it.
        fig.add_trace(
            go.Scatter(
                x=unit_labels,
                y=counts['Count'],
                mode='text',
                text=bar_text,
                textposition='top center',
                textfont=dict(size=value_font_size, color='#2c3e50'),
                showlegend=False,
                hoverinfo='skip',
                cliponaxis=False,
            ),
            secondary_y=False,
        )
        fig.add_trace(
            go.Scatter(
                x=counts['UnitId'],
                y=counts['CumulativePct'],
                customdata=unit_customdata,
                name=t("tab_mantenciones_general.acumulado"),
                mode='lines+markers+text',
                text=cumulative_text,
                textposition='top center',
                textfont=dict(size=value_font_size, color=PARETO_LINE_COLOR),
                line=dict(color=PARETO_LINE_COLOR, width=2),
                marker=dict(size=6, color=PARETO_LINE_COLOR),
                cliponaxis=False,
                hovertemplate=t("alerts_charts.acumulado_extra_extra"),
            ),
            secondary_y=True,
        )

        xaxis_kwargs = dict(
            title_text=t("alerts_charts.identificador_de_unidad"),
            type='category',
            # Bars are separate traces now, so pin the Pareto order (busiest first, "Otras" last).
            categoryorder='array',
            categoryarray=unit_labels,
            tickangle=-45,
            tickfont=dict(size=tick_font_size),
        )
        if unit_count > 40:
            # Thin out the X-axis tick labels (not the bars themselves) once
            # there are too many units for every label to stay readable.
            xaxis_kwargs.update(tickmode='linear', dtick=math.ceil(unit_count / 40))
        fig.update_xaxes(**xaxis_kwargs)
        fig.update_yaxes(
            title_text=t("alerts_charts.numero_de_alertas"),
            range=[0, axis_max],
            nticks=6,
            secondary_y=False,
        )
        fig.update_yaxes(
            title_text=t("alerts_charts.porcentaje_acumulado"),
            range=[0, 100],
            tickvals=[0, 20, 40, 60, 80, 100],
            ticksuffix='%',
            secondary_y=True,
        )
        # No legend: the treemap next to this chart is the colour reference, and the hover
        # names the system and its count. The cumulative line is told by its axis title.
        fig.update_layout(
            template='plotly_white',
            barmode='stack',
            showlegend=False,
            height=ALERTS_CHART_HEIGHT,
            margin=dict(l=55, r=55, t=55, b=80),
            hovermode='x unified',
        )
        fig.add_annotation(
            text=summary_text(split, t("pareto.noun_alerts")),
            xref="paper", yref="paper", x=0, y=1.0, xanchor="left", yanchor="bottom",
            showarrow=False, font=dict(size=12, color='#2c3e50'),
        )

        logger.info("Created alerts per unit Pareto chart successfully")
        return fig

    except Exception as e:
        logger.error(f"Error creating alerts per unit chart: {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def create_alerts_per_month_chart(alerts_df: pd.DataFrame) -> go.Figure:
    """
    Create vertical bar chart showing distribution of alerts per month.
    
    Args:
        alerts_df: DataFrame with columns ['Month', 'sistema']
    
    Returns:
        Plotly Figure with vertical bar chart
    """
    if alerts_df.empty:
        logger.warning("Cannot create alerts per month chart: empty dataframe")
        return go.Figure().add_annotation(
            text=t("alerts_callbacks.no_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )
    
    try:
        # Count alerts per month and translated display system.
        alerts_per_month = alerts_df.copy()
        stored_systems = _stored_systems(alerts_per_month)
        alerts_per_month['_system_display'] = stored_systems.map(translate_system_label)
        alerts_per_month = alerts_per_month.groupby(
            ['Month', '_system_display']
        ).size().reset_index(name='Count')
        alerts_per_month['Month_str'] = alerts_per_month['Month'].astype(str)

        # Stack the systems in the colour table's order.
        alerts_per_month['_system_display'] = pd.Categorical(
            alerts_per_month['_system_display'],
            categories=system_display_order(stored_systems),
            ordered=True
        )
        alerts_per_month = alerts_per_month.sort_values('_system_display')
        
        # Create vertical bar chart
        fig = px.bar(
            alerts_per_month,
            x='Month_str',
            y='Count',
            color='_system_display',
            title=None,
            labels={'Month_str': t("tab_mantenciones_general.mes"), 'Count': t("alerts_charts.numero_de_alertas"), '_system_display': t("alerts_general.filter_system")},
            template='plotly_white',
            height=500,
            color_discrete_map=system_display_colors(stored_systems)
        )
        # Horizontal, compact legend at top right
        fig.update_layout(
            xaxis_tickangle=-45,
            showlegend=True,
            legend=dict(
                title=t("alerts_general.filter_system"),
                orientation='h',
                x=1,
                y=1.08,
                xanchor='right',
                yanchor='bottom',
                font=dict(size=11),
                itemwidth=80
            ),
            hovermode='x unified'
        )
        
        logger.info("Created alerts per month chart successfully")
        return fig
    
    except Exception as e:
        logger.error(f"Error creating alerts per month chart: {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def create_alerts_per_week_chart(
    alerts_df: pd.DataFrame, selected_week: Optional[str] = None, week_range: Optional[tuple] = None,
    mark_empty_weeks: bool = False,
    show_legend: bool = True,
) -> go.Figure:
    """Create a weekly stacked alert evolution chart.

    ``selected_week`` (the ISO date of the filtered week's Monday) is drawn at full
    strength while the other weeks fade back. ``week_range`` is a (first, last) pair of
    timestamps the x axis must cover even where ``alerts_df`` has no alerts, so that
    filtering on another dimension thins the bars without dropping weeks off the axis.
    ``mark_empty_weeks`` writes a "0" on the axis of every week without alerts, so an empty
    week reads as a value rather than as a missing bar.

    Each system is stacked in the colour table's order and drawn in its fixed colour
    (see SYSTEM_COLOR_TABLE). ``show_legend=False`` drops the legend where another chart
    already explains the colours (Vista General, next to the treemap); the hover still
    names the system and its count. Resumen > Unidad keeps the default, since nothing
    explains the colours there.
    """
    if alerts_df is None or alerts_df.empty:
        return go.Figure().add_annotation(text=t("alerts_charts.no_hay_alertas_para_el_periodo"), x=0.5, y=0.5, showarrow=False)
    frame = alerts_df.copy()
    timestamp = pd.to_datetime(frame.get('Timestamp'), errors='coerce')
    frame = frame.loc[timestamp.notna()].copy()
    frame['_week_start'] = timestamp.loc[frame.index].dt.to_period('W-SUN').dt.start_time
    stored_systems = _stored_systems(frame)
    frame['_system_display'] = stored_systems.map(translate_system_label)
    grouped = frame.groupby(['_week_start', '_system_display']).size().reset_index(name='Count')
    first_week, last_week = frame['_week_start'].min(), frame['_week_start'].max()
    if week_range is not None:
        extent = pd.to_datetime(list(week_range), errors='coerce').dropna()
        if len(extent):
            first_week = min(first_week, extent.min().to_period('W-SUN').start_time)
            last_week = max(last_week, extent.max().to_period('W-SUN').start_time)
    weeks = pd.date_range(first_week, last_week, freq='7D')
    systems = system_display_order(stored_systems)
    full = pd.MultiIndex.from_product([weeks, systems], names=['_week_start', '_system_display']).to_frame(index=False)
    grouped = full.merge(grouped, how='left', on=['_week_start', '_system_display']).fillna({'Count': 0})
    grouped['Semana'] = grouped['_week_start'].dt.strftime('%d/%m')
    grouped['_week_start_iso'] = grouped['_week_start'].dt.strftime('%Y-%m-%d')
    # Blank labels for zero-filled (week, system) combos so empty stack
    # segments don't render a dangling "0" at the baseline.
    grouped['_label'] = grouped['Count'].apply(lambda count: '' if count <= 0 else f'{int(count)}')
    fig = px.bar(
        grouped,
        x='Semana',
        y='Count',
        color='_system_display',
        barmode='stack',
        text='_label',
        labels={'Semana': t("alerts_charts.week"), 'Count': t("erp.source.alertas"), '_system_display': t("alerts_general.filter_system")},
        color_discrete_map=system_display_colors(stored_systems),
        category_orders={'_system_display': systems},
        template='plotly_white',
        height=ALERTS_CHART_HEIGHT,
        custom_data=['_week_start_iso'],
    )
    fig.update_traces(
        textposition='auto',
        insidetextfont=dict(size=10, color='white'),
        outsidetextfont=dict(size=10, color='#2c3e50'),
        cliponaxis=False,
        hovertemplate=t("alerts_charts.weekly_hover"),
    )
    if selected_week:
        for trace in fig.data:
            is_selected = [week[0] == selected_week for week in trace.customdata]
            trace.marker.opacity = [1.0 if chosen else WEEK_FADED_OPACITY for chosen in is_selected]
            trace.marker.line = dict(width=[2.5 if chosen else 0 for chosen in is_selected], color=PARETO_SELECTED_OUTLINE)
    # A single-system client sees every stacked bar in one color anyway, so
    # the "Sistema" legend is redundant - only show it once there's more
    # than one system to actually distinguish.
    show_legend = show_legend and len(systems) >= 2
    fig.update_layout(
        margin=dict(l=40, r=10, t=14 if show_legend else 8, b=48),
        showlegend=show_legend,
        legend=dict(orientation='h', y=1.08, x=1, xanchor='right', yanchor='bottom', font=dict(size=10)),
        hovermode='x unified',
    )
    if mark_empty_weeks:
        totals = grouped.groupby('Semana', sort=False)['Count'].sum()
        for week_label in totals.index[totals <= 0]:
            fig.add_annotation(x=week_label, y=0, text='0', showarrow=False, yshift=10,
                               font=dict(size=10, color='#4b5563'))
    return fig


def create_trigger_distribution_treemap(alerts_df: pd.DataFrame) -> go.Figure:
    """
    Create treemap showing distribution of alert triggers.
    
    Args:
        alerts_df: DataFrame with column ['Trigger_type']
    
    Returns:
        Plotly Figure with treemap
    """
    if alerts_df.empty:
        logger.warning("Cannot create trigger distribution treemap: empty dataframe")
        return go.Figure().add_annotation(
            text=t("alerts_callbacks.no_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )
    
    try:
        # Count alerts by trigger type
        trigger_counts = alerts_df['Trigger_type'].value_counts().reset_index()
        trigger_counts.columns = ['Trigger_type', 'Frequency']
        
        # Create treemap (no frequency bar, just label)
        fig = px.treemap(
            trigger_counts,
            path=['Trigger_type'],
            values='Frequency',
            title=None,
            color_discrete_sequence=['#3498db'],
            height=500
        )
        fig.update_traces(
            textinfo='label+percent parent',
            textfont_size=14
        )
        fig.update_layout(showlegend=False)
        logger.info("Created trigger distribution treemap successfully")
        return fig
    
    except Exception as e:
        logger.error(f"Error creating trigger distribution treemap: {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def create_sensor_trends_chart(
    telemetry_values: pd.DataFrame,
    telemetry_states: pd.DataFrame,
    limits_config: pd.DataFrame,
    unit_id: str,
    sensor_columns: List[str],
    alert_time: datetime,
    window_start: datetime,
    window_end: datetime,
    feature_names: Dict[str, str]
) -> go.Figure:
    """
    **DEPRECATED**: Use create_sensor_trends_chart_golden() instead.
    
    Old implementation: Create multi-panel time series chart showing sensor trends with limits.
    This function loads from silver layer and performs complex merging operations.
    
    Args:
        telemetry_values: DataFrame with telemetry sensor values
        telemetry_states: DataFrame with operational states
        limits_config: DataFrame with sensor limits
        unit_id: Unit identifier
        sensor_columns: List of sensor column names to display
        alert_time: Alert timestamp
        window_start: Start of time window
        window_end: End of time window
        feature_names: Dictionary mapping feature codes to Spanish names
    
    Returns:
        Plotly Figure with subplots (one per sensor)
    """
    if telemetry_values.empty:
        logger.warning("Cannot create sensor trends chart: empty telemetry values")
        return go.Figure().add_annotation(
            text=t("alerts_charts.no_telemetry_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )
    
    try:
        # Filter data for unit and time window
        unit_data = telemetry_values[
            (telemetry_values['Unit'] == unit_id) &
            (telemetry_values['Fecha'] >= window_start) &
            (telemetry_values['Fecha'] <= window_end)
        ].copy()
        
        # Merge with states
        if not telemetry_states.empty:
            unit_data = unit_data.merge(
                telemetry_states[['Fecha', 'Unit', 'Estado', 'EstadoCarga']],
                on=['Fecha', 'Unit'],
                how='left'
            )
        
        if unit_data.empty:
            logger.warning("No telemetry data in time window")
            return go.Figure().add_annotation(
                text=t("alerts_charts.no_data_in_time_window"),
                xref="paper", yref="paper",
                x=0.5, y=0.5, showarrow=False
            )
        
        # Merge limits into unit_data
        if not limits_config.empty:
            unit_limits = limits_config[limits_config['Unit'] == unit_id].copy()
            
            for sensor in sensor_columns:
                feature_limits = unit_limits[unit_limits['Feature'] == sensor].copy()
                
                if not feature_limits.empty:
                    feature_limits = feature_limits.rename(columns={
                        'Limit_Lower': f'{sensor}_Lower',
                        'Limit_Upper': f'{sensor}_Upper'
                    })
                    
                    unit_data = unit_data.merge(
                        feature_limits[['Estado', 'EstadoCarga', f'{sensor}_Lower', f'{sensor}_Upper']],
                        on=['Estado', 'EstadoCarga'],
                        how='left'
                    )
        
        # Create subplots
        fig = make_subplots(
            rows=len(sensor_columns),
            cols=1,
            shared_xaxes=True,
            subplot_titles=[feature_names.get(sensor, sensor) for sensor in sensor_columns],
            vertical_spacing=0.08
        )
        
        # Plot each sensor
        for idx, sensor in enumerate(sensor_columns, 1):
            sensor_name = feature_names.get(sensor, sensor)
            
            # Plot data points colored by operational state
            for estado in unit_data['Estado'].dropna().unique():
                estado_data = unit_data[unit_data['Estado'] == estado]
                
                fig.add_trace(
                    go.Scatter(
                        x=estado_data['Fecha'],
                        y=estado_data[sensor],
                        mode='markers',
                        name=f'{estado}',
                        legendgroup=estado,
                        showlegend=(idx == 1),  # Only show legend for first subplot
                        marker=dict(
                            color=_state_color(estado),
                            size=6
                        ),
                        hovertemplate=(
                            f'<b>{sensor_name}</b><br>' +
                            t("alerts_charts.hora_br") +
                            t("alerts_charts.valor_br") +
                            t("alerts_charts.estado_br", estado=estado) +
                            '<extra></extra>'
                        )
                    ),
                    row=idx,
                    col=1
                )
            
            # Plot continuous limit lines
            lower_col = f'{sensor}_Lower'
            upper_col = f'{sensor}_Upper'
            
            if lower_col in unit_data.columns and unit_data[lower_col].notna().any():
                fig.add_trace(
                    go.Scatter(
                        x=unit_data['Fecha'],
                        y=unit_data[lower_col],
                        mode='lines',
                        name=t("alerts_charts.limite_inferior"),
                        legendgroup='limits',
                        showlegend=(idx == 1),
                        line=dict(color='red', width=2, dash='dash'),
                        hovertemplate=t("alerts_charts.limite_inferior_extra_extra")
                    ),
                    row=idx,
                    col=1
                )
            
            if upper_col in unit_data.columns and unit_data[upper_col].notna().any():
                fig.add_trace(
                    go.Scatter(
                        x=unit_data['Fecha'],
                        y=unit_data[upper_col],
                        mode='lines',
                        name=t("alerts_charts.limite_superior"),
                        legendgroup='limits',
                        showlegend=(idx == 1),
                        line=dict(color='red', width=2, dash='dash'),
                        hovertemplate=t("alerts_charts.limite_superior_extra_extra")
                    ),
                    row=idx,
                    col=1
                )
            
            # Add alert time marker
            y_min = unit_data[sensor].min()
            y_max = unit_data[sensor].max()
            
            if lower_col in unit_data.columns and unit_data[lower_col].notna().any():
                y_min = min(y_min, unit_data[lower_col].min())
            if upper_col in unit_data.columns and unit_data[upper_col].notna().any():
                y_max = max(y_max, unit_data[upper_col].max())
            
            if pd.notna(y_min) and pd.notna(y_max):
                y_range = y_max - y_min if y_max != y_min else 1
                y_extended_min = y_min - (0.1 * y_range)
                y_extended_max = y_max + (0.1 * y_range)
                
                fig.add_trace(
                    go.Scatter(
                        x=[alert_time, alert_time],
                        y=[y_extended_min, y_extended_max],
                        mode='lines',
                        name=t("alerts_charts.alerta"),
                        legendgroup='alert',
                        showlegend=(idx == 1),
                        line=dict(color='orange', width=3),
                        hovertemplate=t("alerts_charts.momento_de_alerta_extra_extra", alert_time=alert_time)
                    ),
                    row=idx,
                    col=1
                )
        
        # Update layout
        fig.update_layout(
            title={
                'text': t("alerts_charts.analisis_de_tendencias", unit_id=unit_id),
                'x': 0.5,
                'xanchor': 'center',
                'font': dict(size=16, color='#2c3e50')
            },
            height=300 * len(sensor_columns),
            template='plotly_white',
            hovermode='x unified',
            margin=dict(l=60, r=20, t=50, b=40)
        )
        
        # Update axes
        fig.update_xaxes(
            title_text=t("alerts_charts.hora"),
            showgrid=True,
            gridwidth=1,
            gridcolor='#ecf0f1',
            row=len(sensor_columns),
            col=1
        )
        
        for i in range(1, len(sensor_columns) + 1):
            fig.update_yaxes(
                title_text=t("alerts_charts.valor"),
                showgrid=True,
                gridwidth=1,
                gridcolor='#ecf0f1',
                row=i,
                col=1
            )
        
        logger.info(f"Created sensor trends chart with {len(sensor_columns)} sensors")
        return fig
    
    except Exception as e:
        logger.error(f"Error creating sensor trends chart: {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def create_gps_route_map(
    telemetry_values: pd.DataFrame,
    unit_id: str,
    alert_time: datetime,
    window_start: datetime,
    window_end: datetime,
    mapbox_token: str
) -> go.Figure:
    """
    **DEPRECATED**: Use create_gps_route_map_golden() instead.
    
    Old implementation: Create GPS route map with alert location.
    This function loads from silver layer and performs filtering operations.
    
    Args:
        telemetry_values: DataFrame with GPS columns (GPSLat, GPSLon, Fecha)
        unit_id: Unit identifier
        alert_time: Alert timestamp
        window_start: Start of time window
        window_end: End of time window
        mapbox_token: Mapbox access token
    
    Returns:
        Plotly Figure with GPS map
    """
    if telemetry_values.empty:
        logger.warning("Cannot create GPS map: empty telemetry values")
        return go.Figure().add_annotation(
            text=t("alerts_charts.no_gps_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )
    
    try:
        # Filter data
        unit_data = telemetry_values[
            (telemetry_values['Unit'] == unit_id) &
            (telemetry_values['Fecha'] >= window_start) &
            (telemetry_values['Fecha'] <= window_end)
        ].copy()
        
        gps_data = unit_data.dropna(subset=['GPSLat', 'GPSLon']).copy()
        
        if gps_data.empty:
            logger.warning("No GPS data in time window")
            return go.Figure().add_annotation(
                text=t("alerts_charts.no_gps_data_in_time_window"),
                xref="paper", yref="paper",
                x=0.5, y=0.5, showarrow=False
            )
        
        # Normalize time for color gradient
        time_min = gps_data['Fecha'].min()
        time_max = gps_data['Fecha'].max()
        
        if time_max > time_min:
            gps_data['TimeNorm'] = (gps_data['Fecha'] - time_min) / (time_max - time_min)
        else:
            gps_data['TimeNorm'] = 0.5
        
        # Create map
        fig = go.Figure()
        
        # Add route line
        fig.add_trace(go.Scattermapbox(
            lat=gps_data['GPSLat'],
            lon=gps_data['GPSLon'],
            mode='lines',
            line=dict(width=2, color='rgba(100, 100, 100, 0.5)'),
            showlegend=False,
            hoverinfo='skip'
        ))
        
        # Add colored points
        fig.add_trace(go.Scattermapbox(
            lat=gps_data['GPSLat'],
            lon=gps_data['GPSLon'],
            mode='markers',
            marker=dict(
                size=10,
                color=gps_data['TimeNorm'],
                colorscale='Reds',
                showscale=False
            ),
            showlegend=False,
            text=gps_data['Fecha'].dt.strftime('%H:%M:%S'),
            hovertemplate=t("alerts_charts.hora_extra_extra")
        ))
        
        # Add alert marker
        alert_idx = (gps_data['Fecha'] - alert_time).abs().argmin()
        alert_point = gps_data.iloc[alert_idx]
        
        fig.add_trace(go.Scattermapbox(
            lat=[alert_point['GPSLat']],
            lon=[alert_point['GPSLon']],
            mode='markers',
            marker=dict(
                size=25,
                color='black',
                symbol='marker'
            ),
            showlegend=False,
            text=[t("alerts_charts.alerta_2", alert_time_strftim=alert_time.strftime('%H:%M:%S'))],
            hovertemplate='%{text}<extra></extra>'
        ))
        
        fig.update_layout(
            mapbox=dict(
                accesstoken=mapbox_token,
                style="satellite-streets",
                center=dict(
                    lat=gps_data['GPSLat'].mean(),
                    lon=gps_data['GPSLon'].mean()
                ),
                zoom=14
            ),
            title=t("alerts_charts.ruta_gps_vista_satelital"),
            height=600,
            margin=dict(l=0, r=0, t=40, b=0),
            showlegend=False
        )
        
        logger.info(f"Created GPS route map with {len(gps_data)} points")
        return fig
    
    except Exception as e:
        logger.error(f"Error creating GPS route map: {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def create_oil_radar_chart(oil_report: pd.Series, essay_cols: List[str]) -> go.Figure:
    """
    Create radar chart showing oil essay levels.
    
    Args:
        oil_report: Series with oil report data
        essay_cols: List of essay column names (ending with _ppm)
    
    Returns:
        Plotly Figure with radar chart
    """
    # Check if data is available (Series doesn't have .empty attribute)
    if oil_report is None or len(oil_report) == 0 or not essay_cols:
        logger.warning("Cannot create oil radar chart: empty data or no essay columns")
        return go.Figure().add_annotation(
            text=t("alerts_charts.no_oil_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )
    
    try:
        fig = go.Figure()
        
        # Get values for each essay column
        r_values = [float(oil_report.get(col, 0)) if pd.notna(oil_report.get(col, 0)) else 0 for col in essay_cols]
        theta_values = [col.replace('_ppm', '').replace('_', ' ').title() for col in essay_cols]
        
        # Calculate max value for scale (ensure at least 1 for visibility)
        max_value = max(r_values) if max(r_values) > 0 else 1
        
        # Add actual values
        fig.add_trace(go.Scatterpolar(
            r=r_values,
            theta=theta_values,
            fill='toself',
            name=t("alerts_charts.valores_actuales"),
            line_color='#3498db',
            hovertemplate=t("alerts_charts.b_b_br_valor_ppm_extra")
        ))
        
        fig.update_layout(
            polar=dict(
                radialaxis=dict(
                    visible=True,
                    range=[0, max_value * 1.2]
                )
            ),
            title=t("alerts_charts.analisis_de_aceite_niveles_de_elementos"),
            height=500,
            showlegend=True
        )
        
        logger.info(f"Created oil radar chart successfully with {len(essay_cols)} essays")
        return fig
    
    except Exception as e:
        logger.error(f"Error creating oil radar chart: {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def first_signal_key(trigger_var) -> Optional[str]:
    """Return the raw (untranslated) code for only the *first* Señal/Variable
    on an alert row's ``Trigger_Var``.

    ``Trigger_Var`` is a real Golden-layer column but isn't uniform: Capstone
    stores a bare scalar code, CDA/Emin store a string-serialized Python list
    (mixed telemetry+tribology alerts can carry several signals in one row).
    One alert must size exactly one treemap leaf - so only the first value is
    kept and the rest are intentionally dropped here, rather than exploding
    one alert into multiple leaves.
    """
    if trigger_var is None or (not isinstance(trigger_var, (list, tuple, set)) and pd.isna(trigger_var)):
        return None
    parsed = trigger_var
    if isinstance(parsed, str):
        try:
            parsed = ast.literal_eval(parsed)
        except (ValueError, SyntaxError):
            pass
    if isinstance(parsed, (list, tuple, set)):
        parsed = next(iter(parsed), None)
    if parsed is None:
        return None
    signal_key = str(parsed).strip()
    return signal_key or None


def _first_signal_display(trigger_var) -> Optional[str]:
    """Return the Spanish display label for `first_signal_key`."""
    key = first_signal_key(trigger_var)
    if key is None:
        return None
    return FEATURE_NAMES_ES.get(key, key)


# Filter value for alerts that carry no trigger signal. The treemap draws them as a
# leaf like any other, so that leaf needs a clickable, non-empty filter value (an empty
# one would read as "no filter").
NO_SIGNAL_KEY = '__sin_senal__'

# Treemap click-to-filter dimensions: the keys of the General tab's shared filter state
# (alerts-general-active-filters), carried in each node's ``customdata``.
TREEMAP_FILTER_SYSTEM = 'system'
TREEMAP_FILTER_TRIGGER = 'trigger'


def _subsystem_label(value) -> str:
    """Display label for a raw ``subsistema`` value.

    Capstone publishes lowercase ids (``oil_filter``) that the catalog translates
    (``alerts_charts.subsystem_<id>``); other clients publish readable names that pass
    through unchanged. An id missing from the catalog is reformatted, never shown raw.
    """
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return t("alerts_charts.sin_subsistema")
    raw = str(value).strip()
    if not raw:
        return t("alerts_charts.sin_subsistema")
    key = re.sub(r'[\s-]+', '_', raw.casefold())
    fallback = raw.replace('_', ' ').capitalize() if raw == raw.lower() else raw
    return t_or(f"alerts_charts.subsystem_{key}", fallback)


def _text_color_on(background: str) -> str:
    """Dark or white text, whichever reads on a ``#rrggbb`` background."""
    red, green, blue = (int(background.lstrip('#')[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return '#1a252f' if 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.55 else '#ffffff'


def _wrap_cell_label(label: str, width: int = 16) -> str:
    """Break a cell label over lines (Plotly's ``<br>``) so it needs a narrower cell to
    be drawn; a label that still does not fit is hidden, never clipped."""
    return '<br>'.join(textwrap.wrap(label, width=width, break_long_words=False)) or label


def create_system_signal_treemap(
    alerts_df: pd.DataFrame, selected_system: Optional[str] = None, selected_trigger: Optional[str] = None,
) -> go.Figure:
    """
    Create a three-level treemap of alerts, area sized by alert count:
    Sistema -> Subsistema -> Señal gatillo (trigger).

    The hierarchy is read from the data (``sistema``, ``subsistema`` and the first
    signal of ``Trigger_Var``), so it grows or shrinks with the fleet: no category is
    listed here. A missing ``subsistema`` column or value falls under "Sin subsistema".

    Each alert contributes to exactly one leaf: when ``Trigger_Var`` carries several
    signals only the first is used (see `first_signal_key`), so the treemap's total
    area always equals the total alert count - no alert is double-counted.

    Click-to-filter: every node's ``customdata`` is ``[filter key, filter value]``,
    which the General tab feeds to the same toggle as every other chart. System cells
    filter by ``system`` (the displayed label) and trigger cells by ``trigger`` (the raw
    signal code, ``NO_SIGNAL_KEY`` when absent). Subsystem cells are a visual grouping
    only - their ``customdata`` is empty, so a click on one filters nothing.

    Selected state: ``selected_system`` / ``selected_trigger`` (the General tab's filters)
    never remove cells - the whole tree stays drawn so the selection has something to be
    compared with. The selected cell gets an outline, the cells that lead to or sit under
    it keep their color and every other cell fades back.

    Every cell has a hover with its full system / subsystem / trigger path and count; the
    inline label is drawn only where it fits (``uniformtext`` hides the rest instead of
    shrinking or clipping it).

    Args:
        alerts_df: DataFrame with columns ['sistema', 'Trigger_Var'] and, optionally, 'subsistema'

    Returns:
        Plotly Figure with a go.Treemap
    """
    if alerts_df.empty:
        logger.warning("Cannot create system/signal treemap: empty dataframe")
        return go.Figure().add_annotation(
            text=t("alerts_callbacks.no_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )

    try:
        frame = alerts_df.copy()
        frame['_system'] = frame['sistema'].map(translate_system_label)
        subsystem = frame['subsistema'] if 'subsistema' in frame.columns else pd.Series(None, index=frame.index, dtype=object)
        frame['_subsystem'] = subsystem.map(_subsystem_label)
        trigger_var = frame['Trigger_Var'] if 'Trigger_Var' in frame.columns else pd.Series(None, index=frame.index, dtype=object)
        frame['_signal_key'] = trigger_var.map(first_signal_key).fillna(NO_SIGNAL_KEY)

        total = len(frame)
        leaves = frame.groupby(['_system', '_subsystem', '_signal_key'], sort=False).size().reset_index(name='Count')
        # Each system root keeps its fixed colour (SYSTEM_COLOR_TABLE); the subsystem and
        # signal cells below it are lighter tints of it.
        root_colors = system_display_colors(_stored_systems(frame))

        def signal_label(key: str) -> str:
            return t("alerts_report.sin_senal_registrada") if key == NO_SIGNAL_KEY else FEATURE_NAMES_ES.get(key, key)

        dim_system = t("alerts_general.filter_system")
        dim_subsystem = t("alerts_general.filter_subsystem")
        dim_trigger = t("alerts_general.filter_trigger")

        ids, labels, parents, values, colors, hover_text, node_text, node_filter = [], [], [], [], [], [], [], []
        outline_widths = []
        has_selection = bool(selected_system or selected_trigger)

        def leaf_in_selection(system, key):
            return (not selected_system or system == selected_system) and (not selected_trigger or key == selected_trigger)

        def add_node(node_id, label, parent, count, color, path_lines, text, filter_target, active=True, selected=False):
            if has_selection and not active:
                color = light_tint(color, 0.7)
            outline_widths.append(3 if selected else 1)
            share = t("alerts_charts.treemap_hover_tail", count=count, pct=count / total * 100 if total else 0.0)
            ids.append(node_id)
            labels.append(label)
            parents.append(parent)
            values.append(count)
            colors.append(color)
            hover_text.append("<br>".join([*path_lines, share]))
            node_text.append(text)
            node_filter.append(filter_target)

        # Ids are positional ("0", "0/1", "0/1/2"), so two cells can never collide on a
        # shared name (the same subsystem under two systems, a signal under two subsystems).
        system_totals = leaves.groupby('_system', sort=False)['Count'].sum().sort_values(ascending=False)
        for system_index, (system, system_count) in enumerate(system_totals.items()):
            system_id = str(system_index)
            base_color = root_colors.get(system, UNMAPPED_SYSTEM_COLOR)
            system_line = f"<b>{dim_system}:</b> {system}"
            system_leaves = leaves[leaves['_system'] == system]
            leaf_active = [leaf_in_selection(system, key) for key in system_leaves['_signal_key']]
            add_node(
                system_id, system, '', int(system_count), base_color, [system_line],
                f"{system} ({int(system_count)})", [TREEMAP_FILTER_SYSTEM, system],
                active=any(leaf_active), selected=bool(selected_system) and system == selected_system and not selected_trigger,
            )

            subsystem_totals = system_leaves.groupby('_subsystem', sort=False)['Count'].sum().sort_values(ascending=False)
            for subsystem_index, (subsystem_name, subsystem_count) in enumerate(subsystem_totals.items()):
                subsystem_id = f"{system_id}/{subsystem_index}"
                subsystem_line = f"<b>{dim_subsystem}:</b> {subsystem_name}"
                signal_rows = system_leaves[system_leaves['_subsystem'] == subsystem_name].sort_values('Count', ascending=False)
                add_node(
                    subsystem_id, subsystem_name, system_id, int(subsystem_count), light_tint(base_color, 0.3),
                    [system_line, subsystem_line], f"{subsystem_name} ({int(subsystem_count)})", ['', ''],
                    active=any(leaf_in_selection(system, key) for key in signal_rows['_signal_key']),
                )

                for signal_index, signal_row in enumerate(signal_rows.to_dict('records')):
                    key = signal_row['_signal_key']
                    label = signal_label(key)
                    count = int(signal_row['Count'])
                    add_node(
                        f"{subsystem_id}/{signal_index}", label, subsystem_id, count,
                        light_tint(base_color, 0.62),
                        [system_line, subsystem_line, f"<b>{dim_trigger}:</b> {label}"],
                        f"{_wrap_cell_label(label)}<br>{count}", [TREEMAP_FILTER_TRIGGER, key],
                        active=leaf_in_selection(system, key),
                        selected=bool(selected_trigger) and leaf_in_selection(system, key),
                    )

        fig = go.Figure(
            go.Treemap(
                ids=ids,
                labels=labels,
                parents=parents,
                values=values,
                branchvalues='total',
                marker=dict(
                    colors=colors,
                    line=dict(width=outline_widths, color=[PARETO_SELECTED_OUTLINE if width > 1 else 'white' for width in outline_widths]),
                    pad=dict(t=22, l=3, r=3, b=3),
                ),
                customdata=node_filter,
                text=node_text,
                texttemplate='%{text}',
                hovertext=hover_text,
                hoverinfo='text',
                textfont=dict(size=12, color=[_text_color_on(color) for color in colors]),
                maxdepth=-1,
                pathbar=dict(visible=True, thickness=18),
            )
        )
        fig.update_layout(
            template='plotly_white',
            height=ALERTS_CHART_HEIGHT,
            margin=dict(l=5, r=5, t=5, b=5),
            # Draw a label only where it fits at a readable size; every cell keeps its hover.
            uniformtext=dict(minsize=10, mode='hide'),
        )
        logger.info("Created system/subsystem/signal treemap successfully")
        return fig

    except Exception as e:
        logger.error(f"Error creating system/signal treemap: {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def _split_gap_segments(df: pd.DataFrame, time_col: str) -> List[pd.DataFrame]:
    """Split a time-sorted dataframe into contiguous chunks wherever the gap
    between consecutive samples exceeds ~3x the series' median sampling
    interval. Used so real data gaps render as a visible break in the line
    instead of a straight connector implying data that doesn't exist.
    """
    if len(df) < 2:
        return [df]
    deltas = df[time_col].diff().dt.total_seconds()
    median_interval = deltas.iloc[1:].median()
    if not median_interval or median_interval <= 0:
        return [df]
    gap_threshold = median_interval * 3
    segment_id = (deltas > gap_threshold).cumsum()
    return [group for _, group in df.groupby(segment_id)]


# Main signal line style (REQ-AD-02): gray, reduced thickness, shared by
# both clients so CDA and Capstone render identically (REQ-AD-01).
SIGNAL_LINE_COLOR = '#95a5a6'
SIGNAL_LINE_WIDTH = 1.3

# Limit lines must stand out against the (now thin, gray) signal line rather
# than blend in with it.
LIMIT_LINE_WIDTH = 3

# Trigger emphasis uses a color reserved for "this is the panel that
# matters" that doesn't collide with any state/limit semantic (green/
# orange/gray/red/purple), so highlighting the trigger never reads as an
# upper-limit cue.
TRIGGER_ACCENT_COLOR = '#2980b9'

# ================================
# NEW GOLDEN LAYER CHART FUNCTIONS
# ================================

def create_sensor_trends_chart_golden(
    alert_data: pd.DataFrame,
    feature_names: List[str],
    unit_id: str,
    alert_time: datetime,
    feature_name_map: Optional[Dict[str, str]] = None,
    client: Optional[str] = None
) -> go.Figure:
    """
    Create multi-panel time series chart using pre-processed golden layer data.
    
    Args:
        alert_data: DataFrame with alert data from golden layer
        feature_names: List of feature names to plot
        unit_id: Unit identifier
        alert_time: Alert timestamp
        feature_name_map: Dictionary mapping feature codes to Spanish names
    
    Returns:
        Plotly Figure with subplots (one per sensor)
    """
    if alert_data.empty or not feature_names:
        logger.warning("Cannot create sensor trends chart: empty data or no features")
        return go.Figure().add_annotation(
            text=t("alerts_charts.no_sensor_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )
    try:
        is_capstone = str(client or '').strip().upper() == 'CAPSTONE'
        # Filter data to M1 minutes before and M2 minutes after alert
        M1 = 90  # minutes before alert
        M2 = 10   # minutes after alert
        time_window_start = alert_time - timedelta(minutes=M1)
        time_window_end = alert_time + timedelta(minutes=M2)
        
        alert_data_filtered = alert_data[
            (alert_data['TimeStart'] >= time_window_start) &
            (alert_data['TimeStart'] <= time_window_end)
        ].copy()
        
        if alert_data_filtered.empty:
            logger.warning(f"No data in time window [{time_window_start}, {time_window_end}]")
            return go.Figure().add_annotation(
                text=t("alerts_charts.no_sensor_data_in_time_window"),
                xref="paper", yref="paper",
                x=0.5, y=0.5, showarrow=False
            )
        
        # Use filtered data for plotting
        alert_data = alert_data_filtered

        # W34-06: the window above compares in UTC-naive (unchanged) — this
        # is the last point that matters. From here on the axis itself is
        # what a person reads, so it — and alert_time, which everything
        # below measures itself against (the highlight box, the trigger
        # lookup by nearest time) — shift to local wall-clock time together.
        # A fixed offset shift does not change relative deltas (gap
        # detection, the +/-30s highlight box width), so nothing downstream
        # needs to know this happened.
        alert_data = alert_data.copy()
        alert_data['TimeStart'] = to_local_naive(alert_data['TimeStart'])
        alert_time = to_local_naive(alert_time)

        # REQ-AD-03: the trigger panel is emphasized by *position* (always
        # first) plus a stronger title -- resolved once, up front.
        trigger_feature = None
        if 'Trigger' in alert_data.columns and not alert_data['Trigger'].empty:
            raw_trigger = alert_data['Trigger'].iloc[0]
            if pd.notna(raw_trigger):
                trigger_feature = str(raw_trigger).strip().casefold()

        # Resolve each panel's columns (incl. Capstone alias fallback) up
        # front so both the ordering below and the plotting loop share the
        # same resolved column names.
        panel_specs = []
        for feature in feature_names:
            value_col = f'{feature}_Value'
            upper_col = f'{feature}_Upper_Limit'
            lower_col = f'{feature}_Lower_Limit'
            display_name = feature_name_map.get(feature, feature) if feature_name_map else feature
            if is_capstone:
                # Capstone may expose the same context signal under the
                # legacy CDA aliases. Prefer the canonical ETL column, but
                # fall back to the alias when the canonical series is empty.
                alias = {'engine_speed_rpm': 'EngSpd', 'engine_load_pct': 'EngLoad'}.get(feature)
                if alias:
                    canonical_has_values = (
                        value_col in alert_data.columns
                        and pd.to_numeric(alert_data[value_col], errors='coerce').notna().any()
                    )
                    if not canonical_has_values and f'{alias}_Value' in alert_data.columns:
                        value_col = f'{alias}_Value'
                        upper_col = f'{alias}_Upper_Limit'
                        lower_col = f'{alias}_Lower_Limit'
            is_trigger = (
                trigger_feature is not None
                and trigger_feature == str(feature).strip().casefold()
            )
            title = t("alerts_charts.b_gatillo_b", display_name=display_name) if is_trigger else display_name

            panel_specs.append(dict(
                feature=feature,
                value_col=value_col,
                upper_col=upper_col,
                lower_col=lower_col,
                display_name=display_name,
                is_trigger=is_trigger,
                title=title,
            ))

        # Emphasize the trigger through position: it always renders as the
        # first time series, ahead of the remaining signals in their
        # original order -- no extra chart decoration needed to spot it.
        panel_specs.sort(key=lambda spec: not spec['is_trigger'])

        subplot_titles = [spec['title'] for spec in panel_specs]

        # Plotly limits vertical_spacing to 1 / (rows - 1). Charts can expose
        # many mapped signals, so keep spacing tight to fit more signals in
        # the first viewport, regardless of client (REQ-AD-01).
        panel_count = len(panel_specs)
        vertical_spacing = 0.1 if panel_count <= 1 else min(0.035, 0.85 / (panel_count - 1))
        fig = make_subplots(
            rows=panel_count,
            cols=1,
            shared_xaxes=True,
            subplot_titles=subplot_titles,
            vertical_spacing=vertical_spacing
        )
        # Only the subplot-title annotations exist at this point; anything
        # added later (e.g. the "Alerta" time labels) must not be swept up
        # by the title-styling loop further down.
        title_annotation_count = len(fig['layout']['annotations'])

        limit_legend_shown = False

        # Plot each feature
        for idx, spec in enumerate(panel_specs, 1):
            feature = spec['feature']
            value_col = spec['value_col']
            upper_col = spec['upper_col']
            lower_col = spec['lower_col']
            display_name = spec['display_name']
            is_trigger_feature = spec['is_trigger']

            if value_col not in alert_data.columns:
                logger.warning("Skipping feature without value column: %s", feature)
                continue
            # One continuous signal per variable, rendered identically for
            # every client (REQ-AD-01). State is retained in hover metadata
            # and represented via explicit legend swatches below.
            value_columns = ['TimeStart', value_col]
            if 'State' in alert_data.columns:
                value_columns.append('State')
            value_data = alert_data[value_columns].copy()
            value_data[value_col] = pd.to_numeric(value_data[value_col], errors='coerce')
            value_data = value_data.dropna(subset=['TimeStart', value_col]).sort_values('TimeStart')
            if value_data.empty:
                continue
            if 'State' not in value_data.columns:
                value_data['State'] = ''
            value_data['_state_label'] = value_data['State'].map(
                lambda state: _state_label(state) if str(state).strip() else ''
            )
            value_data['_state_color'] = value_data['State'].map(
                lambda state: _state_color(state) if str(state).strip() else SIGNAL_LINE_COLOR
            )

            # REQ-AD-03: the trigger panel keeps the same state palette but
            # renders with a heavier line/marker so it reads as "the panel
            # that matters" without recoloring the signal itself.
            line_width = SIGNAL_LINE_WIDTH * 1.8 if is_trigger_feature else SIGNAL_LINE_WIDTH
            marker_size = 8 if is_trigger_feature else 6
            marker_line_width = 1.5 if is_trigger_feature else 1

            # REQ-AD-02: break the line at real time gaps instead of
            # connecting them, by rendering one trace per contiguous segment.
            for segment in _split_gap_segments(value_data, 'TimeStart'):
                fig.add_trace(
                    go.Scatter(
                        x=segment['TimeStart'],
                        y=segment[value_col],
                        mode='lines+markers',
                        name=display_name,
                        showlegend=False,
                        customdata=segment['_state_label'].to_numpy(),
                        marker=dict(
                            size=marker_size,
                            color=segment['_state_color'].to_numpy(),
                            line=dict(width=marker_line_width, color='white')
                        ),
                        line=dict(color=SIGNAL_LINE_COLOR, width=line_width),
                        hovertemplate=(
                            f'<b>{display_name}</b><br>' +
                            t("alerts_charts.hora_br_2") +
                            t("alerts_charts.valor_br") +
                            t("alerts_charts.estado_br_2") +
                            '<extra></extra>'
                        )
                    ),
                    row=idx,
                    col=1
                )

            # Highlight rectangle around the alert moment, only on the panel
            # of the feature that actually triggered the alert -- 30s
            # before/after the alert timestamp on the x-axis, and (alert
            # value +/- 1) on the y-axis. Uses the trigger accent color
            # (blue), never red, so it can't be mistaken for the
            # upper-limit semantic.
            if is_trigger_feature:
                time_deltas = (value_data['TimeStart'] - alert_time).abs()
                nearest_idx = time_deltas.idxmin()
                alert_value = value_data.loc[nearest_idx, value_col]
                if pd.notna(alert_value):
                    fig.add_shape(
                        type='rect',
                        x0=alert_time - timedelta(seconds=30),
                        x1=alert_time + timedelta(seconds=30),
                        y0=alert_value - 1,
                        y1=alert_value + 1,
                        line=dict(color=TRIGGER_ACCENT_COLOR, width=3),
                        fillcolor='rgba(41, 128, 185, 0.2)',
                        layer='above',
                        row=idx,
                        col=1
                    )
            # Plot limits (SECONDARY PRIORITY - Visually lighter), also
            # gap-segmented so a missing limit window doesn't draw a
            # straight connector across it.
            for limit_col, limit_label, dash_style in (
                (lower_col, t("alerts_charts.limite_inferior"), 'dash'),
                (upper_col, t("alerts_charts.limite_superior"), 'dash'),
            ):
                if limit_col not in alert_data.columns or not alert_data[limit_col].notna().any():
                    continue
                limit_data = alert_data[['TimeStart', limit_col]].dropna(subset=[limit_col]).sort_values('TimeStart')
                for segment in _split_gap_segments(limit_data, 'TimeStart'):
                    fig.add_trace(
                        go.Scatter(
                            x=segment['TimeStart'],
                            y=segment[limit_col],
                            mode='lines',
                            name=t("alerts_charts.limite"),
                            legendgroup='limits',
                            showlegend=not limit_legend_shown,
                            line=dict(
                                color='rgba(231, 76, 60, 0.4)',
                                width=LIMIT_LINE_WIDTH,
                                dash=dash_style
                            ),
                            hovertemplate=(
                                limit_label + '<br>' +
                                t("alerts_charts.hora_br_2") +
                                t("alerts_charts.valor_br") +
                                '<extra></extra>'
                            )
                        ),
                        row=idx,
                        col=1
                    )
                    limit_legend_shown = True

        # Add state swatches after the real sensor traces so they cannot
        # interfere with the first subplot's data rendering (both clients,
        # REQ-AD-01).
        state_values = alert_data.get(
            'State', pd.Series(index=alert_data.index, dtype='object')
        ).fillna('').astype(str)
        seen_states = []
        for raw_state in state_values.tolist():
            if raw_state and raw_state not in seen_states:
                seen_states.append(raw_state)
        for raw_state in reversed(seen_states):
            state_label = _state_label(raw_state)
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode='markers',
                    name=state_label,
                    legendgroup=raw_state,
                    marker=dict(
                        size=8,
                        color=_state_color(raw_state),
                        line=dict(width=1, color='white')
                    ),
                    hoverinfo='skip',
                    showlegend=True
                ),
                row=1,
                col=1
            )

        # Update layout with proper spacing and horizontal legend at the
        # bottom (below the last subplot's x-axis labels). Compact
        # per-panel height/margins so more signals fit in the first
        # viewport, while staying readable for markers and hover targets.
        fig.update_layout(
            height=150 + 130 * panel_count,
            template='plotly_white',
            showlegend=True,  # Show legend for state colors and limits
            legend=dict(
                orientation='h',  # Horizontal orientation
                traceorder='reversed',
                yanchor='top',
                y=-0.06,
                xanchor='center',
                x=0.5,
                entrywidth=90,
                entrywidthmode='pixels',
                font=dict(size=10),
                bgcolor='rgba(255, 255, 255, 0.9)',
                bordercolor='#e0e0e0',
                borderwidth=1
            ),
            margin=dict(l=55, r=25, t=30, b=60),
            hovermode='x unified',
        )

        # The alert-context header (above the card) and subplot titles
        # identify the chart; avoid a second global title covering the
        # first panel or the legend (both clients, REQ-AD-01).
        fig.layout.title = None

        # Add alert time vertical lines as shapes (full height in each
        # subplot), each carrying a visible "Alerta" label so the reference
        # is unambiguous on every panel.
        for idx in range(1, panel_count + 1):
            xref = 'x' if idx == 1 else f'x{idx}'
            yref = 'y' if idx == 1 else f'y{idx}'
            fig.add_shape(
                type='line',
                x0=alert_time,
                x1=alert_time,
                y0=0,
                y1=1,
                yref=f'{yref} domain',
                line=dict(color='rgba(128, 128, 128, 0.6)', width=2.5, dash='dot'),
                row=idx,
                col=1
            )
            fig.add_annotation(
                x=alert_time,
                y=1,
                xref=xref,
                yref=f'{yref} domain',
                text=t("erp.condition.alerta"),
                showarrow=False,
                xanchor='left',
                yanchor='top',
                font=dict(size=9, color='#7f8c8d', family='Arial, sans-serif'),
                bgcolor='rgba(255, 255, 255, 0.75)',
                borderpad=1
            )

        # Update subplot backgrounds for better separation. Trigger
        # emphasis comes from position (first panel) and the title, not
        # from a per-panel highlight, so every panel shares the same
        # subtle background.
        for idx in range(1, panel_count + 1):
            xref = 'x' if idx == 1 else f'x{idx}'
            yref = 'y' if idx == 1 else f'y{idx}'

            fig.add_shape(
                type='rect',
                xref=f'{xref} domain',
                yref=f'{yref} domain',
                x0=0, x1=1,
                y0=0, y1=1,
                fillcolor='rgba(248, 249, 250, 0.5)',
                layer='below',
                line_width=0,
                row=idx,
                col=1
            )

        # Update x and y axes for better readability
        fig.update_xaxes(
            showgrid=True,
            gridwidth=1,
            gridcolor='rgba(220, 220, 220, 0.5)',
            showline=True,
            linewidth=1,
            linecolor='#e0e0e0'
        )
        
        fig.update_yaxes(
            showgrid=True,
            gridwidth=1,
            gridcolor='rgba(220, 220, 220, 0.5)',
            showline=True,
            linewidth=1,
            linecolor='#e0e0e0',
            title_font=dict(size=11)
        )
        
        # Style subplot titles (annotations). Only the first
        # `title_annotation_count` annotations are subplot titles -- the
        # "Alerta" time labels added above keep their own smaller styling
        # and must not be swept up here. The trigger panel gets a bolder,
        # accent-colored title (REQ-AD-03: stronger title).
        for i, annotation in enumerate(fig['layout']['annotations'][:title_annotation_count]):
            is_trigger = panel_specs[i]['is_trigger']
            annotation['font'] = (
                dict(size=14, color=TRIGGER_ACCENT_COLOR, family='Arial, sans-serif')
                if is_trigger
                else dict(size=12, color='#2c3e50', family='Arial, sans-serif')
            )
            annotation['xanchor'] = 'center'
            annotation['yanchor'] = 'bottom'

        logger.info(f"Created sensor trends chart (golden layer) with {len(feature_names)} features")
        return fig
    
    except Exception as e:
        logger.error(f"Error creating sensor trends chart (golden layer): {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def create_gps_route_map_golden(
    alert_data: pd.DataFrame,
    unit_id: str,
    alert_time: datetime,
    mapbox_token: str
) -> go.Figure:
    """
    Create the GPS map of the alert's location (a single marker, no route) using
    pre-processed golden layer data.

    Args:
        alert_data: DataFrame with GPS data from golden layer
        unit_id: Unit identifier
        alert_time: Alert timestamp
        mapbox_token: Mapbox access token
    
    Returns:
        Plotly Figure with GPS map
    """
    if alert_data.empty:
        logger.warning("Cannot create GPS map: empty data")
        return go.Figure().add_annotation(
            text=t("alerts_charts.no_gps_data_available"),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )
    
    try:
        # Filter data to M1 minutes before alert (GPS shows route only up to alert time)
        M1 = 90  # minutes before alert
        time_window_start = alert_time - timedelta(minutes=M1)
        
        alert_data_filtered = alert_data[
            (alert_data['TimeStart'] >= time_window_start) &
            (alert_data['TimeStart'] <= alert_time)
        ].copy()
        alert_data_filtered.sort_values('TimeStart', inplace=True)
        
        # Filter GPS data
        gps_data = alert_data_filtered.dropna(subset=['GPSLat', 'GPSLon']).copy()
        
        if gps_data.empty:
            logger.warning("No GPS data with valid coordinates")
            return go.Figure().add_annotation(
                text=t("alerts_charts.no_gps_data_with_valid_coordinates"),
                xref="paper", yref="paper",
                x=0.5, y=0.5, showarrow=False
            )
        
        # Only the alert's own location is drawn (no route): the GPS fix closest to alert_time.
        # The window/closest-point math stays in UTC-naive; local time is applied only to the
        # hover text below.
        alert_idx = (gps_data['TimeStart'] - alert_time).abs().argmin()
        alert_point = gps_data.iloc[alert_idx]

        fig = go.Figure()

        # Add white border circle first (bottom layer) for alert point
        fig.add_trace(go.Scattermapbox(
            lat=[alert_point['GPSLat']],
            lon=[alert_point['GPSLon']],
            mode='markers',
            marker=dict(
                size=35,
                color='white',
                opacity=0.9,
                symbol='circle',
                allowoverlap=True
            ),
            showlegend=False,
            hoverinfo='skip'
        ))
        
        # Add red circle on top for alert point
        fig.add_trace(go.Scattermapbox(
            lat=[alert_point['GPSLat']],
            lon=[alert_point['GPSLon']],
            mode='markers',
            marker=dict(
                size=25,
                color='red',
                symbol='circle',
                allowoverlap=True
            ),
            showlegend=False,
            text=[t("alerts_charts.alerta_3", to_local_naive_ale=to_local_naive(alert_time).strftime('%H:%M:%S'))],
            hovertemplate='%{text}<extra></extra>'
        ))
        
        fig.update_layout(
            mapbox=dict(
                accesstoken=mapbox_token,
                style="satellite-streets",
                center=dict(
                    lat=float(alert_point['GPSLat']),
                    lon=float(alert_point['GPSLon'])
                ),
                zoom=15
            ),
            title=None,
            height=600,
            margin=dict(l=0, r=0, t=10, b=0),
            showlegend=False
        )

        logger.info("Created GPS alert-location map (golden layer)")
        return fig

    except Exception as e:
        logger.error(f"Error creating GPS alert-location map (golden layer): {e}")
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(e)),
            xref="paper", yref="paper",
            x=0.5, y=0.5, showarrow=False
        )


def _first_numeric_context_value(alert_point: pd.Series, column_names: List[str]) -> Optional[float]:
    """Return the first non-null numeric context value from candidate columns."""
    for column_name in column_names:
        if column_name not in alert_point.index:
            continue

        raw_value = alert_point[column_name]
        if pd.isna(raw_value):
            continue

        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            logger.warning(
                "Ignoring non-numeric context value in %s: %r",
                column_name,
                raw_value,
            )
            continue

        if pd.notna(value):
            logger.info("Found context value in column: %s with value: %s", column_name, value)
            return value

    return None


# Context indicators describe the operating conditions at the alert moment; they
# are not severity-scored, so every tile uses the same informational tint instead
# of the red/amber/green palette.
CONTEXT_TILE_BACKGROUND = '#f0f8ff'
# At or above this engine load the unit counts as running at full load.
FULL_LOAD_THRESHOLD_PCT = 95


def _context_tile(icon: str, label: str, value: str, caption: Optional[str] = None) -> dbc.Card:
    """Standard KPI tile (ui_notes.md "Summary Statistics Cards") for a context indicator."""
    return dbc.Card([
        dbc.CardBody([
            html.Div([
                html.I(className=f"fas {icon} fa-2x text-info mb-2"),
                html.H6(label, className="text-muted text-uppercase mb-2",
                        style={'fontSize': '0.85rem', 'letterSpacing': '0.5px'}),
                html.H3(value, className="mb-0 fw-bold context-tile__value"),
                html.Small(caption, className="text-muted d-block mt-2 context-tile__caption") if caption else None,
            ], className="text-center")
        ])
    ], className="shadow-sm border-0 context-tile", style={'backgroundColor': CONTEXT_TILE_BACKGROUND})


def create_context_kpis_cards_golden(
    alert_data: pd.DataFrame,
    alert_time: pd.Timestamp,
    trigger: str
) -> dbc.Row:
    """
    Create KPI cards using pre-processed golden layer data.
    Shows 4 KPIs: Elevación, Carga (Payload), Carga de Motor, Velocidad de Motor.
    
    Args:
        alert_data: DataFrame with golden layer data
        alert_time: Alert timestamp
        trigger: Trigger feature name
    
    Returns:
        Bootstrap Row with 4 KPI cards
    """
    if alert_data.empty:
        return dbc.Alert(t("alerts_tables.no_hay_datos_de_contexto_disponibles"), color="info")
    
    try:
        # Sort by time
        alert_data = alert_data.sort_values('TimeStart').reset_index(drop=True)
        
        # Find point closest to alert time
        alert_data['time_diff'] = abs((alert_data['TimeStart'] - alert_time).dt.total_seconds())
        alert_idx = alert_data['time_diff'].idxmin()
        alert_point = alert_data.iloc[alert_idx]
        
        # KPI 1: Elevación
        elevation_status = t("alerts_tables.plano")

        if 'GPSElevation' in alert_data.columns:
            before_data = alert_data[alert_data['TimeStart'] < alert_time]
            after_data = alert_data[alert_data['TimeStart'] >= alert_time]

            if not before_data.empty and not after_data.empty:
                elevation_before = before_data['GPSElevation'].tail(5).mean()
                elevation_after = after_data['GPSElevation'].head(5).mean()

                if pd.notna(elevation_before) and pd.notna(elevation_after):
                    gradient = (elevation_after - elevation_before) / 5

                    if gradient > 0.05:
                        elevation_status = t("alerts_tables.subiendo")
                    elif gradient < -0.05:
                        elevation_status = t("alerts_tables.bajando")

        # The shared catalog texts carry a leading arrow emoji; the tile has its own icon.
        elevation_status = re.sub(r'^[^\w]+', '', elevation_status)

        # KPI 2: Carga (Payload)
        payload_value = alert_point.get('Payload_Value', 'N/A')
        if pd.isna(payload_value):
            payload_value = 'N/A'
        else:
            # Round to 0 decimals if numeric
            try:
                payload_value = f"{float(payload_value):.0f} t"
            except (TypeError, ValueError):
                pass

        # KPI 3: Carga de Motor (EngLoad)
        engine_load = "N/A"
        engine_load_caption = None

        # Log available columns for debugging
        logger.info(f"Available columns for KPI: {list(alert_point.index)[:10]}...")  # First 10 columns

        # Capstone publishes canonical snake_case signals and may also carry
        # the legacy aliases. Prefer the canonical contract, while retaining
        # the aliases used by the CDA golden layer.
        engload_cols = [
            'engine_load_pct_Value',
            'EngLoad_Value',
            'engine_load_pct',
            'EngLoad',
            'Engine Load',
            'EngineLoad',
        ]
        engload_value = _first_numeric_context_value(alert_point, engload_cols)

        if engload_value is not None:
            engine_load = f"{engload_value:.0f}%"
            # A bare "100%" reads as an alarm; say what it means at the alert moment.
            engine_load_caption = (
                t("alerts_charts.carga_motor_plena")
                if engload_value >= FULL_LOAD_THRESHOLD_PCT
                else t("alerts_charts.carga_motor_contexto")
            )
        else:
            logger.warning("EngLoad_Value not found in data or is NaN")

        # KPI 4: Velocidad de Motor (EngSpd)
        engine_rpm = "N/A"

        rpm_value = _first_numeric_context_value(
            alert_point,
            [
                'engine_speed_rpm_Value',
                'EngSpd_Value',
                'engine_speed_rpm',
                'EngSpd',
            ],
        )
        if rpm_value is not None:
            engine_rpm = f"{rpm_value:.0f} RPM"

        # Four tiles of one style, stacked in a single column.
        return html.Div([
            html.Div(_context_tile("fa-mountain", t("alerts_charts.elevacion"), elevation_status), className="mb-3"),
            html.Div(_context_tile("fa-weight-hanging", t("alerts_charts.carga"), payload_value), className="mb-3"),
            html.Div(_context_tile("fa-cog", t("alerts_charts.carga_de_motor"), engine_load,
                                   caption=engine_load_caption), className="mb-3"),
            html.Div(_context_tile("fa-tachometer-alt", t("alerts_charts.velocidad_motor"), engine_rpm)),
        ])

    except Exception as e:
        logger.error(f"Error creating context KPIs (golden): {e}")
        return dbc.Alert(t("alerts_charts.error_al_crear_kpis_de_contexto", str_e=str(e)), color="danger")