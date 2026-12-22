"""One severity scale for the whole dashboard (ui_notes_improved.md §1.1 and §1.2).

Any value-driven metric (a score, a ranking, a unit status) takes its colors from here - never a
one-off palette per card. Import this anywhere a computed metric needs a color:

    from shared.severity import SEVERITY_TIERS, classify_severity

If a tab needs different thresholds than another, that is a parameter of `classify_severity`,
not a reason to invent a new palette.
"""

SEVERITY_TIERS = {
    "bajo":     {"bg": "#dcfce7", "text": "#15803d", "border": "#86efac", "fill": "#16a34a", "label": "Bajo"},
    "atencion": {"bg": "#fef3c7", "text": "#92400e", "border": "#fde68a", "fill": "#f59e0b", "label": "Atención"},
    "alto":     {"bg": "#fee2e2", "text": "#b91c1c", "border": "#fca5a5", "fill": "#dc2626", "label": "Alto"},
}


def classify_severity(value, low_max=40, high_min=70):
    """Map a 0-100 score to a tier.

    Thresholds (40/70) are placeholders from the Evidencia mockup - CONFIRM with the team before
    relying on them anywhere (ui_notes_improved.md §10). The Oil frequency panel passes its own
    (`low_max=80, high_min=100`).
    """
    if value < low_max:
        return "bajo"
    if value < high_min:
        return "atencion"
    return "alto"


# §1.2: a unit/alert status surface has three tiers, not two, so the worst one keeps headroom.
# `normal` is quiet (no alarm color at all), `anormal` is amber/orange, `critico` is the deep red.
STATUS_TIERS = {
    "normal":  {"bg": "#ffffff", "text": "#0f172a", "border": "#d1d5db",
                "badge_bg": "#dcfce7", "badge_text": "#15803d"},
    "anormal": {"bg": "#c2410c", "text": "#ffffff", "border": "#c2410c",
                "badge_bg": "rgba(255,255,255,.16)", "badge_text": "#ffffff"},
    "critico": {"bg": "#b91c1c", "text": "#ffffff", "border": "#b91c1c",
                "badge_bg": "rgba(255,255,255,.16)", "badge_text": "#ffffff"},
    # Neutral, not a severity: a subject with no usable data (Monitor de Telemetría). It sits outside the
    # normal/anormal/critico ladder so "no data" is never read as "healthy" nor as "worse than abnormal".
    "sin_datos": {"bg": "#f1f5f9", "text": "#0f172a", "border": "#cbd5e1",
                  "badge_bg": "#e2e8f0", "badge_text": "#475569"},
}

# The Oil status words (Normal / Alerta / Anormal) onto those tiers. The mapping was approved with
# the requirement: Alerta is the orange tier and Anormal the deep red one.
STATUS_TIER_BY_ESTADO = {"Normal": "normal", "Alerta": "anormal", "Anormal": "critico"}

# The tinted component cells keep three tints, taken from the severity tiers.
SEVERITY_TIER_BY_ESTADO = {"Normal": "bajo", "Alerta": "atencion", "Anormal": "alto"}


# ── EMIN condition levels (Análisis Histórico de Flota) ──────────────────────────────────────────
# The producer publishes a level per unit (clear / monitor / alert / critical). The four levels map
# onto the shared tiers so a level has one colour and one word everywhere it appears. "clear"
# (Sin hallazgos) is a known zero, not a severity: it takes the neutral tone, not a green one.
# The Puntos de Riesgo bands (1-10 / 11-28 / 29+) are parameters of `classify_condition_level`,
# passed in from the published model, never written into a view.
NEUTRAL_TIER = {"bg": "#f1f5f9", "text": "#334155", "border": "#cbd5e1", "fill": "#94a3b8", "label": "Neutral"}

CONDITION_LEVELS = ("critical", "alert", "monitor", "clear")  # worst first, the display order
CONDITION_LEVEL_TIER = {"critical": "alto", "alert": "atencion", "monitor": "bajo", "clear": None}
# The unit banner has three tiers: only Alerta and Crítico raise it above the quiet one.
CONDITION_LEVEL_STATUS_TIER = {"critical": "critico", "alert": "anormal", "monitor": "normal", "clear": "normal"}


def condition_level_tone(level):
    """The chip/fill colours of a condition level; the neutral tone for 'clear' and for no level."""
    tier = CONDITION_LEVEL_TIER.get(level)
    return SEVERITY_TIERS[tier] if tier else NEUTRAL_TIER


def classify_condition_level(points, alert_min=None, critical_min=None):
    """Level of a Puntos de Riesgo value. `alert_min` / `critical_min` come from the published model
    (11 and 29 in the pilot); when omitted they come from `shared.risk_thresholds`, the one place that
    also feeds the scatter zones and the e-mails. ``None`` points mean the unit was not evaluated."""
    if points is None:
        return None
    if alert_min is None or critical_min is None:
        from shared.risk_thresholds import get_risk_thresholds
        limits = get_risk_thresholds()
        alert_min = limits.alert_min if alert_min is None else alert_min
        critical_min = limits.red_min if critical_min is None else critical_min
    if points >= critical_min:
        return "critical"
    if points >= alert_min:
        return "alert"
    return "monitor" if points > 0 else "clear"
