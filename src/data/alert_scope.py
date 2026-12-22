"""Scope consolidated alerts before any downstream aggregation."""

import pandas as pd


def scope_alerts(frame: pd.DataFrame, client: str) -> pd.DataFrame:
    """EMIN includes only explicitly mechanical alerts."""
    if (client or '').strip().lower() != 'emin':
        return frame
    if 'tipo_alerta' not in frame.columns:
        return frame.iloc[0:0]
    return frame.loc[frame['tipo_alerta'].eq('Mecánica').fillna(False)]
